"""Exercise encrypted payment evidence across application restarts on a disposable root."""

import argparse
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from app.backend.tenant_pilot import create_pilot
from tests.test_bill_allocations_pilot import EXPORT
from tests.test_invoice_trace_pilot import TRACE
from tests.test_payment_returns_pilot import additional_window, prepare
from tests.test_tally_pilot import PASSWORD, client


def seed(root, key):
    app = create_pilot(root, file_key=key)
    with ExitStack() as stack:
        users = {}
        for user, role in (
            ("owner", "admin"),
            ("worker", "staff"),
            ("reviewer", "reviewer"),
        ):
            app.state.security.provision("A", user, role, PASSWORD)
            users[user] = client(stack, app, user)
            if user != "owner":
                r = users["owner"].post(
                    "/api/security/assignments?client_id=c1",
                    json={"username": user, "grant": True},
                )
                assert r.status_code == 200
        app.state.security.provision("B", "other", "admin", PASSWORD)
        _, runs, _, params = prepare(users)
        other_range = additional_window(
            users, runs[0], repeated=True, outside=True, declared=False
        )
        return params, runs[0]["daybook_id"], other_range


def evaluate(c, params, expected):
    result = c.get(TRACE, params=params)
    assert result.status_code == 200
    data = result.json()
    assert data["shared_total"] == expected
    query = {**params, "fingerprint": data["fingerprint"]}
    export = c.get(EXPORT, params=query)
    assert export.status_code == 200
    return query, export.content


def check(app, params, other_range):
    with ExitStack() as stack:
        worker, reviewer, other, owner = (
            client(stack, app, name)
            for name in ("worker", "reviewer", "other", "owner")
        )
        month = {k: v for k, v in params.items() if k != "range_id"}
        with ThreadPoolExecutor(max_workers=3) as pool:
            historical = pool.submit(evaluate, worker, month, "20800.00")
            window = pool.submit(evaluate, reviewer, params, "0.00")
            outside = pool.submit(other.get, TRACE, params=params)
            assert outside.result().status_code == 404
            q1, first = historical.result()
            q2, second = window.result()
        assert b"RET-77" not in first and b"RET-77" in second
        assert (
            worker.get(
                EXPORT, params={**q1, "range_id": params["range_id"]}
            ).status_code
            == 409
        )
        assert other.get(EXPORT, params=q2).status_code == 404
        # Even two approved ranges with the same dates and invoice outcome
        # must never be interchangeable on a preview-bound worksheet.
        assert (
            reviewer.get(EXPORT, params={**q2, "range_id": other_range}).status_code
            == 409
        )
        for grant in (False, True):
            change = owner.post(
                "/api/security/assignments?client_id=c1",
                json={"username": "worker", "grant": grant},
            )
            assert change.status_code == 200
            response = worker.get(EXPORT, params=q2)
            # Revocation kills the session. A new grant cannot revive it.
            assert response.status_code == 401 and b"RET-77" not in response.content
        fresh = client(stack, app, "worker")
        response = fresh.get(EXPORT, params=q2)
        assert response.status_code == 200 and response.content == second
        return first, second


def run(minutes):
    with TemporaryDirectory() as tmp:
        root, key = Path(tmp), os.urandom(32)
        params, _, other_range = seed(root, key)
        start = time.monotonic()
        previous = None
        count = 0
        while True:
            current = check(create_pilot(root, file_key=key), params, other_range)
            assert previous is None or current == previous
            previous = current
            count += 1
            elapsed = time.monotonic() - start
            print(
                f"{count} restarts, exports and access changes verified after {elapsed:.1f}s",
                flush=True,
            )
            if elapsed >= minutes * 60:
                break
            # Five successful logins per cycle count against the desk login limit.
            time.sleep(min(61, minutes * 60 - elapsed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", default=0, type=int)
    run(parser.parse_args().minutes)
