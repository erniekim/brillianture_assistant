import os
from http.server import SimpleHTTPRequestHandler
from socketserver import TCPServer

import i18n

_HEALTH_PATHS = ("/health", "/healthz")
_HEALTH_BODY = b'{"status":"ok"}'

# ---------------------------------------------------------
# Handler and runner for serving static HTML files
# ---------------------------------------------------------
class CustomHTTPRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, directory=None, **kwargs):
        # Set the specified OUTPUT_BASE_DIR directory as the root
        super().__init__(*args, directory=directory, **kwargs)

    def _is_health_request(self) -> bool:
        # Check whether the path excluding the query string is a health check path
        return self.path.split("?", 1)[0] in _HEALTH_PATHS

    def _send_health_ok(self, send_body: bool = True):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(_HEALTH_BODY)))
        self.end_headers()
        if send_body:
            self.wfile.write(_HEALTH_BODY)

    def do_GET(self):
        if self._is_health_request():
            self._send_health_ok()
            return
        super().do_GET()

    def do_HEAD(self):
        if self._is_health_request():
            self._send_health_ok(send_body=False)
            return
        super().do_HEAD()

    def log_message(self, fmt, *args):
        ua = self.headers.get("User-Agent", "-") if getattr(self, "headers", None) else "-"
        print(f'🌐 [HTML Server] {self.address_string()} {fmt % args} UA="{ua}"', flush=True)

def run_html_server(target_dir: str, port: int = 8000):
    """Static web server runner based on OUTPUT_BASE_DIR."""
    try:
        os.makedirs(target_dir, exist_ok=True)
        handler = lambda *args, **kwargs: CustomHTTPRequestHandler(*args, directory=target_dir, **kwargs)
        
        TCPServer.allow_reuse_address = True
        
        with TCPServer(("", port), handler) as httpd:
            # Add flush=True so logs are printed immediately without delay
            print(f"🌐 [HTML Server] Serving HTML at http://0.0.0.0:{port} (Root: {target_dir})", flush=True)
            httpd.serve_forever()
    except Exception as e:
        print(i18n.localize(f"❌ [HTML Server Error] 서버 구동 실패: {e}", f"❌ [HTML Server Error] Failed to start server: {e}"), flush=True)