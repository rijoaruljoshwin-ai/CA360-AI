"""Local pilot identity, authorization and audit store. No external dependencies."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

ROLES = frozenset(("admin", "reviewer", "staff"))
READ = {"csv": {"read", "check"}, "cases": {"read"}}
WRITE = {"csv": {"run", "select"}, "cases": {"request", "reply"}}
REVIEW = {"cases": {"accept", "reject", "more", "reopen"}}
TTL = 4 * 60 * 60
ROUNDS = 600_000
IDENT = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")


class Denied(Exception):
    pass


def permitted(role, area, action):
    if role not in ROLES or not isinstance(action, str):
        return False
    return (action in READ.get(area, set())
            or role in {"admin", "staff"} and action in WRITE.get(area, set())
            or role in {"admin", "reviewer"} and action in REVIEW.get(area, set()))


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ROUNDS)


def token_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


CSV_CLIENTS = ("c1", "c2", "c3")


class Security:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.file = self.root / "identity.sqlite3"
        self.dummy_salt = secrets.token_bytes(16)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS firms(id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL);
                CREATE TABLE IF NOT EXISTS users(
                    username TEXT PRIMARY KEY, firm TEXT NOT NULL REFERENCES firms(id),
                    role TEXT NOT NULL CHECK(role IN ('admin','reviewer','staff')),
                    salt BLOB NOT NULL, password BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS disabled_accounts(
                    username TEXT PRIMARY KEY REFERENCES users(username));
                CREATE TABLE IF NOT EXISTS csv_assignments(
                    firm TEXT NOT NULL REFERENCES firms(id),
                    username TEXT NOT NULL REFERENCES users(username),
                    client TEXT NOT NULL CHECK(client IN ('c1','c2','c3')),
                    PRIMARY KEY(firm,username,client));
                CREATE TABLE IF NOT EXISTS sessions(
                    digest TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES users(username),
                    expires INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires);
                CREATE TABLE IF NOT EXISTS audit(
                    id INTEGER PRIMARY KEY, firm TEXT NOT NULL, actor TEXT NOT NULL,
                    event TEXT NOT NULL, outcome TEXT NOT NULL,
                    request_id TEXT NOT NULL, stamp INTEGER NOT NULL, target TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS audit_firm ON audit(firm,id);
                CREATE TABLE IF NOT EXISTS failures(stamp INTEGER NOT NULL);
            """)
            if "target" not in {r[1] for r in db.execute("PRAGMA table_info(audit)")}:
                db.execute("ALTER TABLE audit ADD COLUMN target TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.file, timeout=8)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def provision(self, firm, username, role, password):
        username = username.strip().lower()
        firm = firm.strip()
        if (not IDENT.fullmatch(username) or not 1 <= len(firm) <= 100
                or role not in ROLES or not 12 <= len(password) <= 128):
            raise ValueError("Invalid account details. Password must be 12–128 characters.")
        salt = secrets.token_bytes(16)
        digest = password_digest(password, salt)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id FROM firms WHERE name=?", (firm,)).fetchone()
            firm_id = row["id"] if row else secrets.token_hex(16)
            if not row:
                db.execute("INSERT INTO firms VALUES(?,?)", (firm_id, firm))
            db.execute("INSERT INTO users VALUES(?,?,?,?,?)", (username, firm_id, role, salt, digest))
            self._audit(db, firm_id, username, "account.provisioned", "success", secrets.token_hex(12))

    def csv_clients(self, actor):
        if actor["role"] == "admin":
            return list(CSV_CLIENTS)
        with self.connect() as db:
            return [row[0] for row in db.execute(
                "SELECT client FROM csv_assignments WHERE firm=? AND username=? ORDER BY client",
                (actor["firm"],actor["username"])) if row[0] in CSV_CLIENTS]

    def csv_access(self,actor,client,username=None,grant=None):
        if actor["role"] != "admin":
            raise Denied()
        if client not in CSV_CLIENTS:
            raise ValueError()
        with self.connect() as db:
            firm = actor["firm"]
            if username is not None:
                if not isinstance(username,str) or type(grant) is not bool:
                    raise ValueError()
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("""SELECT 1 FROM users WHERE firm=? AND username=?
                    AND role IN ('staff','reviewer') AND username NOT IN
                    (SELECT username FROM disabled_accounts)""",(firm,username)).fetchone():
                    raise ValueError()
                values = (firm,username,client)
                if grant:
                    result = db.execute("INSERT OR IGNORE INTO csv_assignments VALUES(?,?,?)",values)
                else:
                    result = db.execute("DELETE FROM csv_assignments WHERE firm=? AND username=? AND client=?",values)
                    if result.rowcount:
                        db.execute("DELETE FROM sessions WHERE username=?",(username,))
                self._audit(db,firm,actor["username"],"csv.grant" if grant else "csv.revoke",
                    "success" if result.rowcount else "unchanged",secrets.token_hex(12),f"{username} / {client}")
            return [{"username":row[0],"role":row[1],"assigned":bool(row[2])} for row in db.execute(
                """SELECT u.username,u.role,a.client FROM users u
                LEFT JOIN csv_assignments a ON a.firm=u.firm AND a.username=u.username AND a.client=?
                WHERE u.firm=? AND u.role IN ('staff','reviewer') AND u.username NOT IN
                (SELECT username FROM disabled_accounts) ORDER BY u.username""",(client,firm))]

    def manage_account(self, firm, username, operation, password=None):
        """Trusted local operator only. Credential changes invalidate every session."""
        if operation not in ("disable", "reset-password", "reactivate"):
            raise ValueError("Unknown operation.")
        username = username.strip().lower()
        if operation != "disable":
            if not isinstance(password, str) or not 12 <= len(password) <= 128:
                raise ValueError("Password must be 12–128 characters.")
            salt = secrets.token_bytes(16)
            digest = password_digest(password, salt)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user = db.execute("""SELECT u.firm,d.username AS disabled FROM users u
                JOIN firms f ON u.firm=f.id LEFT JOIN disabled_accounts d ON d.username=u.username
                WHERE u.username=? AND f.name=?""", (username, firm.strip())).fetchone()
            if not user:
                raise ValueError("Account not found in this firm.")
            if operation == "disable":
                db.execute("INSERT OR IGNORE INTO disabled_accounts VALUES(?)", (username,))
                db.execute("DELETE FROM csv_assignments WHERE username=?", (username,))
                # The optional GST desk owns this table. Never restore prior grants on rehire.
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desk_assignments'").fetchone():
                    db.execute("DELETE FROM desk_assignments WHERE username=?", (username,))
            else:
                if bool(user["disabled"]) != (operation == "reactivate"):
                    raise ValueError("Use reactivate for disabled accounts and reset-password for active accounts.")
                db.execute("UPDATE users SET salt=?,password=? WHERE username=?", (salt,digest,username))
                db.execute("DELETE FROM disabled_accounts WHERE username=?", (username,))
            db.execute("DELETE FROM sessions WHERE username=?", (username,))
            self._audit(db, user["firm"], "local operator", "account." + operation,
                        "success", secrets.token_hex(12), username)

    def login(self, username, password, now=None):
        now = int(time.time()) if now is None else now
        if not isinstance(username, str) or not isinstance(password, str) or len(username)>64 or len(password)>128:
            raise Denied()
        username = username.strip().lower()
        # Reserve a bounded local attempt before running the expensive hash.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM failures WHERE stamp<=?", (now-60,))
            if db.execute("SELECT count(*) FROM failures").fetchone()[0] >= 12:
                raise Denied()
            db.execute("INSERT INTO failures VALUES(?)", (now,))
            row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        candidate = password_digest(password, row["salt"] if row else self.dummy_salt)
        if not row or not hmac.compare_digest(candidate, row["password"]):
            if row:
                self.audit(dict(row), "session.login", "denied", secrets.token_hex(12))
            raise Denied()
        token = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Recheck after hashing in case the operator changed access meanwhile.
            current = db.execute("""SELECT 1 FROM users WHERE username=? AND password=?
                AND NOT EXISTS (SELECT 1 FROM disabled_accounts WHERE username=?)""",
                (username,row["password"],username)).fetchone()
            if not current:
                self._audit(db, row["firm"], username, "session.login", "denied", secrets.token_hex(12))
                db.commit()
                raise Denied()
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (token_digest(token), username, now+TTL))
            self._audit(db, row["firm"], username, "session.login", "success", secrets.token_hex(12))
        return token

    def session(self, token, now=None):
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise Denied()
        now = int(time.time()) if now is None else now
        with self.connect() as db:
            row = db.execute("""SELECT u.username,u.firm,u.role,f.name
                FROM sessions s JOIN users u ON u.username=s.username
                JOIN firms f ON f.id=u.firm WHERE s.digest=? AND s.expires>?
                AND NOT EXISTS (SELECT 1 FROM disabled_accounts d WHERE d.username=u.username)""",
                (token_digest(token), now)).fetchone()
        if not row:
            raise Denied()
        return dict(row)

    def logout(self, token, actor):
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE digest=?", (token_digest(token),))
            self._audit(db, actor["firm"], actor["username"], "session.logout", "success", secrets.token_hex(12))

    def database(self, actor):
        # Identifier originates only from the server-side identity store.
        firm = actor["firm"]
        if not re.fullmatch("[0-9a-f]{32}", firm):
            raise Denied()
        return self.root / "firms" / firm / "workspace.sqlite3"

    @staticmethod
    def _audit(db, firm, actor, event, outcome, request_id, target=""):
        db.execute("INSERT INTO audit(firm,actor,event,outcome,request_id,stamp,target) VALUES(?,?,?,?,?,?,?)",
                   (firm,actor,event,outcome,request_id,int(time.time()),target))

    def audit(self, actor, event, outcome, request_id, target=""):
        with self.connect() as db:
            self._audit(db, actor["firm"], actor["username"], event, outcome, request_id, target)

    def history(self, actor):
        if actor["role"] != "admin":
            raise Denied()
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT actor,event,outcome,request_id,stamp,target FROM audit WHERE firm=? ORDER BY id DESC LIMIT 100",
                (actor["firm"],))]
