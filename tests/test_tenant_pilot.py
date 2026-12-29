"""Integration tests of the isolated main API, using only synthetic records."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.backend.tenant_pilot import COOKIE, create_pilot
from app.database import db
from app.security.scope import firm_scope
from app.security.file_vault import MAGIC, FileVault

ORIGIN = "http://127.0.0.1:43170"
PASSWORD = "synthetic-pilot-password"
ROOT = Path(__file__).resolve().parents[1]


class TenantPilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.env = patch.dict(
            os.environ, {"DATABASE_URL": f"sqlite:///{cls.root / 'legacy.db'}"}
        )
        cls.env.start()
        cls.file_key = os.urandom(32)
        cls.app = create_pilot(cls.root / "identity", file_key=cls.file_key)
        cls.store = cls.app.state.security
        cls.clients = {}
        for firm, user, role in [
            ("Alpha firm", "alpha-admin", "admin"),
            ("Alpha firm", "alpha-staff", "staff"),
            ("Alpha firm", "alpha-reviewer", "reviewer"),
            ("Beta firm", "beta-admin", "admin"),
        ]:
            cls.store.provision(firm, user, role, PASSWORD)
            c = TestClient(cls.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
            r = c.post(
                "/api/security/login", json={"username": user, "password": PASSWORD}
            )
            assert r.status_code == 200, r.text
            context = c.get("/api/security/session").json()["context"]
            c.headers["X-CA360-Session"] = context
            cls.clients[user] = c

        for user in ("alpha-staff", "alpha-reviewer"):
            cls.grant("c1", user)

    @classmethod
    def grant(cls, cid, user):
        result = cls.clients["alpha-admin"].post(
            "/api/security/assignments",
            params={"client_id": cid},
            json={"username": user, "grant": True},
        )
        assert result.status_code == 200, result.text

    @classmethod
    def tearDownClass(cls):
        for c in cls.clients.values():
            c.close()
        cls.env.stop()
        cls.tmp.cleanup()

    def client(self, user):
        return self.clients[user]

    def test_reference_access_and_privacy(self):
        endpoint = "/api/reference/gst"
        question = {"question": "Can I revise GSTR-3B unusual-query-marker?"}
        with TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as guest:
            self.assertEqual(guest.post(endpoint, json=question).status_code, 401)
        staff = self.client("alpha-staff")
        self.assertEqual(
            staff.post(
                endpoint, json=question, headers={"X-CA360-Session": "old"}
            ).status_code,
            409,
        )
        result = staff.post(endpoint, json=question)
        self.assertEqual(result.json()["topic"], "revise")
        self.assertEqual(result.headers["cache-control"], "no-store")
        for invalid in (
            {"question": " "},
            {"question": "x" * 301},
            {"question": 42},
            {**question, "client_id": "c1"},
        ):
            self.assertEqual(staff.post(endpoint, json=invalid).status_code, 400)
        log = self.client("alpha-admin").get("/api/security/audit").text
        self.assertIn("reference.gst", log)
        self.assertNotIn("unusual-query-marker", log)
        self.assertNotIn(
            "reference.gst", self.client("beta-admin").get("/api/security/audit").text
        )

    def test_official_catalog_and_press_access(self):
        from unittest.mock import patch
        with TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as guest:
            for endpoint in ("/api/reference/catalog", "/api/reference/press"):
                self.assertEqual(guest.get(endpoint).status_code, 401)
        staff = self.client("alpha-staff")
        endpoint = "/api/reference/press"
        result = staff.get("/api/reference/catalog")
        self.assertEqual(len(result.json()["topics"]), 43)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(staff.get(endpoint, headers={"X-CA360-Session":"wrong"}).status_code, 409)
        rows = staff.get(endpoint).json()["rows"]
        self.assertEqual(len(rows), 4)
        with patch("app.ai.pib_notices.fetch", return_value=[]) as fetch:
            self.assertEqual(staff.post(endpoint,json={"query":"private-marker"}).status_code, 400)
            fetch.assert_not_called()
            self.assertEqual(staff.post(endpoint,json={}).json()["mode"], "no_relevant_items")
            fetch.assert_called_once_with()
        log = self.client("alpha-admin").get("/api/security/audit").text
        self.assertIn("reference.press", log)
        self.assertNotIn("private-marker", log)
        self.assertNotIn("reference.press", self.client("beta-admin").get("/api/security/audit").text)

    def test_transition_research_boundary(self):
        endpoint = "/api/reference/research"
        staff = self.client("alpha-staff")
        body = dict(transition="contractor_tds", credit_date="2026-02-13", payment_date="2026-04-01")
        with TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as guest:
            self.assertEqual(guest.post(endpoint, json=body).status_code, 401)
        result = staff.post(endpoint, json=body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.json()["event"], "2026-02-13")
        self.assertNotIn("2026-02-13", self.client("alpha-admin").get("/api/security/audit").text)
        duplicate = b'{"transition":"ims_credit_note","gstr2b_period":"2025-09","gstr2b_period":"2025-10"}'
        for raw in (duplicate, b"[" * 1010 + b"]" * 1010, b"{}" + b" " * 2048):
            self.assertEqual(staff.post(endpoint, content=raw, headers={"Content-Type":"application/json"}).status_code, 400)
        for invalid in ({"question":"override"}, {"source":"https://example.invalid"}, {"period":"2026-27"},
                        {"transition":[]}, {"payment_date":None}):
            self.assertEqual(staff.post(endpoint, json={**body, **invalid}).status_code, 400)

    def test_research_security_and_scenarios(self):
        endpoint = "/api/reference/research"
        staff = self.client("alpha-staff")
        payload = {"question":"TDS certificate mismatch tax credit private-query-marker","period":"2026-27"}
        with TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as guest:
            self.assertEqual(guest.post(endpoint,json=payload).status_code,401)
            self.assertEqual(guest.get("/api/reference/scenarios").status_code,401)
        self.assertEqual(staff.post(endpoint,json=payload,headers={"X-CA360-Session":"wrong"}).status_code,409)
        self.assertEqual(staff.post(endpoint,json=payload,headers={"Origin":"https://example.invalid"}).status_code,403)
        r=staff.post(endpoint,json=payload)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()["mode"],"research_only")
        self.assertIsNone(r.json()["answer"])
        self.assertEqual(r.headers["cache-control"],"no-store")
        self.assertNotIn("private-query-marker",r.text)
        for invalid in ({"question":[]},{"question":"CSI file","period":"2026-29"},
                        {"question":"CSI file","category":[]},{"question":"CSI file","client_id":"c1"}):
            self.assertEqual(staff.post(endpoint,json=invalid).status_code,400)
        self.assertEqual(len(staff.get("/api/reference/scenarios").json()["cases"]),6)
        log = self.client("alpha-admin").get("/api/security/audit").text
        self.assertIn("reference.research",log)
        self.assertNotIn("private-query-marker",log)
        self.assertNotIn("reference.research",self.client("beta-admin").get("/api/security/audit").text)

    def test_anonymous_forged_origin_and_unlisted(self):
        c = TestClient(self.app, base_url=ORIGIN)
        self.assertEqual(c.get("/api/dashboard").status_code, 401)
        c.cookies.set(COOKIE, "x" * 43)
        self.assertEqual(c.get("/api/clients").status_code, 401)
        admin = self.client("alpha-admin")
        self.assertEqual(
            admin.post(
                "/api/clients",
                json={"name": "Blocked"},
                headers={"Origin": "http://wrong.invalid"},
            ).status_code,
            403,
        )
        self.assertEqual(
            admin.get("/api/clients", headers={"X-CA360-Session": "old"}).status_code,
            409,
        )
        self.assertEqual(
            admin.get("/api/clients", headers={"Host": "wrong.invalid"}).status_code,
            403,
        )
        for method, path in [
            ("POST", "/api/assistant/configure"),
            ("POST", "/api/demo/reset"),
            ("POST", "/api/orchestrator/run"),
            ("GET", "/dashboard"),
            ("GET", "/openapi.json"),
        ]:
            self.assertEqual(admin.request(method, path).status_code, 403, path)

    def test_firm_isolation_full_workflow(self):
        admin = self.client("alpha-admin")
        staff = self.client("alpha-staff")
        reviewer = self.client("alpha-reviewer")
        beta = self.client("beta-admin")
        cid = "alpha-unique"
        r = admin.post(
            "/api/clients",
            json={
                "id": cid,
                "business_name": "Alpha synthetic client",
                "financial_period": "Nov 2026",
            },
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(staff.get(f"/api/clients/{cid}").status_code, 404)
        self.grant(cid, "alpha-staff")
        self.grant(cid, "alpha-reviewer")
        self.assertEqual(staff.get(f"/api/clients/{cid}").status_code, 200)
        self.assertEqual(beta.get(f"/api/clients/{cid}").status_code, 404)
        self.assertEqual(
            staff.post("/api/clients", json={"name": "Cannot create"}).status_code, 403
        )

        doc_ids = []
        paths = []
        for filename, kind in [
            ("purchase_register_nov2026.csv", "PURCHASE_REGISTER"),
            ("gstr2b_export_nov2026.csv", "GSTR_2B"),
        ]:
            file = ROOT / "sample_data" / filename
            resp = staff.post(
                "/api/documents/upload",
                data={
                    "client_id": cid,
                    "period": "Nov 2026",
                    "document_category": kind,
                },
                files={"file": (filename, file.read_bytes(), "text/csv")},
            )
            self.assertEqual(resp.status_code, 200, resp.text)
            doc = resp.json()["document"]
            doc_ids.append(doc["id"])
            paths.append(Path(doc["storage_path"]))
            self.assertEqual(beta.get("/api/documents/" + doc["id"]).status_code, 404)
            self.assertTrue(paths[-1].is_file())
            self.assertEqual(
                reviewer.post(
                    "/api/documents/upload",
                    files={"file": (filename, b"a,b", "text/csv")},
                ).status_code,
                403,
            )

        res = staff.post(
            "/api/reconcile/gst",
            json={
                "client_id": cid,
                "period": "Nov 2026",
                "purchase_document_id": doc_ids[0],
                "gstr2b_document_id": doc_ids[1],
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        run_id = res.json()["run_id"]
        self.assertEqual(res.json()["summary"]["total_exceptions"], 2)
        original_blob = paths[0].read_bytes()
        try:
            paths[0].write_bytes(original_blob[:-1] + bytes([original_blob[-1] ^ 1]))
            blocked = staff.post("/api/reconcile/gst", json={
                "client_id": cid, "period": "Nov 2026",
                "purchase_document_id": doc_ids[0], "gstr2b_document_id": doc_ids[1],
            })
            self.assertEqual(blocked.status_code, 503)
        finally:
            paths[0].write_bytes(original_blob)
        self.assertEqual(beta.get("/api/reconcile/" + run_id).status_code, 404)
        self.assertEqual(
            beta.post(
                "/api/reconcile/gst",
                json={
                    "client_id": "c1",
                    "period": "Nov 2026",
                    "purchase_document_id": doc_ids[0],
                    "gstr2b_document_id": doc_ids[1],
                },
            ).status_code,
            404,
        )

        rev = staff.post(
            "/api/reviews",
            json={
                "client_id": cid,
                "period": "Nov 2026",
                "proposed_action": "Verify evidence",
                "draft_content": "Synthetic review",
            },
        )
        self.assertEqual(rev.status_code, 200, rev.text)
        rid = rev.json()["review"]["id"]
        decision = {
            "action": "APPROVE_DRAFT",
            "reviewer": "forged-reviewer",
            "comment": "Checked synthetic invoices",
        }
        self.assertEqual(
            staff.post(f"/api/reviews/{rid}/decision", json=decision).status_code, 403
        )
        self.assertEqual(
            beta.post(f"/api/reviews/{rid}/decision", json=decision).status_code, 404
        )
        approved = reviewer.post(f"/api/reviews/{rid}/decision", json=decision)
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["review"]["updated_by"], "alpha-reviewer")
        self.assertNotIn("forged-reviewer", approved.text)

        rep = reviewer.post(
            "/api/reports/generate",
            json={
                "client_id": cid,
                "report_type": "GST_RECONCILIATION",
                "period": "2026-11",
                "format": "CSV",
            },
        )
        self.assertEqual(rep.status_code, 200, rep.text)
        url = rep.json()["download_url"]
        self.assertEqual(reviewer.get(url).status_code, 200)
        self.assertIn("INV-002", reviewer.get(url).text)
        self.assertEqual(rep.json()["report"]["data"]["reconciliation"]["id"], run_id)
        for period, present in [
            ("November 2026", True),
            ("2025-11", False),
            ("2026-10", False),
        ]:
            result = staff.get(
                "/api/findings", params={"client_id": cid, "period": period}
            )
            self.assertEqual(bool(result.json()["findings"]), present)
        self.assertEqual(beta.get(url).status_code, 404)
        self.assertEqual(
            beta.post("/api/reports/generate", json={"client_id": cid}).status_code, 404
        )
        self.assertNotIn(cid, beta.get("/api/dashboard").text)
        self.assertIn(cid, admin.get("/api/dashboard").text)
        self.assertEqual(reviewer.get("/api/security/audit").status_code, 403)
        audit = admin.get("/api/security/audit").json()["events"]
        self.assertTrue(
            any(
                e["actor"] == "alpha-reviewer"
                and e["target"] == "/api/reviews/{review_id}/decision"
                and e["outcome"] == "success"
                for e in audit
            )
        )
        self.assertTrue(
            all(
                e["actor"] == "beta-admin"
                for e in beta.get("/api/security/audit").json()["events"]
            )
        )
        self.assertNotIn("Checked synthetic invoices", str(audit))
        actor = self.store.session(admin.cookies.get(COOKIE))
        root = self.store.database(actor).parent / "backend"
        self.assertTrue(all(p.is_relative_to(root / "uploads") for p in paths))
        report_file = root / "reports" / (rep.json()["report_id"] + ".csv")
        vault = FileVault(root, actor["firm"], self.file_key)
        self.assertTrue(report_file.read_bytes().startswith(MAGIC))
        self.assertEqual(vault.read(report_file, "reports"), reviewer.get(url).content)
        self.assertNotIn("Private practice client", reviewer.get(url).text)
        for doc_id, path, sample in zip(doc_ids, paths, ("purchase_register_nov2026.csv", "gstr2b_export_nov2026.csv")):
            original = (ROOT / "sample_data" / sample).read_bytes()
            self.assertTrue(path.read_bytes().startswith(MAGIC))
            self.assertNotEqual(path.read_bytes(), original)
            self.assertEqual(vault.read(path, "uploads"), original)
            endpoint = f"/api/documents/{doc_id}/download"
            download = reviewer.get(endpoint)
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download.content, original)
            self.assertEqual(download.headers["cache-control"], "no-store")
            self.assertIn("attachment", download.headers["content-disposition"])
            self.assertEqual(beta.get(endpoint).status_code, 404)
        self.assertFalse((self.root / "legacy.db").exists())

    def test_file_download_scope_tampering_and_duplicate(self):
        admin = self.client("alpha-admin")
        staff = self.client("alpha-staff")
        beta = self.client("beta-admin")
        cid = "file-vault-private"
        self.assertEqual(admin.post("/api/clients", json={"id": cid, "name": "Private file sample"}).status_code, 201)
        source = b"invoice_no,supplier_name,taxable_value\nVAULT-1,Example,120.01\n"
        data = {"client_id": cid, "period": "2026-11", "document_category": "PURCHASE_REGISTER"}

        def upload():
            return admin.post("/api/documents/upload", data=data, files={"file": ("private.csv", source)})

        result = upload()
        self.assertEqual(result.status_code, 200, result.text)
        doc = result.json()["document"]
        endpoint = "/api/documents/" + doc["id"] + "/download"
        self.assertEqual(staff.get(endpoint).status_code, 404)
        self.assertEqual(beta.get(endpoint).status_code, 404)
        with TestClient(self.app, base_url=ORIGIN) as guest:
            self.assertEqual(guest.get(endpoint).status_code, 401)
        self.assertEqual(admin.get(endpoint).content, source)
        metadata = admin.get("/api/documents", params={"client_id": cid, "metadata_only": True}).json()["documents"]
        self.assertEqual(metadata[0]["original_registered"], True)
        self.assertNotIn("storage_path", metadata[0])
        self.assertNotIn("extracted", metadata[0])
        dupe = upload()
        self.assertEqual(dupe.status_code, 200)
        self.assertEqual(dupe.json()["document"]["id"], doc["id"])

        path = Path(doc["storage_path"])
        ciphertext = path.read_bytes()
        try:
            path.write_bytes(ciphertext[:-1] + bytes([ciphertext[-1] ^ 1]))
            self.assertEqual(admin.get(endpoint).status_code, 503)
            self.assertEqual(upload().status_code, 503)
            self.assertEqual(staff.get(endpoint).status_code, 404)
        finally:
            path.write_bytes(ciphertext)
        self.assertEqual(admin.get(endpoint).content, source)
        self.assertEqual(admin.delete("/api/documents/" + doc["id"]).status_code, 200)
        self.assertFalse(path.exists())
        self.assertEqual(admin.get(endpoint).status_code, 404)

    def test_report_storage_and_tampering(self):
        admin = self.client("beta-admin")
        actor = self.store.session(admin.cookies.get(COOKIE))
        root = self.store.database(actor).parent / "backend"
        for fmt, magic in (("CSV", b"CA360 AI Report"), ("PDF", b"%PDF")):
            result = admin.post("/api/reports/generate", json={
                "client_id": "c1", "report_type": "GST_RECONCILIATION",
                "format": fmt, "period": "2026-11",
            })
            self.assertEqual(result.status_code, 200, result.text)
            report = result.json()
            path = root / "reports" / (report["report_id"] + "." + fmt.lower())
            blob = path.read_bytes()
            self.assertTrue(blob.startswith(MAGIC))
            self.assertTrue(admin.get(report["download_url"]).content.startswith(magic))
            try:
                path.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
                self.assertEqual(admin.get(report["download_url"]).status_code, 503)
            finally:
                path.write_bytes(blob)
            self.assertTrue(admin.get(report["download_url"]).content.startswith(magic))

    def test_independent_decision_and_racing_reviewers(self):
        admin = self.client("alpha-admin")
        reviewer = self.client("alpha-reviewer")
        staff = self.client("alpha-staff")
        body = {
            "client_id": "c1",
            "period": "Nov 2026",
            "proposed_action": "Confirm evidence",
            "draft_content": "Request invoice",
            "updated_by": "fake-author",
        }
        decision = {"action": "APPROVE_DRAFT"}

        def submit(client):
            response = client.post("/api/reviews", json=body)
            self.assertEqual(response.status_code, 200, response.text)
            review = response.json()["review"]
            self.assertNotEqual(review["updated_by"], "fake-author")
            return "/api/reviews/" + review["id"] + "/decision"

        url = submit(admin)
        self.assertEqual(admin.post(url, json=decision).status_code, 403)
        self.assertEqual(
            reviewer.post(url, json={"action": "REQUEST_MORE_EVIDENCE"}).status_code,
            200,
        )
        self.assertEqual(admin.post(url, json=decision).status_code, 403)
        self.assertEqual(reviewer.post(url, json=decision).status_code, 200)
        self.assertEqual(
            admin.post(
                "/api/approvals/legacy", json={"decision": "approved"}
            ).status_code,
            403,
        )
        url = submit(staff)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda c: c.post(url, json=decision), [admin, reviewer])
            )
        self.assertEqual(sorted(r.status_code for r in results), [200, 400])
        self.assertEqual(
            len(next(r for r in results if r.status_code == 200).json()["decisions"]), 1
        )

    def test_period_and_empty_run(self):
        staff = self.client("alpha-staff")
        empty = staff.post(
            "/api/reconciliation/run", data={"client_id": "c1", "period": "2027-04"}
        )
        self.assertEqual(empty.status_code, 400)
        docs = []
        for name, category in [
            ("purchase_register_nov2026.csv", "PURCHASE_REGISTER"),
            ("gstr2b_export_nov2026.csv", "GSTR_2B"),
        ]:
            data = {
                "client_id": "c1",
                "period": "2027-04",
                "document_category": category,
            }
            content = (
                (ROOT / "sample_data" / name)
                .read_bytes()
                .replace(b"Nov 2026", b"Apr 2027")
                .replace(b"2026-11", b"2027-04")
            )
            upload = {"file": (name, content, "text/csv")}
            for invalid in ({"financial_year": "2026-27"}, {"period": "2027-13"}):
                self.assertEqual(
                    staff.post(
                        "/api/documents/upload", data={**data, **invalid}, files=upload
                    ).status_code,
                    400,
                )
            result = staff.post("/api/documents/upload", data=data, files=upload)
            doc = result.json()["document"]
            self.assertEqual(doc["financial_year"], "2027-28")
            docs.append(doc["id"])
        run = staff.post(
            "/api/reconcile/gst",
            json={
                "client_id": "c1",
                "period": "2027-04",
                "purchase_document_id": docs[0],
                "gstr2b_document_id": docs[1],
            },
        )
        self.assertEqual(run.status_code, 200, run.text)
        stored = staff.get("/api/reconcile/" + run.json()["run_id"]).json()
        self.assertEqual(stored["financial_year"], "2027-28")

    def test_assignment_boundaries(self):
        admin = self.client("alpha-admin")
        staff = self.client("alpha-staff")
        reviewer = self.client("alpha-reviewer")
        cid = "restricted"
        endpoint = "/api/security/assignments?client_id=" + cid
        self.assertEqual(
            admin.post(
                "/api/clients", json={"id": cid, "name": "Private practice client"}
            ).status_code,
            201,
        )
        self.assertEqual(staff.get(endpoint).status_code, 403)
        self.assertEqual(
            staff.post(
                endpoint, json={"username": "alpha-staff", "grant": True}
            ).status_code,
            403,
        )
        for username in ("alpha-admin", "beta-admin", "unknown"):
            self.assertEqual(
                admin.post(
                    endpoint, json={"username": username, "grant": True}
                ).status_code,
                404,
            )
        self.assertEqual(
            admin.post(
                endpoint, json={"username": "alpha-staff", "grant": "false"}
            ).status_code,
            400,
        )
        self.assertEqual(
            staff.get("/api/clients", params={"q": "Private practice"}).json()[
                "clients"
            ],
            [],
        )
        self.assertEqual(staff.get("/api/dashboard").status_code, 403)
        for route in (
            "documents",
            "reports",
            "reviews",
            "tasks",
            "approvals",
            "findings",
            "activity",
        ):
            for query in ("", "?client_id=" + cid, "?client_id=c1&client_id=" + cid):
                response = staff.get("/api/" + route + query)
                self.assertEqual(response.status_code, 404, (route, query))
        report = admin.post(
            "/api/reports/generate",
            json={"client_id": cid, "format": "CSV", "report_type": "REVIEW_SUMMARY"},
        ).json()
        task = admin.post(
            "/api/tasks", json={"client_id": cid, "title": "Private task"}
        ).json()["task"]
        review = admin.post(
            "/api/reviews",
            json={
                "client_id": cid,
                "draft_content": "Independent review",
                "proposed_action": "Check",
            },
        ).json()["review"]
        for path in (
            "/api/clients/" + cid,
            "/api/clients/" + cid + "/missing-documents",
            report["download_url"],
            "/api/reports/" + cid,
            "/api/reports/" + cid + "/pdf",
            "/api/tasks/" + task["id"],
        ):
            self.assertEqual(staff.get(path).status_code, 404, path)
        self.assertEqual(
            staff.patch(
                "/api/tasks/" + task["id"], json={"title": "Other"}
            ).status_code,
            404,
        )
        self.assertEqual(
            admin.get("/api/tasks/" + task["id"]).json()["task"]["title"],
            "Private task",
        )
        self.assertEqual(
            reviewer.post(
                "/api/reviews/" + review["id"] + "/decision",
                json={"action": "APPROVE_DRAFT"},
            ).status_code,
            404,
        )
        self.assertEqual(
            staff.post("/api/reports/generate", json={"client_id": cid}).status_code,
            404,
        )
        self.assertEqual(
            staff.post(
                "/api/documents/upload",
                data={"client_id": cid},
                files={"file": ("test.csv", b"test", "text/csv")},
            ).status_code,
            404,
        )
        self.assertEqual(
            staff.post(
                "/api/tasks", json={"client_id": cid, "title": "Blocked"}
            ).status_code,
            404,
        )
        self.assertEqual(
            len(admin.get("/api/tasks?client_id=" + cid).json()["tasks"]), 1
        )

    def test_grant_restart_and_revoke(self):
        admin = self.client("alpha-admin")
        username = "case-worker"
        self.store.provision("Alpha firm", username, "staff", PASSWORD)
        endpoint = "/api/security/assignments?client_id=c1"
        with TestClient(
            self.app, base_url=ORIGIN, headers={"Origin": ORIGIN}
        ) as worker:
            self.assertEqual(
                worker.post(
                    "/api/security/login",
                    json={"username": username, "password": PASSWORD},
                ).status_code,
                200,
            )
            worker.headers["X-CA360-Session"] = worker.get(
                "/api/security/session"
            ).json()["context"]
            self.assertEqual(
                worker.get("/api/clients").json(),
                {"clients": [], "active_client_id": None},
            )
            self.grant("c1", username)
            self.grant("c1", username)
            restarted = create_pilot(self.root / "identity", file_key=self.file_key)
            with TestClient(
                restarted,
                base_url=ORIGIN,
                headers={
                    "Origin": ORIGIN,
                    "X-CA360-Session": worker.headers["X-CA360-Session"],
                },
            ) as second:
                second.cookies.set(COOKIE, worker.cookies.get(COOKIE))
                self.assertEqual(
                    [c["id"] for c in second.get("/api/clients").json()["clients"]],
                    ["c1"],
                )
                self.assertEqual(
                    admin.post(
                        endpoint, json={"username": username, "grant": False}
                    ).status_code,
                    200,
                )
                self.assertEqual(second.get("/api/clients/c1").status_code, 401)
            self.assertEqual(worker.get("/api/security/session").status_code, 401)
            self.assertEqual(
                worker.post(
                    "/api/security/login",
                    json={"username": username, "password": PASSWORD},
                ).status_code,
                200,
            )
            worker.headers["X-CA360-Session"] = worker.get(
                "/api/security/session"
            ).json()["context"]
            self.assertEqual(worker.get("/api/clients/c1").status_code, 404)
        events = admin.get("/api/security/audit").json()["events"]
        self.assertTrue(
            any(
                e["event"] == "assignment.revoke"
                and e["actor"] == "alpha-admin"
                and username in e["target"]
                for e in events
            )
        )

    def test_reactivation_requires_fresh_assignment(self):
        admin = self.client("alpha-admin")
        username = "returning-worker"
        self.store.provision("Alpha firm", username, "reviewer", PASSWORD)
        self.grant("c1", username)
        self.store.manage_account("Alpha firm", username, "disable")
        url = "/api/security/assignments?client_id=c1"
        self.assertEqual(
            admin.post(url, json={"username": username, "grant": True}).status_code, 404
        )
        self.store.manage_account(
            "Alpha firm", username, "reactivate", PASSWORD + "-new"
        )
        users = admin.get(url).json()["users"]
        self.assertFalse(
            next(u["assigned"] for u in users if u["username"] == username)
        )

    def test_parallel_users_same_firm(self):
        admin = self.client("alpha-admin")
        staff = self.client("alpha-staff")
        reviewer = self.client("alpha-reviewer")
        cid = "clerk-only"
        self.assertEqual(
            admin.post(
                "/api/clients", json={"id": cid, "name": "Clerk only"}
            ).status_code,
            201,
        )
        self.grant(cid, "alpha-staff")

        def read(index):
            client = staff if index % 2 else reviewer
            rows = client.get("/api/clients", params={"q": "Clerk only"}).json()[
                "clients"
            ]
            return [row["id"] for row in rows], client.get(
                "/api/clients/" + cid
            ).status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(
                list(pool.map(read, range(24))), [([], 404), ([cid], 200)] * 12
            )

    def test_parallel_scope_and_reset(self):
        # Independent clients with identical identifiers can hold different values.
        a = self.client("alpha-admin")
        b = self.client("beta-admin")
        for c, name in [(a, "Alpha parallel"), (b, "Beta parallel")]:
            self.assertEqual(
                c.post(
                    "/api/clients", json={"id": "shared-key", "name": name}
                ).status_code,
                201,
            )

        def read(i):
            c = a if i % 2 == 0 else b
            return c.get("/api/clients/shared-key").json()["client"]["name"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(
                list(pool.map(read, range(16))), ["Alpha parallel", "Beta parallel"] * 8
            )
        self.assertEqual(db.get_db_path(), self.root / "legacy.db")
        self.assertFalse(db.get_db_path().exists())

    def test_scoped_evidence_and_duplicate_review(self):
        staff = self.client("alpha-staff")
        admin = self.client("alpha-admin")
        cid = "evidence-client"
        self.assertEqual(
            admin.post(
                "/api/clients", json={"id": cid, "name": "Evidence sample"}
            ).status_code,
            201,
        )
        self.grant(cid, "alpha-staff")
        docs = []
        for filename, category in [
            ("purchase_register_nov2026.csv", "PURCHASE_REGISTER"),
            ("gstr2b_export_nov2026.csv", "GSTR_2B"),
        ]:
            result = staff.post(
                "/api/documents/upload",
                data={
                    "client_id": cid,
                    "period": "2026-11",
                    "document_category": category,
                },
                files={
                    "file": (
                        filename,
                        (ROOT / "sample_data" / filename).read_bytes(),
                        "text/csv",
                    )
                },
            )
            docs.append(result.json()["document"]["id"])
        body = {
            "client_id": cid,
            "period": "2026-11",
            "purchase_document_id": docs[0],
            "gstr2b_document_id": docs[0],
        }
        self.assertEqual(staff.post("/api/reconcile/gst", json=body).status_code, 400)
        body["gstr2b_document_id"] = docs[1]
        run = staff.post("/api/reconcile/gst", json=body).json()
        finding = staff.get("/api/reconcile/" + run["run_id"] + "/findings").json()[
            "findings"
        ][0]
        reviewer = self.client("alpha-reviewer")
        for path in (
            "/api/documents/" + docs[0],
            "/api/reconcile/" + run["run_id"],
            "/api/reconcile/" + run["run_id"] + "/findings",
            "/api/findings/" + finding["id"],
        ):
            self.assertEqual(reviewer.get(path).status_code, 404, path)
        request = {
            "client_id": cid,
            "period": "2026-11",
            "finding_id": finding["id"],
            "evidence": "untrusted text",
            "proposed_action": "Check supplier",
            "draft_content": "Check invoice",
        }
        for change in ({"client_id": "c1"}, {"period": "2026-10"}):
            self.assertEqual(
                staff.post("/api/reviews", json={**request, **change}).status_code, 404
            )
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda c: c.post("/api/reviews", json=request), [admin, staff])
            )
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        review = next(r for r in results if r.status_code == 200).json()["review"]
        self.assertIn(run["run_id"], review["evidence"])
        self.assertNotIn("untrusted text", review["evidence"])
        for month, present in [("2026-10", False), ("2026-11", True)]:
            report = admin.post(
                "/api/reports/generate",
                json={
                    "client_id": cid,
                    "period": month,
                    "report_type": "REVIEW_SUMMARY",
                    "format": "CSV",
                },
            ).json()
            self.assertEqual(
                review["id"] in admin.get(report["download_url"]).text, present
            )

    def test_audit_unavailable_blocks_write(self):
        import sqlite3

        admin = self.client("alpha-admin")
        with patch.object(
            self.store, "audit", side_effect=sqlite3.OperationalError("offline")
        ):
            result = admin.post(
                "/api/clients", json={"id": "blocked-audit", "name": "Must not persist"}
            )
            self.assertEqual(result.status_code, 503)
        self.assertEqual(admin.get("/api/clients/blocked-audit").status_code, 404)

    def test_csv_cell_text_and_numbers(self):
        from app.services.reporting import _spreadsheet_cell

        for value in ["=1+1", "  +12", "\t@sample", "\ufeff-2"]:
            self.assertEqual(_spreadsheet_cell(value), "'" + value)
        self.assertEqual(_spreadsheet_cell(-123), -123)
        self.assertEqual(_spreadsheet_cell("INV-01"), "INV-01")

    def test_scope_file_pointer_and_logout(self):
        c = self.client("beta-admin")
        actor = self.store.session(c.cookies.get(COOKIE))
        root = self.store.database(actor).parent / "backend"
        # Simulate an invalid legacy file pointer in a scoped database.
        c.get("/api/clients")
        outside = self.root / "private-outside.csv"
        outside.write_text("outside")
        with firm_scope(root, actor["username"]):
            db.save_report_record(
                {
                    "id": "invalid-pointer",
                    "client_id": "c1",
                    "report_type": "GST_RECONCILIATION",
                    "period": "Nov 2026",
                    "format": "CSV",
                    "file_path": str(outside),
                    "payload": {},
                }
            )
        self.assertEqual(
            c.get("/api/reports/invalid-pointer/download").status_code, 404
        )
        new = TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        self.assertEqual(
            new.post(
                "/api/security/login",
                json={"username": "beta-admin", "password": PASSWORD},
            ).status_code,
            200,
        )
        new.headers["X-CA360-Session"] = new.get("/api/security/session").json()[
            "context"
        ]
        token = new.cookies.get(COOKIE)
        self.assertEqual(new.post("/api/security/logout").status_code, 200)
        new.cookies.set(COOKIE, token)
        self.assertEqual(new.get("/api/security/session").status_code, 401)


if __name__ == "__main__":
    unittest.main()
