import CaseDesk from './CaseDesk'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Download, RefreshCw, ArrowRight, ArrowUp, Check, Copy, FileText, ListChecks, Plus, Scale, Sparkles, Table2 } from 'lucide-react'
import { useStore, draftKey, engagementChecklist } from '@/store/useStore'
import { mapReconFromBackend, toBackendPeriod } from '@/lib/backendSync'
import { apiCall } from '@/lib/service'
import { readReview } from '@/lib/reviewData'
import { ask, looksSensitive, overview, type Answer, type Context } from '@/lib/workspaceAssistant'
import { TAX_PERIODS, FINANCIAL_YEARS, type ReconResult } from '@/types'
import './localAssistant.css'

const links = {gst:'GST Reconciliation',documents:'Document Hub',tasks:'Tasks',reviews:'Review Queue',regulatory:'Regulatory Updates',audit:'Audit & Verification'}
const prompts = [
  ['Which invoices need attention?',ListChecks],
  ['Explain the GST difference',Scale],
  ['Which documents are missing?',FileText],
  ['Show open tasks',Table2],
] as const
type Load = Pick<Context,'issue'|'result'>
type Exchange = {q:string, reply:Answer}
const localModelPreview=window.location.origin==='http://127.0.0.1:43168'
const MODEL_SOURCE='Qwen2.5 · local model'


const statusText = {
  checking: 'Checking local chat…',
  offline: 'Ollama is stopped or missing. Run the Windows launcher for general chat.',
  missing: 'Ollama is running. The Qwen model still needs to download.',
  invalid: 'Unexpected response on local port 11434. Check Ollama.',
  unreachable: 'Ollama did not respond. Check the service and retry.',
  lost: 'Preview disconnected. Restart the launcher and refresh this tab.',
  installing: 'Setting up Ollama. Check PowerShell for progress.',
  downloading: 'Downloading Qwen. You can use the workspace now.',
  testing: 'Testing a local Qwen reply. The first answer can take a minute.',
  failed: 'Qwen did not finish the test. See the PowerShell message.',
  detected: 'Qwen detected. Try a general question to test it.',
  verified: 'Qwen replied successfully on this computer.',
}
type Mode = keyof typeof statusText
function ChatStatus({revision}:{revision:number}) {
  const [mode,setMode]=useState<Mode>('checking')
  const [tick,setTick]=useState(0)
  useEffect(()=>{
    const controller=new AbortController()
    const timeout=window.setTimeout(()=>controller.abort(),5000)
    let active=true
    let next=0
    async function check(){
      let state:Mode='lost'
      try {
        const response=await fetch('/api/local-status',{signal:controller.signal,cache:'no-store'})
        const data=await response.json()
        if(response.ok && data.app==='ca360-csv-v5'){
          if(['installing','downloading','testing'].includes(data.setup)) state=data.setup
          else if(data.model==='detected') state=data.verified?'verified':data.setup==='failed'?'failed':'detected'
          else if(['offline','missing','invalid','unreachable'].includes(data.model)) state=data.model
        }
      } catch { /* Keep the workspace usable when the bridge is down. */ }
      finally {window.clearTimeout(timeout)}
      if(active){
        setMode(state)
        next=window.setTimeout(()=>setTick(n=>n+1),['installing','downloading','testing'].includes(state)?3500:30000)
      }
    }
    void check()
    return ()=>{active=false;controller.abort();window.clearTimeout(timeout);window.clearTimeout(next)}
  },[tick,revision])
  return <div className="ca-health" data-mode={mode}>
    <span className="ca-state" aria-hidden="true"/>
    <span role="status"><b>General chat</b> · {statusText[mode]}</span>
    <button onClick={()=>{setMode('checking');setTick(n=>n+1)}} disabled={mode==='checking'}>
      <RefreshCw size={13}/>Recheck</button>
  </div>
}

export default function LocalAssistant() {
  const s=useStore()
  const period=toBackendPeriod(s.taxMonth,s.financialYear)
  const scope=JSON.stringify([s.selectedClientId,period,s.backendOnline])
  return <SelectedWorkspace key={scope} period={period} />
}

function SelectedWorkspace({period}:{period:string}) {
  const s=useStore()
  const id=s.selectedClientId
  const online=s.backendOnline
  const client=s.clients.find(c=>c.id===id)
  const [attempt,setAttempt]=useState(0)
  const [saved,setSaved]=useState<Load>({result:null,issue:'loading'})
  useEffect(()=>{
    if (!online) return
    let active=true
    const controller=new AbortController()
    const timeout=window.setTimeout(()=>controller.abort(),12000)
    const params=new URLSearchParams({client_id:id,period})
    setSaved({result:null,issue:'loading'})
    void apiCall<{reconciliation:Record<string,unknown>|null}>('/api/reconciliation/latest?'+params,{signal:controller.signal})
      .then(data=>{
        if (!active) return
        if (!data || !('reconciliation' in data)) {setSaved({result:null,issue:'invalid'});return}
        if (data.reconciliation===null) {setSaved({result:null});return}
        try {
          const verified=readReview(data.reconciliation,id,period)
          const mapped=mapReconFromBackend(data.reconciliation)
          if (mapped.runId!==verified.runId) throw Error('Run mismatch')
          setSaved({result:{...mapped,reviewData:verified}})
        } catch { setSaved({result:null,issue:'invalid'}) }
      }).catch(()=>{ if (active) setSaved({result:null,issue:'failed'}) })
      .finally(()=>window.clearTimeout(timeout))
    return ()=>{active=false;window.clearTimeout(timeout);controller.abort()}
  },[online,id,period,attempt])
  const local:ReconResult|undefined=s.reconResults[draftKey(id,period)]
  const loaded:Load=online?saved:{result:local??null}
  const identity=loaded.issue || loaded.result?.runId || loaded.result?.ranAt || 'empty'
  const context=useMemo(()=>client ? {client,period,fy:s.financialYear,result:loaded.result,issue:loaded.issue,checklist:engagementChecklist,
    otherClients:s.clients.filter(x=>x.id!==id).map(x=>x.name),documents:s.documents,tasks:s.tasks,reviews:s.reviews} : null,[client,id,period,s.financialYear,loaded.result,loaded.issue,s.clients,s.documents,s.tasks,s.reviews])
  return <section className="ca-ask" aria-label="Ask CA360">
    <header className="ca-head">
      <div className="ca-brand"><span className="ca-mark"><Sparkles size={22}/></span>
      <div><h1>Ask CA360</h1><p>{localModelPreview?'Workspace evidence and local chat':'Local workspace assistant'}</p></div></div>
      <div className="ca-pickers">
        <label>Client<select aria-label="Assistant client" value={id} onChange={e=>s.setClient(e.target.value)}>
          {s.clients.filter(c=>c.status!=='Archived'||c.id===id).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
        </select></label>
        <label>Month<select aria-label="Assistant month" value={s.taxMonth} onChange={e=>s.setTaxMonth(e.target.value)}>
          {TAX_PERIODS.map(p=><option key={p}>{p}</option>)}
        </select></label>
        <label>FY<select aria-label="Assistant year" value={s.financialYear} onChange={e=>s.setYear(e.target.value)}>
          {FINANCIAL_YEARS.map(y=><option key={y}>{y}</option>)}
        </select></label>
      </div>
    </header>
    {context?<Conversation key={identity} context={context} retry={()=>setAttempt(a=>a+1)}/>:<p role="alert">Select a client to start.</p>}
  </section>
}

function Conversation({context:c,retry}:{context:Context;retry:()=>void}) {
  const [turns,setTurns]=useState<Exchange[]>([])
  const [input,setInput]=useState('')
  const [busy,setBusy]=useState(false)
  const [revision,setRevision]=useState(0)
  const [waiting,setWaiting]=useState('')
  const pending=useRef<AbortController|null>(null)
  useEffect(()=>()=>pending.current?.abort(),[])
  const [notice,setNotice]=useState('')
  const [copied,setCopied]=useState<Answer|null>(null)
  const entry=useRef<HTMLInputElement>(null)
  const log=useRef<HTMLDivElement>(null)
  const last=turns[turns.length-1]?.reply
  const snapshot=useMemo(()=>overview(c),[c])
  useEffect(()=>{
    const box=log.current
    if (!box) return
    const start=box.lastElementChild?.querySelector('h3')
    if (start && !busy) {
      const offset=start.getBoundingClientRect().top-box.getBoundingClientRect().top
      box.scrollTop=Math.max(0,box.scrollTop+offset-12)
    } else box.scrollTop=box.scrollHeight
  },[turns,busy])
  async function submit(q:string) {
    const trimmed=q.trim()
    if (!trimmed || c.issue==='loading' || pending.current) return
    setNotice('')
    setInput('')
    entry.current?.focus()
    if (looksSensitive(trimmed)) {setNotice('That looks like a secret. It was cleared. Ask without keys or passwords.');return}
    const reply=ask(trimmed,c,last?.invoice)
    const shouldGenerate=localModelPreview && reply.general
    if (!shouldGenerate) {setTurns(old=>[...old.slice(-29),{q:trimmed,reply}]);return}
    const controller=new AbortController()
    pending.current=controller
    setWaiting(trimmed)
    setBusy(true)
    const history=turns.filter(t=>t.reply.source===MODEL_SOURCE).slice(-3)
        .flatMap(t=>[{role:'user',content:t.q.slice(0,700)},{role:'assistant',content:t.reply.text.slice(0,900)}])
    const failed=(message:string)=>setTurns(old=>[...old.slice(-29),{q:trimmed,reply:{
      title:'General chat needs attention',text:message+' Basic greetings and workspace questions still work. Try “Explain INV-003”.',
      source:'Connection status',hints:['Retry question','Summarise GST']}}])
    const timeout=window.setTimeout(()=>controller.abort(),120000)
    try {
      const response=await fetch('/api/local-conversation',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({messages:[...history,{role:'user',content:trimmed}]}),signal:controller.signal})
      const data=await response.json()
      if (pending.current!==controller) return
      if(!response.ok||typeof data.answer!=='string'||!data.answer.trim()){
        failed(response.status===503 && typeof data.error==='string'?data.error:'The local chat service rejected this request. Try a shorter question without personal details.')
      }else{
        setTurns(old=>[...old.slice(-29),{q:trimmed,reply:{title:'Ask CA360',text:data.answer,source:MODEL_SOURCE}}])
      }
    } catch {
      if(pending.current===controller) failed(controller.signal.aborted?'The model took too long.':'Check whether the preview is still running.')
    } finally {
      window.clearTimeout(timeout)
      if(pending.current===controller){pending.current=null;setBusy(false);setRevision(r=>r+1)}
    }

  }
  function saveReview(reply:Answer) {
    if (!reply.reviewDraft && !reply.checklistExport) return
    const content=reply.checklistExport?['CA360   |   SYNTHETIC DEMO',reply.title,reply.source,'',reply.text].join('\r\n'):['CA360   |   SYNTHETIC DEMO   |   UNSENT DRAFT',c.client.name+'   /   '+c.period,
      'Verify the source records and get CA approval before sharing.', '',reply.text,'',
      'Internal evidence reference (remove before sharing)',reply.source].join('\r\n')
    const link=document.createElement('a')
    link.href=URL.createObjectURL(new Blob(['\uFEFF',content],{type:'text/plain;charset=utf-8'}))
    link.download=reply.checklistExport?'CA360-checklist-'+c.period+'.txt':'CA360-review-'+c.period+'-'+(reply.invoice||'draft').replace(/[^a-zA-Z0-9-]/g,'_').slice(0,60)+'.txt'
    document.body.appendChild(link)
    link.click()
    link.remove()
    window.setTimeout(()=>URL.revokeObjectURL(link.href),3000)
  }
  async function copy(reply:Answer) {
    try {await navigator.clipboard.writeText(reply.text);setCopied(reply);setNotice('')}
    catch {setNotice('Clipboard access is unavailable. Select and copy the answer directly.')}
  }
  return <>{localModelPreview && c.result?.reviewData && <CaseDesk key={c.result.reviewData.runId} run={c.result.reviewData} client={c.client.name}/>}
  <div className="ca-grid">
    <div className="ca-chat">
      <div className="ca-bar"><strong>{c.client.name}</strong>
        <button onClick={()=>{pending.current?.abort();pending.current=null;setBusy(false);setInput('');setTurns([]);setCopied(null);setNotice('');entry.current?.focus()}}><Plus size={15}/>New chat</button></div>
      {localModelPreview&&<ChatStatus revision={revision}/>}
      <div className="ca-log" ref={log} role="log" aria-label="Conversation" aria-live="polite">
        {!turns.length && <div className="ca-empty">
          <h2>What would you like to check?</h2>
          <p>Greetings and invoice checks work without a model. Try “GST difference enna?”</p>
          <div className="ca-suggestions">{prompts.map(([q,Icon])=>
            <button key={q} disabled={busy||c.issue==='loading'} onClick={()=>submit(q)}><Icon size={18}/>{q}</button>)}</div>
        </div>}
        {turns.map(({q,reply:r},i)=><article key={i}>
          <p className="ca-q">{q}</p>
          <h3>{r.title}</h3><p className="ca-answer">{r.text}</p>
          <div className="ca-ref"><span>{r.source}</span>
            <button onClick={()=>void copy(r)} aria-label="Copy answer">{copied===r?<><Check size={14}/> Copied</>:<><Copy size={14}/> Copy</>}</button>
          </div>
          {r.checklistExport&&<button className="ca-save" onClick={()=>saveReview(r)}><Download size={14}/>Save checklist</button>}
          {r.reviewDraft&&<button className="ca-save" onClick={()=>saveReview(r)}><Download size={14}/>Save review draft</button>}
          {r.area&&<Link to={'/app/'+r.area}>{links[r.area]} <ArrowRight size={14}/></Link>}
        </article>)}
        {busy&&<p className="ca-q">{waiting}</p>}
      </div>
      <div className="ca-input">
        {last && <div className="ca-hints">{(last.hints?.length?last.hints:['Summarise GST','Which documents are missing?','Show open tasks']).map((hint,i)=>
          <button key={i} disabled={busy} onClick={()=>submit(hint==='Retry question'?turns[turns.length-1].q:hint)}>{hint}</button>)}</div>}
        {busy&&<p role="status">Waiting for Qwen… <button onClick={()=>{
          pending.current?.abort();pending.current=null;setBusy(false);setInput(value=>value||waiting);entry.current?.focus()
        }}>Stop waiting</button></p>}
        {notice && <p role="status">{notice}</p>}
        <form onSubmit={e=>{e.preventDefault();submit(input)}}>
          <input value={input} ref={entry} onChange={e=>setInput(e.target.value)} aria-label="Ask a question" placeholder="Ask about an invoice or start a conversation…" maxLength={700} autoComplete="off" />
          <button aria-label="Send message" type="submit" disabled={busy||c.issue==='loading'||!input.trim()}><ArrowUp size={20}/></button>
        </form>
        <p>Model replies can be wrong. Keep private records and keys out of chat.</p>
      </div>
    </div>
    <aside>
      <div className="ca-sub"><Table2 size={16}/> GST records <span>{c.period}</span></div>
      {snapshot ? <>
        <dl><dt>Purchase register</dt><dd>{snapshot.books}</dd><dt>GSTR-2B</dt><dd>{snapshot.twoB}</dd>
          <dt>Taxable value gap</dt><dd>{snapshot.variance}</dd></dl>
        {snapshot.ids.length>0&&<><h3>Inspect an invoice</h3>
          {snapshot.ids.map(name=><button key={name} disabled={busy} onClick={()=>submit('Explain '+name)}>{name}<ArrowRight size={15}/></button>)}</>}
      </>:<div role="status">{c.issue==='loading'?'Loading saved records…':c.issue==='failed'?'Could not load the saved run.':c.issue==='invalid'||c.result?'Review evidence is incomplete.':'No reconciliation for this month.'}
        {(c.issue==='failed'||c.issue==='invalid')&&<button onClick={retry}>Retry</button>}</div>}
      <Link to="/app/documents#mail">Client email &amp; reminders <ArrowRight size={15}/></Link>
      {snapshot&&<button disabled={busy} onClick={()=>submit("GST review checklist")}>GST review checklist<ListChecks size={15}/></button>}
      <Link to="/app/gst">Open reconciliation <ArrowRight size={14}/></Link>
    </aside>
  </div></>
}
