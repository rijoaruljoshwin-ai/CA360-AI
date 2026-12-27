"""Integration/soak exercise with one identity store, two desks, and independent grants."""

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
from fastapi.testclient import TestClient

from app.backend.tenant_pilot import create_pilot

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "csv-desk"))
import secure

PASSWORD = "temporary-test-password"
GST = "http://127.0.0.1:43170"


def exercise(root, minutes, *, file_key=None):
    pilot = create_pilot(root, file_key=file_key if file_key is not None else os.urandom(32))
    for user, role in [("owner", "admin"), ("worker", "staff")]:
        pilot.state.security.provision("Sample", user, role, PASSWORD)
    with secure.server_for(root, 0) as server:
        csv = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with (
                TestClient(pilot, base_url=GST, headers={"Origin": GST}) as admin,
                TestClient(pilot, base_url=GST, headers={"Origin": GST}) as staff,
                httpx.Client(
                    base_url=csv, headers={"Origin": csv}, trust_env=False
                ) as csv_admin,
                httpx.Client(
                    base_url=csv, headers={"Origin": csv}, trust_env=False
                ) as csv_staff,
            ):

                def login(client, user, is_csv):
                    prefix = "/api/" if is_csv else "/api/security/"
                    result = client.post(
                        prefix + "login", json={"username": user, "password": PASSWORD}
                    )
                    result.raise_for_status()
                    session = client.get(prefix + ("me" if is_csv else "session"))
                    client.headers["X-CA360-Session"] = session.json()["context"]

                login(admin, "owner", False)
                login(csv_admin, "owner", True)
                login(staff, "worker", False)
                login(csv_staff, "worker", True)
                assert staff.get("/api/clients").json()["clients"] == []
                assert csv_staff.get("/api/me").json()["clients"] == []
                grant = {"username": "worker", "grant": True}
                route = "/api/security/assignments?client_id=c1"
                admin.post(route, json=grant).raise_for_status()
                assert csv_staff.get("/api/me").json()["clients"] == []
                csv_admin.post(
                    "/api/access", json={**grant, "client": "c2"}
                ).raise_for_status()

                def check(i):
                    if i % 2:
                        result = staff.get("/api/clients/c" + str(1 + i // 2))
                        return result.status_code
                    return csv_staff.post(
                        "/api/csv",
                        json={
                            "client": "c" + str(1 + i // 2),
                            "action": "read",
                            "period": "2026-11",
                        },
                    ).status_code

                start = time.monotonic()
                rounds = 0
                with ThreadPoolExecutor(4) as pool:
                    while True:
                        assert list(pool.map(check, range(4))) == [403, 200, 200, 404]
                        rounds += 1
                        elapsed = time.monotonic() - start
                        if rounds % 10 == 0 or elapsed >= 60 * minutes:
                            print(rounds, round(elapsed, 1), flush=True)
                        if elapsed >= 60 * minutes:
                            break
                        time.sleep(min(5, 60 * minutes - elapsed))
                csv_admin.post(
                    "/api/access", json={**grant, "client": "c2", "grant": False}
                ).raise_for_status()
                assert staff.get("/api/clients").status_code == 401
                assert csv_staff.get("/api/me").status_code == 401
                login(staff, "worker", False)
                login(csv_staff, "worker", True)
                assert staff.get("/api/clients/c1").status_code == 200
                assert csv_staff.get("/api/me").json()["clients"] == []
                admin.post(route, json={**grant, "grant": False}).raise_for_status()
                assert csv_staff.get("/api/me").status_code == 401
                assert staff.get("/api/clients").status_code == 401
                print(
                    "PASS: separate grants and bidirectional session revocation",
                    flush=True,
                )
        finally:
            server.shutdown()
            thread.join(5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, default=0)
    with TemporaryDirectory() as tmp:
        exercise(Path(tmp), parser.parse_args().minutes)
