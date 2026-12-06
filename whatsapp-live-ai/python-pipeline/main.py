"""Entry point for the WhatsApp live-call audio pipeline.

Usage:
    .venv/bin/python -m main -config config.yaml
"""

from __future__ import annotations

from audio_ws_server import main

if __name__ == "__main__":
    main()
