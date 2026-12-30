"""Repeat authenticated evidence checks across pilot restarts on a disposable root."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import time

from app.backend.tenant_pilot import create_pilot
from tests.test_forensic_review import repeated_batch, journal, envelope
from tests.test_forensic_pilot import url, query
from tests.test_tally_pilot import PASSWORD, client, inspect, save


def seed(root, key):
    app = create_pilot(root, file_key=key)
    for firm, user, role in (("A", "owner", "admin"), ("A", "worker", "staff"),
                             ("A", "reviewer", "reviewer"), ("B", "other", "admin")):
        app.state.security.provision(firm, user, role, PASSWORD)
    with ExitStack() as stack:
        owner = client(stack, app, "owner")
        for name in ("worker", "reviewer"):
            assert owner.post("/api/security/assignments?client_id=c1",
                              json={"username": name, "grant": True}).status_code == 200
        cluster = envelope(*(journal(i, ("Rent", v), ("Accrual", -v))
                             for i in range(400) for v in [200 if i % 2 else -200]))
        return save(owner, repeated_batch()), save(owner, cluster)


def read(user, ref, rule):
    opened = inspect(user, ref)
    assert opened.status_code == 200
    review = opened.json()["forensics"]
    assert {f["code"] for f in review["findings"]} == {rule}
    params = query(review)
    content = user.get(url(ref), params=params)
    assert content.status_code == 200 and rule.encode() in content.content
    return params, content.content


def check(app, bills, journals):
    with ExitStack() as stack:
        worker, reviewer, other, owner = (
            client(stack, app, name) for name in ("worker", "reviewer", "other", "owner")
        )
        with ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(read, worker, bills, "overallocated_bill")
            second = pool.submit(read, reviewer, journals, "opposite_journals")
            outside = pool.submit(inspect, other, bills)
            q1, payments = first.result()
            q2, postings = second.result()
            assert outside.result().status_code == 404
        assert b"PAY-NEW" in payments and b"PAY-NEW" not in postings
        assert other.get(url(bills), params=q1).status_code == 404
        assert worker.get(url(bills), params=q2).status_code == 409
        assert reviewer.get(url(journals), params=q1).status_code == 409
        for grant in (False, True):
            change = owner.post("/api/security/assignments?client_id=c1",
                                json={"username": "worker", "grant": grant})
            assert change.status_code == 200
            denied = worker.get(url(bills), params=q1)
            assert denied.status_code == 401 and b"PAY-NEW" not in denied.content
        fresh = client(stack, app, "worker")
        assert fresh.get(url(bills), params=q1).content == payments
        return payments, postings


def run(minutes):
    with TemporaryDirectory() as tmp:
        root, key = Path(tmp), os.urandom(32)
        refs = seed(root, key)
        start = time.monotonic()
        expected = None
        count = 0
        while True:
            result = check(create_pilot(root, file_key=key), *refs)
            assert expected is None or result == expected
            expected = result
            count += 1
            elapsed = time.monotonic() - start
            print(f"{count} restarts with concurrent forensic exports checked after {elapsed:.1f}s", flush=True)
            if elapsed >= minutes * 60:
                return
            # Respect the existing login limit even when a cycle runs very quickly.
            time.sleep(min(61, minutes * 60 - elapsed))


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--minutes", default=0, type=int)
    run(parser.parse_args().minutes)
