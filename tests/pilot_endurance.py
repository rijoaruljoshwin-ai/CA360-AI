"""Repeat the two-firm restart test. Default is one cycle. Use --minutes for soak testing."""

import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app.backend.tenant_pilot import COOKIE, HOST, PORT, create_pilot

URL = f"http://{HOST}:{PORT}"


def run(minutes):
    with TemporaryDirectory() as temp:
        root = Path(temp)
        file_key = os.urandom(32)
        app = create_pilot(root, file_key=file_key)
        accounts = []
        for name in ("alpha", "beta"):
            app.state.security.provision(name, name, "admin", "synthetic-test-only")
            with TestClient(app, base_url=URL, headers={"Origin": URL}) as client:
                assert (
                    client.post(
                        "/api/security/login",
                        json={"username": name, "password": "synthetic-test-only"},
                    ).status_code
                    == 200
                )
                context = client.get("/api/security/session").json()["context"]
                client.headers["X-CA360-Session"] = context
                assert (
                    client.post(
                        "/api/clients", json={"id": "shared", "name": name}
                    ).status_code
                    == 201
                )
                result = client.post(
                    "/api/reviews",
                    json={
                        "client_id": "shared",
                        "proposed_action": "Verify invoice",
                        "draft_content": name,
                    },
                )
                assert result.status_code == 200
                accounts.append(
                    (
                        name,
                        client.cookies.get(COOKIE),
                        context,
                        result.json()["review"]["id"],
                    )
                )
        start = time.monotonic()
        count = 0
        while True:
            app = create_pilot(root, file_key=file_key)

            def check(account, app=app):
                name, token, context, ref = account
                with TestClient(
                    app,
                    base_url=URL,
                    headers={"Origin": URL, "X-CA360-Session": context},
                ) as client:
                    client.cookies.set(COOKIE, token)
                    assert (
                        client.get("/api/clients/shared").json()["client"]["name"]
                        == name
                    )
                    rows = client.get("/api/reviews?client_id=shared").json()["reviews"]
                    assert len(rows) == 1
                    assert (
                        rows[0]["id"],
                        rows[0]["draft_content"],
                        rows[0]["submitted_by"],
                    ) == (ref, name, name)
                    assert (
                        client.post(
                            f"/api/reviews/{ref}/decision",
                            json={"action": "APPROVE_DRAFT"},
                        ).status_code
                        == 403
                    )
                    events = client.get("/api/security/audit").json()["events"]
                    assert events and all(e["actor"] == name for e in events)

            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(check, accounts))
            count += 1
            elapsed = time.monotonic() - start
            print(
                f"{count} application initializations checked after {elapsed:.1f}s",
                flush=True,
            )
            if elapsed >= minutes * 60:
                return
            time.sleep(min(15, minutes * 60 - elapsed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, default=0)
    run(parser.parse_args().minutes)
