package main

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"net/url"
	"sync"
	"sync/atomic"
	"time"

	"github.com/coder/websocket"
	"github.com/rs/zerolog"
)

const (
	writeTimeout = 5 * time.Second
	readLimit    = 4 << 20
)

// audioBridge connects one WhatsApp call to one Python pipeline session over a
// WebSocket. It implements meowcaller.AudioSink (caller audio → Python) and owns
// the pcmSource that Python TTS audio is written into for playback.
type audioBridge struct {
	ctx    context.Context
	cancel context.CancelFunc
	log    zerolog.Logger

	endpoint        string
	callID          string
	peer            string
	peerPN          string
	dialTimeout     time.Duration
	maxBackoff      time.Duration
	hangupOnFailure bool
	onHangup        func(reason string)

	source *pcmSource

	// announce, when non-empty, makes this a one-shot outbound announcement:
	// the pipeline only speaks this text and then requests a hangup.
	announce     string
	announceLang string

	outCh  chan []byte
	ctrlCh chan []byte

	writeMu sync.Mutex
	connMu  sync.Mutex
	conn    *websocket.Conn

	connected     atomic.Bool
	closed        atomic.Bool
	everConnected atomic.Bool
	ready         atomic.Bool
	spokenEnd     atomic.Bool
	drainOnce     sync.Once
}

func newAudioBridge(
	parent context.Context,
	cfg *Config,
	callID, peer, peerPN string,
	source *pcmSource,
	log zerolog.Logger,
	onHangup func(reason string),
) *audioBridge {
	ctx, cancel := context.WithCancel(parent)
	return &audioBridge{
		ctx:             ctx,
		cancel:          cancel,
		log:             log.With().Str("call_id", callID).Logger(),
		endpoint:        withQuery(cfg.Python.WSURL, callID, peer, peerPN),
		callID:          callID,
		peer:            peer,
		peerPN:          peerPN,
		dialTimeout:     time.Duration(cfg.Python.ConnectTimeoutS) * time.Second,
		maxBackoff:      time.Duration(cfg.Python.MaxBackoffS) * time.Second,
		hangupOnFailure: cfg.Python.HangupOnFailure,
		onHangup:        onHangup,
		source:          source,
		outCh:           make(chan []byte, cfg.Audio.OutboundQueueFrames),
		ctrlCh:          make(chan []byte, 16),
	}
}

func withQuery(raw, callID, peer, peerPN string) string {
	u, err := url.Parse(raw)
	if err != nil {
		return raw
	}
	q := u.Query()
	q.Set("call_id", callID)
	q.Set("peer", peer)
	q.Set("peer_pn", peerPN)
	u.RawQuery = q.Encode()
	return u.String()
}

// withAnnounce flags the session as a one-shot announcement. The text itself is
// sent over the WebSocket as a control message (URLs are too small for long
// daily briefs).
func withAnnounce(raw, lang string) string {
	u, err := url.Parse(raw)
	if err != nil {
		return raw
	}
	q := u.Query()
	q.Set("announce", "1")
	q.Set("announce_lang", lang)
	u.RawQuery = q.Encode()
	return u.String()
}

// run maintains the connection, reconnecting with backoff until the call ends.
func (b *audioBridge) run() {
	backoff := time.Second
	for {
		if b.closed.Load() || b.ctx.Err() != nil {
			return
		}
		dialCtx, cancel := context.WithTimeout(b.ctx, b.dialTimeout)
		conn, _, err := websocket.Dial(dialCtx, b.endpoint, &websocket.DialOptions{})
		cancel()
		if err != nil {
			b.log.Warn().Err(err).Msg("pipeline connect failed")
			if (b.hangupOnFailure || b.announce != "") && !b.everConnected.Load() && b.onHangup != nil {
				b.log.Error().Msg("pipeline unreachable at call start; hanging up")
				b.onHangup("pipeline_unreachable")
				return
			}
			if !b.sleep(backoff) {
				return
			}
			backoff *= 2
			if backoff > b.maxBackoff {
				backoff = b.maxBackoff
			}
			continue
		}

		backoff = time.Second
		b.setConn(conn)
		b.connected.Store(true)
		b.everConnected.Store(true)
		b.log.Info().Str("url", b.endpoint).Msg("pipeline connected")
		b.sendCtrl(map[string]any{
			"type":        "call_started",
			"call_id":     b.callID,
			"peer":        b.peer,
			"peer_pn":     b.peerPN,
			"sample_rate": sampleRate,
		})
		if b.announce != "" {
			b.sendCtrl(map[string]any{
				"type": "announce",
				"text": b.announce,
				"lang": b.announceLang,
			})
		}

		errCh := make(chan error, 2)
		go func() { errCh <- b.writeLoop(conn) }()
		go func() { errCh <- b.readLoop(conn) }()
		<-errCh

		b.connected.Store(false)
		b.setConn(nil)
		_ = conn.Close(websocket.StatusNormalClosure, "")
		if b.announce == "" {
			// Drop stale audio before a reconnect. For announcements there is no
			// reconnect: the remaining buffer must still be played out.
			b.source.Flush()
		}
		if b.closed.Load() || b.ctx.Err() != nil {
			return
		}
		if b.announce != "" && b.everConnected.Load() {
			if b.ready.Load() {
				if !b.spokenEnd.Load() {
					b.log.Warn().Msg("announcement stream closed before speaking_end; the tail was truncated")
				}
				b.log.Info().Msg("announcement stream closed; draining before hangup")
				b.drainAndHangup()
			} else {
				b.log.Warn().Msg("announcement rejected before ready")
				if b.onHangup != nil {
					b.onHangup("pipeline_unavailable")
				}
			}
			return
		}
		b.log.Warn().Msg("pipeline disconnected; reconnecting")
		if !b.sleep(500 * time.Millisecond) {
			return
		}
	}
}

func (b *audioBridge) writeLoop(conn *websocket.Conn) error {
	for {
		// Always give control messages priority.
		select {
		case msg := <-b.ctrlCh:
			if err := b.writeConn(conn, websocket.MessageText, msg); err != nil {
				return err
			}
			continue
		case <-b.ctx.Done():
			return b.ctx.Err()
		default:
		}
		select {
		case <-b.ctx.Done():
			return b.ctx.Err()
		case msg := <-b.ctrlCh:
			if err := b.writeConn(conn, websocket.MessageText, msg); err != nil {
				return err
			}
		case data := <-b.outCh:
			if err := b.writeConn(conn, websocket.MessageBinary, data); err != nil {
				return err
			}
		}
	}
}

func (b *audioBridge) readLoop(conn *websocket.Conn) error {
	conn.SetReadLimit(readLimit)
	for {
		typ, data, err := conn.Read(b.ctx)
		if err != nil {
			return err
		}
		switch typ {
		case websocket.MessageBinary:
			b.source.Push(bytesToInt16(data))
		case websocket.MessageText:
			b.handleControl(data)
		}
	}
}

func (b *audioBridge) handleControl(data []byte) {
	var msg struct {
		Type   string `json:"type"`
		Reason string `json:"reason"`
	}
	if err := json.Unmarshal(data, &msg); err != nil {
		b.log.Warn().Err(err).Msg("bad control message")
		return
	}
	switch msg.Type {
	case "ready":
		b.ready.Store(true)
		b.log.Info().Msg("pipeline ready")
	case "flush":
		b.source.Flush()
		b.log.Debug().Msg("playback flushed (barge-in)")
	case "speaking_start":
		if b.announce != "" {
			b.log.Info().Int("chars", len([]rune(b.announce))).Msg("announcement playback started")
		} else {
			b.log.Debug().Msg("assistant speaking")
		}
	case "speaking_end":
		if b.announce != "" {
			b.spokenEnd.Store(true)
			b.log.Info().Msg("announcement fully sent; waiting for playback to drain")
			b.drainAndHangup()
		} else {
			b.log.Debug().Msg("assistant done speaking")
		}
	case "hangup":
		reason := msg.Reason
		if reason == "" {
			reason = "pipeline_request"
		}
		b.log.Info().Str("reason", reason).Msg("hangup requested by pipeline")
		if b.onHangup != nil {
			b.onHangup(reason)
		}
	case "ping":
		b.sendCtrl(map[string]any{"type": "pong"})
	default:
		b.log.Debug().Str("type", msg.Type).Msg("unknown control message")
	}
}

// drainAndHangup waits until the media engine has consumed every queued TTS
// frame, then hangs up. Announcements are generated slightly ahead of real time,
// so hanging up as soon as the last frame arrives would cut off the tail.
func (b *audioBridge) drainAndHangup() {
	b.drainOnce.Do(func() {
		go func() {
			b.log.Info().Int("pending_frames", b.source.Pending()).Msg("draining announcement playback")
			ticker := time.NewTicker(50 * time.Millisecond)
			defer ticker.Stop()
			for b.source.Pending() > 0 {
				select {
				case <-b.ctx.Done():
					return
				case <-ticker.C:
				}
			}
			// Let the engine encode/send the final frame before tearing down.
			select {
			case <-b.ctx.Done():
				return
			case <-time.After(300 * time.Millisecond):
			}
			reason := "announce_done"
			if !b.spokenEnd.Load() {
				reason = "announce_truncated"
			}
			b.log.Info().Str("reason", reason).Msg("announcement drained; hanging up")
			if b.onHangup != nil {
				b.onHangup(reason)
			}
		}()
	})
}

// WriteFrame implements meowcaller.AudioSink. It never blocks; frames are dropped
// when the pipeline is not connected or the send queue is full.
func (b *audioBridge) WriteFrame(frame []float32) error {
	// Announcement sessions never read caller audio. Forwarding it fills the
	// pipeline's receive queue (it is busy speaking) and can block the writer,
	// including WebSocket pongs, which eventually tears the call down.
	if b.closed.Load() || !b.connected.Load() || b.announce != "" {
		return nil
	}
	data := floatToS16(frame)
	select {
	case b.outCh <- data:
	default:
	}
	return nil
}

// Close implements meowcaller.AudioSink.
func (b *audioBridge) Close() error {
	b.source.Close()
	return nil
}

// end tears the pipeline session down; call_ended is written best-effort.
func (b *audioBridge) end(reason string) {
	if b.closed.Swap(true) {
		return
	}
	msg, _ := json.Marshal(map[string]any{
		"type":    "call_ended",
		"call_id": b.callID,
		"reason":  reason,
	})
	if conn := b.getConn(); conn != nil {
		_ = b.writeConn(conn, websocket.MessageText, msg)
	}
	b.cancel()
	b.source.Close()
}

func (b *audioBridge) sendCtrl(payload map[string]any) {
	msg, err := json.Marshal(payload)
	if err != nil {
		return
	}
	select {
	case b.ctrlCh <- msg:
	default:
	}
}

func (b *audioBridge) writeConn(conn *websocket.Conn, typ websocket.MessageType, data []byte) error {
	ctx, cancel := context.WithTimeout(b.ctx, writeTimeout)
	defer cancel()
	b.writeMu.Lock()
	defer b.writeMu.Unlock()
	return conn.Write(ctx, typ, data)
}

func (b *audioBridge) sleep(d time.Duration) bool {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-b.ctx.Done():
		return false
	case <-t.C:
		return true
	}
}

func (b *audioBridge) setConn(c *websocket.Conn) {
	b.connMu.Lock()
	b.conn = c
	b.connMu.Unlock()
}

func (b *audioBridge) getConn() *websocket.Conn {
	b.connMu.Lock()
	defer b.connMu.Unlock()
	return b.conn
}

func bytesToInt16(buf []byte) []int16 {
	out := make([]int16, len(buf)/2)
	for i := range out {
		out[i] = int16(binary.LittleEndian.Uint16(buf[i*2:]))
	}
	return out
}
