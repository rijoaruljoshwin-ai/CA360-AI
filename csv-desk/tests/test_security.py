"""Real HTTP tests against isolated temporary pilot databases."""
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import secure
from preview.security import Denied, Security, TTL, token_digest

PASSWORD = "synthetic-test-password"
CSV = {"name":"books.csv","text":"Invoice ID,Supplier,Taxable Value\nA1,Practice supplier,100"}
TWO = {"name":"two.csv","text":"Invoice ID,Supplier,Taxable Value\nA1,Practice supplier,90"}
SCOPE = {"client":"c1","period":"2026-11"}


class PilotSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.server=secure.server_for(Path(cls.tmp.name),0)
        cls.auth=cls.server.security
        for firm,user,role in [("Alpha","alpha-admin","admin"),("Alpha","alpha-staff","staff"),
                               ("Alpha","alpha-review","reviewer"),("Beta","beta-admin","admin")]:
            cls.auth.provision(firm,user,role,PASSWORD)
        cls.worker=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.worker.start()
        cls.origin=f"http://127.0.0.1:{cls.server.server_port}"
        cls.tokens={}
        for user in ("alpha-admin","alpha-staff","alpha-review","beta-admin"):
            status,data,headers=cls.request("/api/login",{"username":user,"password":PASSWORD})
            assert status==200,(status,data)
            cls.tokens[user]=headers["Set-Cookie"].split(";",1)[0]
            assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]

        for username in ("alpha-staff","alpha-review"):
            status,_,_=cls.request("/api/access",{"client":"c1","username":username,"grant":True},cls.tokens["alpha-admin"])
            assert status==200

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.join()
        cls.tmp.cleanup()

    @classmethod
    def request(cls,path,data=None,cookie=None,origin=None,headers=None):
        conn=http.client.HTTPConnection("127.0.0.1",cls.server.server_port,timeout=10)
        try:
            h={"Origin":origin or cls.origin,"Content-Type":"application/json"}
            if cookie:
                h["Cookie"]=cookie
                h["X-CA360-Session"]=token_digest(cookie.split("=",1)[1])[:32]
            h.update(headers or {})
            conn.request("POST" if data is not None else "GET",path,json.dumps(data) if data is not None else None,h)
            r=conn.getresponse()
            raw=r.read()
            result=json.loads(raw) if r.getheader("Content-Type","").startswith("application/json") else raw
            return r.status,result,dict(r.getheaders())
        finally:
            conn.close()

    def call(self,user,path,data=None):
        return self.request(path,data,self.tokens[user])[:2]

    def csv(self,user,action,**fields):
        return self.call(user,"/api/csv",{**SCOPE,"action":action,**fields})

    def case(self,user,run,finding,action,version,detail=""):
        return self.call(user,"/api/cases",{**SCOPE,"run":run,"finding":finding,
                        "action":action,"version":version,"detail":detail})

    def test_anonymous_and_forged(self):
        for path,body in [("/api/csv",{**SCOPE,"action":"read"}),("/api/me",None),("/api/audit",None),
                          ("/api/cases",{**SCOPE,"action":"read"})]:
            self.assertEqual(self.request(path,body)[0],401)
        self.assertEqual(self.request("/api/me",cookie=secure.COOKIE+"="+"a"*43)[0],401)
        self.assertEqual(self.request("/api/login",{"username":"alpha-admin","password":"incorrect"})[0],401)
        self.assertEqual(self.request("/api/login",{"username":"unknown","password":"incorrect"})[0],401)

    def test_origin_host_and_body(self):
        self.assertEqual(self.request("/api/csv",{**SCOPE,"action":"read"},self.tokens["alpha-admin"],origin="http://example.invalid")[0],403)
        self.assertEqual(self.request("/api/me",cookie=self.tokens["alpha-admin"],headers={"Host":"example.invalid"})[0],403)
        self.assertEqual(self.request("/api/csv",{**SCOPE,"action":"read"},self.tokens["alpha-admin"],headers={"Content-Type":"text/plain"})[0],403)
        self.assertEqual(self.request("/api/csv",{**SCOPE,"action":"read"},self.tokens["alpha-admin"],headers={"X-CA360-Session":"stale-tab"})[0],409)
        self.assertEqual(self.csv("alpha-admin","read",firm="anything")[0],400)
        self.assertEqual(self.csv("alpha-admin",["read"])[0],400)
        self.assertEqual(self.request("/api/cases",{"action":{}},cookie=self.tokens["alpha-admin"])[0],400)

    def test_role_and_tenant_full_flow(self):
        # Staff can import, reviewer can read same firm, Beta has separate history.
        _,before=self.csv("alpha-staff","read")
        code,result=self.csv("alpha-staff","run",revision=before["revision"],books=CSV,two=TWO)
        self.assertEqual(code,200)
        rec=result["reconciliation"];run=rec["id"];finding=rec["findings"][0]["finding_id"]
        self.assertEqual(rec["summary"]["difference"],"10.00")
        self.assertEqual(self.csv("alpha-review","read")[1]["reconciliation"]["id"],run)
        beta=self.csv("beta-admin","read")[1]
        self.assertNotEqual(beta["reconciliation"]["id"],run)
        self.assertEqual(self.csv("beta-admin","select",id=run,revision=beta["revision"])[0],422)
        self.assertEqual(self.case("beta-admin",run,finding,"read",0)[0],422)
        self.assertEqual(self.csv("alpha-review","run",revision=result["revision"],books=CSV,two=TWO)[0],403)
        self.assertEqual(self.case("alpha-staff",run,finding,"request",0)[0],200)
        self.assertEqual(self.case("alpha-staff",run,finding,"reply",1,"MAIL-121 · Invoice supplied")[0],200)
        self.assertEqual(self.case("alpha-staff",run,finding,"accept",2,"Cannot approve")[0],403)
        self.assertEqual(self.case("alpha-review",run,finding,"accept",2,"Checked source evidence")[0],200)
        code,history=self.case("alpha-admin",run,finding,"read",0)
        self.assertEqual(code,200)
        self.assertEqual([row["actor"] for row in history[finding]],["alpha-staff","alpha-staff","alpha-review"])
        self.assertEqual(self.call("alpha-review","/api/audit")[0],403)
        alpha_audit=self.call("alpha-admin","/api/audit")[1]["events"]
        beta_audit=self.call("beta-admin","/api/audit")[1]["events"]
        self.assertTrue(any(x["actor"]=="alpha-review" and x["event"]=="cases.accept" and x["outcome"]=="success" for x in alpha_audit))
        self.assertTrue(any(x["actor"]=="alpha-staff" and x["event"]=="cases.accept" and x["outcome"]=="denied" for x in alpha_audit))
        self.assertTrue(all(x["actor"]=="beta-admin" for x in beta_audit))
        self.assertNotIn("Checked source evidence",json.dumps(alpha_audit))
        self.assertNotIn(PASSWORD,json.dumps(alpha_audit))

    def test_session_revocation_and_expiry(self):
        token=self.auth.login("alpha-admin",PASSWORD,now=1)
        self.assertEqual(self.auth.session(token,now=1)["role"],"admin")
        with self.assertRaises(Denied):self.auth.session(token,now=1+TTL)
        with self.auth.connect() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM sessions WHERE digest=?",(token_digest(token),)).fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM sessions WHERE digest=?",(token,)).fetchone())
        raw=self.auth.login("alpha-admin",PASSWORD)
        cookie=secure.COOKIE+"="+raw
        self.assertEqual(self.request("/api/logout",{},cookie)[0],200)
        self.assertEqual(self.request("/api/me",cookie=cookie)[0],401)

    def test_client_permissions(self):
        for user in ("alpha-staff","alpha-review"):
            self.assertEqual(self.call(user,"/api/me")[1]["clients"],["c1"])
            for action in ("read","check","run","select"):
                self.assertEqual(self.csv(user,action,client="c2")[0],403)
            for action in ("read","request","reply","more","accept","reject","reopen"):
                self.assertEqual(self.call(user,"/api/cases",{**SCOPE,"client":"c2","action":action})[0],403)
            self.assertEqual(self.call(user,"/api/access",{"client":"c1"})[0],403)
        for user in ("beta-admin","alpha-admin","unknown"):
            self.assertEqual(self.call("alpha-admin","/api/access",{"client":"c2","username":user,"grant":True})[0],400)
        self.assertEqual(self.call("alpha-admin","/api/access",{"client":"c2","username":"alpha-staff","grant":"false"})[0],400)

    def test_independent_admin_review(self):
        period="2026-10"
        _,before=self.csv("alpha-admin","read",period=period)
        code,result=self.csv("alpha-admin","run",period=period,revision=before["revision"],books=CSV,two=TWO)
        self.assertEqual(code,200)
        rec=result["reconciliation"]
        def act(user,action,version,detail=""):
            return self.call(user,"/api/cases",{"client":"c1","period":period,"run":rec["id"],
                "finding":rec["findings"][0]["finding_id"],"action":action,"version":version,"detail":detail})[0]
        self.assertEqual(act("alpha-admin","request",0),200)
        self.assertEqual(act("alpha-admin","reply",1,"MAIL-488 · Invoice supplied"),200)
        for action in ("more","accept","reject"):
            self.assertEqual(act("alpha-admin",action,2,"Check this invoice"),403)
        self.assertEqual(act("alpha-review","more",2,"Supply additional evidence"),200)
        self.assertEqual(act("alpha-staff","reply",3,"MAIL-489 · Invoice supplied"),200)
        self.assertEqual(act("alpha-admin","accept",4,"Checked additional reply"),403)
        self.assertEqual(act("alpha-review","accept",4,"Checked additional reply"),200)

    def test_rate_limit_and_restart(self):
        with tempfile.TemporaryDirectory() as root:
            first=Security(root)
            first.provision("Practice","practice-admin","admin",PASSWORD)
            token=first.login("practice-admin",PASSWORD,now=100)
            reopened=Security(root)
            self.assertEqual(reopened.session(token,now=101)["name"],"Practice")
            for _ in range(11):
                with self.assertRaises(Denied):reopened.login("unknown","wrong",now=101)
            with self.assertRaises(Denied):reopened.login("practice-admin",PASSWORD,now=101)
            self.assertTrue(reopened.login("practice-admin",PASSWORD,now=162))

    def test_static_and_no_legacy_routes(self):
        for path in ("/","/secure.js","/secure.css"):
            code,_,headers=self.request(path)
            self.assertEqual(code,200)
            self.assertEqual(headers["Cache-Control"],"no-store")
        for path in ("/api/local-status","/api/local-csv","/fixture-data.js","/app/gst"):
            self.assertEqual(self.request(path)[0],404)

    def test_secrets_and_store_isolation(self):
        with self.auth.connect() as db:
            users=db.execute("SELECT salt,password,firm FROM users").fetchall()
        self.assertEqual(len({row["salt"] for row in users}),4)
        self.assertEqual(len({row["password"] for row in users}),4)
        self.assertTrue(all(row["password"]!=PASSWORD.encode() for row in users))
        a=self.auth.session(self.tokens["alpha-admin"].split("=",1)[1])
        b=self.auth.session(self.tokens["beta-admin"].split("=",1)[1])
        self.assertNotEqual(self.auth.database(a),self.auth.database(b))
        self.assertEqual(self.auth.database(a).name,"workspace.sqlite3")
