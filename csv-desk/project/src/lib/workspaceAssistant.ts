/** Local, read-only answers for one CA360 workspace. No model calls or browser storage. */
import { timing } from './clientMail.mjs'
import type { ReconResult, ReconException, Task, ReviewItem, Client } from '../types'
import { formatInr } from '../components/gst/formatInr.ts'
import { getStatusMeta } from '../components/gst/findingStatus.ts'

type DocumentEntry = {clientId: string; period: string; category: string; fileName: string; status: string}
export interface Context {
  client: Pick<Client, 'id' | 'name'>
  period: string
  fy: string
  otherClients?: string[]
  result: ReconResult | null
  issue?: 'loading' | 'failed' | 'invalid'
  documents: DocumentEntry[]
  checklist: readonly string[]
  tasks: (Pick<Task, 'clientId' | 'title' | 'dueDate' | 'status'> & {description?:string})[]
  reviews: (Pick<ReviewItem, 'clientId' | 'finding' | 'status'> & {evidence?:string})[]
}
export type Area = 'gst' | 'documents' | 'tasks' | 'reviews' | 'regulatory' | 'audit'
export interface Answer {
  title: string
  text: string
  source: string
  area?: Area
  checklistExport?: boolean
  reviewDraft?: boolean
  general?: boolean
  invoice?: string
  hints?: string[]
}
type Row = {invoice: string; supplier: string; status: string; books: string | null;
  twoB: string | null; difference: string | null; refs: string[]; id?: string}
const months = 'January February March April May June July August September October November December'.split(' ')
function periodLabel(period: string) {
  const [y,m] = period.split('-').map(Number)
  const start = m < 4 ? y - 1 : y
  return months[m-1] + ' ' + y + ' (FY ' + start + '-' + String(start+1).slice(-2) + ')'
}
function decimal(paise: number | null) {
  if (paise === null || !Number.isSafeInteger(paise)) return null
  const s = String(Math.abs(paise)).padStart(3,'0')
  return (paise < 0 ? '-' : '') + s.slice(0,-2) + '.' + s.slice(-2)
}
function ref(label: string, rows?: number[], row?: number) {
  const numbers = (rows?.length ? rows : [row]).filter(n => n != null && Number.isSafeInteger(n) && n > 0)
  return numbers.length ? [label + (numbers.length === 1 ? ' row ' : ' rows ') + numbers.join(', ')] : []
}
const codes: Record<ReconException['status'],string> = {
  'Value Mismatch':'VALUE_MISMATCH', 'Missing in GSTR-2B':'MISSING_IN_2B',
  'Missing in Purchase Register':'MISSING_IN_BOOKS', 'Duplicate':'DUPLICATE',
  'Invalid Record':'INVALID_RECORD', 'Matched':'MATCHED',
}
function readRow(r: ReconException): Row {
  const status = codes[r.status] || 'UNKNOWN'
  const amounts = r.exactAmounts
  const invalid = status === 'INVALID_RECORD'
  const hasBoth = status === 'VALUE_MISMATCH' || status === 'MATCHED'
  return {
    invoice:r.invoiceId, supplier:r.supplier || r.supplierGstin, status, id:r.findingId,
    books:invalid ? null : amounts ? amounts.booksValue : decimal(r.booksValue),
    twoB:invalid ? null : amounts ? amounts.twoBValue : decimal(r.gstr2bValue),
    difference:!hasBoth ? null : amounts ? amounts.difference : decimal(r.difference),
    refs:[...ref('Purchase register',r.sourceRowsBooks,r.sourceRowBooks),...ref('GSTR-2B',r.sourceRows2b,r.sourceRow2b)],
  }
}
// Use durable findings for exceptions. A matched row is not itself a finding.
function readRun(c: Context) {
  const r = c.result
  if (!r || c.issue || r.clientId !== c.client.id || !/^\d{4}-(0[1-9]|1[012])$/.test(c.period)
    || (r.period !== c.period && r.period !== periodLabel(c.period))) return null
  const v = r.reviewData
  if (v) {
    if (v.period !== c.period || v.clientId !== c.client.id || !r.runId || r.runId !== v.runId) return null
    const byFinding = new Map(r.rows.filter(a=>a.findingId).map(a=>[a.findingId,a]))
    const findings = v.findings.map(f => {
      const raw = byFinding.get(f.id)
      const corroborated = raw && raw.invoiceId === f.invoice && (!f.supplierId || raw.supplierGstin === f.supplierId)
      const refs = corroborated ? readRow(raw).refs : []
      return {invoice:f.invoice, supplier:corroborated ? raw.supplier || f.supplierId || '' : f.supplierId || '',
        status:f.status, id:f.id, books:f.booksValue, twoB:f.twoBValue, difference:f.difference,
        refs:refs.length ? refs : f.sourceRow ? ['Source row ' + f.sourceRow] : []}
    })
    const matches = r.rows.filter(a=>!a.findingId && a.status === 'Matched').map(readRow)
    return {...v, rows:[...findings,...matches]}
  }
  // A saved API run without canonical evidence should never be described as a clean run.
  if (r.runId) return null
  const t = r.totals
  const rows = r.rows.map(readRow)
  return {rows,runId:'',books:decimal(t.booksTotal),twoB:decimal(t.gstr2bTotal),
    variance:decimal(t.booksTotal)!==null && decimal(t.gstr2bTotal)!==null ? decimal(t.booksTotal-t.gstr2bTotal) : null,
    matched:t.matched, mismatched:t.mismatches, missingIn2B:t.missingIn2b, missingInBooks:t.missingInBooks,
    duplicates:t.duplicates, exceptions:rows.filter(row=>row.status!=='MATCHED').length}
}
export function overview(c:Context) {
  const run = readRun(c)
  if (!run) return null
  return {books:formatInr(run.books), twoB:formatInr(run.twoB), variance:formatInr(run.variance),
    ids:[...new Set(run.rows.filter(r=>r.status!=='MATCHED').map(r=>r.invoice))].slice(0,5)}
}
const tidy = (q:string) => q.normalize('NFKC').toLowerCase().replace(/[‐‑–—−]/g,'-').replace(/\s+/g,' ').trim()
const key = (q:string) => tidy(q).replace(/[ ._\/-]/g,'')
export function looksSensitive(text: string) {
  return /(?:\b(?:api[ _-]?key|password|secret|bearer|token)\s*[:= ]\s*\S{6,}|\b[A-Za-z0-9._-]{32,}\b)/i.test(text)
}
function lookup(q: string, rows: Row[],strict=false) {
  const tokens: string[] = q.match(/[\p{L}\p{N}]+(?:[._\/-][\p{L}\p{N}]+)*/gu) || []
  const names = new Set(tokens.map(key))
  // Support spaced invoice references as well as arbitrary IDs from the selected run.
  for (const m of q.matchAll(/\binv(?:oice)?\s*(?:#|no\.?|number)?\s*[- ]?\s*(\d+)\b/g)) names.add('inv'+m[1])
  const idQuery = /\b(?:invoice|inv|bill)\s*(?:number|no\.?|id|#)\s*\S+/i.test(q) || /\binv(?:oice)?\s*(?:#|no\.?|number)?\s*[- ]?\s*\d|\binvoice\s+(?:id\s*)?[a-z]+[-/]\d/.test(q)
  if(strict) {
    const reference=q.replace(/^(?:(?:explain|show|inspect|review|draft (?:an? )?(?:email|reminder|follow-up) for) +)?(?:(?:invoice|bill) +(?:id +|# *)?)?/,'')
    const exact=rows.filter(r=>[q,reference,reference.replace(/[?!]$/,'')].includes(tidy(r.invoice)))
    const identifiers=tokens.filter(t=>/\d/.test(t)&&/[a-z]/.test(t))
    const direct=exact.length?exact:rows.filter(r=>identifiers.includes(tidy(r.invoice)))
    return {direct,idQuery:idQuery||/\b[a-z]+[-/]\d+/.test(q)}
  }
  const direct = rows.filter(r => {
    const id = tidy(r.invoice)
    if (!id || id==='(blank)') return false
    if (/^\d+$/.test(id)) return /\b(?:invoice|inv|bill)\b/.test(q) && names.has(key(id))
    if (/^\p{L}+$/u.test(id)) return q === id || (/\b(?:inv|invoice|bill|explain|show)\b/.test(q) && tokens.includes(id))
    return names.has(key(id))
  })
  return {direct,idQuery}
}
function line(r:Row) {
  const label = getStatusMeta(r.status).label
  const action = r.status === 'VALUE_MISMATCH' ? 'Taxable value gap ' + formatInr(r.difference)
    : r.status === 'MISSING_IN_2B' ? 'Books ' + formatInr(r.books)
    : r.status === 'MISSING_IN_BOOKS' ? 'GSTR-2B ' + formatInr(r.twoB) : ''
  return r.invoice + ' · ' + label + (action ? ' · ' + action : '')
}
function explain(r: Row, scope:string): Answer {
  const source = [scope, r.id, ...r.refs].filter(Boolean).join(' · ')
  const supplier = r.supplier ? ' ('+r.supplier+')' : ''
  const amount = 'Purchase register ' + formatInr(r.books) + ' · GSTR-2B ' + formatInr(r.twoB)
  let detail = ''
  switch (r.status) {
    case 'MATCHED': detail = amount + '. The taxable values match in this run.'; break
    case 'VALUE_MISMATCH':
      detail = amount + '.\nBooks minus GSTR-2B is ' + formatInr(r.difference) + ' in taxable value. Compare the original invoice and any adjustments before correcting either record.'; break
    case 'MISSING_IN_2B':
      detail = 'The purchase register shows ' + formatInr(r.books) + '. No matching entry appears in the supplied GSTR-2B. The records do not establish why. Check the invoice number, supplier and period, then request confirmation.'; break
    case 'MISSING_IN_BOOKS':
      detail = 'GSTR-2B shows ' + formatInr(r.twoB) + '. There is no match in the supplied purchase register. Check the ledger and posting period.'; break
    case 'INVALID_RECORD': detail = 'This row could not be validated. Check its source fields before using any amounts.'; break
    case 'DUPLICATE_IN_BOOKS': case 'DUPLICATE_IN_2B': case 'DUPLICATE': case 'AMBIGUOUS_MATCH':
      detail = 'Multiple records need review. Compare all the referenced rows before choosing a value. No adjustment was made.'; break
    default: detail = 'This status needs CA review. I cannot infer an adjustment.'
  }
  return {title:r.invoice + ' · ' + getStatusMeta(r.status).label + supplier, text:detail, source, area:'gst',invoice:r.invoice,
    hints:['Show evidence',...(['MISSING_IN_2B','MISSING_IN_BOOKS','VALUE_MISMATCH'].includes(r.status)?['Draft invoice follow-up']:[]),'Summarise GST']}
}
const shortlist = (lines:string[]) => lines.slice(0,8).join('\n') + (lines.length>8 ? '\n'+(lines.length-8)+' more in the workspace.' : '')
// Reconcile a two-part gap only when all rows support the calculation.
function gapExplanation(rows:Row[],variance:string|null) {
  if (rows.length!==2 || !variance) return ''
  const mismatch=rows.find(r=>r.status==='VALUE_MISMATCH')
  const missing=rows.find(r=>r.status==='MISSING_IN_2B')
  if (!mismatch?.difference || !missing?.books || !mismatch.books || !mismatch.twoB) return ''
  const values=[mismatch.difference,missing.books,variance,mismatch.books,mismatch.twoB]
  if (values.some(v=>!/^\d+\.\d{2}$/.test(v))) return ''
  const [gap,absent,total,left,right]=values.map(v=>BigInt(v.replace('.','')))
  if (gap+absent!==total || left-right!==gap) return ''
  return '\nThe gap combines '+formatInr(mismatch.difference)+' on '+mismatch.invoice+' and '+formatInr(missing.books)+' on '+missing.invoice+', absent from the supplied GSTR-2B. This is a taxable value comparison.'
}

function differentPeriod(q:string,c:Context) {
  const dates=q.match(/\b\d{4}-(?:0[1-9]|1[0-2])\b/g)??[]
  if (dates.some(date=>date!==c.period)) return true
  const requestedFy=q.match(/\bfy\s*(\d{4}-\d{2})\b/)
  if(requestedFy && requestedFy[1]!==c.fy) return true
  for (let i=0;i<months.length;i++) {
    const month=months[i].toLowerCase()
    const match=q.match(new RegExp('\\b(?:'+month+'|'+month.slice(0,3)+')\\b(?:\\s+(\\d{4}))?'))
    if (match && (month!=='may'||match[1]||/\bin may\b/.test(q)) && (i+1!==Number(c.period.slice(-2)) || (match[1] && match[1]!==c.period.slice(0,4)))) return true
  }
  return false
}
const advice = /\b(?:itc|claim|deductible|eligible|eligibility|liable|law|section|notification|penalty|interest rate|tax rate|rate of|rates?|statutory|deadline|tax payable|tax loss|tax credit|due date for|file returns?|should i file|can i file|credit allowed|tax advice|tax due|gst payable|input credit|tax liability|how much (?:gst|tax)|is it legal|should i pay|rules?|circular)\b|வரிச் சலுகை|சட்டம்/
export function ask(question:string,c:Context,previousInvoice?:string): Answer {
  const q = tidy(question)
  const info = (title:string,text:string,source='CA360 guide',area?:Area):Answer=>({title,text,source,area})
  if (looksSensitive(question)) return info('Private details removed','Keep passwords, tokens and API keys out of chat.')
  const basic = (title:string,text:string) => info(title,text,'Built-in reply')
  const small = q.replace(/[\s!?.]+$/u,'').replace(/^(?:hey|hello|hi)[, ]+(?=how |are |thanks)/,'')
  if (/^(?:hi|hello|hey|hey there|good (?:morning|evening|afternoon))(?: (?:ask )?ca\s?360(?: ai)?)?$/.test(small))
    return basic('Hello!', 'I can help you compare GST records, inspect an invoice or draft a message. What would you like to do?')
  if (/^(?:vanakkam|வணக்கம்|ஹலோ)(?: ca\s?360)?$/u.test(small))
    return basic('வணக்கம்!', 'எந்த இன்வாய்ஸைப் பார்க்க வேண்டும்? உதாரணமாக, “INV-003” என்று கேட்கலாம்.')
  if (/^(?:how (?:are you(?: doing| today)?|do you feel|r u)|how['’]s it going|how about you|how are u)$/.test(small))
    return basic('Ready to help', 'I’m here and ready to help. How are you doing?')
  if (/^(?:எப்படி இருக்கீங்க|எப்படி இருக்கிறாய்|epdi iruka|eppadi irukkinga)$/u.test(small))
    return basic('வணக்கம்!', 'உதவத் தயாராக இருக்கிறேன். உங்களுக்கு என்ன உதவி வேண்டும்?')
  if (/^(?:are you (?:full|hungry)|did you eat|have you eaten|saaptiya|சாப்பிட்டாயா)$/u.test(small))
    return basic('About me', 'I don’t eat or feel hungry. If you mean whether this chat has room for more questions, yes, you can keep asking.')
  if (/^(?:thank you(?: so much)?|thanks|நன்றி|nandri)$/u.test(small))
    return basic('You’re welcome!', 'You can ask another question or start a new chat.')
  if (/^help[?!. ]*$/.test(q) || /\b(?:what (?:is|can|does) (?:ask )?ca\s?360|what can you do|who are you|about (?:this project|ca360)|how (?:do i|to) use ca360|ca360 (?:ai )?(?:project |na )?enna|project pathi)\b|என்ன செய்ய|ca360 என்றால்/.test(q))
    return info('How CA360 works','Choose a client and period. Add the purchase register and GSTR-2B, run GST reconciliation, then inspect each finding. You can prepare a follow-up and submit a draft for CA review. I can explain the workspace records in this chat.')
  if (advice.test(q))
    return info('A current source and CA review are needed','I can explain what the supplied records show. This local assistant cannot verify current law, filing deadlines or credit eligibility. Check the applicable official provision and effective date with your CA.','Scope of this assistant','regulatory')
  if (differentPeriod(q,c) || c.otherClients?.some(name=>name && q.includes(tidy(name))))
    return info('Check the workspace selection','Select the requested client, financial year and month above, then ask again.','Current selection')
  const scopeName=months[Number(c.period.slice(-2))-1]+' · FY '+c.fy
  const mailSource='Client email · '+c.client.name+' · '+scopeName
  const replies=c.reviews.filter(r=>r.clientId===c.client.id && r.finding.startsWith('Review email · ') && r.finding.endsWith(' · '+scopeName))
  const request=c.tasks.find(t=>t.clientId===c.client.id && t.title==='Collect documents · '+scopeName && t.status!=='Completed')
  const reference=q.match(/\bmail-[a-z0-9_-]+\b/i)?.[0].toUpperCase()
  if (reference) {
    const found=replies.filter(r=>r.evidence==='Email · '+scopeName+' · '+reference)
    if (found.length!==1) return info('Check the reference','No unique reply matches this reference for the selected client and period.',mailSource,'documents')
    const r=found[0], topics=r.finding.slice('Review email · '.length,-(' · '+scopeName).length)
    if (/\b(?:draft|write|compose|prepare)\b/.test(q)){
      const clarify=topics.includes('TDR (clarify)')?'\nPlease spell out TDR and confirm which document and period you mean.':''
      return info('Reply draft · unsent','Dear '+c.client.name+',\n\nThank you for your message regarding '+scopeName+'. Please confirm the upload references for the relevant records so we can verify them against our checklist.'+clarify+'\n\nRegards,\nCA360 engagement team',mailSource+' · '+reference,'documents')
    }
    return {...info(reference+' · '+r.status,topics+'\nCheck the original message before acting. A category does not confirm delivery.',mailSource,'reviews'),hints:['Draft reply to '+reference,'Mail status']}
  }
  const mailStatus=()=>request?'Delivery target '+request.dueDate+' · '+(timing(request.dueDate)||'Check date')+'.':'No open document deadline is tracked here.'
  if (/^(?:what is |explain |define |what are |difference between )?(?:b2b|b2c|b2cs|b2cl)(?: (?:and|vs\.?|or) b2[bc])?(?: sales| invoices| meaning| na enna)?[?!. ]*$/.test(q))
    return info('B2B and B2C','B2B means business to business. B2C means business to consumer. In a reply like “B2B sales enclosed, B2C pending”, select both topics and verify each file separately. A keyword alone cannot determine filing treatment.','CA360 email guide','documents')
  if (/^(?:what is |explain |define |what does )?(?:tdrs?|tds)(?: (?:and|vs\.?) (?:tdrs?|tds))?(?: mean| meaning| na enna)?[?!. ]*$/.test(q))
    return info('TDR and TDS','TDS means tax deducted at source. TDR is ambiguous here. Ask the client for the full term, related document and period. Keep TDR separate until confirmed.','CA360 email guide','documents')
  if (/\b(?:email|mail|reply|replies|responded|respond|overdue|delayed|reminders?|follow[- ]?ups?)\b|மின்னஞ்சல்/.test(q)
      && !/\b(?:inv[- ]?\d|invoices?|draft|write|compose|generate|prepare|create|send|request documents)\b/.test(q)
      && !/^(?:follow[- ]?up|email|remind)$/.test(q)){
    const rows=replies.map(r=>(r.evidence?.split(' · ').pop()||'Reference missing')+' · '+r.finding.slice('Review email · '.length,-(' · '+scopeName).length)+' · '+r.status)
    return {...info('Client mail · '+replies.length+' logged '+(replies.length===1?'reply':'replies'),
      [mailStatus(),rows.length?shortlist(rows):'No reply has been logged for this period. The inbox has not been checked.',
       'Next step · '+(rows.length?'Verify the original reply and files before closing the request.':request?'Check the mailbox before sending a reminder.':'Select outstanding items and set an agreed date in Client email.')].join('\n'),mailSource,rows.length?'reviews':'documents'),
       hints:['Which documents are missing?','Draft a follow-up','Show open tasks']}
  }
  if (/^(?:what is|explain|how (?:do i|to) (?:check|verify)) (?:a |an |the )?(?:purchase register|sales register|bank reconciliation|bank statement|credit note|debit note|audit trail|source row|taxable value gap|trial balance|ledger)[?.! ]*$/.test(q)){
    const guide:Record<string,string>={
      'purchase register':'A list of purchases recorded in the books. Check invoice ID, supplier, date and taxable value against the original invoice and the selected period.',
      'sales register':'A list of sales recorded in the books. Check invoice sequence, customer, dates, values and adjustments before comparing totals.',
      'bank reconciliation':'Compare bank entries to the cash book. List unmatched items and check timing differences, charges and duplicate entries before proposing adjustments.',
      'bank statement':'Check the account and period, then compare opening balance, transactions and closing balance against the ledger.',
      'credit note':'A supplier credit note generally reduces the invoiced amount. Match it to the original invoice and confirm the reason and posting period.',
      'debit note':'A supplier debit note can increase the invoiced amount. Verify the linked invoice, amount and reason before changing a record.',
      'audit trail':'A record of changes, evidence and decisions. This demo has temporary activity history and cannot establish an independent audit trail.',
      'source row':'The row in the supplied file that supports a finding. Ask about an invoice, then choose Show evidence.',
      'taxable value gap':'CA360 subtracts the GSTR-2B taxable value from the purchase register taxable value. This difference alone cannot establish tax payable.',
      'trial balance':'A list of ledger balances at a point in time. Equal debit and credit totals do not rule out omissions or misclassification.',
      'ledger':'The transaction history for an account. Check opening balance, entries and closing balance against supporting documents.'
    }
    const term=Object.keys(guide).find(t=>q.includes(t))!
    return info(term[0].toUpperCase()+term.slice(1),guide[term],'CA360 accounting guide · general explanation')
  }
  if (/^(?:what is gst|gst (?:na )?enna|gst என்றால் என்ன)[?.! ]*$/.test(q))
    return info('GST in this workspace','GST stands for Goods and Services Tax. The GST page compares taxable values in your purchase register with the supplied GSTR-2B. A gap alone does not determine tax payable.','CA360 guide','gst')
  if (/\b(?:how does duplicate|duplicate detection|detect duplicates)\b/.test(q))
    return info('Reviewing duplicate records','Check all rows with the same invoice and supplier. Compare their dates and amounts against the source documents. A repeated reference needs review before you remove a row.','CA360 guide','gst')
  if (/\b(?:how.*(?:ca review|review workflow)|human review)\b/.test(q))
    return info('How review works','Inspect the source rows, record the proposed action and send the item to the Review Queue. A reviewer can request more evidence, approve or reject the draft. This chat cannot approve it.','CA360 guide','reviews')
  if (/what (?:is|does) (?:a |an )?(?:gst reconciliation|gstr[- ]?2b|mismatch|value mismatch|reconciliation)\s*[?.!]*$|how (?:to|do i) (?:run|start|reconcile)|reconciliation (?:na |is )?enna|reconciliation என்றால்/.test(q))
    return info('GST reconciliation in CA360','CA360 compares the purchase register with the supplied GSTR-2B by supplier and invoice. It flags differences in taxable values, missing entries and duplicate records. Open GST Reconciliation, load both files and run the comparison.','CA360 guide','gst')
  if (/\b(?:audit|verification)\b/.test(q)) return info('Check the audit workspace','Open Audit & Verification to see the checks and their supporting rows. An audit conclusion needs professional review.','CA360 guide','audit')
  if (/\b(?:tasks?|to[- ]?dos?|workload|pending work)\b|பணி|பணிகள்/.test(q)) {
    const tasks=c.tasks.filter(t=>t.clientId===c.client.id && t.status!=='Completed')
    return info('Open tasks · '+tasks.length,shortlist(tasks.map(t=>t.title+' · '+t.status+(t.dueDate?' · due '+t.dueDate:'')))||'No open tasks are listed here.','Client task board · all periods','tasks')
  }
  if (/\b(?:review queue|pending approvals?|awaiting review|pending reviews?)\b/.test(q)) {
    const reviews=c.reviews.filter(r=>r.clientId===c.client.id && r.status==='Pending')
    return info('Pending reviews · '+reviews.length,shortlist(reviews.map(r=>r.finding))||'No pending items are listed here.','Client review queue · all periods','reviews')
  }
  const checklistRequest=/^(?:(?:show|create|prepare|export|download) (?:a |the )?)?(?:gst |invoice )?(?:review|exception|exceptions) checklist[?!. ]*$/.test(q)
  const draft = /(?:send|write|draft|prepare|compose|create|generate).*(?:mail|reminder)|follow[- ]?up|draft|email|remind|request documents|மின்னஞ்சல்/.test(q)
  const run=readRun(c)
  const {direct,idQuery}=lookup(q,run?.rows??[],run?.runId?.startsWith('csv-'))
  const draftCurrent = /^(?:draft (?:an? )?(?:invoice )?(?:follow[- ]?up|email|reminder)(?: for (?:this|it|this invoice))?)[.!? ]*$/.test(q) && !!previousInvoice && !direct.length
  const invoiceDraft = draft && (draftCurrent || idQuery || direct.length>0 || /\binvoice\b/.test(q))
  if (!checklistRequest && !invoiceDraft && (draft || /\b(?:docs?|documents?|files?|uploads?|checklist|parsed)\b|ஆவண|கோப்பு/.test(q))) {
    const docs=c.documents.filter(d=>d.clientId===c.client.id && (d.period===c.fy || d.period===c.period))
    const source='Document Hub · FY '+c.fy+' and selected month'
    const missing=c.checklist.filter(k=>!docs.some(d=>d.category===k && ['Received','Parsed'].includes(d.status)))
    if (draft) {
      if(request?.description?.startsWith('Verify delivery of ')){
        const requested=request.description.slice('Verify delivery of '.length).split('. Check correspondence')[0].split(', ')
        const items=missing.filter(item=>requested.includes(item))
        if(!items.length)return info('Verify the tracked request','No outstanding categories matched the tracked list. Verify coverage before closing it.',mailSource,'documents')
        return info('Draft for review · unsent','Dear '+c.client.name+',\n\nPlease confirm the status of these items for '+scopeName+' against our agreed date of '+request.dueDate+'.\n\n'+items.map(item=>'• '+item).join('\n')+'\n\nIf already shared, please confirm the upload reference. Otherwise please confirm the expected delivery date.\n\nRegards,\nCA360 engagement team',mailSource,'documents')
      }
      if (!docs.length) return info('Check the checklist first','No document entries are loaded for this selection. Confirm the required documents in Document Hub before drafting a request.',source,'documents')
      if (!missing.length) return info('No follow-up needed','Each checklist category has a received or parsed entry. Check monthly coverage separately.',source,'documents')
      return info('Draft for review · unsent','Dear '+c.client.name+',\n\nPlease confirm the status of these items for FY '+c.fy+' and share any outstanding records through our agreed secure channel.\n\n'+missing.map(m=>'• '+m).join('\n')+'\n\nThank you,\nCA360 engagement team',source,'documents')
    }
    if (!docs.length) return info('No document entries loaded','Confirm the client and year in Document Hub. An empty list does not prove that the client missed an upload.',source,'documents')
    const pending = missing.length ? 'Check these categories for missing or unprocessed files: '+missing.join(', ')+'.' : 'All checklist categories have a received or parsed entry.'
    return {...info('Document checklist', pending+' FY entries do not establish monthly coverage.\n\n'+shortlist(docs.map(d=>d.fileName+' · '+d.status)),source,'documents'),hints:['Draft a follow-up','Show open tasks']}
  }
  const follow=draftCurrent || !!previousInvoice && /^(?:show (?:me )?(?:the )?(?:source|evidence|details)|why|what (?:next|should i do(?: next)?)|explain (?:it|that|this)|source|evidence|enna pannanum|அடுத்து என்ன)[?.! ]*$/.test(q)
  const gst = checklistRequest || direct.length || idQuery || follow || /\b(?:invoices?|gst|gstr[- ]?2b|2b|books?|purchase register|recon\w*|mismatc\w*|match(?:es|ed)?|miss(?:ing|ed)|duplicates?|invalid|exceptions?|attention|variance|gap|difference|discrepanc\w*|totals?|summari[sz]e|summary|evidence|supplier|taxable|vithiyasam)\b|கணக்கு|வேறுபாடு|வித்தியாசம்|விடுபட்ட|விடுபாடு|பொருந்த|இன்வாய்ஸ்|தொகை|சுருக்கம்/.test(q)
  if (!gst) return {...info('Which record should I check?', 'Try an invoice ID, “Summarise GST”, “Which documents are missing?” or “Show open tasks”. I can only answer from this workspace.'),general:true}
  const scope = c.client.name+' · '+c.period
  if (!run) {
    if (c.issue==='loading') return info('Loading the selected run','Please retry when the records finish loading.',scope,'gst')
    if (c.issue==='failed') return info('Could not load the saved run','Retry the workspace connection. I cannot tell whether a run exists.',scope,'gst')
    if (c.issue==='invalid' || c.result) return info('Evidence could not be verified','The saved run is incomplete or does not match this selection. Open GST Reconciliation and check the run before relying on its figures.',scope,'gst')
    return info('No reconciliation for this month','Select a month with a saved run, or load both registers in GST Reconciliation and run the comparison.',scope,'gst')
  }
  const src = 'GST · '+c.period+' · '+(run.runId||'Browser calculation')
  if (checklistRequest) {
    const pending=run.rows.filter(r=>r.status!=='MATCHED')
    if (!pending.length) return info('No flagged rows listed','Check the reconciliation coverage before closing the review.',src,'gst')
    const items=pending.map((r,index)=>{
      const next=r.status==='VALUE_MISMATCH'?'Compare the original invoice and adjustments with both values.'
        :r.status==='MISSING_IN_2B'?'Verify supplier, invoice number and period against the supplied GSTR-2B.'
        :r.status==='MISSING_IN_BOOKS'?'Verify the posting period and purchase register.'
        :'Inspect the original rows and resolve any ambiguity before using the amount.'
      return ['[ ] '+(index+1)+'. '+line(r),r.supplier && 'Supplier · '+r.supplier,
        r.id && 'Finding · '+r.id, r.refs.join(' / ')||'Source rows unavailable. Verify manually.',next,
        'Reviewer / date / notes ____________________'].filter(Boolean).join('\n')
    })
    return {title:'GST review checklist · '+items.length+' flagged rows',area:'gst',source:src,
      text:[c.client.name+' · '+periodLabel(c.period),'Taxable value gap (books minus GSTR-2B) · '+formatInr(run.variance),
        'For internal review only. No approval or filing has been recorded.',...items].join('\n\n'),
      checklistExport:true,hints:['Which invoices need attention?','Summarise GST']}
  }
  const selected=follow ? run.rows.filter(r=>r.invoice===previousInvoice) : direct
  if (selected.length===1) {
    const row=selected[0]
    const requested=Array.from(q.matchAll(/\binv(?:oice)?\s*(?:#|no\.?|number)?\s*[- ]?\s*(\d+)\b/g),m=>'inv'+m[1])
    if (!follow && requested.some(id=>id!==key(row.invoice) && id!=='inv'+key(row.invoice))) return info('Some invoices could not be matched','Ask about one invoice at a time and check the current client and month.',src,'gst')
    if (invoiceDraft) {
      const existing=explain(row,src)
      const books=formatInr(row.books),twoB=formatInr(row.twoB)
      let detail=''
      if (row.status==='VALUE_MISMATCH' && books!==twoB && ![books,twoB].includes('Unavailable'))
        detail='The purchase register shows a taxable value of '+books+' and the supplied GSTR-2B shows '+twoB+'.'
      if (row.status==='MISSING_IN_2B' && books!=='Unavailable')
        detail='The purchase register shows a taxable value of '+books+'. We could not find a matching entry in the supplied GSTR-2B.'
      if (row.status==='MISSING_IN_BOOKS' && twoB!=='Unavailable')
        detail='The supplied GSTR-2B shows a taxable value of '+twoB+'. We could not find a matching purchase register entry.'
      if (!detail || !row.refs.length || /[\r\n]/.test(row.invoice+c.client.name))
        return info('Check the invoice first','A follow-up needs a confirmed discrepancy with a supported amount and a source row.',existing.source,'gst')
      return {...existing,reviewDraft:true,title:'Draft for CA review · unsent',
        text:'Subject: Please confirm invoice '+row.invoice+' for '+periodLabel(c.period)+'\n\nDear '+c.client.name+' team,\n\nCould you confirm the invoice number, date and taxable value for '+row.invoice+'? '+detail+'\n\nPlease share the invoice and any relevant adjustments through our agreed secure channel so we can check the difference.\n\nThank you,\nCA360 engagement team',
        hints:['Show evidence','Summarise GST']}
    }
    if (follow && /source|evidence|details/.test(q)) return {
      ...explain(row,src), title:'Evidence for '+row.invoice,
      text:[row.supplier && 'Supplier · '+row.supplier, ...row.refs, row.id && 'Finding · '+row.id,
        row.status==='MISSING_IN_2B' && 'GSTR-2B has no matching entry in this run.',
        row.status==='MISSING_IN_BOOKS' && 'The purchase register has no matching entry in this run.',
        !row.refs.length && 'Source rows are unavailable. Open the reconciliation to inspect the record.'].filter(Boolean).join('\n')}
    return explain(row,src)
  }
  if (selected.length>1) return info('Multiple records match',shortlist(selected.map(r=>line(r)+' · '+r.supplier+' · '+r.refs.join(' / ')))+'\nCheck the supplier and source rows before choosing a record.',src,'gst')
  if (idQuery || follow) return info('Invoice not found in this run','Check the invoice ID, client and period. I cannot infer whether it is missing from either register.',src,'gst')
  if (invoiceDraft) return info('Which invoice?', 'Choose one invoice from the selected run to draft a follow-up.',src,'gst')
  const open=run.rows.filter(r=>r.status!=='MATCHED')
  const totals = 'Purchase register '+formatInr(run.books)+' · GSTR-2B '+formatInr(run.twoB)+'\nBooks minus GSTR-2B '+formatInr(run.variance)+' in taxable value.'+gapExplanation(open,run.variance)
  const header = run.matched+' matched · '+run.mismatched+' mismatched · '+run.missingIn2B+' missing in GSTR-2B · '+run.missingInBooks+' missing in books · '+run.duplicates+' duplicate rows'
  const filter = /duplicate|repeated/.test(q) ? /DUPLICATE|AMBIGUOUS/ : /invalid/.test(q) ? /INVALID/ :
    /miss(?:ing|ed)|விடுபட்ட/.test(q) ? /in (?:the )?(?:purchase register|books)/.test(q)? /^MISSING_IN_BOOKS$/ : /(?:2b|2-b)/.test(q)? /^MISSING_IN_2B$/ : /^MISSING/ :
    /mismatch|பொருந்தாத/.test(q) ? /^VALUE_MISMATCH$/ : /\bmatched invoices?\b/.test(q) ? /^MATCHED$/ : null
  const rows=filter?run.rows.filter(r=>filter.test(r.status)):open
  const hints=rows.slice(0,3).map(r=>'Explain '+r.invoice)
  const detail=shortlist(rows.map(line)) || (filter?'No rows in this run match that filter.':'No review rows in this run.')
  return {...info(filter?'Filtered invoices · '+rows.length:'GST reconciliation · '+run.exceptions+(run.runId?' unique exceptions':' flagged rows'),
      (filter ? '' : totals+'\n'+header+'\n\n')+detail,src,'gst'),hints}
}
