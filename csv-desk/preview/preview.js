/* Local mock adapter only. Synthetic preview of the local assistant build. */
(() => {
  'use strict';
  const fixture = window.__CA360_PREVIEW_FIXTURE__;
  const notify = message => {
    const output = document.getElementById('preview-message');
    if (output) output.textContent = message;
  };
  // Browser speech services may use external processing; block them for this
  // preview origin as well as provider API calls. No OS/browser settings changed.
  const voiceDisabled = () => notify('Voice and external AI are disabled in this local preview.');
  for (const name of ['SpeechRecognition','webkitSpeechRecognition']) {
    if (name in window) Object.defineProperty(window, name, {value:undefined, configurable:true});
  }
  if (window.speechSynthesis) window.speechSynthesis.speak = voiceDisabled;
  const url = new URL(location.href);
  if (url.searchParams.has('sample')) {
    url.searchParams.delete('sample');
    history.replaceState(null, '', url);
  }
  sessionStorage.removeItem('ca360-sample');
  const json = (value, status = 200) => new Response(JSON.stringify(value), {
    status, headers: {'Content-Type':'application/json; charset=utf-8'}
  });
  const unsupported = () => json({detail:'Local preview only: this action requires the real backend and is disabled.'}, 501);
  const transport = window.fetch.bind(window);
  let active = 'c1';
  const storeKey='ca360.mail.v1';
  const mail=JSON.parse(sessionStorage.getItem(storeKey)||'null')||{tasks:[],reviews:[],activity:[]};
  const save=()=>sessionStorage.setItem(storeKey,JSON.stringify(mail));
  const events=(client_id,message)=>mail.activity.unshift({id:crypto.randomUUID(),client_id,action:message,created_at:new Date().toISOString()});
  const clients=fixture.clients.map(c=>({...c,contact_email:c.id+'@example.invalid'}));
  window.fetch = async (input, init = {}) => {
    const u = new URL(typeof input === 'string' || input instanceof URL ? input : input.url, location.href);
    const method = (init.method || input.method || 'GET').toUpperCase();
    if (init.signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    if (u.origin !== location.origin || !u.pathname.startsWith('/api/')) return unsupported();
    if (method === 'POST' && ['/api/local-conversation','/api/local-cases','/api/local-csv'].includes(u.pathname)) return transport(input, init);
    if (method === 'GET' && u.pathname === '/api/local-status') return transport(input, init);
    if (method==='POST' && ['/api/tasks','/api/reviews'].includes(u.pathname)) {
      const d=JSON.parse(init.body), id=crypto.randomUUID(), now=new Date().toISOString();
      if (!clients.some(c=>c.id===d.client_id)) return unsupported();
      if(u.pathname==='/api/tasks' && d.title?.startsWith('Collect documents · ')){
        const prior=mail.tasks.find(t=>t.client_id===d.client_id && t.title===d.title && t.status!=='Completed');
        if(prior)return json({task:prior});
        const task={id,client_id:d.client_id,title:d.title,description:d.description,assigned_person:d.assigned_person,due_date:d.due_date,priority:d.priority,status:'Open',created_at:now};
        mail.tasks.unshift(task);events(d.client_id,d.title+' · '+d.due_date);save();return json({task});
      }
      if(u.pathname==='/api/reviews' && d.evidence?.startsWith('Email · ') && d.category?.startsWith('Review email · ')){
        const prior=mail.reviews.find(r=>r.client_id===d.client_id && r.evidence===d.evidence);
        if(prior)return json({review:prior});
        const review={id,client_id:d.client_id,evidence:d.evidence,proposed_action:d.category,draft_content:d.draft_content,status:'Pending',updated_at:now};
        mail.reviews.unshift(review);events(d.client_id,d.evidence+' · queued');save();return json({review});
      }
      return unsupported();
    }
    if(method==='POST' && u.pathname.startsWith('/api/reviews/')){
      const row=mail.reviews.find(r=>u.pathname==='/api/reviews/'+r.id+'/decision');
      const d=JSON.parse(init.body);
      const actions={APPROVE_DRAFT:'Approved',REJECT:'Rejected',REQUEST_MORE_EVIDENCE:'More Evidence Requested',RETURN_FOR_CORRECTION:'Returned'};
      if(!row||!Object.hasOwn(actions,d.action)||['Approved','Rejected'].includes(row.status))return unsupported();
      if(!d.comment?.trim())return json({detail:'Enter a review note first.'},400);
      row.status=actions[d.action];row.reviewer_comment=d.comment;row.updated_at=new Date().toISOString();
      events(row.client_id,row.evidence+' · '+row.status);save();return json({review:row});
    }
    if(method==='PATCH' && u.pathname.startsWith('/api/tasks/')){
      const task=mail.tasks.find(t=>u.pathname==='/api/tasks/'+t.id);
      if(!task)return unsupported();
      const data=JSON.parse(init.body);
      for(const key of ['status','priority','description','due_date','assigned_person','title'])if(data[key])task[key]=data[key];
      events(task.client_id,task.title+' · '+task.status);save();return json({task});
    }
    if (method === 'GET') {
      switch (u.pathname) {
        case '/api/health': return json({status:'ok', mode:'LOCAL_SYNTHETIC_MOCK'});
        case '/api/clients': return json({clients});
        case '/api/dashboard': return json({active_client:{id:active}, tasks:[...mail.tasks,{id:'plan-1',client_id:'c1',title:'Check Supplier B invoice',due_date:'2026-12-28',status:'Open'}], reviews:[...mail.reviews,{id:'review-1',client_id:'c1',proposed_action:'Review missing GSTR-2B entry for INV-003',status:'Pending'}], approvals:[], recent_activity:mail.activity, latest_reconciliation:null});
        case '/api/documents': return json({documents:[
 {id:'book',client_id:'c1',period:'2026-11',document_category:'PURCHASE_REGISTER',status:'PARSED',filename:'synthetic_purchase_register.csv'},
 {id:'two',client_id:'c1',period:'2026-11',document_category:'GSTR_2B',status:'PARSED',filename:'synthetic_gstr2b.csv'}]});
        case '/api/regulations': return json({regulations:[]});
        case '/api/system/status': return json({gemini_configured:false, elevenlabs_configured:false, mode:'LOCAL_SYNTHETIC_MOCK'});
        case '/api/reconciliation/latest': {
          return transport('/api/local-csv',{method:'POST',signal:init.signal,headers:{'Content-Type':'application/json'},
            body:JSON.stringify({action:'read',client:u.searchParams.get('client_id'),period:u.searchParams.get('period')})});
        }
        default: return unsupported();
      }
    }
    if (method === 'POST' && /^\/api\/clients\/c[123]\/select$/.test(u.pathname)) {
      active = u.pathname.split('/')[3];
      return json({selected:true});
    }
    return unsupported();
  };
  // Disallow real files and external navigation through app controls; no user files needed.
  const blockUpload = () => notify('Use GST Reconciliation to import synthetic CSV pairs. Other file uploads are disabled.');
  document.addEventListener('click', e => {
    const el = e.target instanceof Element ? e.target : null;
    if (!el) return;
    if(el.closest('[data-register-import]'))return;
    if (el.closest('input[type="file"]') || el.closest('label')?.querySelector('input[type="file"]')) {
      e.preventDefault(); e.stopImmediatePropagation(); blockUpload(); return;
    }
    const link = el.closest('a[href]');
    if (link && !link.hasAttribute('download')) {
      const target = new URL(link.href, location.href);
      if (link.dataset.caDraft==='yes' && target.protocol==='mailto:' &&
          clients.some(c=>c.contact_email===target.pathname) &&
          [...target.searchParams.keys()].join(',')==='subject,body' &&
          !/[\r\n]/.test(target.searchParams.get('subject'))) return;
      if (target.origin !== location.origin) {
        e.preventDefault(); e.stopImmediatePropagation(); notify('External links are disabled in this preview.');
      }
    }
  },true);
  document.addEventListener('change', e => {
    if (e.target instanceof HTMLInputElement && e.target.type === 'file' && !e.target.closest('[data-register-import]')) {
      e.stopImmediatePropagation(); e.target.value = ''; blockUpload();
    }
  },true);
  for (const event of ['dragover','drop']) document.addEventListener(event,e => {
    if (e.dataTransfer?.types.includes('Files')) { e.preventDefault(); e.stopImmediatePropagation(); blockUpload(); }
  },true);
})();
