//! WebSocket audio front for the WhatsApp call pipeline.
//!
//! Sits between the Go bridge and the Python audio pipeline:
//!
//!   Go bridge  <--ws-->  voice-gateway  <--ws-->  Python pipeline
//!
//! The gateway owns the real-time audio concerns that benefit from a predictable
//! runtime: caller PCM resampling to 16 kHz, energy VAD telemetry, and a bounded
//! outbound jitter buffer with optional pacing. Control messages are forwarded in
//! order; `speaking_end`/`hangup` are delayed until buffered audio drains so the
//! bridge never truncates the tail.

use std::{
    collections::VecDeque,
    env,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc,
    },
    time::Duration,
};

use anyhow::Context;
use axum::{
    extract::{
        ws::{Message as ClientMsg, WebSocket, WebSocketUpgrade},
        State,
    },
    http::{StatusCode, Uri},
    response::{IntoResponse, Response},
    routing::get,
    Router,
};
use futures_util::{stream::SplitSink, SinkExt, StreamExt};
use serde_json::Value;
use tokio::sync::{mpsc, OwnedSemaphorePermit, Semaphore};
use tokio_tungstenite::{connect_async, tungstenite::Message as UpstreamMsg};
use tracing::{info, warn};

const TARGET_RATE: u32 = 16_000;

#[derive(Debug, Clone)]
struct Config {
    listen: String,
    upstream: String,
    max_connections: usize,
    jitter_frames: usize,
    pace_ms: u64,
    vad_threshold: f32,
}

impl Config {
    fn from_env() -> anyhow::Result<Self> {
        let upstream = env::var("VOICE_GATEWAY_UPSTREAM")
            .or_else(|_| env::var("PIPELINE_WS_URL"))
            .context("VOICE_GATEWAY_UPSTREAM is required (e.g. ws://voice-pipeline:8765/audio)")?;
        Ok(Self {
            listen: env::var("VOICE_GATEWAY_LISTEN").unwrap_or_else(|_| "0.0.0.0:8765".into()),
            upstream,
            max_connections: env_usize("VOICE_GATEWAY_MAX_CONNECTIONS", 4).max(1),
            jitter_frames: env_usize("VOICE_GATEWAY_JITTER_FRAMES", 3).max(1),
            pace_ms: env_u64("VOICE_GATEWAY_PACE_MS", 0),
            vad_threshold: env_f32("VOICE_GATEWAY_VAD_THRESHOLD", 0.015),
        })
    }
}

fn env_u64(key: &str, default: u64) -> u64 {
    env::var(key)
        .ok()
        .and_then(|v| v.trim().parse().ok())
        .unwrap_or(default)
}

fn env_usize(key: &str, default: usize) -> usize {
    env::var(key)
        .ok()
        .and_then(|v| v.trim().parse().ok())
        .unwrap_or(default)
}

fn env_f32(key: &str, default: f32) -> f32 {
    env::var(key)
        .ok()
        .and_then(|v| v.trim().parse().ok())
        .unwrap_or(default)
}

#[derive(Default)]
struct Stats {
    connections: AtomicU64,
    active: AtomicU64,
    frames_in: AtomicU64,
    frames_out: AtomicU64,
    speech_frames: AtomicU64,
    frames_dropped: AtomicU64,
    resampled_frames: AtomicU64,
}

struct App {
    cfg: Config,
    sem: Arc<Semaphore>,
    stats: Arc<Stats>,
}

enum OutMsg {
    Binary(Vec<u8>),
    Text(String),
    Close,
}

struct EnergyVad {
    threshold: f32,
}

impl EnergyVad {
    fn new(threshold: f32) -> Self {
        Self {
            threshold: threshold.max(0.0),
        }
    }

    fn is_speech(&self, data: &[u8]) -> bool {
        let mut sum = 0.0f64;
        let mut count = 0usize;
        for chunk in data.chunks_exact(2) {
            let sample = i16::from_le_bytes([chunk[0], chunk[1]]) as f64 / 32768.0;
            sum += sample * sample;
            count += 1;
        }
        if count == 0 {
            return false;
        }
        ((sum / count as f64).sqrt() as f32) >= self.threshold
    }
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info")),
        )
        .init();

    let cfg = Config::from_env()?;
    let app = Arc::new(App {
        sem: Arc::new(Semaphore::new(cfg.max_connections)),
        stats: Arc::new(Stats::default()),
        cfg,
    });

    let router = Router::new()
        .route("/healthz", get(health))
        .route("/stats", get(stats))
        .route("/audio", get(ws_handler))
        .fallback(get(ws_handler))
        .with_state(app.clone());

    let listener = tokio::net::TcpListener::bind(&app.cfg.listen).await?;
    info!(
        listen = %app.cfg.listen,
        upstream = %app.cfg.upstream,
        max_connections = app.cfg.max_connections,
        jitter_frames = app.cfg.jitter_frames,
        pace_ms = app.cfg.pace_ms,
        "voice gateway listening"
    );

    axum::serve(listener, router)
        .with_graceful_shutdown(shutdown_signal())
        .await?;
    Ok(())
}

async fn health(State(app): State<Arc<App>>) -> impl IntoResponse {
    axum::Json(serde_json::json!({
        "status": "ok",
        "upstream": app.cfg.upstream,
        "active": app.stats.active.load(Ordering::Relaxed),
    }))
}

async fn stats(State(app): State<Arc<App>>) -> impl IntoResponse {
    axum::Json(serde_json::json!({
        "upstream": app.cfg.upstream,
        "connections_total": app.stats.connections.load(Ordering::Relaxed),
        "active": app.stats.active.load(Ordering::Relaxed),
        "frames_in": app.stats.frames_in.load(Ordering::Relaxed),
        "frames_out": app.stats.frames_out.load(Ordering::Relaxed),
        "speech_frames": app.stats.speech_frames.load(Ordering::Relaxed),
        "frames_dropped": app.stats.frames_dropped.load(Ordering::Relaxed),
        "resampled_frames": app.stats.resampled_frames.load(Ordering::Relaxed),
    }))
}

async fn ws_handler(ws: WebSocketUpgrade, State(app): State<Arc<App>>, uri: Uri) -> Response {
    let permit = match app.sem.clone().try_acquire_owned() {
        Ok(permit) => permit,
        Err(_) => {
            return (StatusCode::SERVICE_UNAVAILABLE, "voice gateway at capacity").into_response()
        }
    };

    let query = uri.query().map(str::to_string);
    app.stats.connections.fetch_add(1, Ordering::Relaxed);
    app.stats.active.fetch_add(1, Ordering::Relaxed);

    ws.on_upgrade(move |socket| async move {
        let app_for_finish = app.clone();
        handle_socket(socket, app, query, permit).await;
        app_for_finish.stats.active.fetch_sub(1, Ordering::Relaxed);
    })
}

async fn handle_socket(
    socket: WebSocket,
    app: Arc<App>,
    query: Option<String>,
    _permit: OwnedSemaphorePermit,
) {
    let upstream_url = build_upstream(&app.cfg.upstream, query.as_deref());
    let upstream = match connect_async(&upstream_url).await {
        Ok((stream, _response)) => stream,
        Err(err) => {
            warn!(url = %upstream_url, error = %err, "pipeline upstream connect failed");
            let mut socket = socket;
            let _ = socket.send(ClientMsg::Close(None)).await;
            return;
        }
    };

    let (mut client_tx, mut client_rx) = socket.split();
    let (mut upstream_tx, mut upstream_rx) = upstream.split();
    let (out_tx, out_rx) = mpsc::channel::<OutMsg>(app.cfg.jitter_frames.max(8) * 4);

    // Upstream -> bounded outbound queue.
    let out_tx_upstream = out_tx.clone();
    let upstream_task = tokio::spawn(async move {
        while let Some(message) = upstream_rx.next().await {
            match message {
                Ok(UpstreamMsg::Binary(data)) => {
                    if out_tx_upstream.send(OutMsg::Binary(data)).await.is_err() {
                        break;
                    }
                }
                Ok(UpstreamMsg::Text(text)) => {
                    if out_tx_upstream.send(OutMsg::Text(text)).await.is_err() {
                        break;
                    }
                }
                Ok(UpstreamMsg::Close(_)) | Err(_) => break,
                _ => {}
            }
        }
        let _ = out_tx_upstream.send(OutMsg::Close).await;
    });
    drop(out_tx);

    // Outbound queue -> client with jitter buffering/pacing.
    let outbound_stats = app.stats.clone();
    let pace_ms = app.cfg.pace_ms;
    let jitter_frames = app.cfg.jitter_frames;
    let send_task = tokio::spawn(async move {
        send_outbound(
            &mut client_tx,
            out_rx,
            pace_ms,
            jitter_frames,
            outbound_stats,
        )
        .await;
    });

    // Client -> upstream.
    let inbound_stats = app.stats.clone();
    let vad = EnergyVad::new(app.cfg.vad_threshold);
    let mut src_rate = TARGET_RATE;

    while let Some(message) = client_rx.next().await {
        match message {
            Ok(ClientMsg::Binary(data)) => {
                let data = if src_rate != TARGET_RATE {
                    inbound_stats
                        .resampled_frames
                        .fetch_add(1, Ordering::Relaxed);
                    resample_i16(&data, src_rate, TARGET_RATE)
                } else {
                    data
                };
                if vad.is_speech(&data) {
                    inbound_stats.speech_frames.fetch_add(1, Ordering::Relaxed);
                }
                inbound_stats.frames_in.fetch_add(1, Ordering::Relaxed);
                if upstream_tx.send(UpstreamMsg::Binary(data)).await.is_err() {
                    break;
                }
            }
            Ok(ClientMsg::Text(text)) => {
                if let Ok(value) = serde_json::from_str::<Value>(&text) {
                    if value.get("type").and_then(Value::as_str) == Some("call_started") {
                        if let Some(rate) = value.get("sample_rate").and_then(Value::as_u64) {
                            if rate > 0 {
                                src_rate = rate as u32;
                            }
                        }
                    }
                }
                if upstream_tx.send(UpstreamMsg::Text(text)).await.is_err() {
                    break;
                }
            }
            Ok(ClientMsg::Ping(payload)) => {
                let _ = upstream_tx.send(UpstreamMsg::Ping(payload)).await;
            }
            Ok(ClientMsg::Pong(payload)) => {
                let _ = upstream_tx.send(UpstreamMsg::Pong(payload)).await;
            }
            Ok(ClientMsg::Close(_)) | Err(_) => break,
        }
    }

    let _ = upstream_tx.send(UpstreamMsg::Close(None)).await;
    let _ = upstream_tx.close().await;
    // The upstream may never close its side; abort it first so its outbound
    // sender drops and the send task can finish instead of waiting forever.
    upstream_task.abort();
    let _ = send_task.await;
}

async fn send_outbound(
    client_tx: &mut SplitSink<WebSocket, ClientMsg>,
    mut rx: mpsc::Receiver<OutMsg>,
    pace_ms: u64,
    jitter_frames: usize,
    stats: Arc<Stats>,
) {
    let mut audio: VecDeque<Vec<u8>> = VecDeque::new();
    let mut ticker = tokio::time::interval(Duration::from_millis(pace_ms.max(1)));
    ticker.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);

    loop {
        tokio::select! {
            maybe = rx.recv() => {
                let Some(message) = maybe else { break; };
                match message {
                    OutMsg::Binary(data) => {
                        audio.push_back(data);
                        while audio.len() > jitter_frames {
                            audio.pop_front();
                            stats.frames_dropped.fetch_add(1, Ordering::Relaxed);
                        }
                        if pace_ms == 0 && !drain_audio(client_tx, &mut audio, &stats).await {
                            break;
                        }
                    }
                    OutMsg::Text(text) => {
                        let kind = control_type(&text);
                        if kind.as_deref() == Some("flush") {
                            audio.clear();
                        }
                        if matches!(kind.as_deref(), Some("speaking_end") | Some("hangup"))
                            && !drain_audio(client_tx, &mut audio, &stats).await
                        {
                            break;
                        }
                        if client_tx.send(ClientMsg::Text(text)).await.is_err() {
                            break;
                        }
                    }
                    OutMsg::Close => {
                        let _ = drain_audio(client_tx, &mut audio, &stats).await;
                        let _ = client_tx.send(ClientMsg::Close(None)).await;
                        break;
                    }
                }
            }
            _ = ticker.tick(), if pace_ms > 0 => {
                if audio.len() > jitter_frames {
                    if let Some(frame) = audio.pop_front() {
                        if client_tx.send(ClientMsg::Binary(frame)).await.is_err() {
                            break;
                        }
                        stats.frames_out.fetch_add(1, Ordering::Relaxed);
                    }
                }
            }
        }
    }

    let _ = client_tx.close().await;
}

async fn drain_audio(
    client_tx: &mut SplitSink<WebSocket, ClientMsg>,
    audio: &mut VecDeque<Vec<u8>>,
    stats: &Stats,
) -> bool {
    while let Some(frame) = audio.pop_front() {
        if client_tx.send(ClientMsg::Binary(frame)).await.is_err() {
            return false;
        }
        stats.frames_out.fetch_add(1, Ordering::Relaxed);
    }
    true
}

fn control_type(text: &str) -> Option<String> {
    serde_json::from_str::<Value>(text).ok().and_then(|value| {
        value
            .get("type")
            .and_then(Value::as_str)
            .map(str::to_string)
    })
}

fn build_upstream(base: &str, query: Option<&str>) -> String {
    let query = query.unwrap_or("").trim_start_matches('?');
    if query.is_empty() {
        base.to_string()
    } else if base.contains('?') {
        format!("{base}&{query}")
    } else {
        format!("{base}?{query}")
    }
}

/// Linear resampling of little-endian int16 mono PCM. The production path is
/// already 16 kHz, so this mostly exists to normalise future clients.
fn resample_i16(input: &[u8], src_rate: u32, dst_rate: u32) -> Vec<u8> {
    if src_rate == dst_rate || input.len() < 4 {
        return input.to_vec();
    }
    let samples: Vec<i16> = input
        .chunks_exact(2)
        .map(|chunk| i16::from_le_bytes([chunk[0], chunk[1]]))
        .collect();
    if samples.is_empty() {
        return Vec::new();
    }
    let ratio = dst_rate as f64 / src_rate as f64;
    let out_len = ((samples.len() as f64) * ratio).round().max(1.0) as usize;
    let mut out = Vec::with_capacity(out_len * 2);
    for index in 0..out_len {
        let position = index as f64 / ratio;
        let base = position.floor() as usize;
        let frac = position - base as f64;
        let a = samples.get(base).copied().unwrap_or(0) as f64;
        let b = samples.get(base + 1).copied().unwrap_or(a as i16) as f64;
        let value = (a + (b - a) * frac).round().clamp(-32768.0, 32767.0) as i16;
        out.extend_from_slice(&value.to_le_bytes());
    }
    out
}

async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };

    #[cfg(unix)]
    let terminate = async {
        use tokio::signal::unix::{signal, SignalKind};
        if let Ok(mut sig) = signal(SignalKind::terminate()) {
            sig.recv().await;
        }
    };

    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();

    tokio::select! {
        _ = ctrl_c => {},
        _ = terminate => {},
    }
}
