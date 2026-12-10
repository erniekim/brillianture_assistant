package main

import (
	"context"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"time"

	whatsmeow "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/proto/waCompanionReg"
	"github.com/polymorfa/hypermeow/store"
	"github.com/polymorfa/hypermeow/store/sqlstore"
	"github.com/polymorfa/hypermeow/types"
	"github.com/polymorfa/hypermeow/types/events"
	waLog "github.com/polymorfa/hypermeow/util/log"
	"github.com/rs/zerolog"
	"google.golang.org/protobuf/proto"

	_ "modernc.org/sqlite"
)

// newWhatsAppClient builds a whatsmeow client backed by a SQLite device store.
func newWhatsAppClient(ctx context.Context, cfg *Config, log zerolog.Logger) (*whatsmeow.Client, error) {
	waLogger := waLog.Zerolog(log)

	// SQLite cannot create the database file if its parent directory is missing.
	if dir := filepath.Dir(cfg.WhatsApp.DBPath); dir != "" && dir != "." {
		if err := os.MkdirAll(dir, 0o755); err != nil {
			return nil, fmt.Errorf("create data dir %q: %w", dir, err)
		}
	}

	dsn := fmt.Sprintf("file:%s?_pragma=foreign_keys(1)&_pragma=busy_timeout(5000)", cfg.WhatsApp.DBPath)
	container, err := sqlstore.New(ctx, "sqlite", dsn, waLogger)
	if err != nil {
		return nil, fmt.Errorf("open device store: %w", err)
	}
	device, err := container.GetFirstDevice(ctx)
	if err != nil {
		return nil, fmt.Errorf("load device: %w", err)
	}

	client := whatsmeow.NewClient(device, waLogger)

	// WhatsApp rejects stale client versions with 405, and the version baked
	// into a pinned library goes stale every few weeks. Fetch the current
	// version from web.whatsapp.com on every start so this can never 405 the
	// connect again. Falls back to the bundled version when the fetch fails.
	fetchCtx, cancel := context.WithTimeout(ctx, 10*time.Second)
	latest, fetchErr := whatsmeow.GetLatestVersion(fetchCtx, http.DefaultClient)
	cancel()
	if fetchErr == nil && latest != nil && !latest.IsZero() && store.GetWAVersion().LessThan(*latest) {
		store.SetWAVersion(*latest)
		log.Info().Str("wa_version", latest.String()).Msg("using latest WhatsApp Web version")
	} else if fetchErr != nil {
		log.Warn().Err(fetchErr).Msg("could not fetch latest WhatsApp Web version; using bundled version")
	}

	// Advertise a desktop-like companion so call media is negotiated normally.
	// Matches meowcaller's reference: only set DeviceProps.Os + platform, do NOT
	// rewrite the client user agent (SetOSInfo) before pairing.
	store.DeviceProps.Os = proto.String(cfg.WhatsApp.OsName)
	store.DeviceProps.PlatformType = waCompanionReg.DeviceProps_CHROME.Enum()
	if cfg.WhatsApp.PushName != "" {
		client.Store.PushName = cfg.WhatsApp.PushName
	}

	client.AddEventHandler(func(evt interface{}) {
		switch v := evt.(type) {
		case *events.Connected:
			log.Info().Msg("whatsapp connected")
			if err := client.SendPresence(context.Background(), types.PresenceAvailable); err != nil {
				log.Warn().Err(err).Msg("send presence failed")
			}
		case *events.Disconnected:
			log.Warn().Msg("whatsapp disconnected")
		case *events.LoggedOut:
			log.Error().Msg("whatsapp logged out; deleting the device store and restarting to re-pair")
			// Drop the invalid device so the next start creates a fresh one and
			// prints a QR code. Without this the container restarts with the
			// same 401 credentials and loops forever.
			if err := client.Store.Delete(context.Background()); err != nil {
				log.Error().Err(err).Msg("failed to delete device store; remove the db and re-pair")
			}
			os.Exit(1)
		case *events.StreamError:
			log.Warn().Str("code", v.Code).Msg("whatsapp stream error")
		}
	})

	return client, nil
}
