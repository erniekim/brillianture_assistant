package main

import (
	"context"
	"flag"
	"fmt"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"
	"time"

	"github.com/mdp/qrterminal/v3"
	whatsmeow "github.com/polymorfa/hypermeow"
	"github.com/purpshell/meowcaller"
	"github.com/rs/zerolog"
	"rsc.io/qr"
)

func main() {
	configPath := flag.String("config", "config.yaml", "path to config file")
	flag.Parse()

	cfg, err := loadConfig(*configPath)
	if err != nil {
		panic(err)
	}
	log := newLogger(cfg.WhatsApp.LogLevel)

	ctx := context.Background()
	wa, err := newWhatsAppClient(ctx, cfg, log)
	if err != nil {
		log.Fatal().Err(err).Msg("whatsapp setup failed")
	}

	// meowcaller must be constructed before the whatsmeow client connects.
	mc := meowcaller.NewClient(wa)
	mgr := newCallManager(cfg, wa, mc, log)
	mc.OnIncomingCall(mgr.HandleIncoming)

	if wa.Store.ID == nil {
		paired, err := pair(ctx, wa, cfg, log)
		if err != nil {
			log.Fatal().Err(err).Msg("pairing failed")
		}
		if !paired {
			log.Fatal().Msg("pairing did not complete; re-run and scan a fresh QR code")
		}
	} else if err := wa.Connect(); err != nil {
		log.Fatal().Err(err).Msg("connect failed")
	}

	if err := waitUntilReady(ctx, wa, log, 60*time.Second); err != nil {
		log.Fatal().Err(err).Msg("not connected")
	}
	if lid := wa.Store.GetLID(); !lid.IsEmpty() {
		log.Info().Str("self_lid", lid.String()).Str("self_pn", wa.Store.GetJID().String()).Msg("connected and logged in")
	} else {
		log.Info().Msg("connected and logged in")
	}

	log.Info().Msg("bridge running; waiting for calls (Ctrl+C to quit)")

	control := newControlServer(cfg, mgr, log)
	go func() {
		log.Info().Str("addr", cfg.Control.Listen).Msg("control API listening")
		if err := control.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Error().Err(err).Msg("control API stopped")
		}
	}()

	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	<-sig

	log.Info().Msg("shutting down")
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	_ = control.Shutdown(shutdownCtx)
	cancel()
	mgr.hangupAll()
	wa.Disconnect()
	time.Sleep(500 * time.Millisecond)
}

// emitQR prints the QR to stdout using half blocks (aspect-correct for terminals)
// and also writes a PNG next to the session DB. The PNG is the reliable fallback
// when the terminal rendering is broken, e.g. because `docker compose logs`
// prepends a "service | " prefix to every line.
func emitQR(code string, dataDir string, log zerolog.Logger) {
	os.Stdout.WriteString("\nScan this QR code with WhatsApp → Linked devices:\n\n")
	qrterminal.GenerateHalfBlock(code, qrterminal.L, os.Stdout)
	os.Stdout.WriteString("\n")

	if qc, err := qr.Encode(code, qr.L); err == nil {
		qc.Scale = 8
		path := filepath.Join(dataDir, "wa-qr.png")
		if werr := os.WriteFile(path, qc.PNG(), 0o644); werr == nil {
			log.Info().Str("path", path).Msg("QR PNG saved; open it on the host if the terminal QR is unreadable")
			return
		} else {
			log.Warn().Err(werr).Msg("failed to write QR PNG")
		}
	} else {
		log.Warn().Err(err).Msg("failed to encode QR PNG")
	}
	log.Info().Msg("if the terminal QR looks broken, view logs with: docker compose logs --no-log-prefix -f whatsapp-bridge")
}

// pair walks the user through linking this companion via QR code. It returns true
// only when the device was successfully linked.
func pair(ctx context.Context, client *whatsmeow.Client, cfg *Config, log zerolog.Logger) (bool, error) {
	qrChan, err := client.GetQRChannel(ctx)
	if err != nil {
		return false, err
	}
	if err := client.Connect(); err != nil {
		return false, err
	}
	success := false
	for evt := range qrChan {
		switch evt.Event {
		case whatsmeow.QRChannelEventCode:
			emitQR(evt.Code, filepath.Dir(cfg.WhatsApp.DBPath), log)
			log.Info().Int("valid_s", int(evt.Timeout.Seconds())).Msg("QR displayed (refresh happens automatically; scan the newest one)")
		case "success":
			success = true
			log.Info().Msg("paired successfully")
		case "timeout":
			return false, fmt.Errorf("pairing timed out (QR was not scanned in time)")
		case whatsmeow.QRChannelEventError:
			return false, fmt.Errorf("pairing error: %w", evt.Error)
		default:
			if evt.Error != nil {
				return false, fmt.Errorf("pairing error: %w", evt.Error)
			}
			log.Info().Str("event", evt.Event).Msg("pairing event")
		}
	}
	return success, nil
}

// waitUntilReady blocks until whatsmeow reports the client as logged in, tolerating
// the expected post-pair (515) disconnect+reconnect.
func waitUntilReady(ctx context.Context, client *whatsmeow.Client, log zerolog.Logger, timeout time.Duration) error {
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if client.IsLoggedIn() {
			return nil
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(500 * time.Millisecond):
		}
	}
	return fmt.Errorf("timed out after %s waiting for connection", timeout)
}

func newLogger(level string) zerolog.Logger {
	lvl, err := zerolog.ParseLevel(level)
	if err != nil || level == "" {
		lvl = zerolog.InfoLevel
	}
	return zerolog.New(zerolog.ConsoleWriter{Out: os.Stdout, TimeFormat: time.TimeOnly}).
		Level(lvl).
		With().
		Timestamp().
		Logger()
}
