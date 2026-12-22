import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useStore } from '@/store/useStore';
import type { Client } from '@/types';
import { categories, suggest, timing, validContact, mailLink } from '@/lib/clientMail.mjs';

export default function ClientMail({ client, missing }: { client: Client; missing: string[] }) {
  const s = useStore();
  const period = s.taxMonth + ' · FY ' + s.financialYear;
  const title = 'Collect documents · ' + period;
  const task = s.tasks.find(t => t.clientId === client.id && t.title === title && t.status !== 'Completed');
  const [date, setDate] = useState('');
  const due = task?.dueDate || date;
  const status = timing(due);
  const [omit, setOmit] = useState<string[]>(() => task?.description.startsWith('Verify delivery of ')
    ? missing.filter(x => !task.description.includes(x)) : []);
  const requested = missing.filter(x => !omit.includes(x));
  const address = (client.contactEmail || '').trim();
  const subject = (status.includes('overdue') ? 'Reminder · outstanding documents · ' : 'Document request · ') + period;
  const demo=address.endsWith('@example.invalid')
  const history=s.reviews.filter(r=>r.clientId===client.id && r.evidence.startsWith('Email · '+period+' · '))
  const [copied,setCopied]=useState('')
  const body = ['Dear ' + client.name + ',', '',
    'Please upload the following items for ' + period + ' through our agreed secure channel.',
    ...requested.map(x => '• ' + x), '',
    'Agreed delivery date: ' + due + '. ' + (status.includes('overdue') ? 'Please confirm a revised delivery date if needed.' : ''),
    'If you have already shared these items, please confirm the upload reference.',
    '', 'Regards,', 'CA360 engagement team'].join('\n');
  const link = status && requested.length ? mailLink(address, subject, body) : '';
  const [reply, setReply] = useState('');
  const [sender, setSender] = useState('');
  const [tags,setTags]=useState<string[]>([]);
  const category=tags.join(' / ');
  const [ref, setRef] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [queued, setQueued] = useState(false);
  const hits = suggest(reply);
  const matches = validContact(address) && sender.trim().toLowerCase() === address.toLowerCase();
  const evidence = 'Email · ' + period + ' · ' + ref.trim().toUpperCase();
  const duplicate = s.reviews.some(r => r.clientId === client.id && r.evidence === evidence);
  const ready = matches && reply.trim() && category && confirmed && /^[a-z0-9_-]{3,40}$/i.test(ref.trim()) && !duplicate;
  const field = 'input w-full mt-1';
  return <details open={location.hash==='#mail'} className="card p-5 mb-4 text-sm">
    <summary className="cursor-pointer font-semibold">Client email · {client.name} · {period} {status && ' — ' + status}</summary>
    {demo&&<p className="mt-3 rounded-lg p-3 bg-blue-50 text-blue-900">Practice mailbox · {address} is a synthetic address. Opening a draft does not send it. Paste a sample reply below. Review entries stay in this tab across reloads.</p>}
    {history.map(r=><div key={r.id} className="mt-3 p-3 bg-slate-500/10 rounded-lg"><strong>{r.status}</strong> · {r.evidence} <br/>{r.finding}</div>)}
    <div className="grid gap-6 lg:grid-cols-2 mt-5">
      <section className="space-y-3">
        <h3 className="font-semibold">1. Request missing documents</h3>
        <p>Check the FY checklist against this month’s engagement before sending. Dates are internal targets in IST.</p>
        {missing.map(x => <label key={x} className="block">
          <input type="checkbox" disabled={!!task} checked={!omit.includes(x)} onChange={e => setOmit(e.target.checked ? omit.filter(y => y !== x) : [...omit, x])} /> {x}
        </label>)}
        {!missing.length && <p>No outstanding checklist items.</p>}
        <label className="block">Agreed delivery date
          <input type="date" className={field} value={due} disabled={!!task} onChange={e => setDate(e.target.value)} />
        </label>
        <div className="flex flex-wrap gap-3 items-center">
          <strong>{status}</strong>
          {task ? <Link className="underline" to="/app/tasks">View tracked request in Tasks</Link> :
            <button className="btn-secondary" disabled={!status || !requested.length} onClick={() => s.addTask({
              title, clientId: client.id, dueDate: due, assignee: client.staff,
              description: 'Verify delivery of ' + requested.join(', ') + '. Check correspondence before following up.',
              priority: status.includes('overdue') ? 'High' : 'Medium'
            })}>Track deadline</button>}
        </div>
        {!validContact(address) && <p>Set a valid client contact email in Clients first.</p>}
        {link && <>
          <p className="break-all">To {address} · {subject}</p>
          <pre className="whitespace-pre-wrap break-words bg-slate-500/10 p-3 rounded-lg font-sans">{body}</pre>
          <div className="flex flex-wrap gap-2">
          <a className="btn-primary" data-ca-draft="yes" href={link}>Open email draft</a>
          <button className="btn-secondary" onClick={async()=>{try{await navigator.clipboard.writeText(subject+'\n\n'+body);setCopied('Draft copied')}catch{setCopied('Select the text above to copy it.')}}}>Copy draft</button>
          <span role="status">{copied}</span></div>
          <p>Review the draft in your mail app. The preview address cannot receive mail.</p>
        </>}
      </section>
      <section className="space-y-3">
        <h3 className="font-semibold">2. Review a client reply</h3>
        <p>Use synthetic text only. Check supporting files separately. Only categories, period and reference go into review.</p>
        {demo&&<button className="btn-secondary" onClick={()=>{
          setSender(address); setReply('B2B sales and B2C returns are ready. Please clarify the TDRs requested.');setTags([]);setRef('MAIL-'+(history.length+1).toString().padStart(3,'0'));setConfirmed(false);setQueued(false)
        }}>Load sample reply</button>}
        <label className="block">Sender email<input type="email" autoComplete="off" value={sender} className={field} onChange={e => { setSender(e.target.value); setConfirmed(false); }} /></label>
        {sender && !matches && <p role="alert">Sender does not match the selected client contact.</p>}
        <label className="block">Latest reply without quoted history
          <textarea className={field + ' !h-32'} maxLength={12000} value={reply} onChange={e => { setReply(e.target.value); setTags([]); setConfirmed(false); setQueued(false); }} />
        </label>
        <p aria-live="polite">Keyword suggestions · {hits.join(' / ') || 'Manual review needed'}</p>
        <fieldset className="space-y-2"><legend className="font-semibold">Confirm work categories</legend>
          {hits.includes('TDR (clarify)')&&<p>Ask what TDR means in this engagement. Do not assume TDS.</p>}
          <div className="flex flex-wrap gap-2">{categories.map(x=><label key={x} className="rounded-lg border px-3 py-2 cursor-pointer">
            <input type="checkbox" checked={tags.includes(x)} onChange={e=>{setTags(e.target.checked?[...tags,x]:tags.filter(t=>t!==x));setConfirmed(false)}}/> {x}
          </label>)}</div>
        </fieldset>
        <label className="block">Internal reference (3–40 letters, digits, _ or -)
          <input className={field} placeholder="MAIL-001" maxLength={40} value={ref} onChange={e => { setRef(e.target.value); setConfirmed(false); setQueued(false); }} />
        </label>
        {duplicate && <p>This reference is already in review for this client and period.</p>}
        <label className="block"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> {demo?'I checked the sample sender, client, period and categories.':'I verified the sender in the mailbox, client, period and categories.'}</label>
        <button className="btn-primary" disabled={!ready} onClick={() => {
          if (!ready) return;
          const action = 'Review email · ' + category + ' · ' + period;
          s.logActivity('note', action + ' requested for ' + evidence, client.id);
          s.addReview({ clientId: client.id, finding: action, evidence, proposedAction: action,
            recommendation: 'Check the original correspondence and documents against the engagement before taking action.' });
          setQueued(true); setReply(''); setSender(''); setRef(''); setConfirmed(false); setTags([]);
        }}>Queue for CA review</button>
        {queued && <p role="status">Added to the workspace. Check the <Link className="underline" to="/app/reviews">Review Queue</Link>. No documents were marked received. Ask the assistant “Mail status” to see the review history.</p>}
      </section>
    </div>
  </details>;
}
