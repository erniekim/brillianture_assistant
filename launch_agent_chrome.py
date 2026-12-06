#!/usr/bin/env python3
"""
launch_agent_chrome.py
======================
Host-side launcher for the local Chrome instance used by chrome_background.

Why this exists
---------------
The agent must reuse a *persistent* Chrome profile so logins survive between
jobs (the single biggest reliability factor), stay headed, and expose CDP to
the Docker container.  Running Chrome with ``--user-data-dir=/tmp/...`` loses
every session on reboot, and Chrome binds CDP to 127.0.0.1 only on macOS, so a
socat bridge is required for ``host.docker.internal:9222``.

Usage (host machine):
    python3 launch_agent_chrome.py
    python3 launch_agent_chrome.py --profile-dir ~/.chrome-agent-profile
    python3 launch_agent_chrome.py --no-socat
    python3 launch_agent_chrome.py --check

The profile is created once.  Log in to the sites you need in that window;
later ``start_chrome_task`` calls will reuse the same session.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_CHROME_PORT = 9223
DEFAULT_FORWARD_PORT = 9222
DEFAULT_PROFILE_DIR = "~/.chrome-agent-profile"
CDP_PROBE_TIMEOUT = 2.0


def _cdp_version(url: str) -> dict | None:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{url.rstrip('/')}/json/version", timeout=CDP_PROBE_TIMEOUT) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _find_chrome() -> str | None:
    env_path = os.environ.get("CHROME_BIN")
    if env_path and Path(env_path).exists():
        return env_path

    if sys.platform == "darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
        ]
        for candidate in candidates:
            if Path(candidate).exists():
                return candidate
        return None

    if os.name == "nt":
        candidates = [
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        ]
        for candidate in candidates:
            if Path(candidate).exists():
                return candidate
        return None

    for name in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
    ):
        found = shutil.which(name)
        if found:
            return found
    return None


def _wait_for_cdp(url: str, timeout: float) -> dict | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = _cdp_version(url)
        if data and data.get("webSocketDebuggerUrl"):
            return data
        time.sleep(0.5)
    return None


def _start_socat(chrome_port: int, forward_port: int, bind: str) -> subprocess.Popen | None:
    socat = shutil.which("socat")
    if not socat:
        print(
            "⚠️  socat not found. The Docker container cannot reach the host Chrome.\n"
            "   macOS: brew install socat\n"
            f"   Or run Chrome with a port reachable from the container manually.",
            file=sys.stderr,
        )
        return None

    command = [
        socat,
        f"TCP-LISTEN:{forward_port},fork,reuseaddr,bind={bind}",
        f"TCP:127.0.0.1:{chrome_port}",
    ]
    print(f"🔀 CDP bridge: {bind}:{forward_port} -> 127.0.0.1:{chrome_port}")
    if bind in {"0.0.0.0", "::"}:
        print(
            "⚠️  The CDP bridge listens on all interfaces. Anyone on this network "
            "could control the browser profile. Use only on trusted networks."
        )
    return subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch persistent Chrome for the browser agent.")
    parser.add_argument("--port", type=int, default=DEFAULT_CHROME_PORT, help="Chrome CDP port")
    parser.add_argument(
        "--forward-port",
        type=int,
        default=DEFAULT_FORWARD_PORT,
        help="Host port bridged to Docker (0 disables)",
    )
    parser.add_argument("--profile-dir", default=DEFAULT_PROFILE_DIR)
    parser.add_argument("--profile-directory", default="Default")
    parser.add_argument("--socat-bind", default="0.0.0.0", help="Address for the socat bridge")
    parser.add_argument("--no-socat", action="store_true", help="Do not start the Docker bridge")
    parser.add_argument("--headless", action="store_true", help="Not recommended; increases bot detection")
    parser.add_argument("--url", default="about:blank")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--check", action="store_true", help="Only verify the CDP endpoint")
    args = parser.parse_args()

    profile_dir = Path(os.path.expanduser(args.profile_dir)).resolve()
    chrome_url = f"http://127.0.0.1:{args.port}"
    forward_url = f"http://127.0.0.1:{args.forward_port}"

    if args.check:
        checks = [("chrome", chrome_url)]
        if args.forward_port:
            checks.append(("bridge", forward_url))
        for label, url in checks:
            data = _cdp_version(url)
            if data:
                print(f"✅ {label} CDP OK: {url} ({data.get('Browser', 'unknown')})")
            else:
                print(f"❌ {label} CDP unavailable: {url}")
        return 0

    chrome_ok = bool(_cdp_version(chrome_url))
    bridge_ok = bool(
        args.forward_port
        and _port_open("127.0.0.1", args.forward_port)
        and _cdp_version(forward_url)
    )

    if chrome_ok and (not args.forward_port or bridge_ok):
        print(f"✅ CDP already available at {chrome_url}")
        if bridge_ok:
            print(f"✅ CDP bridge already available at {forward_url}")
        return 0

    if bridge_ok and not chrome_ok:
        print(
            f"⚠️  Port {args.forward_port} already answers CDP but the persistent "
            f"Chrome is not on {chrome_url}.\n"
            "   This is usually an old Chrome/socat from the previous setup. Stop it "
            "and run this script again so the container gets the correct bridge.",
            file=sys.stderr,
        )
        return 1

    chrome_bin = _find_chrome()
    if not chrome_bin:
        print(
            "❌ Google Chrome was not found. Set CHROME_BIN or install Chrome.",
            file=sys.stderr,
        )
        return 1

    profile_dir.mkdir(parents=True, exist_ok=True)
    if _cdp_version(chrome_url):
        print(f"✅ Chrome CDP already available at {chrome_url}")
    else:
        if (profile_dir / "SingletonLock").exists():
            print(
                f"⚠️  Chrome is already running with profile {profile_dir} but without "
                f"CDP on port {args.port}.\n"
                "   Quit that Chrome window completely, then run this script again.",
                file=sys.stderr,
            )
            return 1

        command = [
            chrome_bin,
            f"--remote-debugging-port={args.port}",
            f"--user-data-dir={profile_dir}",
            f"--profile-directory={args.profile_directory}",
            "--remote-allow-origins=*",
            "--disable-blink-features=AutomationControlled",
            "--no-first-run",
            "--no-default-browser-check",
            "--lang=ko-KR",
        ]
        if args.headless:
            command.append("--headless=new")
        if args.url:
            command.append(args.url)

        print(f"🚀 Launching Chrome ({'headless' if args.headless else 'headed'})")
        print(f"   profile: {profile_dir}")
        subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        if not _wait_for_cdp(chrome_url, args.timeout):
            print(
                f"❌ Chrome did not expose CDP at {chrome_url} within {args.timeout:.0f}s.\n"
                "   Check that no other Chrome instance is using the same profile.",
                file=sys.stderr,
            )
            return 1
        print(f"✅ Chrome CDP ready: {chrome_url}")

    if not args.no_socat and args.forward_port and args.forward_port != args.port:
        if _cdp_version(forward_url):
            print(f"✅ CDP bridge already available at {forward_url}")
        elif _port_open("127.0.0.1", args.forward_port):
            print(
                f"⚠️  Port {args.forward_port} is already in use but does not answer CDP. "
                "Stop the other process or choose a different --forward-port.",
                file=sys.stderr,
            )
        else:
            _start_socat(args.port, args.forward_port, args.socat_bind)

    container_port = args.forward_port if not args.no_socat and args.forward_port else args.port
    print(
        "\nNext:\n"
        "  1. Log in to the sites you need once in this Chrome profile.\n"
        "  2. Keep Chrome running while the agent works.\n"
        f"  3. Container env: BROWSER_CDP_URL=http://host.docker.internal:{container_port}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
