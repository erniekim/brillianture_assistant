package main

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"time"

	"github.com/rs/zerolog"
)

// callRequest is the body of POST /call.
type callRequest struct {
	Text   string `json:"text"`
	Lang   string `json:"lang"`
	Target string `json:"target"`
}

// newControlServer exposes a small local HTTP API used by the Brillianture Assistant
// assistant to place an outbound call that reads an announcement aloud.
func newControlServer(cfg *Config, mgr *callManager, log zerolog.Logger) *http.Server {
	mux := http.NewServeMux()

	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{"status": "ok"})
	})

	mux.HandleFunc("/call", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			writeJSON(w, http.StatusMethodNotAllowed, map[string]any{"status": "error", "error": "POST required"})
			return
		}
		var req callRequest
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"status": "error", "error": "invalid json"})
			return
		}
		text := strings.TrimSpace(req.Text)
		if text == "" {
			writeJSON(w, http.StatusBadRequest, map[string]any{"status": "error", "error": "text required"})
			return
		}
		target := strings.TrimSpace(req.Target)
		if target == "" {
			target = strings.TrimSpace(cfg.Outbound.Number)
		}
		if target == "" {
			writeJSON(w, http.StatusBadRequest, map[string]any{"status": "error", "error": "no outbound number configured"})
			return
		}
		lang := strings.TrimSpace(req.Lang)
		if lang == "" {
			lang = "ko"
		}

		timeout := announceTimeout(cfg, text)
		if s := cfg.Control.AnnounceTimeoutS; s > 0 {
			if fixed := time.Duration(s) * time.Second; fixed < timeout {
				log.Warn().
					Dur("configured", fixed).
					Dur("estimated", timeout).
					Int("chars", len([]rune(text))).
					Msg("control.announce_timeout_sec is shorter than the speech estimate; using the estimate")
			}
		}
		ctx := r.Context()
		cancel := func() {}
		if timeout > 0 {
			ctx, cancel = context.WithTimeout(ctx, timeout)
		}
		defer cancel()

		if err := mgr.Announce(ctx, target, text, lang); err != nil {
			log.Warn().Err(err).Str("target", target).Msg("outbound announcement failed")
			writeJSON(w, http.StatusOK, map[string]any{"status": "failed", "error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"status": "ok"})
	})

	return &http.Server{
		Addr:              cfg.Control.Listen,
		Handler:           mux,
		ReadHeaderTimeout: 10 * time.Second,
	}
}

func writeJSON(w http.ResponseWriter, status int, payload map[string]any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

// announceTimeout returns how long to allow the whole call. A negative value
// disables the cap (the call lasts until the callee hangs up or the
// announcement drains). Positive values are fixed but are never allowed below
// the speech estimate, because a too-short cap truncates the announcement. Zero
// estimates it from the text at a deliberately slow 3 characters per second,
// plus margin for answer, media setup and the drain.
func announceTimeout(cfg *Config, text string) time.Duration {
	s := cfg.Control.AnnounceTimeoutS
	if s < 0 {
		return 0
	}
	est := estimateAnnounceTimeout(text)
	if s > 0 {
		if fixed := time.Duration(s) * time.Second; fixed > est {
			return fixed
		}
	}
	return est
}

// estimateAnnounceTimeout is the auto policy: a deliberately slow 3 characters
// per second, plus margin for answer, media setup and the drain.
func estimateAnnounceTimeout(text string) time.Duration {
	chars := len([]rune(strings.TrimSpace(text)))
	secs := (chars+2)/3 + 180
	if secs < 240 {
		secs = 240
	}
	if secs > 7200 {
		secs = 7200
	}
	return time.Duration(secs) * time.Second
}
