import {useState,useEffect,useRef} from 'react'
import type {ReviewData} from '@/lib/reviewData'
import {formatInr} from '@/components/gst/formatInr'
import {looksSensitive} from '@/lib/workspaceAssistant'
import './cases.css'

type Step={seq:number,action:string,detail:string,stamp:string}
type History=Record<string,Step[]>
const names:Record<string,string>={new:'Needs request',request:'Draft saved',reply:'Awaiting review',more:'More evidence needed',accept:'Response accepted',reject:'Response rejected',reopen:'Reopened'}
export default function CaseDesk({run,client,target}:{run:ReviewData,client:string,target?:{id:string}}){
 const panel=useRef<HTMLDetailsElement>(null)
 const findings=run.findings.filter(f=>['VALUE_MISMATCH','MISSING_IN_2B','MISSING_IN_BOOKS'].includes(f.status))
 const [selected,pick]=useState(0), [data,set]=useState<History|null>(null)
 const [error,warn]=useState(''), [busy,wait]=useState(false)
 const [ref,reference]=useState(''), [kind,choose]=useState('Invoice supplied')
 const [reviewer,code]=useState(''),[note,reason]=useState(''),[verified,confirm]=useState(false)
 const generation=useRef(0)
 const f=findings[selected], events=data?.[f?.id]||[], last=events[events.length-1],state=last?.action||'new'
 function reset(){reference('');choose('Invoice supplied');code('');reason('');confirm(false)}
 async function act(action:string,detail=''){
   const n=++generation.current
   wait(true);warn('')
   try {
     const response=await fetch('/api/local-cases',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({client:run.clientId,period:run.period,run:run.runId,finding:f.id,version:events.length,action,detail})})
     const next=await response.json()
     if(n!==generation.current)return
     if(!response.ok)throw Error(next.error||'Unable to save. Refresh the case.')
     set(next);reset()
   }catch(e){if(n===generation.current)warn(e instanceof Error?e.message:'Preview disconnected.')}
   finally{if(n===generation.current)wait(false)}
 }
 useEffect(()=>{if(findings.length)void act('read');return ()=>{generation.current++}},[run.runId])
 useEffect(()=>{
   if(!target||!panel.current)return
   const index=findings.findIndex(x=>x.id===target.id)
   if(index<0)return
   if(busy){warn('Wait for the current save, then open the follow-up again.');return}
   pick(index);reset();warn('')
   panel.current.open=true
   const frame=requestAnimationFrame(()=>panel.current?.querySelector<HTMLButtonElement>('button[aria-pressed=true]')?.focus())
   return ()=>cancelAnimationFrame(frame)
 },[target])
 if(!f)return null
 const source=[client,run.period,run.runId,f.id,f.invoice,'Source row '+(f.sourceRow??'unavailable')+' · '+(f.supplierId||f.supplierName||'Name match')].join(' · ')
 const amount='Purchase register '+(f.status==='MISSING_IN_BOOKS'?'No match':formatInr(f.booksValue))+' · GSTR-2B '+(f.status==='MISSING_IN_2B'?'No match':formatInr(f.twoBValue))+(f.status==='VALUE_MISMATCH'?' · Difference '+formatInr(f.difference):'')
 function exportFile(){
  const text=['CA360 | SYNTHETIC INVOICE HISTORY',source,amount,'Review outcome only. No ledger change, tax determination or email delivery.','',...events.map(e=>e.seq+'. '+names[e.action]+' · '+e.stamp+'\n'+e.detail)].join('\n\n')
  const a=document.createElement('a')
  a.href=URL.createObjectURL(new Blob(['\uFEFF',text],{type:'text/plain;charset=utf-8'}));a.download='CA360-'+run.clientId+'-'+run.period+'-'+f.id+'.txt';a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),3000)
 }
 const sign=/^CA-\d{2}$/.test(reviewer)&&note.trim().length>=8&&!looksSensitive(note)&&!note.includes('@')
 const decision=(action:string,label:string)=><button disabled={!sign} onClick={()=>act(action,reviewer+' · '+note.trim())}>{label}</button>
 return <details ref={panel} className="case-desk">
 <summary>Invoice follow-up <span>{findings.length} findings · {events.length?names[state]:'Open case desk'}</span></summary>
 <div className="cd-tools">
 {findings.map((x,i)=><button key={x.id} aria-pressed={selected===i} disabled={busy} onClick={()=>{pick(i);reset();warn('')}}>{x.invoice} · {data?names[data[x.id]?.slice(-1)[0]?.action||'new']:'Loading'}{(x.supplierId||x.supplierName)?' · '+(x.supplierId||x.supplierName):''}</button>)}
 <button disabled={busy} onClick={()=>act('read')}>Refresh history</button>
 </div>
 {error&&<p role="alert">{error}</p>}
 {data&&<div className="cd-cols"><section>
 <strong>{source}</strong><p>{amount}</p>
 <fieldset disabled={busy||!!error}>
 {['new','reject','reopen'].includes(state)&&<><p>Prepare a request for the invoice and any adjustments. This saves an unsent draft locally.</p><button onClick={()=>act('request')}>Prepare request</button></>}
 {['request','more'].includes(state)&&<>
 <label>Reply reference<input placeholder="MAIL-001" value={ref} maxLength={13} onChange={e=>{reference(e.target.value.toUpperCase());confirm(false)}}/></label>
 <label>Sample reply<select value={kind} onChange={e=>{choose(e.target.value);confirm(false)}}><option>Invoice supplied</option><option>Correction promised</option><option>Clarification requested</option></select></label>
 <label><input type="checkbox" checked={verified} onChange={e=>confirm(e.target.checked)}/> I checked the sample sender, period and invoice.</label>
 <button disabled={!verified||!/^MAIL-\d{3,8}$/.test(ref)} onClick={()=>act('reply',ref+' · '+kind)}>Log sample reply</button></>}
 {['reply','accept'].includes(state)&&<>
 <label>Reviewer code<input placeholder="CA-01" value={reviewer} maxLength={5} onChange={e=>code(e.target.value.toUpperCase())}/></label>
 <label>Reason · 8–80 characters<input value={note} maxLength={80} onChange={e=>reason(e.target.value)}/></label>
 {looksSensitive(note)&&<p role="alert">Remove sensitive details.</p>}
 {state==='accept'?decision('reopen','Reopen case'):<>{decision('more','Request evidence')}{decision('reject','Reject response')}{decision('accept','Accept response')}</>}
 </>}
 </fieldset>
 <p>Practice only. Decisions do not change GST records. Use invented codes and notes.</p>
 </section><section><strong>History on this computer</strong>
 {!events.length&&<p>No events yet. Start with a request.</p>}
 <ol>{[...events].reverse().map(e=><li key={e.seq}><b>{names[e.action]}</b> · {new Date(e.stamp).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})} IST<p>{e.detail}</p></li>)}</ol>
 {events.length>0&&<button disabled={busy||!!error} onClick={exportFile}>Export case history</button>}
 </section></div>}
 </details>
}
