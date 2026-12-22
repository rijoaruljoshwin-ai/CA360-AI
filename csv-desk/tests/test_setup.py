import runpy,unittest
from unittest.mock import patch, Mock
import sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
s=runpy.run_path(str(root/'__main__.py'))['main'].__globals__
class Tests(unittest.TestCase):
 def test_existing_skipped(self):
  with patch.dict(s,probe=lambda t:"installed"),patch('subprocess.run') as run:
   self.assertTrue(s['ensure']('Git',False)); run.assert_not_called()
 def test_no_writes(self):
  with patch.dict(s,probe=lambda t:None),patch('subprocess.run') as run:
   self.assertIsNone(s['ensure']('Git',True));run.assert_not_called()
 def test_install(self):
  with patch.dict(s,probe=Mock(side_effect=[None,'installed']),locate=lambda n:'winget.exe'),patch('subprocess.run',return_value=Mock(returncode=0)) as run:
   self.assertTrue(s['ensure']('Git',False));self.assertIn('Git.Git',run.call_args.args[0])
 def test_missing(self):
  with patch.dict(s,ensure=lambda *a:'exe',models=lambda:[]),patch('subprocess.run') as run:
   self.assertFalse(s['setup_ai'](True));run.assert_not_called()
 def test_pull(self):
  with patch.dict(s,ensure=lambda *a:'exe',models=Mock(side_effect=[[],[],[s['MODEL']]]),request=lambda *a:{'answer':'example'}),patch('subprocess.run',return_value=Mock(returncode=0)) as run,patch('webbrowser.open'):
   self.assertTrue(s['setup_ai'](False));self.assertEqual(run.call_args.args[0],['exe','pull',s['MODEL']])
 def test_no_fake(self):
  with patch.dict(s,ensure=lambda *a:'exe',models=lambda:[s['MODEL']],request=lambda *a:{'answer':'TRANSPORT TEST: simulated'}):
   with self.assertRaises(RuntimeError):s['setup_ai'](False)
 def test_service_without_cli(self):
  with patch.dict(s,ensure=Mock(side_effect=AssertionError),models=lambda:[s['MODEL']]),patch('subprocess.run') as run:
   self.assertTrue(s['setup_ai'](True));run.assert_not_called()
 def test_wrong_service(self):
  with patch.dict(s,request=lambda *args:{"unexpected":[]}),patch("subprocess.run") as run:
   with self.assertRaises(RuntimeError):s["setup_ai"](False)
   run.assert_not_called()
 def test_launch_offline_does_not_install(self):
  mock=Mock()
  with patch.dict(s,configure=mock),patch.object(s['web'],'ThreadingHTTPServer',side_effect=OSError),patch.dict(s,request=lambda *args:{"app":s['web'].APP_ID}),patch.object(sys,"argv",["start","--offline","--no-browser"]):
   self.assertEqual(s["main"](),0);mock.assert_not_called()
if __name__=="__main__":unittest.main()
