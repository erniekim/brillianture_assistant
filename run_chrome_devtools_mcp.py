#!/usr/bin/env python3
import json
import os
import socket
import sys
import urllib.parse
import urllib.request

DEFAULT_CDP_URL = "http://host.docker.internal:9222"
TIMEOUT_SECONDS = 5.0


def _is_loopback(host: str) -> bool:
    return host in {"localhost", "127.0.0.1", "::1", "0.0.0.0", "::"}


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _resolve_ipv4(host: str, port: int) -> str:
    infos = socket.getaddrinfo(
        host, port, family=socket.AF_INET, type=socket.SOCK_STREAM
    )
    if not infos:
        raise RuntimeError(f"CDP 호스트를 확인할 수 없습니다: {host}")
    return str(infos[0][4][0])


def _version_url(parsed: urllib.parse.ParseResult, ip: str, port: int) -> str:
    return urllib.parse.urlunparse(
        parsed._replace(
            netloc=f"{ip}:{port}",
            path="/json/version",
            params="",
            query="",
            fragment="",
        )
    )


def main() -> int:
    cdp_url = (os.getenv("BROWSER_CDP_URL") or DEFAULT_CDP_URL).strip()
    if not cdp_url or cdp_url.lower() == "none":
        print(
            "BROWSER_CDP_URL이 비어 있거나 'none'입니다. 호스트 Chrome CDP 주소를 설정하세요.",
            file=sys.stderr,
        )
        return 1

    if cdp_url.startswith(("ws://", "wss://")):
        ws_url = cdp_url
    else:
        parsed = urllib.parse.urlparse(cdp_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            print(f"BROWSER_CDP_URL 형식이 올바르지 않습니다: {cdp_url}", file=sys.stderr)
            return 1

        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            ip = _resolve_ipv4(parsed.hostname, port)
        except Exception as exc:
            print(
                f"CDP 호스트 이름을 IP로 변환하지 못했습니다: {parsed.hostname}: {exc}",
                file=sys.stderr,
            )
            return 1

        version_url = _version_url(parsed, ip, port)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(version_url, timeout=TIMEOUT_SECONDS) as response:
                payload = json.load(response)
        except Exception as exc:
            print(
                f"호스트 Chrome CDP에 연결할 수 없습니다: {version_url}: {exc}\n"
                "호스트에서 다음을 실행하세요(영구 프로필 + headed + Docker 브리지):\n"
                "  python3 launch_agent_chrome.py\n"
                "또는 Chrome을 직접 실행:\n"
                '  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" '
                "--remote-debugging-port=9223 --user-data-dir=$HOME/.chrome-agent-profile "
                "--remote-allow-origins=* --disable-blink-features=AutomationControlled\n"
                "Docker에서 접근하려면 socat으로 9222 -> 127.0.0.1:9223 브리지를 여세요:\n"
                "  socat TCP-LISTEN:9222,fork,reuseaddr TCP:127.0.0.1:9223",
                file=sys.stderr,
            )
            return 1

        ws_url = str(payload.get("webSocketDebuggerUrl") or "").strip()
        if not ws_url:
            print(f"{version_url} 응답에 webSocketDebuggerUrl이 없습니다.", file=sys.stderr)
            return 1

        ws = urllib.parse.urlparse(ws_url)
        if ws.hostname and _is_loopback(ws.hostname):
            ws_url = urllib.parse.urlunparse(ws._replace(netloc=f"{ip}:{port}"))

    if "--check" in sys.argv[1:]:
        print(f"Chrome CDP OK: {ws_url}")
        return 0

    command = [
        "chrome-devtools-mcp",
        f"--wsEndpoint={ws_url}",
        "--no-usage-statistics",
        "--no-performance-crux",
    ]
    if _env_bool("CHROME_DEVTOOLS_MCP_SLIM", True):
        command.append("--slim")
    else:
        command.append("--no-page-id-routing")
    if _env_bool("CHROME_DEVTOOLS_MCP_ALLOW_UNRESTRICTED_PATHS", True):
        command.append("--allow-unrestricted-paths")

    os.execvp(command[0], command)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
