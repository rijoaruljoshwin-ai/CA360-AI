"""Assignments apply only to the authenticated GST desk."""

import secrets
from contextlib import contextmanager
from contextvars import ContextVar

from fastapi import HTTPException

_allowed = ContextVar("allowed_clients", default=None)


@contextmanager
def restrict(clients):
    marker = _allowed.set(clients)
    try:
        yield
    finally:
        _allowed.reset(marker)


def restricted():
    return _allowed.get() is not None


def visible(client_id):
    allowed = _allowed.get()
    return allowed is None or bool(client_id and client_id in allowed)


def require_client(client_id):
    if not visible(client_id):
        raise HTTPException(404, "Client or record unavailable.")


def require_record(loader, key, client_id=None):
    if _allowed.get() is None:
        return
    row = loader(key)
    if not row or (client_id is not None and row["client_id"] != client_id):
        raise HTTPException(404, "Client or record unavailable.")
    require_client(row["client_id"])


def initialize_access(store):
    with store.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS desk_assignments(
          firm TEXT NOT NULL REFERENCES firms(id),
          username TEXT NOT NULL REFERENCES users(username),
          client_id TEXT NOT NULL, PRIMARY KEY(firm,username,client_id))""")


def assigned(store, actor):
    if actor["role"] == "admin":
        return None
    with store.connect() as conn:
        return frozenset(
            row[0]
            for row in conn.execute(
                "SELECT client_id FROM desk_assignments WHERE firm=? AND username=?",
                (actor["firm"], actor["username"]),
            )
        )


def manage(store, actor, client_id, change=None):
    if actor["role"] != "admin":
        raise HTTPException(403, "Administrator required.")
    firm = actor["firm"]
    with store.connect() as conn:
        if change is not None:
            conn.execute("BEGIN IMMEDIATE")
            username = change["username"]
            user = conn.execute(
                """SELECT 1 FROM users WHERE username=? AND firm=? AND role IN ('staff','reviewer') AND username NOT IN (SELECT username FROM disabled_accounts)""",
                (username, firm),
            ).fetchone()
            if not user:
                raise HTTPException(404, "User unavailable.")
            args = (firm, username, client_id)
            if change["grant"]:
                result = conn.execute(
                    "INSERT OR IGNORE INTO desk_assignments VALUES(?,?,?)", args
                )
                action = "grant"
            else:
                result = conn.execute(
                    "DELETE FROM desk_assignments WHERE firm=? AND username=? AND client_id=?",
                    args,
                )
                action = "revoke"
                if result.rowcount:
                    conn.execute("DELETE FROM sessions WHERE username=?", (username,))
            store._audit(
                conn,
                firm,
                actor["username"],
                "assignment." + action,
                "success" if result.rowcount else "unchanged",
                secrets.token_hex(12),
                f"{username} / {client_id}",
            )
        return [
            {"username": row[0], "role": row[1], "assigned": bool(row[2])}
            for row in conn.execute(
                """SELECT u.username,u.role,a.client_id FROM users u
                LEFT JOIN desk_assignments a ON u.username=a.username AND u.firm=a.firm AND a.client_id=?
                WHERE u.firm=? AND u.role IN ('staff','reviewer') AND u.username NOT IN (SELECT username FROM disabled_accounts) ORDER BY u.username""",
                (client_id, firm),
            )
        ]
