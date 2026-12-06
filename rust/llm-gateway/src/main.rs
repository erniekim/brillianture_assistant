//! Streaming Ollama/LLM reverse proxy.
//!
//! Keeps upstream HTTP connections pooled, bounds concurrent generations, retries
//! connection failures before a response starts, and passes streaming bodies
//! through without buffering. The Python agent only changes its host env to point
//! at this gateway.

use std::{
    env,
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc,
    },
    time::Duration,
};

use anyhow::Context;
use axum::{
    body::Body,
    extract::{Request, State},
    http::{HeaderMap, HeaderName, Method, StatusCode},
    response::{IntoResponse, Response},
    routing::get,
    Router,
};
use futures_util::StreamExt;
use reqwest::Client;
use serde_json::json;
use tokio::sync::{OwnedSemaphorePermit, Semaphore};
use tracing::{info, warn};

#[derive(Debug, Clone)]
struct Config {
    listen: String,
    upstream: String,
    name: String,
    max_concurrency: usize,
    queue_timeout: Duration,
    connect_timeout: Duration,
    header_timeout: Duration,
    retries: u32,
    max_body: usize,
}

impl Config {
    fn from_env() -> anyhow::Result<Self> {
        let upstream = env::var("LLM_GATEWAY_UPSTREAM")
            .or_else(|_| env::var("OLLAMA_UPSTREAM"))
            .context("LLM_GATEWAY_UPSTREAM is required")?;
        Ok(Self {
            listen: env::var("LLM_GATEWAY_LISTEN").unwrap_or_else(|_| "0.0.0.0:11434".into()),
            upstream: upstream.trim_end_matches('/').to_string(),
            name: env::var("LLM_GATEWAY_NAME").unwrap_or_else(|_| "llm".into()),
            max_concurrency: env_usize("LLM_GATEWAY_MAX_CONCURRENCY", 8).max(1),
            queue_timeout: Duration::from_secs(env_u64("LLM_GATEWAY_QUEUE_TIMEOUT_SEC", 60)),
            connect_timeout: Duration::from_secs(env_u64("LLM_GATEWAY_CONNECT_TIMEOUT_SEC", 10)),
            header_timeout: Duration::from_secs(env_u64("LLM_GATEWAY_HEADER_TIMEOUT_SEC", 300)),
            retries: env_u64("LLM_GATEWAY_RETRIES", 2) as u32,
            max_body: env_usize("LLM_GATEWAY_MAX_BODY_BYTES", 64 * 1024 * 1024),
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

#[derive(Default)]
struct Stats {
    requests: AtomicU64,
    errors: AtomicU64,
    retries: AtomicU64,
    active: AtomicU64,
}

struct App {
    cfg: Config,
    client: Client,
    sem: Arc<Semaphore>,
    stats: Arc<Stats>,
}

/// Holds a concurrency permit and the active counter until the response stream
/// (including a streamed body) is finished.
struct ActiveGuard {
    _permit: OwnedSemaphorePermit,
    stats: Arc<Stats>,
}

impl Drop for ActiveGuard {
    fn drop(&mut self) {
        self.stats.active.fetch_sub(1, Ordering::Relaxed);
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
    let client = Client::builder()
        .pool_max_idle_per_host(cfg.max_concurrency * 4)
        .pool_idle_timeout(Duration::from_secs(90))
        .tcp_keepalive(Duration::from_secs(30))
        .connect_timeout(cfg.connect_timeout)
        .build()
        .context("build upstream client")?;

    let app = Arc::new(App {
        sem: Arc::new(Semaphore::new(cfg.max_concurrency)),
        client,
        stats: Arc::new(Stats::default()),
        cfg,
    });

    let router = Router::new()
        .route("/healthz", get(health))
        .route("/readyz", get(ready))
        .route("/stats", get(stats))
        .fallback(proxy)
        .with_state(app.clone());

    let listener = tokio::net::TcpListener::bind(&app.cfg.listen).await?;
    info!(
        listen = %app.cfg.listen,
        upstream = %app.cfg.upstream,
        name = %app.cfg.name,
        max_concurrency = app.cfg.max_concurrency,
        "llm gateway listening"
    );

    axum::serve(listener, router)
        .with_graceful_shutdown(shutdown_signal())
        .await?;
    Ok(())
}

/// Liveness only: the remote Ollama host may sleep, and that should not mark
/// this container unhealthy (the Python side handles upstream errors).
async fn health(State(app): State<Arc<App>>) -> impl IntoResponse {
    axum::Json(json!({
        "status": "ok",
        "name": app.cfg.name,
        "upstream": app.cfg.upstream,
    }))
}

/// Deep check that also probes the upstream `/api/version`.
async fn ready(State(app): State<Arc<App>>) -> Response {
    let url = format!("{}/api/version", app.cfg.upstream);
    let result = tokio::time::timeout(Duration::from_secs(5), app.client.get(&url).send()).await;
    match result {
        Ok(Ok(resp)) if resp.status().is_success() => (
            StatusCode::OK,
            axum::Json(json!({
                "status": "ok",
                "name": app.cfg.name,
                "upstream": app.cfg.upstream,
            })),
        )
            .into_response(),
        Ok(Ok(resp)) => (
            StatusCode::BAD_GATEWAY,
            axum::Json(json!({
                "status": "degraded",
                "code": resp.status().as_u16(),
                "upstream": app.cfg.upstream,
            })),
        )
            .into_response(),
        Ok(Err(err)) => (
            StatusCode::BAD_GATEWAY,
            axum::Json(json!({
                "status": "down",
                "error": err.to_string(),
                "upstream": app.cfg.upstream,
            })),
        )
            .into_response(),
        Err(_) => (
            StatusCode::GATEWAY_TIMEOUT,
            axum::Json(json!({"status": "timeout", "upstream": app.cfg.upstream})),
        )
            .into_response(),
    }
}

async fn stats(State(app): State<Arc<App>>) -> impl IntoResponse {
    axum::Json(json!({
        "name": app.cfg.name,
        "upstream": app.cfg.upstream,
        "max_concurrency": app.cfg.max_concurrency,
        "requests_total": app.stats.requests.load(Ordering::Relaxed),
        "errors_total": app.stats.errors.load(Ordering::Relaxed),
        "retries_total": app.stats.retries.load(Ordering::Relaxed),
        "active": app.stats.active.load(Ordering::Relaxed),
    }))
}

async fn proxy(State(app): State<Arc<App>>, req: Request) -> Response {
    let method = req.method().clone();
    let path = req
        .uri()
        .path_and_query()
        .map(|p| p.as_str().to_string())
        .unwrap_or_else(|| "/".to_string());
    let headers = req.headers().clone();

    let body = match axum::body::to_bytes(req.into_body(), app.cfg.max_body).await {
        Ok(body) => body,
        Err(err) => {
            app.stats.errors.fetch_add(1, Ordering::Relaxed);
            return json_error(
                StatusCode::PAYLOAD_TOO_LARGE,
                format!("request body too large or unreadable: {err}"),
            );
        }
    };

    app.stats.requests.fetch_add(1, Ordering::Relaxed);

    let permit =
        match tokio::time::timeout(app.cfg.queue_timeout, app.sem.clone().acquire_owned()).await {
            Ok(Ok(permit)) => permit,
            Ok(Err(_)) => {
                return json_error(StatusCode::SERVICE_UNAVAILABLE, "gateway shut down".into())
            }
            Err(_) => {
                return json_error(
                    StatusCode::TOO_MANY_REQUESTS,
                    "gateway concurrency limit reached".into(),
                )
            }
        };
    app.stats.active.fetch_add(1, Ordering::Relaxed);

    let url = format!("{}{}", app.cfg.upstream, path);
    let mut last_error: Option<String> = None;
    let mut upstream_response = None;

    for attempt in 0..=app.cfg.retries {
        let mut builder = app.client.request(method.clone(), &url);
        for (name, value) in headers.iter() {
            if !is_hop_by_hop(name) && name.as_str() != "accept-encoding" {
                builder = builder.header(name, value);
            }
        }
        if !body.is_empty() || matches!(method, Method::POST | Method::PUT | Method::PATCH) {
            builder = builder.body(body.clone());
        }

        match tokio::time::timeout(app.cfg.header_timeout, builder.send()).await {
            Ok(Ok(resp)) => {
                upstream_response = Some(resp);
                break;
            }
            Ok(Err(err)) => {
                last_error = Some(err.to_string());
                let retryable = err.is_connect() || err.is_timeout();
                if retryable && attempt < app.cfg.retries {
                    app.stats.retries.fetch_add(1, Ordering::Relaxed);
                    let delay = Duration::from_millis(200 * (1u64 << attempt.min(6)));
                    warn!(
                        attempt,
                        url = %url,
                        error = %err,
                        "upstream connect failed; retrying"
                    );
                    tokio::time::sleep(delay).await;
                    continue;
                }
                break;
            }
            Err(_) => {
                last_error = Some(format!(
                    "upstream header timeout after {:?}",
                    app.cfg.header_timeout
                ));
                break;
            }
        }
    }

    let resp = match upstream_response {
        Some(resp) => resp,
        None => {
            app.stats.errors.fetch_add(1, Ordering::Relaxed);
            app.stats.active.fetch_sub(1, Ordering::Relaxed);
            return json_error(
                StatusCode::BAD_GATEWAY,
                format!(
                    "upstream request failed: {}",
                    last_error.unwrap_or_else(|| "unknown error".into())
                ),
            );
        }
    };

    let status = resp.status();
    let mut out_headers = HeaderMap::new();
    for (name, value) in resp.headers() {
        if !is_hop_by_hop(name) {
            out_headers.insert(name.clone(), value.clone());
        }
    }

    // Keep the permit and active counter until the streamed body is consumed.
    let guard = ActiveGuard {
        _permit: permit,
        stats: app.stats.clone(),
    };
    let stream = resp.bytes_stream().map(move |chunk| {
        let _ = &guard;
        chunk.map_err(|err| std::io::Error::new(std::io::ErrorKind::Other, err))
    });

    let mut response = Response::new(Body::from_stream(stream));
    *response.status_mut() = status;
    *response.headers_mut() = out_headers;
    response
}

fn json_error(status: StatusCode, message: String) -> Response {
    (status, axum::Json(json!({"error": message}))).into_response()
}

fn is_hop_by_hop(name: &HeaderName) -> bool {
    matches!(
        name.as_str(),
        "connection"
            | "keep-alive"
            | "proxy-authenticate"
            | "proxy-authorization"
            | "te"
            | "trailer"
            | "transfer-encoding"
            | "upgrade"
            | "host"
            | "content-length"
    )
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
