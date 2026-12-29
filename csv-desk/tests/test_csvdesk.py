from pathlib import Path
import sys,tempfile,unittest
from concurrent.futures import ThreadPoolExecutor
root=Path(__file__).resolve().parents[1]/'preview'
sys.path.insert(0,str(root))
import csvdesk as cd, cases

class RegisterTests(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory()
  self.addCleanup(temp.cleanup)
  self.path=Path(temp.name)/'test.db'
 def csv(self,content,name='books.csv'):
  return dict(name=name,text='Invoice ID,Supplier,Taxable Value\n'+content)
 def call(self,op='read',rev=0,**kw):
  return cd.handle(dict({'action':op,'revision':rev,'client':'c1','period':'2026-11'},**kw),root,self.path)
 def runpair(self,left,right,rev=0,**kw):
  return self.call('run',rev,books=self.csv(left),two=self.csv(right,'2b.csv'),**kw)
 def check(self,text):
  return self.call('check',side='books',books=dict(name='a.csv',text=text))
 def test_practice(self):
  def sample(f):
   return dict(name=f,text=(root.parent/'practice'/f).read_text(encoding='utf8'))
  r=self.call('run',books=sample('Practice-Books.csv'),two=sample('Practice-2B.csv'))['reconciliation']
  self.assertEqual(r['summary'],dict(purchase_total='16251.25',gstr2b_total='12325.74',difference='3925.51',matched=1,mismatched=1,missing_in_2b=1,missing_in_books=1,duplicate_rows=2,unique_exceptions=4))
  self.assertEqual([v['difference'] for v in r['rows']],['500.01','0.00',None,None,None])
  self.assertEqual(r['rows'][3]['books_rows'],[5,6])
 def test_grouping(self):
  for value in ['1,23,456.78','123,456.78','₹123456.78']:
   self.assertEqual(cd.paise(value),12345678)
  self.assertEqual(self.check('\ufeffDocument No;Trade Name;Taxable Value (₹)\r\n01;"Sky, Sample";₹1,20,000.3')['total'],'120000.30')
  self.assertEqual(self.check('Bill No\tSupplier ID\tTaxable Amount\nF1\tS1\t3')['total'],'3.00')
 def test_money(self):
  r=self.runpair('1,A,99999999999999999.98','1,A,99999999999999999.99')['reconciliation']
  self.assertEqual(r['summary']['difference'],'-0.01')
  self.assertEqual(r['rows'][0]['books'],'99999999999999999.98')
 def test_invalid(self):
  for n in ['','-2','1.234','1e2','NaN','12,34','1,01,3000','100000000000000000','=1+2','1..1','+3']:
   with self.subTest(value=n),self.assertRaises(cd.Invalid):self.runpair('A,B,"'+n+'"','A,B,1')
  self.assertEqual(self.call()['revision'],0)
 def test_bad_format(self):
  for t in ['','Invoice ID,Supplier,Taxable Value','Invoice,Invoice,Taxable Value\nA,B,1','Invoice,Invoice No,Supplier,Taxable Value\nA,A,B,2','Invoice,Supplier,Amount\nA,B,1','Invoice,Supplier,Taxable Value\nA,"B,1','Invoice,Supplier,Taxable Value\n,B,1','Invoice,Supplier,Taxable Value\nA,,2','Invoice,Supplier,Taxable Value\nA,B,1,2']:
   with self.subTest(text=t),self.assertRaises(cd.Invalid):self.check(t)
 def test_supplier_and_invoice(self):
  left='\n01,  Sample   Works,0\n1,Sample Works,1\nAB-1,Sample Works,2\nAB1,Sample Works,3\n01,Other,0'
  r=self.runpair(left,'01,sample works,0\nab-1,Sample works,2\n01,other,0')['reconciliation']
  self.assertEqual(r['summary']['matched'],3)
  self.assertEqual(r['summary']['missing_in_2b'],2)
  self.assertEqual(r['summary']['duplicate_rows'],0)
  self.assertEqual(r['rows'][1]['books_rows'],[3])
 def test_duplicate_groups(self):
  single='1,X,1';dupe=single+'\n1,X,2'
  for rev,(a,b,key) in enumerate([(single,dupe,'DUPLICATE_IN_2B'),(dupe,single,'DUPLICATE_IN_BOOKS'),(dupe,dupe,'AMBIGUOUS_MATCH')]):
   r=self.runpair(a,b,rev)['reconciliation']
   self.assertEqual(r['findings'][0]['status'],key)
   self.assertIsNone(r['findings'][0]['difference'])
   self.assertEqual(r['summary']['unique_exceptions'],1)
 def test_scope(self):
  for suffix in ['Period','Client ID']:
   with self.assertRaises(cd.Invalid):self.check('Invoice,Supplier,Taxable Value,'+suffix+'\nA,B,1,bad')
  with self.assertRaises(cd.Invalid):self.call('run',books=self.csv('1,A,1'),two=dict(name='a.csv',text='Invoice,Supplier ID,Taxable Value\n1,S1,1'))
  r=self.runpair('1,A,1','1,A,2')['reconciliation']
  with self.assertRaises(cd.Invalid):self.call('select',client='c2',id=r['id'])
  self.assertIsNone(self.call(period='2026-09')['reconciliation'])
 def test_history_and_case(self):
  first=self.runpair('1,A,1','1,A,2')['reconciliation']
  def step(op):return cases.handle(dict(client='c1',period='2026-11',run=first['id'],action=op,finding=first['findings'][0]['finding_id'],detail='',version=0),root,self.path)
  step('request')
  with self.assertRaises(cd.Invalid):self.runpair('1,A,3','1,A,',1)
  self.assertEqual(self.call()['reconciliation'],first)
  self.assertNotEqual(self.runpair('1,A,3','1,A,2',1)['reconciliation']['id'],first['id'])
  again=self.runpair('1,A,1','1,A,2',2)
  self.assertTrue(again['reused'])
  self.assertEqual(first,again['reconciliation'])
  self.assertEqual(len(step('read')[first['findings'][0]['finding_id']]),1)
 def test_simultaneous_saves(self):
  self.call()
  def save(i):
   try:self.runpair('1,A,'+str(i),'1,A,5');return True
   except cd.Stale:return False
  with ThreadPoolExecutor(max_workers=2) as pool:self.assertCountEqual(pool.map(save,[1,2]),[True,False])
  self.assertEqual(self.call()['revision'],1)
 def test_file_limits(self):
  rows=''.join(f'{i},Vendor,1.01\n' for i in range(2500))
  self.assertEqual(self.runpair(rows,rows)['reconciliation']['summary']['matched'],2500)
  for bad in [rows+'2500,Vendor,0', 'X'*2097153]:
   with self.assertRaises(cd.Invalid):self.runpair(bad,rows,1)
