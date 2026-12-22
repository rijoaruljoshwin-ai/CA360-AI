import {useEffect,useState,useRef} from 'react'
import {Link} from 'react-router-dom'
import {ArrowRight,CheckCircle2,Download,FileSpreadsheet,RotateCcw,Play,Search,Upload} from 'lucide-react'
import {useStore,draftKey} from '@/store/useStore'
import {toBackendPeriod,mapReconFromBackend} from '@/lib/backendSync'
import {TAX_PERIODS,FINANCIAL_YEARS} from '@/types'
import {readReview} from '@/lib/reviewData'
import {formatInr as inr} from '@/components/gst/formatInr'
import {getStatusMeta} from '@/components/gst/findingStatus'
import practiceBooks from '../practice/Practice-Books.csv?raw'
import practiceTwo from '../practice/Practice-2B.csv?raw'
import Papa from 'papaparse'
import {downloadCsv} from '@/lib/service'
import {samplePurchaseCsv,sampleGstr2bCsv} from '@/lib/recon'
import CaseDesk from './CaseDesk'
import './csv.css'

type Side='books'|'two'
type Input={name:string,text:string}
type Check={count:number,total:string,duplicates:number,method:string,columns:string[],sample:string}
type FileState={file?:Input,check?:Check,pending?:boolean,error?:string,name?:string}
type Line=[number,string,string,string]
type Row={invoice_no:string,supplier:string,supplier_id:string,finding_id:string|null,books_rows:number[],gstr2b_rows:number[],books_file:string,gstr2b_file:string,lines?:Line[],lines2b?:Line[],exact_amounts?:{books_value:string|null,gstr2b_value:string|null,difference:string|null},status:string}
type Raw=Record<string,unknown>&{run_id:string,rows:Row[],sources?:string[],method?:string}
type Saved={revision:number,reconciliation:Raw|null,versions:{id:string,created:string,files:string[]}[],reused?:boolean}
const sides:Side[]=['books','two']
const labels={books:'Purchase register',two:'GSTR-2B'}
const demo={books:samplePurchaseCsv,two:sampleGstr2bCsv}
const filenames={books:'Purchase-Register.csv',two:'GSTR-2B.csv'}
const blank=():Record<Side,FileState>=>({books:{},two:{}})
async function api<T>(body:object):Promise<T>{
 const response=await fetch('/api/local-csv',{method:'POST',body:JSON.stringify(body),headers:{'Content-Type':'application/json'}})
 const data=await response.json()
 if(!response.ok)throw Error(data.detail||'Unable to process the CSV pair. Check both files and the local server.')
 return data
}
export default function CsvDesk(){
 const s=useStore()
 const period=toBackendPeriod(s.taxMonth,s.financialYear)
 return <Workspace key={s.selectedClientId+'|'+period} client={s.selectedClientId} period={period}/>
}
function Workspace({client,period}:{client:string,period:string}){
 const s=useStore()
 const [files,stage]=useState(blank)
 const [saved,update]=useState<Saved|null>(null)
 const [message,notify]=useState(''),[error,fail]=useState(''),[busy,wait]=useState(true)
 const [approved,confirm]=useState(false)
 const epoch=useRef({books:0,two:0,request:0})
 const scope={client,period}
 const ready=files.books.check&&files.two.check
 const incompatible=ready&&files.books.check?.method!==files.two.check?.method
 const staged=sides.some(k=>files[k].name)
 const equal=ready&&files.books.file?.text===files.two.file?.text
 function reset(){epoch.current.books++;epoch.current.two++;stage(blank());confirm(false);fail('');notify('')}
 async function load(action:'read'|'select'|'run',id?:string){
  const ticket=++epoch.current.request
  wait(true);fail('');notify('')
  try{
   const res=await api<Saved>({...scope,action,id,revision:saved?.revision,...(action==='run'?{books:files.books.file,two:files.two.file}:{})})
   if(ticket!==epoch.current.request)return
   const rec=res.reconciliation
   if(rec){
    const valid=readReview(rec,client,period)
    const result=mapReconFromBackend(rec)
    result.reviewData=valid
    useStore.getState().setReconResult(draftKey(client,period),result)
   }else useStore.getState().resetRecon(draftKey(client,period))
   update(res)
   if(action==='run'){reset();notify(res.reused?'Same files and rows. Reopened the existing run and its history.':'Comparison saved. Review the source rows below.')}
   if(action==='select')notify('Selected comparison is now active in Ask CA360.')
  }catch(e){if(ticket===epoch.current.request)fail(e instanceof Error?e.message:'Check your local preview.')}
  finally{if(ticket===epoch.current.request)wait(false)}
 }
 useEffect(()=>{void load('read');return()=>{epoch.current.request++;epoch.current.books++;epoch.current.two++}},[])
 async function check(side:Side,file:File|Input){
  const ticket=++epoch.current[side]
  function put(v:FileState){if(ticket===epoch.current[side])stage(old=>({...old,[side]:v}))}
  confirm(false);fail('');notify('');put({name:file.name,pending:true})
  try{
   if(!/\.csv$/i.test(file.name))throw Error('Choose a .csv file.')
   if(file instanceof File&&file.size>2097152)throw Error('Choose a file of 2 MiB or less.')
   let value:string
   try{value=file instanceof File?new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer()):file.text}
   catch{throw Error('Cannot read this file. Save it as UTF-8 CSV and retry.')}
   const input={text:value,name:file.name}
   const summary=await api<Check>({...scope,action:'check',side,[side]:input})
   put({file:input,check:summary,name:file.name})
  }catch(e){put({name:file.name,error:e instanceof Error?e.message:'Cannot read this file.'})}
 }
 const rec=saved?.reconciliation
 return <section className="csv-desk">
 <div className="cr-head"><div><h1>GST Reconciliation</h1><p>Compare invoice-level taxable values using synthetic data only.</p></div>
 <Link to="/app/assistant" className="btn-secondary">Ask CA360 <ArrowRight size={15}/></Link></div>
 <div className="card cr-card">
 <div className="cr-scope">
 <label>Client<select className="input" value={client} onChange={e=>s.setClient(e.target.value)} disabled={busy} aria-label="Client">{s.clients.filter(c=>c.status!=='Archived').map(c=><option key={c.id} value={c.id}>{c.name} · {c.id}</option>)}</select></label>
 <label>Financial year<select className="input" aria-label="Financial year" value={s.financialYear} onChange={e=>s.setYear(e.target.value)} disabled={busy}>{FINANCIAL_YEARS.map(y=><option key={y}>{y}</option>)}</select></label>
 <label>Tax period<select className="input" aria-label="Tax period" value={s.taxMonth} onChange={e=>s.setTaxMonth(e.target.value)} disabled={busy}>{TAX_PERIODS.map(m=><option key={m}>{m}</option>)}</select></label>
 </div>
 <div className="cr-pair">{sides.map(k=>{
  const f=files[k],v=f.check
  return <div key={k} className={'cr-file '+(v?'ok':f.error?'bad':'')}>
  <div className="cr-between"><strong>{labels[k]}</strong>
  <button className="cr-link" onClick={()=>downloadCsv(filenames[k],demo[k])} aria-label={'Download '+labels[k]+' example'}><Download size={14}/>Example</button></div>
  <label data-register-import="" className="cr-picker"><Upload size={16}/><span>{f.name||'Choose CSV'}</span>
  <input type="file" aria-label={labels[k]+' CSV'} accept=".csv,text/csv" disabled={busy} onChange={e=>{const x=e.target.files?.[0];e.target.value='';if(x)void check(k,x)}}/></label>
  {f.pending&&<p role="status">Checking rows…</p>}
  {f.error&&<p role="alert">{f.error}</p>}
  {v&&<><p className="cr-total"><CheckCircle2 size={16}/>{v.count} rows · {inr(v.total)}</p>
  <p>{v.method} + invoice ID · First invoice {v.sample}</p><details className="cr-guide"><summary>Recognised columns</summary><p>{v.columns.join(" · ")}</p></details>
  {!!v.duplicates&&<p className="cr-note">{v.duplicates} repeated supplier and invoice combinations to check.</p>}</>}
  {!f.name&&<p>UTF-8 · up to 2 MiB and 2,500 rows</p>}
  </div>
 })}</div>
 <details className="cr-guide"><summary>CSV format and matching rules</summary>
 <p>Use one header row. Include Invoice ID, Supplier, Supplier ID (or Supplier GSTIN) and Taxable Value. Supplier name or ID may be omitted if the other is present. Include IDs in both files to match by ID. With names alone, verify the supplier manually. IDs are matching keys only.</p>
 <p>Use comma, semicolon or tab separators. Quote grouped amounts such as “1,25,000.50” with standard double quotes. Use non-negative values with up to two decimals. Blank amounts stop the import. Optional Client ID and Period columns must equal {client} and {period}.</p>
 <p>Invoice case and outer spaces are ignored. Punctuation and leading zeros are significant. Each file should have one row per invoice and supplier. Repeated keys are held for review. Totals include every valid input row.</p></details>
 {incompatible&&<p role="alert">Include supplier IDs in both files or omit them from both.</p>}
 {equal&&<p className="cr-note">The two files have identical contents. Check you selected the intended pair.</p>}
 {ready&&!incompatible&&<label className="cr-confirm"><input type="checkbox" checked={approved} disabled={busy} onChange={e=>confirm(e.target.checked)}/> Both files contain synthetic records for {client}, {period}. Save the comparison locally.</label>}
 <div className="cr-actions">
 <button className="btn-primary" disabled={busy||!ready||!approved||!!incompatible||!saved} onClick={()=>void load('run')}><Play size={15}/>{busy?'Working…':'Run Reconciliation'}</button>
 <button className="btn-secondary" disabled={busy} onClick={()=>{for(const k of sides)void check(k,{name:filenames[k],text:demo[k]})}}><FileSpreadsheet size={15}/>Load Sample Data</button>
 {client==='c1'&&period==='2026-11'&&<button className="btn-secondary" disabled={busy} onClick={()=>{void check('books',{name:'Practice-Books.csv',text:practiceBooks});void check('two',{name:'Practice-2B.csv',text:practiceTwo})}}>Load practice pair</button>}
 <button className="btn-secondary" disabled={busy||!staged} onClick={reset}><RotateCcw size={14}/>Reset inputs</button>
 </div>
 {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
 </div>
 <div className="cr-history">
 <label>Saved comparisons<select className="input" aria-label="Saved comparisons" disabled={busy||staged||!rec} value={rec?.run_id||''} onChange={e=>void load('select',e.target.value)}>
 {!rec&&<option value="">No saved run</option>}
 {saved?.versions.map(v=><option key={v.id} value={v.id}>{v.created?new Date(v.created).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})+' IST'+' · ':''}{v.files.join(' / ')} · {v.id.slice(-6)}</option>)}
 </select></label><button className="btn-secondary" disabled={busy} onClick={()=>void load('read')}>Reload saved run</button>
 </div>
 {staged&&<p className="cr-note">New inputs are pending. The saved comparison stays active until a successful run. Reset inputs to view it.</p>}
 {!staged&&!busy&&rec&&<Results key={rec.run_id} rec={rec} client={client} period={period}/>}
 </section>
}

function Results({rec,client,period}:{rec:Raw,client:string,period:string}){
 const v=readReview(rec,client,period)
 const [q,search]=useState(''),[filter,show]=useState(''),[page,go]=useState(0)
 const [target,jump]=useState<{id:string}>()
 const [selected,inspect]=useState<number|null>(null)
 const findings=new Map(v.findings.map(f=>[f.id,f]))
 const rows=rec.rows.map((r,i)=>{
  const f=findings.get(r.finding_id||'')
  const code=f?.status||'MATCHED'
  const amounts=r.exact_amounts
  return {r,i,f,code,label:getStatusMeta(code).label,a:f?f.booksValue:amounts?.books_value,b:f?f.twoBValue:amounts?.gstr2b_value,d:f?f.difference:amounts?.difference}
 })
 const current=selected===null?null:rows[selected]
 const visible=rows.filter(x=>(!filter||filter==='open'&&x.f||x.code===filter)&&[x.r.invoice_no,x.r.supplier,x.r.supplier_id].join(' ').toLowerCase().includes(q.toLowerCase().trim()))
 const pages=Math.max(1,Math.ceil(visible.length/30))
 function download(){
  const table=[['Client','Period','Run','Invoice','Supplier','Supplier ID','Books INR','GSTR-2B INR','Difference INR','Status','Books file','Books rows','2B file','2B rows','Finding','Explanation'],
    ...visible.map(({r,f,label,a,b,d})=>[client,period,rec.run_id,r.invoice_no,r.supplier,r.supplier_id,a??'',b??'',d??'',label,r.books_file||'',(r.books_rows||[]).join(' / '),r.gstr2b_file||'',(r.gstr2b_rows||[]).join(' / '),f?.id||'',f?.explanation||''])]
  downloadCsv('CA360-'+client+'-'+period+'-'+rec.run_id+'.csv',Papa.unparse(table,{escapeFormulae:/^(?!-\d+\.\d{2}$)\s*[=+@\-\t\r]/}))
 }
 return <section aria-label="Reconciliation review">
 <div className="cr-between"><h2>Reconciliation review</h2><small>{rec.sources?'Calculated from CSV':'Original sample'} · {rec.run_id}</small></div>
 <div className="cr-metrics">{[['Purchase register',v.books],['GSTR-2B',v.twoB],['Taxable value gap',v.variance]].map(([name,val])=><div key={name}><span>{name}</span><strong>{inr(val)}</strong></div>)}</div>
 <div className="card cr-card">
 <div className="cr-stats">{[['Matched',v.matched],['Mismatches',v.mismatched],['Missing in 2B',v.missingIn2B],['Missing in books',v.missingInBooks],['Duplicate rows',v.duplicates],['Unique exceptions',v.exceptions]].map(([name,val])=><div key={name}><strong>{val}</strong> {name}</div>)}</div>
 <p>{rec.method&&'Matched by '+rec.method.toLowerCase()+' and invoice ID. '}Gap = books minus GSTR-2B. This comparison cannot establish tax payable or credit eligibility.</p>
 {v.duplicates>0&&<p className="cr-note">Totals include repeated rows. Duplicate groups show source sums with no assigned difference. Check the individual lines.</p>}
 {rec.method==='Supplier name'&&<p className="cr-note">Name-only matching can combine unrelated suppliers. Verify identities before review.</p>}
 <div className="cr-filters"><label><Search size={16}/><input aria-label="Find invoice or supplier" placeholder="Invoice or supplier" value={q} onChange={e=>{search(e.target.value);go(0);inspect(null)}}/></label>
 <select className="input" aria-label="Filter by status" value={filter} onChange={e=>{show(e.target.value);go(0);inspect(null)}}><option value="">All records ({rows.length})</option><option value="open">Exceptions ({v.exceptions})</option>
 {[...new Set(rows.map(x=>x.code))].map(code=><option value={code} key={code}>{getStatusMeta(code).label}</option>)}</select>
 <button className="btn-secondary" onClick={download} disabled={!visible.length}><Download size={15}/>Export {filter||q?'filtered':'results'}</button></div>
 <div className="cr-scroll"><table aria-label="All invoice records"><thead><tr>{['Invoice','Supplier','Books','GSTR-2B','Difference','Status','Evidence'].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>
 {visible.slice(page*30,page*30+30).map(({r,i,a,b,d,label,f})=><tr key={i} aria-selected={i===selected}>
 <td>{r.invoice_no}</td><td>{r.supplier}<small>{r.supplier_id}</small></td>
 <td>{inr(a)}</td><td>{inr(b)}</td><td>{d==null?'—':inr(d)}</td>
 <td><span className={f?'cr-alert':'cr-pass'}>{label}</span></td><td><button aria-label={'Review '+r.invoice_no+' '+(r.supplier_id||r.supplier)} className="cr-link" onClick={()=>{inspect(i);requestAnimationFrame(()=>document.getElementById('cr-evidence')?.focus())}}>Inspect <ArrowRight size={14}/></button></td></tr>)}
 </tbody></table></div>
 <div className="cr-between"><span role="status">{visible.length} of {rows.length} records · {pages?'Page '+(page+1)+' of '+pages:'No matching invoices'}</span>
 {pages>1&&<div><button className="btn-secondary" disabled={!page} onClick={()=>{go(page-1);inspect(null)}}>Previous</button> <button className="btn-secondary" disabled={page+1>=pages} onClick={()=>{go(page+1);inspect(null)}}>Next</button></div>}</div>
 {current&&<div id="cr-evidence" tabIndex={-1}><h3>{current.r.invoice_no} · {current.label}</h3> {current.f&&['MISSING_IN_2B','MISSING_IN_BOOKS','VALUE_MISMATCH'].includes(current.code)&&<button className="cr-link" onClick={()=>jump({id:current.f!.id})}>Open invoice follow-up <ArrowRight size={14}/></button>}<p>{current.f?.explanation||'Taxable values agree.'} {current.f?.recommendedAction}</p>
 <div className="cr-pair">{sides.map(k=>{
 const r=current.r,left=k==='books',lines=left?r.lines:r.lines2b,refs=left?r.books_rows:r.gstr2b_rows
 return <div key={k}><strong>{labels[k]}</strong><p>{left?r.books_file:r.gstr2b_file}</p>
 {lines?.length?lines.map(([n,id,name,val])=><p key={n}>Row {n} · {id} · {name} · {inr(val)}</p>):<p>{refs?.length?'Rows '+refs.join(', '):'No linked row'}</p>}</div>})}</div></div>}
 </div>
 <CaseDesk run={v} target={target} client={useStore.getState().clients.find(x=>x.id===client)?.name||client}/>
 </section>
}
