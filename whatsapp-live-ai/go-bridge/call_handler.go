package main

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"

	whatsmeow "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/types"
	"github.com/purpshell/meowcaller"
	"github.com/rs/zerolog"
)

// callManager answers allowed incoming calls and wires each one to a pipeline
// session. It also places outbound announcement calls on behalf of the agent.
type callManager struct {
	cfg *Config
	wa  *whatsmeow.Client
	mc  *meowcaller.Client
	log zerolog.Logger

	mu     sync.Mutex
	active map[string]*activeCall
}

type activeCall struct {
	call   *meowcaller.Call
	bridge *audioBridge
}

func newCallManager(cfg *Config, wa *whatsmeow.Client, mc *meowcaller.Client, log zerolog.Logger) *callManager {
	return &callManager{
		cfg:    cfg,
		wa:     wa,
		mc:     mc,
		log:    log,
		active: make(map[string]*activeCall),
	}
}

// HandleIncoming is registered with meowcaller.Client.OnIncomingCall. It must not
// block the media engine, so the work happens in a goroutine.
func (m *callManager) HandleIncoming(call *meowcaller.Call) {
	go m.answer(call)
}

func (m *callManager) answer(call *meowcaller.Call) {
	peer := call.Peer()
	peerStr := peer.String()

	var peerPN types.JID
	if m.wa != nil && m.wa.Store != nil {
		if pn, err := m.wa.Store.GetAltJID(context.Background(), peer); err == nil {
			peerPN = pn
		}
	}
	peerPNStr := ""
	if !peerPN.IsEmpty() {
		peerPNStr = peerPN.String()
	}

	allowed, reason := m.allowed(peer, peerPN)
	if !allowed {
		m.log.Info().
			Str("call_id", call.ID()).
			Str("peer", peerStr).
			Str("peer_pn", peerPNStr).
			Str("reason", reason).
			Msg("rejecting call: not whitelisted")
		if m.cfg.RejectOther {
			if err := call.Reject(); err != nil {
				m.log.Warn().Err(err).Msg("reject failed")
			}
		}
		return
	}

	if !m.cfg.AutoAnswer {
		m.log.Info().Str("call_id", call.ID()).Str("peer", peerStr).Msg("call allowed but auto_answer is off; ignoring")
		return
	}

	if call.IsVideo() {
		m.log.Info().Str("call_id", call.ID()).Msg("video call; audio will be used if answered")
	}

	if err := call.Answer(); err != nil {
		m.log.Error().Err(err).Str("call_id", call.ID()).Msg("answer failed")
		return
	}
	m.log.Info().Str("call_id", call.ID()).Str("peer", peerStr).Str("peer_pn", peerPNStr).Msg("call answered")

	source := newPCMSource(m.cfg.Audio.OutboundQueueFrames)
	bridge := newAudioBridge(context.Background(), m.cfg, call.ID(), peerStr, peerPNStr, source, m.log, func(reason string) {
		if err := call.Hangup(); err != nil {
			m.log.Warn().Err(err).Msg("hangup failed")
		}
	})

	call.Receive(bridge)
	call.Play(source)
	call.OnReady(func() {
		m.log.Info().Str("call_id", call.ID()).Msg("media ready")
	})
	call.OnEnd(func(reason string) {
		m.log.Info().Str("call_id", call.ID()).Str("reason", reason).Msg("call ended")
		bridge.end(reason)
		m.unregister(call.ID())
	})

	m.register(call.ID(), &activeCall{call: call, bridge: bridge})
	go bridge.run()
}

// Announce places an outbound call to target, waits for it to be answered, then
// streams the announcement text through the Python pipeline. It returns nil only
// when the whole announcement was spoken; any interruption or failure is an error.
func (m *callManager) Announce(ctx context.Context, target, text, lang string) error {
	if m.mc == nil {
		return errors.New("call client unavailable")
	}
	if strings.TrimSpace(text) == "" {
		return errors.New("announcement text is empty")
	}
	if strings.TrimSpace(target) == "" {
		return errors.New("no outbound target number configured")
	}
	started := time.Now()
	m.log.Info().
		Int("chars", len([]rune(text))).
		Str("lang", lang).
		Str("target", target).
		Msg("announcement requested")

	call, err := m.mc.Call(ctx, target)
	if err != nil {
		return fmt.Errorf("place call: %w", err)
	}
	m.log.Info().Str("call_id", call.ID()).Str("target", target).Msg("outbound call placed")

	accepted := make(chan struct{})
	var acceptOnce sync.Once
	call.OnPeerAccept(func() { acceptOnce.Do(func() { close(accepted) }) })

	// OnReady fires on the first inbound RTP, i.e. once the relay is actually
	// bridging the callee's audio. Starting TTS at the signaling accept made the
	// opening words play while the call was still being set up.
	mediaReady := make(chan struct{})
	var readyOnce sync.Once
	call.OnReady(func() { readyOnce.Do(func() { close(mediaReady) }) })

	ended := make(chan string, 1)
	var endOnce sync.Once
	notifyEnd := func(reason string) {
		endOnce.Do(func() {
			select {
			case ended <- reason:
			default:
			}
		})
	}
	call.OnEnd(notifyEnd)

	answerTimeout := time.Duration(m.cfg.Control.AnswerTimeoutS) * time.Second
	if answerTimeout <= 0 {
		answerTimeout = 30 * time.Second
	}
	select {
	case <-accepted:
		m.log.Info().Str("call_id", call.ID()).Msg("outbound call accepted")
	case reason := <-ended:
		_ = call.Hangup()
		return fmt.Errorf("call ended before it was answered: %s", reason)
	case <-time.After(answerTimeout):
		_ = call.Hangup()
		return errors.New("no answer before timeout")
	case <-ctx.Done():
		_ = call.Hangup()
		return ctx.Err()
	}

	// Do not speak until the callee's audio path is live. A fallback timeout
	// keeps a silent relay from blocking the call forever.
	select {
	case <-mediaReady:
		m.log.Info().Str("call_id", call.ID()).Msg("outbound media ready")
	case reason := <-ended:
		_ = call.Hangup()
		return fmt.Errorf("call ended before media was ready: %s", reason)
	case <-time.After(5 * time.Second):
		m.log.Warn().Str("call_id", call.ID()).Msg("media ready timeout; starting announcement anyway")
	case <-ctx.Done():
		_ = call.Hangup()
		return ctx.Err()
	}

	// A short pause gives the callee time to finish answering and put the phone
	// to their ear before the first word.
	if delay := time.Duration(m.cfg.Control.AnnounceStartDelayMS) * time.Millisecond; delay > 0 {
		m.log.Info().Dur("delay", delay).Msg("waiting before announcement")
		select {
		case <-time.After(delay):
		case reason := <-ended:
			_ = call.Hangup()
			return fmt.Errorf("call ended before announcement: %s", reason)
		case <-ctx.Done():
			_ = call.Hangup()
			return ctx.Err()
		}
	}

	source := newPCMSource(m.cfg.Audio.OutboundQueueFrames)
	completed := make(chan string, 1)
	var completeOnce sync.Once
	bridge := newAudioBridge(context.Background(), m.cfg, call.ID(), call.Peer().String(), "", source, m.log, func(reason string) {
		if reason == "announce_done" || reason == "announce_truncated" {
			completeOnce.Do(func() { completed <- reason })
		}
		_ = call.Hangup()
	})
	bridge.announce = text
	bridge.announceLang = lang
	bridge.endpoint = withAnnounce(bridge.endpoint, lang)

	call.Receive(bridge)
	call.Play(source)
	// OnEnd replaces the earlier handler, so report completion from here too.
	call.OnEnd(func(reason string) {
		m.log.Info().Str("call_id", call.ID()).Str("reason", reason).Msg("outbound call ended")
		bridge.end(reason)
		notifyEnd(reason)
	})
	m.register(call.ID(), &activeCall{call: call, bridge: bridge})
	defer m.unregister(call.ID())
	go bridge.run()

	finish := func(reason string) error {
		if reason == "announce_truncated" {
			m.log.Warn().
				Dur("elapsed", time.Since(started)).
				Msg("announcement truncated before speaking_end")
			return errors.New("announcement ended before the text was fully spoken")
		}
		m.log.Info().Dur("elapsed", time.Since(started)).Msg("announcement completed")
		return nil
	}

	select {
	case reason := <-completed:
		_ = call.Hangup()
		return finish(reason)
	case reason := <-ended:
		select {
		case done := <-completed:
			_ = call.Hangup()
			return finish(done)
		default:
		}
		bridge.end(reason)
		return fmt.Errorf("call interrupted: %s", reason)
	case <-ctx.Done():
		m.log.Warn().
			Err(ctx.Err()).
			Dur("elapsed", time.Since(started)).
			Msg("announcement request canceled; hanging up")
		bridge.end("request_cancelled")
		_ = call.Hangup()
		return ctx.Err()
	}
}

// allowed reports whether the caller matches the whitelist.
func (m *callManager) allowed(peer, peerPN types.JID) (bool, string) {
	lidDigits := digitsOnly(peer.User)
	for _, entry := range m.cfg.WhitelistID {
		if lidDigits != "" && digitsOnly(entry) == lidDigits {
			return true, "lid-whitelist"
		}
	}

	if len(m.cfg.Whitelist) == 0 && len(m.cfg.WhitelistID) == 0 {
		return true, "no-whitelist-configured"
	}

	var nums []string
	if !peerPN.IsEmpty() {
		nums = append(nums, canonicalNumber(peerPN.User))
	}
	if peer.Server == types.DefaultUserServer {
		nums = append(nums, canonicalNumber(peer.User))
	}
	for _, entry := range m.cfg.Whitelist {
		want := canonicalNumber(entry)
		if want == "" {
			continue
		}
		for _, got := range nums {
			if got == want {
				return true, "phone-whitelist"
			}
		}
	}
	return false, "no-match"
}

func (m *callManager) register(id string, ac *activeCall) {
	m.mu.Lock()
	m.active[id] = ac
	m.mu.Unlock()
}

func (m *callManager) unregister(id string) {
	m.mu.Lock()
	delete(m.active, id)
	m.mu.Unlock()
}

func (m *callManager) hangupAll() {
	m.mu.Lock()
	calls := make([]*meowcaller.Call, 0, len(m.active))
	for _, ac := range m.active {
		calls = append(calls, ac.call)
	}
	m.mu.Unlock()
	for _, c := range calls {
		_ = c.Hangup()
	}
}

func digitsOnly(s string) string {
	var b strings.Builder
	for _, r := range s {
		if r >= '0' && r <= '9' {
			b.WriteRune(r)
		}
	}
	return b.String()
}

// canonicalNumber normalizes phone numbers by dropping non-digits and rewriting a
// leading Korean country code (82) into the domestic 0 prefix, so "+82 10 1234
// 5678" and "010-1234-5678" compare equal.
func canonicalNumber(s string) string {
	d := digitsOnly(s)
	if len(d) >= 11 && strings.HasPrefix(d, "82") {
		d = "0" + d[2:]
	}
	return d
}
