from pathlib import Path
import sys,tempfile,unittest,json,csv
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
root=Path(__file__).resolve().parents[1]/'preview'
sys.path.insert(0,str(root))
import cases

class CaseTests(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  self.db=Path(tmp.name)/'cases.db'
 def runstep(self,action='read',version=0,detail='',**extra):
  payload=dict(client='c1',period='2026-11',run='rec-dc388973',finding='F-E47385',version=version,detail=detail,action=action)
  return cases.handle({**payload,**extra},root,self.db)
 def test_bad_scope(self):
  for field in [dict(client='c3'),dict(period='2026-12'),dict(run='unknown'),dict(finding='unknown')]:
   with self.assertRaises(ValueError):self.runstep('request',**field)
 def test_race(self):
  def write(i):
   try:self.runstep('request');return 'ok'
   except cases.Conflict:return 'rejected'
  with ThreadPoolExecutor(max_workers=2) as pool:self.assertCountEqual(pool.map(write,range(2)),['ok','rejected'])
  self.assertEqual(len(self.runstep()['F-E47385']),1)
 def test_duplicate_across_invoices(self):
  for f in ['F-E47385','F-0E4C4D']:self.runstep('request',finding=f)
  reply='MAIL-123 · Invoice supplied'
  self.runstep('reply',1,reply)
  with self.assertRaises(cases.Conflict):self.runstep('reply',1,reply,finding='F-0E4C4D')
 def test_review_and_reopen(self):
  note='CA-01 · Rechecked source rows'
  self.runstep('request')
  with self.assertRaises(cases.Conflict):self.runstep('accept',1,note)
  self.runstep('reply',1,'MAIL-222 · Correction promised')
  with self.assertRaises(ValueError):self.runstep('accept',2,'')
  self.runstep('more',2,note)
  self.runstep('reply',3,'MAIL-223 · Invoice supplied')
  self.runstep('accept',4,note)
  with self.assertRaises(cases.Conflict):self.runstep('reject',4,note)
  self.runstep('reopen',5,note)
  self.assertEqual(len(self.runstep()['F-E47385']),6)
 def test_repeat_source(self):
  d=json.loads((root/'fixture-data.js').read_text().split(' = ',1)[1].strip().rstrip(';'))['cases']['c3']
  r=d['reconciliation']
  files=[list(csv.DictReader(d[k].splitlines())) for k in ('books','gstr2b')]
  sums=[sum(Decimal(row['Taxable Value']) for row in rows) for rows in files]
  self.assertEqual(sums[0]-sums[1],Decimal(r['summary']['difference']))
  for f in r['findings']:
   row=files[0][f['source_row_number']-2]
   self.assertEqual(row['Invoice ID'],f['invoice_id'])
   self.assertEqual(Decimal(row['Taxable Value']),Decimal(f['books_value']))
