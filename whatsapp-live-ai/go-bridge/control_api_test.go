package main

import (
	"testing"
	"time"
)

func TestAnnounceTimeout(t *testing.T) {
	cfg := &Config{}

	// Auto: conservative per-character estimate with a floor.
	cfg.Control.AnnounceTimeoutS = 0
	if got := announceTimeout(cfg, "짧은 안내"); got != 240*time.Second {
		t.Fatalf("short auto timeout = %v, want 240s", got)
	}
	long := make([]rune, 3000)
	for i := range long {
		long[i] = '가'
	}
	if got := announceTimeout(cfg, string(long)); got != 1180*time.Second {
		t.Fatalf("long auto timeout = %v, want 1180s", got)
	}

	// Fixed override.
	cfg.Control.AnnounceTimeoutS = 900
	if got := announceTimeout(cfg, "abc"); got != 900*time.Second {
		t.Fatalf("fixed timeout = %v, want 900s", got)
	}

	// A fixed cap shorter than the speech estimate must not truncate the call.
	cfg.Control.AnnounceTimeoutS = 15
	if got := announceTimeout(cfg, string(long)); got != 1180*time.Second {
		t.Fatalf("short fixed timeout = %v, want 1180s", got)
	}

	// Negative disables the cap.
	cfg.Control.AnnounceTimeoutS = -1
	if got := announceTimeout(cfg, "abc"); got != 0 {
		t.Fatalf("uncapped timeout = %v, want 0", got)
	}
}
