"""Authenticated, isolated synthetic CSV Desk pilot on loopback port 43169."""
import argparse
from getpass import getpass
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import hmac
import re
import sqlite3
from urllib.parse import urlsplit

from preview import cases, csvdesk
from preview.security import Security, Denied, permitted, TTL, token_digest

ROOT = Path(__file__).resolve().parent / "preview"
PORT = 43169
COOKIE = "ca360_secure_session"
DEFAULT = Path.home() / ".ca360-secure-pilot"
ROUTES = {"/api/csv": "csv", "/api/cases": "cases"}
ACTIONS = {"csv": {"read","check","run","select"},
           "cases": {"read","request","reply","accept","reject","more","reopen"}}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *args):
        pass

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def respond(self, status, data, kind="application/json; charset=utf-8", cookie=None):
        if isinstance(data, (dict, list)):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def failure(self, code, message):
        self.respond(code, {"error":message})

    def valid_host(self):
        return self.headers.get_all("Host") == [self.origin.removeprefix("http://")]

    def token(self):
        try:
            jar = SimpleCookie(self.headers.get("Cookie", ""))
            return jar[COOKIE].value if COOKIE in jar else ""
        except CookieError:
            return ""

    def actor(self):
        return self.server.security.session(self.token())

    def context(self):
        return token_digest(self.token())[:32]

    def same_context(self):
        return hmac.compare_digest(self.headers.get("X-CA360-Session","").encode(),self.context().encode())

    @staticmethod
    def cookie(token, age):
        return f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}"

    def do_GET(self):
        if not self.valid_host() or self.headers.get("Sec-Fetch-Site") == "cross-site":
            return self.failure(403, "Local requests only.")
        path = urlsplit(self.path).path
        static = {"/":("secure.html","text/html; charset=utf-8"),
                  "/secure.js":("secure.js","text/javascript; charset=utf-8"),
                  "/secure.css":("secure.css","text/css; charset=utf-8")}
        if path in static:
            name, kind = static[path]
            return self.respond(200, (ROOT/name).read_bytes(), kind)
        if path not in ("/api/me","/api/audit"):
            return self.failure(404, "Unavailable.")
        try:
            actor = self.actor()
            if path == "/api/me":
                return self.respond(200, {**{k: actor[k] for k in ("username","role","name")}, "clients":self.server.security.csv_clients(actor), "context":self.context()})
            if not self.same_context():
                return self.failure(409, "Session changed. Sign in again.")
            if actor["role"] != "admin":
                return self.failure(403, "Administrator access required.")
            return self.respond(200, {"events":self.server.security.history(actor)})
        except Denied:
            return self.failure(401, "Sign in required.")
        except (sqlite3.Error, OSError):
            return self.failure(503, "Workspace unavailable.")

    do_HEAD = do_GET

    def do_POST(self):
        if (not self.valid_host() or self.headers.get_all("Origin") != [self.origin]
                or self.headers.get("Content-Type") != "application/json"
                or self.headers.get("Transfer-Encoding") is not None):
            return self.failure(403, "Local JSON requests only.")
        path = self.path
        if path not in (*ROUTES, "/api/login", "/api/logout", "/api/access"):
            return self.failure(404, "Unavailable.")
        try:
            headers = self.headers.get_all("Content-Length", [])
            size = int(headers[0]) if len(headers)==1 else 0
            if not 0 < size <= (10*1024*1024 if path=="/api/csv" else 4096):
                return self.failure(413, "Invalid request size.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, RecursionError, OSError):
            return self.failure(400, "Invalid request.")
        security = self.server.security
        try:
            if path == "/api/login":
                if set(data) != {"username","password"}:
                    raise ValueError()
                # Revoke an existing browser session on successful account switch.
                token = security.login(data["username"], data["password"])
                old = self.token()
                try:
                    security.logout(old, security.session(old))
                except Denied:
                    pass
                return self.respond(200, {"ok":True}, cookie=self.cookie(token, TTL))
            actor = self.actor()
            if not self.same_context():
                return self.failure(409,"Session changed. Sign in again.")
            if path == "/api/logout":
                security.logout(self.token(), actor)
                return self.respond(200, {"ok":True}, cookie=self.cookie("",0))
            if path == "/api/access":
                if actor["role"] != "admin":
                    security.audit(actor,"csv.access","denied",secrets.token_hex(12))
                    return self.failure(403,"Administrator access required.")
                if set(data) not in ({"client"},{"client","username","grant"}) or ("username" in data and not isinstance(data["username"],str)):
                    raise ValueError()
                return self.respond(200,{"users":security.csv_access(actor,**data)})
            area = ROUTES[path]
            action = data.get("action")
            if not isinstance(action,str) or action not in ACTIONS[area]:
                raise ValueError()
            # Reject client-provided identity, role and tenant overrides.
            if area == "csv" and set(data) - {"client","period","action","revision","side","books","two","id"}:
                raise ValueError()
            rid = secrets.token_hex(12)
            event = f"{area}.{action}"
            # Log only validated internal scope identifiers; never raw payloads.
            target = "/".join(str(data.get(k,"")) for k in ("client","period","run","finding")
                              if isinstance(data.get(k),str) and re.fullmatch(r"(?:c[123]|20\d{2}-\d{2}|(?:rec|csv|F)-[A-Fa-f0-9-]{1,40})",data[k]))
            if data.get("client") not in security.csv_clients(actor):
                security.audit(actor,event,"denied",rid,target)
                return self.failure(403,"Client unavailable.")
            if not permitted(actor["role"], area, action):
                security.audit(actor,event,"denied",rid,target)
                return self.failure(403,"Role does not permit this action.")
            security.audit(actor,event,"attempt",rid,target)
            try:
                if area=="csv":
                    result = csvdesk.handle(data, ROOT, security.database(actor))
                else:
                    # The legacy format requires a reviewer code. Identity is
                    # exclusively provided by the verified server session.
                    if action in {"accept","reject","more","reopen"}:
                        if not isinstance(data.get("detail"),str):
                            raise ValueError()
                        data = dict(data, detail="CA-00 · "+data["detail"])
                    result = cases.handle(data, ROOT, security.database(actor), authenticated_actor=actor["username"])
            except cases.IndependentReviewRequired:
                security.audit(actor,event,"denied",rid,target)
                return self.failure(403,"Verified evidence and an independent reviewer are required.")
            except (csvdesk.Stale, cases.Conflict):
                security.audit(actor,event,"conflict",rid,target)
                return self.failure(409,"Saved workspace changed. Reload before retrying.")
            except (ValueError, TypeError, KeyError):
                security.audit(actor,event,"invalid",rid,target)
                return self.failure(422,"Invalid request or record outside the workspace.")
            except (sqlite3.Error,OSError):
                security.audit(actor,event,"error",rid,target)
                return self.failure(503,"Workspace unavailable.")
            security.audit(actor,event,"success",rid,target)
            return self.respond(200,result)
        except Denied:
            return self.failure(401,"Sign in required or credentials unavailable.")
        except (ValueError, TypeError):
            return self.failure(400,"Invalid request.")
        except (sqlite3.Error,OSError):
            return self.failure(503,"Workspace unavailable. Reload before retrying.")


def server_for(root, port=PORT):
    security = Security(root)
    server = ThreadingHTTPServer(("127.0.0.1",port),Handler)
    server.security = security
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir",type=Path,default=DEFAULT)
    sub = parser.add_subparsers(dest="command",required=True)
    add = sub.add_parser("provision")
    add.add_argument("--firm",required=True)
    add.add_argument("--username",required=True)
    add.add_argument("--role",choices=["admin","reviewer","staff"],required=True)
    for operation in ("disable", "reset-password", "reactivate"):
        command = sub.add_parser(operation)
        command.add_argument("--firm", required=True)
        command.add_argument("--username", required=True)
    sub.add_parser("serve")
    args = parser.parse_args()
    password = None
    if args.command not in ("serve", "disable"):
        password = getpass("New password (12+ characters): ")
        if password != getpass("Repeat password: "):
            parser.error("Passwords differ.")
    if args.command == "provision":
        Security(args.data_dir).provision(args.firm,args.username,args.role,password)
        print("Account provisioned.")
    elif args.command != "serve":
        try:
            Security(args.data_dir).manage_account(args.firm, args.username, args.command, password)
        except ValueError as exc:
            parser.error(str(exc))
        print("Account updated. All previous sessions revoked.")
    else:
        with server_for(args.data_dir) as server:
            print(f"Secure synthetic CSV Desk: http://127.0.0.1:{PORT}",flush=True)
            server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
