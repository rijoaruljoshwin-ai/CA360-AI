import {
  Activity, AlertCircle, Bot, CheckCircle2, Cpu, Database, Mail,
  PhoneCall, Play, RefreshCw, ShieldCheck, Workflow,
} from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiCall, isDemoMode } from '@/lib/service';
import { useStore } from '@/store/useStore';

interface ControlCenterData {
  status: {
    ai_assistant: string;
    elevenlabs_voice: string;
    database: string;
    telephony: { configured: boolean; status: string; note?: string };
    email: { configured: boolean; status: string; note?: string };
  };
  metrics: {
    active_clients: number;
    open_findings: number;
    open_tasks: number;
    overdue_tasks: number;
    trained_rules: number;
    total_interactions: number;
    automated_calls_total: number;
    calls_pending_approval: number;
    calls_ready_for_dialer: number;
    emails_sent: number;
    emails_pending_approval: number;
    emails_approved_ready: number;
    emails_received: number;
    completed_workflows: number;
    failed_workflows: number;
    human_handovers: number;
    server_time_ist: string;
  };
  workflows: Array<{
    id: string;
    code: string;
    name: string;
    description: string;
    trigger_event: string;
    enabled: boolean;
  }>;
  recent_runs: Array<{
    id: string;
    workflow_id: string;
    client_id: string;
    status: string;
    summary: string;
    created_at: string;
  }>;
  recent_calls: Array<{
    id: string;
    client_id: string;
    contact_name: string;
    purpose: string;
    status: string;
    script_en: string;
  }>;
  recent_emails: Array<{
    id: string;
    client_id: string;
    direction: string;
    subject: string;
    status: string;
    to_email: string;
    from_email: string;
    summary: string;
  }>;
}

interface CommPrefs {
  client_id: string;
  email_consent: boolean;
  call_consent: boolean;
  whatsapp_consent: boolean;
  preferred_language: string;
  preferred_channel: string;
  contact_phone: string;
}

export default function AIControlCenter() {
  const clientId = useStore(s => s.selectedClientId);
  if (isDemoMode()) return (
    <section className="card p-6 space-y-3">
      <h1 className="text-2xl font-bold">AI Control Center</h1>
      <p>Workflow reviews require the team workspace. The browser sample keeps GST records on this device.</p>
      <a className="btn-primary" href="/">Choose workspace</a>
    </section>
  );
  return <ClientControlCenter key={clientId} />;
}

function ClientControlCenter() {
  const s = useStore();
  const nav = useNavigate();
  const [data, setData] = useState<ControlCenterData | null>(null);
  const [prefs, setPrefs] = useState<CommPrefs | null>(null);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; msg: string } | null>(null);
  const [tab, setTab] = useState<'workflows' | 'emails' | 'calls' | 'consent'>('workflows');

  const client = s.clients.find(c => c.id === s.selectedClientId) ?? null;

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const [cc, cp] = await Promise.all([
        apiCall<ControlCenterData>(`/api/ai/control-center?client_id=${encodeURIComponent(s.selectedClientId)}`),
        apiCall<{ comm_prefs: CommPrefs }>(`/api/ai/clients/${encodeURIComponent(s.selectedClientId)}/comm-prefs`),
      ]);
      if (cc) setData(cc);
      if (cp?.comm_prefs) setPrefs(cp.comm_prefs);
    } catch (err) {
      setNotice({ ok: false, msg: (err as Error).message });
    }
    setLoading(false);
  }, [s.selectedClientId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const toggleWorkflow = async (id: string, enabled: boolean) => {
    try {
      await apiCall(`/api/ai/workflows/${encodeURIComponent(id)}`, {
        method: 'PATCH',
        body: JSON.stringify({ enabled }),
      });
      await refresh();
    } catch (err) {
      setNotice({ ok: false, msg: (err as Error).message });
    }
  };

  const runWorkflow = async (id: string, name: string) => {
    setNotice(null);
    try {
      const res = await apiCall<{ run: { id: string; status: string; summary: string } }>(
        `/api/ai/workflows/${encodeURIComponent(id)}/run`,
        { method: 'POST', body: JSON.stringify({ client_id: s.selectedClientId }) },
      );
      if (res?.run) {
        setNotice({ ok: res.run.status !== 'FAILED', msg: `${name}: ${res.run.status} — ${res.run.summary}` });
      }
      await refresh();
    } catch (err) {
      setNotice({ ok: false, msg: (err as Error).message });
    }
  };

  const draftEmail = async (purpose: string) => {
    setNotice(null);
    try {
      const res = await apiCall<{ email: { id: string; subject: string } }>('/api/ai/emails/draft', {
        method: 'POST',
        body: JSON.stringify({ client_id: s.selectedClientId, purpose }),
      });
      if (res?.email) {
        setNotice({ ok: true, msg: `Draft queued (${res.email.id}): ${res.email.subject}` });
      }
      await refresh();
    } catch (err) {
      setNotice({ ok: false, msg: (err as Error).message });
    }
  };

  const decideEmail = async (emailId: string, decision: 'APPROVE' | 'REJECT') => {
    try {
      await apiCall(`/api/ai/emails/${encodeURIComponent(emailId)}/decision`, {
        method: 'POST',
        body: JSON.stringify({ decision, reviewer: 'Partner CA' }),
      });
      await refresh();
    } catch (err) {
      setNotice({ ok: false, msg: (err as Error).message });
    }
  };

  const decideCall = async (callId: string, decision: 'APPROVE' | 'REJECT') => {
    try {
      await apiCall(`/api/assistant/calls/${encodeURIComponent(callId)}/decision`, {
        method: 'POST',
        body: JSON.stringify({ decision, reviewer: 'Partner CA' }),
      });
      await refresh();
    } catch (err) {
      setNotice({ ok: false, msg: (err as Error).message });
    }
  };

  const updatePref = async (patch: Partial<CommPrefs>) => {
    try {
      const res = await apiCall<{ comm_prefs: CommPrefs }>(
        `/api/ai/clients/${encodeURIComponent(s.selectedClientId)}/comm-prefs`,
        { method: 'PATCH', body: JSON.stringify(patch) },
      );
      if (res?.comm_prefs) setPrefs(res.comm_prefs);
      setNotice({ ok: true, msg: 'Updated client communication consent preferences.' });
    } catch (err) {
      setNotice({ ok: false, msg: (err as Error).message });
    }
  };

  const m = data?.metrics;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-ink-900 dark:text-white flex items-center gap-2">
            <Cpu className="text-brand-600" size={24} /> AI Control Center
          </h1>
          <p className="text-sm text-ink-500 mt-0.5">
            Active client: <strong>{client?.name ?? s.selectedClientId}</strong>
            {m?.server_time_ist ? ` • Synced ${m.server_time_ist}` : ''}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" className="btn-secondary" onClick={() => nav('/app/assistant')}>
            <Bot size={15} /> Open Ask CA360
          </button>
          <button type="button" className="btn-primary" disabled={loading} onClick={() => void refresh()}>
            <RefreshCw size={15} className={loading ? 'animate-spin' : ''} /> Refresh
          </button>
        </div>
      </div>

      {/* Live Integration Status Strip (100% honest) */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="card p-3.5 flex items-center gap-3">
          <Bot className="text-brand-600 shrink-0" size={20} />
          <div className="min-w-0">
            <p className="text-[11px] text-ink-500">AI Accountant</p>
            <p className="text-sm font-semibold truncate">{data?.status.ai_assistant ?? 'checking…'}</p>
          </div>
        </div>
        <div className="card p-3.5 flex items-center gap-3">
          <Database className="text-emerald-600 shrink-0" size={20} />
          <div className="min-w-0">
            <p className="text-[11px] text-ink-500">Database</p>
            <p className="text-sm font-semibold truncate">{data?.status.database ?? 'checking…'}</p>
          </div>
        </div>
        <div className="card p-3.5 flex items-center gap-3">
          <PhoneCall className={data?.status.telephony.configured ? 'text-emerald-600 shrink-0' : 'text-amber-600 shrink-0'} size={20} />
          <div className="min-w-0">
            <p className="text-[11px] text-ink-500">Voice Telephony</p>
            <p className="text-sm font-semibold truncate">{data?.status.telephony.status ?? 'checking…'}</p>
          </div>
        </div>
        <div className="card p-3.5 flex items-center gap-3">
          <Mail className={data?.status.email.configured ? 'text-emerald-600 shrink-0' : 'text-amber-600 shrink-0'} size={20} />
          <div className="min-w-0">
            <p className="text-[11px] text-ink-500">Email Provider</p>
            <p className="text-sm font-semibold truncate">{data?.status.email.status ?? 'checking…'}</p>
          </div>
        </div>
      </div>

      {/* Live Metrics */}
      {m && (
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-3">
          {[
            ['Interactions', m.total_interactions],
            ['Calls Queued', m.automated_calls_total],
            ['Emails Pending', m.emails_pending_approval],
            ['Emails Ready/Sent', m.emails_approved_ready + m.emails_sent],
            ['Workflows Done', m.completed_workflows],
            ['Human Handovers', m.human_handovers],
          ].map(([label, val]) => (
            <div key={String(label)} className="card p-3.5">
              <p className="text-[11px] text-ink-500">{label}</p>
              <p className="text-2xl font-bold text-ink-900 dark:text-white mt-0.5">{val}</p>
            </div>
          ))}
        </div>
      )}

      {notice && (
        <div className={`rounded-xl px-4 py-2.5 text-sm flex items-center gap-2 ${notice.ok ? 'bg-emerald-50 text-emerald-800 border border-emerald-200' : 'bg-amber-50 text-amber-800 border border-amber-200'}`}>
          {notice.ok ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
          <span>{notice.msg}</span>
        </div>
      )}

      {/* Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-ink-200 dark:border-navy-700 pb-2">
        {[
          ['workflows', 'Workflows A–E', Workflow],
          ['emails', 'Email Automation', Mail],
          ['calls', 'Call Automation', PhoneCall],
          ['consent', 'Client Consent', ShieldCheck],
        ].map(([id, label, Icon]) => {
          const Ic = Icon as typeof Workflow;
          return (
            <button
              key={String(id)}
              type="button"
              onClick={() => setTab(id as typeof tab)}
              className={`px-3.5 py-2 rounded-lg text-sm font-semibold inline-flex items-center gap-1.5 ${
                tab === id
                  ? 'bg-navy-900 text-white dark:bg-brand-600'
                  : 'bg-white dark:bg-navy-800 text-ink-700 dark:text-ink-200 border border-ink-200 dark:border-navy-700'
              }`}
            >
              <Ic size={14} /> {String(label)}
            </button>
          );
        })}
      </div>

      {tab === 'workflows' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="space-y-3">
            {(data?.workflows ?? []).map(wf => (
              <div key={wf.id} className="card p-4 space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h3 className="font-semibold text-ink-900 dark:text-white">{wf.name}</h3>
                    <p className="text-xs text-ink-500 mt-0.5">{wf.description}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void toggleWorkflow(wf.id, !wf.enabled)}
                    className={`px-2.5 py-1 rounded-full text-[11px] font-bold ${wf.enabled ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-200 text-slate-600'}`}
                  >
                    {wf.enabled ? 'Enabled' : 'Paused'}
                  </button>
                </div>
                <div className="flex items-center justify-between pt-1">
                  <span className="text-[11px] font-mono text-ink-500">Trigger: {wf.trigger_event}</span>
                  <button
                    type="button"
                    className="btn-primary text-xs h-8 px-3"
                    onClick={() => void runWorkflow(wf.id, wf.name)}
                  >
                    <Play size={12} /> Run on Active Client
                  </button>
                </div>
              </div>
            ))}
          </div>
          <div className="card p-4 space-y-2.5">
            <h3 className="font-semibold text-sm flex items-center gap-1.5">
              <Activity size={15} className="text-brand-600" /> Recent Workflow Runs
            </h3>
            {(data?.recent_runs ?? []).length === 0 ? (
              <p className="text-xs text-ink-500">No workflow runs yet for this client. Click “Run on Active Client” to execute safely in demo mode.</p>
            ) : (
              (data?.recent_runs ?? []).map(run => (
                <div key={run.id} className="rounded-lg border border-ink-200 dark:border-navy-700 p-2.5 text-xs">
                  <div className="flex justify-between font-semibold">
                    <span>{run.id} • {run.workflow_id}</span>
                    <span className="text-brand-600">{run.status}</span>
                  </div>
                  <p className="text-ink-600 dark:text-ink-300 mt-0.5">{run.summary}</p>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {tab === 'emails' && (
        <div className="space-y-4">
          <div className="card p-4 flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold mr-2">Generate AI Draft:</span>
            <button type="button" className="btn-primary text-xs h-8" onClick={() => void draftEmail('DOC_REMINDER')}>
              Document Reminder
            </button>
            <button type="button" className="btn-secondary text-xs h-8" onClick={() => void draftEmail('GST_EXCEPTION_FOLLOWUP')}>
              GST Exception Follow-Up
            </button>
            <button type="button" className="btn-secondary text-xs h-8" onClick={() => void draftEmail('ONBOARDING_WELCOME')}>
              Onboarding Welcome
            </button>
            {data?.status.email.note && (
              <span className="text-[11px] text-amber-700 ml-auto">{data.status.email.note}</span>
            )}
          </div>
          <div className="space-y-2.5">
            {(data?.recent_emails ?? []).length === 0 ? (
              <div className="card p-6 text-center text-sm text-ink-500">No email drafts or inbound logs yet for this client.</div>
            ) : (
              (data?.recent_emails ?? []).map(em => (
                <div key={em.id} className="card p-4 space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-sm">{em.subject}</span>
                    <span className="text-[11px] px-2 py-0.5 rounded-full bg-slate-100 dark:bg-navy-700 font-semibold">{em.direction} • {em.status}</span>
                  </div>
                  <p className="text-xs text-ink-500">
                    {em.direction === 'INBOUND' ? `From: ${em.from_email}` : `To: ${em.to_email || '(no email on client)'}`}
                  </p>
                  {em.summary && <p className="text-xs text-ink-700 dark:text-ink-200">{em.summary}</p>}
                  {em.status === 'PENDING_APPROVAL' && (
                    <div className="flex gap-2 pt-1">
                      <button type="button" className="btn-primary text-xs h-7 px-3" onClick={() => void decideEmail(em.id, 'APPROVE')}>Approve</button>
                      <button type="button" className="btn-secondary text-xs h-7 px-3" onClick={() => void decideEmail(em.id, 'REJECT')}>Reject</button>
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {tab === 'calls' && (
        <div className="space-y-2.5">
          {data?.status.telephony.note && (
            <div className="rounded-xl bg-amber-50 border border-amber-200 px-3.5 py-2 text-xs text-amber-800">
              {data.status.telephony.note}
            </div>
          )}
          {(data?.recent_calls ?? []).length === 0 ? (
            <div className="card p-6 text-center text-sm text-ink-500">
              No outbound calls queued yet. Run Workflow C or open Ask CA360 → Call Queue to generate a bilingual script.
            </div>
          ) : (
            (data?.recent_calls ?? []).map(call => (
              <div key={call.id} className="card p-4 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-sm">{call.id} — {call.contact_name}</span>
                  <span className="text-[11px] px-2 py-0.5 rounded-full bg-slate-100 dark:bg-navy-700 font-semibold">{call.status}</span>
                </div>
                <p className="text-xs text-ink-700 dark:text-ink-200">{call.script_en}</p>
                {call.status === 'PENDING_APPROVAL' && (
                  <div className="flex gap-2 pt-1">
                    <button type="button" className="btn-primary text-xs h-7 px-3" onClick={() => void decideCall(call.id, 'APPROVE')}>Approve Script</button>
                    <button type="button" className="btn-secondary text-xs h-7 px-3" onClick={() => void decideCall(call.id, 'REJECT')}>Reject</button>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      )}

      {tab === 'consent' && prefs && (
        <div className="card p-5 space-y-4 max-w-xl">
          <h3 className="font-semibold">Communication Preferences & Consent — {client?.name}</h3>
          {[
            ['email_consent', 'Allow Email Reminders (still draft-gated for CA approval)'],
            ['call_consent', 'Allow Outbound Call Scripts (approval required before dialing)'],
            ['whatsapp_consent', 'Allow WhatsApp Follow-Up Drafts'],
          ].map(([field, label]) => (
            <label key={String(field)} className="flex items-center justify-between gap-3 text-sm cursor-pointer">
              <span>{String(label)}</span>
              <input
                type="checkbox"
                checked={Boolean(prefs[field as keyof CommPrefs])}
                onChange={e => void updatePref({ [field]: e.target.checked })}
                className="h-4 w-4 accent-brand-600"
              />
            </label>
          ))}
          <div className="grid grid-cols-2 gap-3 pt-2">
            <div>
              <label className="label">Preferred Language</label>
              <select
                className="input"
                value={prefs.preferred_language}
                onChange={e => void updatePref({ preferred_language: e.target.value })}
              >
                <option value="en">English</option>
                <option value="ta">Tamil</option>
              </select>
            </div>
            <div>
              <label className="label">Contact Phone</label>
              <input
                className="input"
                placeholder="+91-90000-00000"
                defaultValue={prefs.contact_phone}
                onBlur={e => void updatePref({ contact_phone: e.target.value })}
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
