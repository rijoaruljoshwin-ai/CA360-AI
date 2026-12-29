import test from 'node:test'
import assert from 'node:assert/strict'
import {ask,overview,looksSensitive} from '../src/lib/workspaceAssistant.ts'
import {runReconciliation} from '../src/lib/recon.ts'
import {demoPurchaseRegister,demoGstr2b,engagementChecklist} from '../src/data/seed.ts'
import {readReview} from '../src/lib/reviewData.ts'
const rows=items=>items.map(x=>({...x,errors:[]}))
const result={...runReconciliation({books:rows(demoPurchaseRegister),b2b:rows(demoGstr2b)}),clientId:'c1',period:'November 2026 (FY 2026-27)'}
const c={client:{id:'c1',name:'Example'},period:'2026-11',fy:'2026-27',result,otherClients:['Second sample'],tasks:[],documents:[],reviews:[],checklist:engagementChecklist}
const answer=(q,changes={},prev)=>Object.values(ask(q,{...c,...changes},prev)).join(' ')
test('greetings and project questions work without a run',()=>{
  for(const q of ['Hi','Hey CA360','Vanakkam','வணக்கம்'])assert.match(answer(q,{result:null}),/Hello!|வணக்கம்!/)
  assert.match(answer('What is CA360?',{result:null}),/How CA360 works/)
})
test('original failing query shows a real row, no implied zero or cause',()=>{
 const a=answer('Why is INV-003 missing?')
 assert.match(a,/₹5,000.00/);assert.match(a,/row 4/);assert.match(a,/do not establish why/);assert.doesNotMatch(a,/₹0.00/)
})
test('mismatch versus aggregate and missing value',()=>{
 assert.match(answer('GST difference enna?'),/₹5,500.00.*\nThe gap combines ₹500.00 on INV-002 and ₹5,000.00 on INV-003/)
 assert.match(answer('எந்த இன்வாய்ஸ் விடுபட்டது?'),/INV-003/);assert.doesNotMatch(answer('Which invoices are missing?'),/INV-002/)
})
test('normalised IDs and immediate follow-up preserve source references',()=>{
 for(const q of ['inv 002','INV–002','invoice 002','Help me with INV-002'])assert.match(answer(q),/₹500.00/)
 assert.match(answer('show evidence',{},'INV-002'),/Evidence for INV-002.*\nPurchase register row 3\nGSTR-2B row 3/)
 assert.match(answer('INV-001'),/Matched/)
})
test('arbitrary IDs, no partial or hardcoded default match',()=>{
 const r=structuredClone(result);r.rows[1].invoiceId='TX/993-A'
 assert.match(answer('Explain TX/993-A',{result:r}),/₹500.00/)
 assert.match(answer('INV-002',{result:r}),/Invoice not found/)
 assert.match(answer('INV-0020'),/Invoice not found/)
})
test('duplicate ID never silently selects a supplier',()=>{
 const r=structuredClone(result);r.rows.push({...r.rows[1],supplier:'Another supplier'})
 assert.match(answer('INV-002',{result:r}),/Multiple records match/)
})
test('client, month and year mismatches suppress stale records',()=>{
 for(const change of [{client:{id:'c2',name:'Second'}},{period:'2026-12'}])assert.doesNotMatch(answer('GST summary',change),/₹/)
 for(const q of ['Show GST for October 2026','GST 2026-12','GST FY 2025-26','Show Second sample GST'])assert.match(answer(q),/Check the workspace selection/)
})
test('no data, failed, stale and unrecognised intent have separate outcomes',()=>{
 assert.match(answer('INV-002',{result:null}),/No reconciliation/)
 assert.match(answer('GST summary',{issue:'failed'}),/Could not load/)
 assert.match(answer('GST summary',{issue:'invalid'}),/could not be verified/)
 assert.match(answer('Where is Paris?'),/Which record should I check/)
})
test('asks for professional review for tax decisions',()=>{
 for(const q of ['Can I claim ITC on INV-002?', 'What is the GST rate?', 'What is the deadline?', 'How much GST should I pay?'])assert.equal(ask(q,c).area,'regulatory')
})
test('tasks and reviews are client-scoped, status-aware and period-labelled',()=>{
 const tasks=[{title:'Call vendor',clientId:'c1',status:'To Do'},{title:'Done',clientId:'c1',status:'Completed'},{title:'Other',clientId:'c2',status:'To Do'}]
 assert.match(answer('Show tasks',{tasks}),/Call vendor.*all periods/);assert.doesNotMatch(answer('Show tasks',{tasks}),/Other|Done/)
 const reviews=[{finding:'Check invoice',clientId:'c1',status:'Pending'},{finding:'Other',clientId:'c2',status:'Pending'}]
 assert.match(answer('Pending reviews',{reviews}),/Check invoice/);assert.doesNotMatch(answer('Pending reviews',{reviews}),/Other/)
})
test('no document claims without uploads, drafts only for selected client and period',()=>{
 assert.match(answer('Draft a follow-up'),/Check the checklist first/)
 const row={category:'Purchase Register',status:'Parsed',period:c.period,clientId:'c1',fileName:'books.csv'}
 const documents=[row,{...row,clientId:'c2',fileName:'other.csv'},{...row,period:'2026-10',fileName:'past.csv'}]
 assert.doesNotMatch(answer('Which documents are missing?',{documents}),/other.csv|past.csv/)
 assert.match(answer('Draft a follow-up',{documents}),/unsent.*Dear Example/);assert.doesNotMatch(answer('Draft a follow-up',{documents}),/Purchase Register/)
})
test('reject suspected secrets without echoing',()=>{
 assert(looksSensitive('api key: DEMO-TOKEN-ONLY'))
 assert.doesNotMatch(answer('token: DEMO-TOKEN-ONLY'),/DEMO-TOKEN/)
})
const raw={client_id:'c1',period:'2026-11',run_id:'demo',summary:{purchase_total:'92233720368547758.07',gstr2b_total:'92233720368547758.06',difference:'0.01',matched:0,mismatched:1,missing_in_2b:0,missing_in_books:0,duplicate_rows:0,unique_exceptions:1},findings:[{finding_id:'abc',invoice_id:'TX-879',status:'VALUE_MISMATCH',books_value:'92233720368547758.07',gstr2b_value:'92233720368547758.06',difference:'0.01',source_row_number:77}]}
const reviewData=readReview(raw,'c1',c.period)
const saved={...result,runId:'demo',reviewData,rows:[]}
test('canonical evidence and one-paise accuracy above JS safety limit',()=>{
 assert.equal(overview({...c,result:saved}).variance,'₹0.01')
 assert.match(answer('TX-879',{result:saved}),/₹92,23,37,20,36,85,47,758.07.*\n.*₹0.01.*Source row 77/)
})
test('mismatched run and missing canonical evidence are never considered clean',()=>{
 for(const r of [{...saved,runId:'other'},{...saved,reviewData:undefined},{...saved,reviewData:{...reviewData,clientId:'c2'}}])assert.match(answer('GST summary',{result:r}),/could not be verified/)
})
test('invalid data and unknown statuses never imply zero or matched',()=>{
 const r=structuredClone(result);r.rows[1].status='Invalid Record';r.rows[1].booksValue=0
 assert.doesNotMatch(answer('INV-002',{result:r}),/₹0.00/)
 const changed=structuredClone(saved);changed.reviewData.findings[0].status='UNCLASSIFIED'
 assert.match(answer('TX-879',{result:changed}),/Unknown status/)
})
test('missing books and duplicate rows use distinct explanations',()=>{
 const r=structuredClone(result);r.rows[1].status='Missing in Purchase Register';r.rows[1].booksValue=null
 assert.match(answer('INV-002',{result:r}),/no match in the supplied purchase register/)
 r.rows[1].status='Duplicate';assert.match(answer('INV-002',{result:r}),/Multiple records/)
})

test('original workspace help prompts give relevant instructions',()=>{
 assert.match(answer('How does duplicate detection work?'),/Reviewing duplicate records/)
 assert.match(answer('How does the CA review workflow work?'),/How review works/)
 assert.match(answer('What is GST?'),/Goods and Services Tax/)
})
test('do not silently ignore an absent ID when two are requested',()=>{
 assert.match(answer('Compare INV-002 and INV-999'),/could not be matched/)
})

test('small talk always stays local, even without a run',()=>{
 for(const q of ['hello','Hi, how are you?', 'are you full?', 'how r u?', 'நன்றி','வணக்கம்','epdi iruka?'])
   assert.equal(ask(q,{...c,result:null}).source,'Built-in reply')
 assert.equal(ask('How does photosynthesis work?',c).general,true)
 assert.equal(ask('Can I claim ITC on INV-002?',c).general,undefined)
})
test('invoice follow-up ties an unsent draft to a single source',()=>{
 const d=ask('Draft invoice follow-up',c,'INV-003')
 assert.match(d.title,/unsent/);assert.match(d.text,/INV-003.*November 2026/)
 assert.match(d.text,/₹5,000.00/);assert.match(d.source,/row 4/);assert.doesNotMatch(d.text,/₹0.00|failed to file/)
 const b=ask('Draft email for INV-002',c,'INV-003')
 assert.match(b.text,/₹8,000.00.*₹7,500.00/);assert.doesNotMatch(b.text,/INV-003/)
})
test('draft requires valid context, unique finding and row evidence',()=>{
 const r=structuredClone(result); r.rows[1].sourceRowBooks=undefined;r.rows[1].sourceRowsBooks=[]
 r.rows[1].sourceRow2b=undefined;r.rows[1].sourceRows2b=[]
 for (const [q,changes] of [['Draft email for INV-001',{}],['Draft email for INV-002',{result:r}],['Draft email for INV-003',{period:'2026-12'}],['Draft email for INV-999',{}],['Draft email for INV-003 and INV-999',{}],['Draft email for INV-003 and INV-002',{}]])assert.doesNotMatch(answer(q,changes),/Subject:/)
})
test('reject mixed unknown references, including expanded invoice notation',()=>{
 assert.doesNotMatch(answer('Draft email for invoice 003 and invoice 999'),/Subject:/)
 assert.equal(ask('Draft email for invoice 003',c).reviewDraft,true)
})
test('review checklist includes both flagged rows and their evidence only',()=>{
 const r=ask('Export GST review checklist',c)
 assert.equal(r.checklistExport,true)
 assert.match(r.text,/₹5,500.00/);assert.match(r.text,/INV-002/);assert.match(r.text,/INV-003/)
 assert.match(r.text,/Purchase register row 4/);assert.doesNotMatch(r.text,/INV-001/)
})
test('checklist cannot cross client or month or hide absent evidence',()=>{
 for (const override of [{result:null},{period:'2026-12'},{client:{id:'c2',name:'Other'}}]){
  const r=ask('Review checklist',{...c,...override})
  assert.equal(r.checklistExport,undefined);assert.doesNotMatch(r.text,/INV-003/)
 }
})
test('mail intelligence is scoped by client and selected period',()=>{
 const reviews=['November','October'].map((m,i)=>({finding:'Review email · '+(i?'Wrong':'B2B / B2C')+' · '+m+' · FY 2026-27',clientId:'c1',status:'Pending'}))
 reviews.push({...reviews[0],clientId:'c2',status:'Rejected'})
 const a=answer('Did my client reply?',{reviews,tasks:[{title:'Collect documents · November · FY 2026-27',clientId:'c1',status:'To Do',dueDate:'2020-01-01'}]})
 assert.match(a,/B2B \/ B2C/);assert.match(a,/overdue/);assert.doesNotMatch(a,/Wrong|Rejected/)
 assert.match(answer('Mail status'),/inbox has not been checked/)
})
test('offline help explains terms without implying filing advice',()=>{
 for(const q of ['What is B2B?','Explain TDR','What is a purchase register?','What is a credit note?','What is a ledger?','What is a trial balance?']) assert.equal(ask(q,c).general,undefined)
 assert.match(answer('What is TDR?'),/ambiguous/)
})
test('reply drafts require an exact reference and include a TDR clarification',()=>{
 const row={finding:'Review email · TDR (clarify) · November · FY 2026-27',clientId:'c1',status:'Pending',evidence:'Email · November · FY 2026-27 · MAIL-001'}
 assert.match(answer('Draft reply to MAIL-001',{reviews:[row]}),/spell out TDR/)
 for (const reviews of [[],[row,row],[{...row,clientId:'c2'}]])assert.doesNotMatch(answer('Draft reply to MAIL-001',{reviews}),/Dear/)
})
