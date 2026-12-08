package main

import (
	"fmt"
	"os"
	"strings"

	"gopkg.in/yaml.v3"
)

// Config is the bridge configuration loaded from config.yaml.
type Config struct {
	WhatsApp    WhatsAppConfig `yaml:"whatsapp"`
	AutoAnswer  bool           `yaml:"auto_answer"`
	RejectOther bool           `yaml:"reject_unknown"`
	Whitelist   []string       `yaml:"whitelist"`
	WhitelistID []string       `yaml:"whitelist_lids"`
	Python      PythonConfig   `yaml:"python"`
	Audio       AudioConfig    `yaml:"audio"`
	Control     ControlConfig  `yaml:"control"`
	Outbound    OutboundConfig `yaml:"outbound"`
}

// WhatsAppConfig groups the WhatsApp / whatsmeow settings.
type WhatsAppConfig struct {
	DBPath     string `yaml:"db_path"`
	PushName   string `yaml:"push_name"`
	OsName     string `yaml:"os_name"`
	LogLevel   string `yaml:"log_level"`
	IgnoredJID string `yaml:"ignored_jid"`
}

// PythonConfig describes how to reach the Python audio pipeline.
type PythonConfig struct {
	WSURL           string `yaml:"ws_url"`
	ConnectTimeoutS int    `yaml:"connect_timeout_sec"`
	MaxBackoffS     int    `yaml:"reconnect_max_backoff_sec"`
	HangupOnFailure bool   `yaml:"hangup_on_pipeline_failure"`
}

// AudioConfig tunes the outbound jitter buffer.
type AudioConfig struct {
	OutboundQueueFrames int `yaml:"outbound_queue_frames"`
}

// ControlConfig is the local HTTP API used by the Brillianture Assistant agent to
// trigger outbound announcement calls.
type ControlConfig struct {
	Listen               string `yaml:"listen"`
	AnswerTimeoutS       int    `yaml:"answer_timeout_sec"`
	AnnounceTimeoutS     int    `yaml:"announce_timeout_sec"`
	AnnounceStartDelayMS int    `yaml:"announce_start_delay_ms"`
}

// OutboundConfig holds defaults for outbound announcement calls.
type OutboundConfig struct {
	Number string `yaml:"number"`
}

func defaultConfig() Config {
	return Config{
		WhatsApp: WhatsAppConfig{
			DBPath:   "./data/wa-voip.db",
			PushName: "Live AI",
			OsName:   "Mac OS",
			LogLevel: "info",
		},
		AutoAnswer:  true,
		RejectOther: true,
		Python: PythonConfig{
			WSURL:           "ws://127.0.0.1:8765/audio",
			ConnectTimeoutS: 5,
			MaxBackoffS:     10,
			HangupOnFailure: false,
		},
		Audio: AudioConfig{
			OutboundQueueFrames: 100,
		},
		Control: ControlConfig{
			Listen:               "0.0.0.0:8770",
			AnswerTimeoutS:       30,
			AnnounceTimeoutS:     0,
			AnnounceStartDelayMS: 1200,
		},
		Outbound: OutboundConfig{},
	}
}

func loadConfig(path string) (*Config, error) {
	cfg := defaultConfig()
	raw, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			applyEnv(&cfg)
			return &cfg, nil
		}
		return nil, fmt.Errorf("read config: %w", err)
	}
	if err := yaml.Unmarshal(raw, &cfg); err != nil {
		return nil, fmt.Errorf("parse config: %w", err)
	}
	applyEnv(&cfg)
	return &cfg, nil
}

// applyEnv overrides the YAML values with environment variables so the phone
// whitelist and outbound number can live in the project root .env file.
func applyEnv(cfg *Config) {
	if v, ok := os.LookupEnv("WHATSAPP_WHITELIST"); ok {
		cfg.Whitelist = splitList(v)
	}
	if v, ok := os.LookupEnv("WHATSAPP_WHITELIST_LIDS"); ok {
		cfg.WhitelistID = splitList(v)
	}
	if v, ok := os.LookupEnv("WHATSAPP_OUTBOUND_NUMBER"); ok {
		cfg.Outbound.Number = strings.TrimSpace(v)
	}
}

func splitList(v string) []string {
	var out []string
	for _, part := range strings.FieldsFunc(v, func(r rune) bool {
		return r == ',' || r == ';' || r == '\n'
	}) {
		if p := strings.TrimSpace(part); p != "" {
			out = append(out, p)
		}
	}
	return out
}
