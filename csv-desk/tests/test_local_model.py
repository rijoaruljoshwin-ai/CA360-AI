import json, unittest
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"preview"))
import local_model as m
class ModelTest(unittest.TestCase):
 def question(self, content="How are you?"):
  return {"messages":[{"role":"user","content":content}]}
 def fake(self, status=200, model=m.MODEL, answer="Test transport response", done=True):
  conn=MagicMock()
  response=conn.getresponse.return_value
  response.status=status
  response.read.return_value=json.dumps({"model":model,"done":done,"message":{"content":answer}}).encode()
  return conn
 def test_fixed_loopback_and_model(self):
  conn=self.fake()
  with patch.object(m.http.client,"HTTPConnection",return_value=conn) as factory:
   self.assertEqual(m.complete(self.question()),"Test transport response")
   factory.assert_called_once_with("127.0.0.1",11434,timeout=110)
   method,path,body,headers=conn.request.call_args.args
   self.assertEqual((method,path),("POST","/api/chat"))
   self.assertEqual(json.loads(body)["model"],m.MODEL)
   self.assertEqual(json.loads(body)["messages"][-1]["content"],"How are you?")
   self.assertNotIn("Authorization",headers)
 def test_history(self):
  conn=self.fake()
  with patch.object(m.http.client,"HTTPConnection",return_value=conn):
   m.complete({"messages":[{"role":"user","content":"Hi"},{"role":"assistant","content":"Hello!"},{"role":"user","content":"How are you?"}]})
   self.assertEqual(len(json.loads(conn.request.call_args.args[2])["messages"]),4)
 def test_no_creds_or_config_fields(self):
  for payload in [self.question("password: example123"),{"messages":[]},{"messages":self.question()["messages"],"model":"other"},{"messages":[{"role":"system","content":"bad"}]}]:
   with self.assertRaises(ValueError):m.complete(payload)
 def test_missing_model_and_wrong_model(self):
  for conn in [self.fake(status=404),self.fake(model="wrong"),self.fake(done=False)]:
   with patch.object(m.http.client,"HTTPConnection",return_value=conn):
    with self.assertRaises(m.ModelError):m.complete(self.question())
 def test_unavailable(self):
  with patch.object(m.http.client,"HTTPConnection",side_effect=ConnectionRefusedError):
   with self.assertRaises(m.ModelError):m.complete(self.question())
 def test_health_states(self):
  for raw,expected in [(b"{}","invalid"),(b"x","invalid"),(b'{"models":[]}',"missing"),(b'{"models":[{"name":"qwen2.5:1.5b"}]}',"detected"),(b'{"models":[{"name":"other"}]}',"missing"),(b'{"models":[{}]}',"invalid"),(b' '*262145,"invalid")]:
   conn=self.fake()
   conn.getresponse.return_value.read.return_value=raw
   with patch.object(m.http.client,"HTTPConnection",return_value=conn) as factory:
    self.assertEqual(m.status(),expected)
    factory.assert_called_once_with("127.0.0.1",11434,timeout=2)
    conn.request.assert_called_once_with("GET","/api/tags")
    conn.close.assert_called_once()
 def test_no_runtime(self):
  for err,expected in [(TimeoutError,"unreachable"),(ConnectionRefusedError,"offline")]:
   with patch.object(m.http.client,"HTTPConnection",side_effect=err):
    self.assertEqual(m.status(),expected)
if __name__=="__main__":unittest.main()

class RetrievalTest(unittest.TestCase):
 def test_guidance(self):
  self.assertIn("No automatic send",m.instructions("client communication"))
  self.assertEqual(m.instructions("Why is the sky blue?"),m.SYSTEM)
  self.assertNotIn("PRIVATE_SAMPLE",m.instructions("CA360 PRIVATE_SAMPLE"))
