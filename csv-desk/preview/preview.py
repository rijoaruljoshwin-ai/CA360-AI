"""Static loopback preview only; uses the Python standard library."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import json, sqlite3
if __package__:
    from . import cases, csvdesk
else:
    import cases, csvdesk
if __package__:
    from .local_model import complete, ModelError, LIMIT, status
    from importlib.resources import files
    ROOT = files(__package__)
else:
    from local_model import complete, ModelError, LIMIT, status
    ROOT = Path(__file__).resolve().parent
APP_ID = "ca360-csv-v5"
setup_state = "idle"
generation_verified = False
PORT = 43168
STATIC = {"/index.html": "text/html; charset=utf-8", "/preview.css": "text/css; charset=utf-8",
          "/preview.js": "text/javascript; charset=utf-8", "/fixture-data.js": "text/javascript; charset=utf-8",
          "/login.html": "text/html; charset=utf-8", "/login.css": "text/css; charset=utf-8"}
for p in (ROOT / "assets").iterdir():
    if p.suffix in (".js", ".css"):
        STATIC["/assets/" + p.name] = ("text/javascript" if p.suffix == ".js" else "text/css") + "; charset=utf-8"
CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; media-src 'self' blob: data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-src 'none'; frame-ancestors 'none'"
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never write request paths or content to the terminal.
    def reply(self, status, content, kind, head=False):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Permissions-Policy", "microphone=(), camera=(), geolocation=()")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head:
            try: self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
    def do_GET(self, head=False):
        global generation_verified
        if self.headers.get("Host") != f"127.0.0.1:{PORT}" or self.headers.get("Sec-Fetch-Site") == "cross-site" and self.path.startswith("/api/local-"):
            return self.reply(403, b"Local requests only.", "text/plain", head)
        path = urlsplit(self.path).path
        if path == "/api/local-status":
            model = status()
            if model != "detected": generation_verified = False
            return self.reply(200, json.dumps({"app":APP_ID,"model":model,"setup":setup_state,
                "verified":generation_verified}).encode(), "application/json", head)
        if path in ("/login", "/api/team"):
            path = "/login.html"
        elif path == "/" or path == "/app" or path.startswith("/app/"):
            path = "/index.html"
        if path in STATIC:
            return self.reply(200, (ROOT / path.lstrip("/")).read_bytes(), STATIC[path], head)
        return self.reply(404, b"Not available in local preview.", "text/plain", head)
    def do_HEAD(self): self.do_GET(True)
    def as_json(self, status, value):
        self.reply(status, json.dumps(value).encode(), "application/json; charset=utf-8")
    def do_POST(self):
        global generation_verified
        if self.path not in ("/api/local-conversation","/api/local-cases","/api/local-csv"):
            return self.as_json(405, {"error":"Unavailable"})
        origin = f"http://127.0.0.1:{PORT}"
        if self.headers.get("Host") != f"127.0.0.1:{PORT}" or self.headers.get("Origin") != origin or self.headers.get("Content-Type") != "application/json":
            return self.as_json(403, {"error":"Only the local preview can send chat requests."})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= (10*1024*1024 if self.path=="/api/local-csv" else LIMIT):
                return self.as_json(413, {"error":"Conversation too large."})
            body = json.loads(self.rfile.read(size))
            if self.path == "/api/local-csv":
                try:
                    return self.as_json(200,csvdesk.handle(body,ROOT))
                except csvdesk.Invalid as e:
                    return self.as_json(422,{"detail":str(e)})
                except csvdesk.Stale:
                    return self.as_json(409,{"detail":"Another tab changed this run. Reload the saved run before importing."})
                except (OSError,sqlite3.Error):
                    return self.as_json(503,{"detail":"Local database unavailable. Check disk space and permissions."})
            if self.path == "/api/local-cases":
                try:
                    result=cases.handle(body,ROOT)
                except cases.Conflict:
                    return self.as_json(409,{"error":"Duplicate reply or changed case. Refresh and check the reference."})
                except (sqlite3.Error,OSError):
                    return self.as_json(503,{"error":"Local history unavailable. Check disk space and permissions."})
                except (ValueError,TypeError):
                    return self.as_json(400,{"error":"Check the selected run, reference and reviewer details."})
                return self.as_json(200,result)
            answer = complete(body)
            generation_verified = not answer.startswith("TRANSPORT TEST:")
            return self.as_json(200, {"answer":answer})
        except (ValueError, RecursionError):
            return self.as_json(400, {"error":"Invalid or sensitive chat request."})
        except ModelError as exc:
            generation_verified = False
            return self.as_json(503, {"error":str(exc)})
    def do_PUT(self):
        self.as_json(405, {"error":"Unavailable"})
    do_PATCH = do_DELETE = do_PUT
if __name__ == "__main__":
    try:
        with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
            print(f"CA360 assistant preview: http://127.0.0.1:{PORT}/app/assistant\nTeam sign-in demo: http://127.0.0.1:{PORT}/login\nKeep this window open. Press Ctrl+C to stop.", flush=True)
            server.serve_forever()
    except OSError as exc:
        print(f"Cannot start local preview: {exc}. Close any other preview using port {PORT} and retry.")
        raise SystemExit(1)
    except KeyboardInterrupt:
        pass
