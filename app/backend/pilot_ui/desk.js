"use strict";
const $ = id => document.getElementById(id);
let session = null, busy = false, reviews = [], findings = [];
let generation = 0, checking = false;
const signIns = typeof BroadcastChannel === "function" ? new BroadcastChannel("ca360-auth") : null;
if (signIns) signIns.onmessage = () => {
  if (session) {
    lock();
    message("Account changed in another tab. Sign in again.", true);
  }
};
const final = review => ["APPROVED", "REJECTED"].includes(review.status);
const words = value => String(value).replaceAll("_", " ");
function node(tag, text, cls) {
  const element = document.createElement(tag);
  if (text != null) element.textContent = text;
  if (cls) element.className = cls;
  return element;
}
function message(text, error = false) {
  $("status").className = error ? "error" : "";
  $("status").textContent = text;
}
function clearRows() {
  traceDesk.reset();
  periodDesk.reset();
  bankDesk.reset();
  clearFinancial();
  $("financial-form").reset();
  $("financial-panel").open = false;
  clearDayBook();
  $("tally-form").reset();
  $("daybook").open = false;
  $("members").replaceChildren();
  $("ask").reset();
  $("guidance").replaceChildren();
  $("research").reset();
  $("transition-check").reset();
  updateTransition();
  $("research-results").replaceChildren();
  $("cases").replaceChildren();
  reviews = []; findings = [];
  for (const id of ["reviews","findings","events","documents"]) $(id).replaceChildren();
  const month = $("compare").elements.period.value;
  $("compare").reset();
  $("compare").elements.period.value = month;
}
function lock() {
  generation++;
  $("access").open = false;
  $("source-files").open = false;
  $("notices").open = false;
  $("notice-filter").value = "";
  $("notice-list").replaceChildren();
  $("checked").textContent = "";
  noticeRows = [];
  $("press").open = false;
  $("press-filter").value = "";
  $("press-list").replaceChildren();
  $("press-checked").textContent = "";
  pressRows = [];
  $("reference").open = false;
  $("research-panel").open = false;
  $("practice").open = false;
  $("coverage").textContent = "";
  $("topic-choice").replaceChildren(new Option("Choose a topic", ""));
  $("compare").reset();
  $("report").reset();
  session = null;
  clearRows();
  $("desk").hidden = true;
  $("identity").textContent = "";
  $("client").replaceChildren();
  $("login").hidden = false;
  $("login").reset();
}
async function run(work) {
  if (busy) return;
  busy = true;
  document.querySelectorAll("button,select").forEach(el => el.disabled = true);
  message("Working…");
  try {
    message(await work() || "Ready.");
  } catch (error) {
    message(error.message, true);
  } finally {
    busy = false;
    document.querySelectorAll("button,select").forEach(el => el.disabled = false);
  }
}
async function api(path, body, download = false, previewId = null, contentType = "application/xml") {
  const current = generation;
  const headers = session ? {"X-CA360-Session":session.context} : {};
  const options = {headers, cache:"no-store"};
  if (body !== undefined) {
    options.method = "POST";
    if (body instanceof Blob) {
      headers["Content-Type"] = contentType;
      if (previewId) headers["X-CA360-Preview"] = previewId;
      options.body = body;
    } else if (body instanceof FormData) options.body = body;
    else {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
  }
  const res = await fetch("/api/" + path, options);
  const data = res.ok && download ? await res.blob() : await res.json();
  if (current !== generation) throw new Error("Session changed. Sign in again.");
  if (!res.ok) {
    if (res.status === 401 || (res.status === 409 && data.detail?.startsWith?.("Session changed"))) lock();
    throw new Error(typeof data.detail === "string" ? data.detail : "Check the supplied fields.");
  }
  return data;
}
function field(form, caption, tag, name, value = "") {
  const label = node("label",caption), input = node(tag);
  input.name = name;
  input.value = value;
  label.append(input);
  form.append(label);
  return input;
}
function evidence(f) {
  return [f.invoice_id || "No invoice ID", f.explanation,
    "Books ₹ " + (f.original_value ?? "Unavailable") + " · GSTR-2B ₹ " + (f.compared_value ?? "Unavailable"),
    "Run " + (f.reconciliation_run_id || "Unavailable") + " · Source row " + (f.source_row_number ?? "Unavailable")].join("\n");
}
function renderReviews() {
  const list = $("reviews"), filter = $("filter").value;
  list.replaceChildren();
  for (const r of reviews) {
    if (filter !== "all" && final(r) !== (filter === "closed")) continue;
    const card = node("article");
    card.append(node("p",r.period + " · " + words(r.status) + " · " + r.id,"meta"),
      node("h3",r.proposed_action),node("p",r.evidence),node("p",r.draft_content));
    if (r.tally_document_id) {
      const inspect = node("button","Inspect Day Book","secondary");
      inspect.id = "inspect-" + r.tally_document_id;
      inspect.onclick = () => inspectDayBook(r.tally_document_id);
      card.append(inspect);
    }
    if (r.bank_importer) bankDesk.addReview(card,r);
    if (r.bank_period_review) periodDesk.addReview(card,r);
    if (r.reviewer_comment) card.append(node("p","Reviewer comment · " + r.reviewer_comment));
    if (r.updated_by) card.append(node("p","Last updated by " + r.updated_by,"meta"));
    if (!final(r) && session.role !== "staff" && r.submitted_by && r.submitted_by !== session.username) {
      const form = node("form");
      const action = field(form,"Decision","select","action");
      for (const value of ["","REQUEST_MORE_EVIDENCE","RETURN_FOR_CORRECTION","REJECT","APPROVE_DRAFT"]) {
        if (value === "APPROVE_DRAFT" && r.bank_importer === session.username) continue;
        action.add(new Option(value ? words(value) : "Choose a decision",value));
      }
      action.required = true;
      const comment = field(form,"Review note","textarea","comment");
      comment.maxLength = 2000;
      comment.required = true;
      form.append(node("button","Record decision"));
      form.onsubmit = event => {
        event.preventDefault();
        run(async () => {
          if (!comment.value.trim()) throw new Error("Enter a review note.");
          await api("reviews/" + encodeURIComponent(r.id) + "/decision",
            {action:action.value,comment:comment.value.trim()});
          await refresh();
          return "Decision recorded. No message was sent.";
        });
      };
      card.append(form);
    } else if (!final(r)) {
      card.append(node("p",r.submitted_by ? "Requires a separate reviewer." : "Sample item without verified authorship. Submit a new review.","meta"));
    }
    list.append(card);
  }
  if (!list.childElementCount) list.append(node("p","No reviews in this view."));
}
function renderFindings() {
  const list = $("findings");
  list.replaceChildren();
  for (const f of findings) {
    const card = node("article");
    card.append(node("h3",f.period + " · " + words(f.category)),node("p",evidence(f)));
    const linked = reviews.find(r => r.finding_id === f.id && !final(r));
    if (linked) card.append(node("p","In review · " + linked.id,"meta"));
    else if (session.role !== "reviewer") {
      const form = node("form");
      const proposal = field(form,"Proposed action","input","proposal",f.recommended_action);
      const draft = field(form,"Draft for CA review","textarea","draft");
      proposal.required = draft.required = true;
      form.append(node("button","Submit for review"));
      form.onsubmit = event => {
        event.preventDefault();
        run(async () => {
          await api("reviews",{client_id:f.client_id,period:f.period,finding_id:f.id,
            proposed_action:proposal.value.trim(),draft_content:draft.value.trim()});
          $("filter").value = "open";
          await refresh();
          $("reviews").scrollIntoView();
          return "Submitted for independent review.";
        });
      };
      card.append(form);
    }
    list.append(card);
  }
  if (!list.childElementCount) list.append(node("p","No GST findings for this client."));
}
async function refresh() {
  const id = $("client").value;
  clearRows();
  $("access").hidden = session.role !== "admin" || !id;
  $("import").hidden = session.role === "reviewer" || !id;
  $("daybook").hidden = !id || session.role === "reviewer";
  $("financial-panel").hidden = !id;
  $("tally-form").hidden = session.role === "reviewer";
  $("export").hidden = !id;
  $("source-files").hidden = !id;
  if (!id) return "No active clients assigned. Ask your administrator, then select Refresh.";
  if (session.role === "admin" && $("access").open) await loadMembers();
  const query = "?client_id=" + encodeURIComponent(id);
  const rows = await api("reviews" + query);
  const results = await api("findings" + query);
  reviews = rows.reviews;
  bankDesk.populate(reviews);
  periodDesk.populate(reviews);
  $("trace-panel").hidden = false;
  findings = results.findings.filter(f => f.reconciliation_run_id);
  renderReviews();
  renderFindings();
  // These controls did not exist when run() disabled the desk. Restore
  // them before the caller returns keyboard focus to the new review.
  const added = document.querySelectorAll("#desk button:enabled, #desk select:enabled");
  added.forEach(el => el.disabled = true);
  try {
    if ($("source-files").open) await loadDocuments();
    if (session.role === "admin" && $("audit").open) await audit();
  } finally {
    added.forEach(el => el.disabled = false);
  }
}
function saveDownload(blob, filename) {
  const link = node("a");
  link.download = filename;
  link.href = URL.createObjectURL(blob);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href),30000);
}
async function loadDocuments() {
  const id = $("client").value;
  if (!session || !id) return;
  const result = await api("documents?metadata_only=true&client_id=" + encodeURIComponent(id));
  const list = $("documents");
  list.replaceChildren();
  for (const doc of result.documents) {
    const item = node("article");
    item.append(node("h3",doc.filename),node("p",doc.period + " · " + doc.status,"meta"));
    if (doc.original_registered) {
      const button = node("button","Download original","secondary");
      button.setAttribute("aria-label","Download original " + doc.filename);
      button.onclick = () => run(async () => {
        const blob = await api("documents/" + encodeURIComponent(doc.id) + "/download",undefined,true);
        saveDownload(blob,doc.filename);
        return "Original downloaded. Protect the local copy.";
      });
      item.append(button);
    } else {
      item.append(node("p","No original file registered.","meta"));
    }
    list.append(item);
  }
  if (!list.childElementCount) list.append(node("p","No documents registered."));
}
$("source-files").ontoggle = () => {
  if ($("source-files").open && session) run(loadDocuments);
};
async function audit() {
  const data = await api("security/audit");
  $("events").replaceChildren(...data.events.map(e => node("p",[
    new Date(e.stamp*1000).toLocaleString("en-IN"),e.actor,e.event,e.target,e.outcome
  ].filter(Boolean).join(" · "),"meta")));
}
$("login").onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const credentials = Object.fromEntries(new FormData($("login")));
    $("login").reset();
    await api("security/login",credentials);
    signIns?.postMessage("changed");
    session = await api("security/session");
    if (session.username !== credentials.username.trim().toLowerCase()) {
      lock();
      throw new Error("Account changed while signing in. Try again.");
    }
    const {clients} = await api("clients");
    $("identity").textContent = [session.name,session.username,session.role].join(" · ");
    $("client").replaceChildren(...clients.map(c => new Option(c.name,c.id)));
    $("import").hidden = session.role === "reviewer";
    $("audit").hidden = session.role !== "admin";
    $("audit").open = false;
    $("desk").hidden = false;
    $("login").hidden = true;
    return refresh();
  });
};
$("compare").onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const data = new FormData($("compare")), client_id = $("client").value, period = data.get("period");
    const [year,month] = period.split("-").map(Number);
    const start = month < 4 ? year - 1 : year;
    async function upload(key, category) {
      const body = new FormData();
      body.set("client_id",client_id);
      body.set("period",period);
      body.set("financial_year",start + "-" + String(start+1).slice(-2));
      body.set("document_category",category);
      body.set("file",data.get(key));
      return (await api("documents/upload",body)).document.id;
    }
    const purchase_document_id = await upload("books","PURCHASE_REGISTER");
    const gstr2b_document_id = await upload("tax","GSTR_2B");
    const result = await api("reconcile/gst",{client_id,period,purchase_document_id,gstr2b_document_id});
    await refresh();
    $("report").elements.month.value = period;
    return "Run " + result.run_id + " · Exceptions found " + result.summary.total_exceptions;
  });
};
$("logout").onclick = () => run(async () => {
  try { await api("security/logout",{}); signIns?.postMessage("changed"); } finally { lock(); }
  return "Signed out.";
});
$("client").onchange = () => run(refresh);
$("refresh").onclick = () => run(async () => {
  const previous = $("client").value;
  const {clients} = await api("clients");
  $("client").replaceChildren(...clients.map(c => new Option(c.name,c.id)));
  if (clients.some(c => c.id === previous)) $("client").value = previous;
  return refresh();
});
$("filter").onchange = renderReviews;
$("audit").ontoggle = () => { if ($("audit").open && session?.role === "admin") run(audit); };
window.addEventListener("pagehide",lock);

$("report").onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const period = new FormData($("report")).get("month");
    const report = await api("reports/generate", {client_id:$("client").value,
      period,report_type:"REVIEW_SUMMARY",format:"CSV"});
    const blob = await api("reports/" + encodeURIComponent(report.report_id) + "/download",undefined,true);
    saveDownload(blob,"CA360-reviews-" + period + "-" + report.report_id + ".csv");
    return "Review CSV prepared for " + period + ".";
  });
};

// Clear stale records when an operator revokes access or a browser changes identity.
async function checkAccess() {
  if (busy || checking || !session || document.hidden) return;
  const current = session;
  checking = true;
  try {
    const res = await fetch("/api/security/session",{cache:"no-store"});
    const data = res.ok ? await res.json() : null;
    if (current === session && data?.context !== current.context) {
      lock();
      message("Session ended. Sign in again.", true);
    }
  } catch {
    if (current === session) {
      lock();
      message("Unable to confirm access. Sign in again.", true);
    }
  } finally {
    checking = false;
  }
}
setInterval(checkAccess, 30000);
document.addEventListener("visibilitychange",checkAccess);
window.addEventListener("focus",checkAccess);

async function loadCatalog() {
  const data = await api("reference/catalog");
  const select = $("topic-choice");
  select.replaceChildren(new Option("Choose a topic", ""));
  const groups = new Map();
  for (const topic of data.topics) {
    if (!groups.has(topic.category)) {
      const group = document.createElement("optgroup");
      group.label = topic.category;
      select.append(group);
      groups.set(topic.category, group);
    }
    groups.get(topic.category).append(new Option(topic.title, topic.example));
  }
  $("coverage").textContent = data.topics.length + " reference topics · " + data.training_examples + " training examples";
}
$("reference").ontoggle = () => {
  if ($("reference").open && session) run(loadCatalog);
};
$("topic-choice").onchange = () => {
  if ($("topic-choice").value) {
    $("ask").elements.question.value = $("topic-choice").value;
    $("guidance").replaceChildren();
  }
};
$("ask").onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const panel = $("guidance");
    panel.replaceChildren();
    const question = new FormData($("ask")).get("question");
    const result = await api("reference/tax",{question});
    if (question !== $("ask").elements.question.value) return "Search again for the edited question.";
    if (result.title) panel.append(node("h3",result.title));
    panel.append(node("p",result.answer));
    if (result.effective_note) panel.append(node("p", result.effective_note, "meta"));
    for (const source of result.sources) {
      const link = node("a",source.label);
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      panel.append(link,node("p",(source.kind ? source.kind + " · " : "") + "Source checked " + source.checked,"meta"));
    }
    return result.topic ? "Reference found." : "Outside reference coverage.";
  });
};
$("ask").oninput = () => $("guidance").replaceChildren();

function sourceLink(source) {
  const link = node("a", source.label);
  link.href = source.url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}
function renderResearch(panel, result) {
  panel.append(node("h3", result.mode === "transition" ? "Historical transition reference" :
    result.mode === "grounded" ? "Source-grounded answer" :
    result.mode === "research_only" ? "Research leads — not a conclusion" : "No answer"));
  if (result.basis) panel.append(node("p",result.basis + " · " + result.event + " · FY " + result.period));
  if (result.answer) panel.append(node("p", result.answer));
  panel.append(node("p", result.note, "meta"));
  for (const item of result.evidence) {
    const card = node("article");
    const prefix = item.selected === undefined ? "" : item.selected ? "Selected · " : "Other period · ";
    card.append(node("h3", prefix + item.title));
    if (!result.answer || item.selected === false) card.append(node("p", item.passage));
    if (item.effective_note) card.append(node("p", item.effective_note, "meta"));
    card.append(sourceLink(item.source), node("p", item.source.kind + " · Checked " + item.source.checked, "meta"));
    panel.append(card);
  }
}
function updateTransition() {
  const form = $("transition-check");
  const ims = form.elements.transition.value === "ims_credit_note";
  $("contractor-dates").hidden = ims;
  $("ims-period").hidden = !ims;
  form.elements.credit_date.disabled = ims;
  form.elements.payment_date.disabled = ims;
  form.elements.gstr2b_period.disabled = !ims;
  $("transition-results").replaceChildren();
}
$("transition-check").oninput = updateTransition;
$("transition-check").onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = () => {
    const {transition_fy, ...dates} = Object.fromEntries(new FormData(form));
    return {...dates, transition:form.elements.transition.value, period:transition_fy};
  };
  run(async () => {
    const panel = $("transition-results");
    panel.replaceChildren();
    const snapshot = values();
    const result = await api("reference/research",snapshot);
    if (JSON.stringify(snapshot) !== JSON.stringify(values())) return "Dates changed. Check again.";
    renderResearch(panel,result);
    return "Transition check complete.";
  });
};
function researchValues() {
  return Object.fromEntries(new FormData($("research")));
}
$("research").onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const panel = $("research-results");
    panel.replaceChildren();
    // run() disables select controls; read their value explicitly.
    const values = researchValues();
    values.category = $("research").elements.category.value;
    const snapshot = JSON.stringify(values);
    const result = await api("reference/research", {
      question:values.question, period:values.financial_year || null, category:values.category || null
    });
    const current = researchValues();
    current.category = $("research").elements.category.value;
    if (JSON.stringify(current) !== snapshot) return "Search again for the edited question.";
    renderResearch(panel, result);
    return "Research complete.";
  });
};
$("research").oninput = () => $("research-results").replaceChildren();
$("load-cases").onclick = () => run(async () => {
  const result = await api("reference/scenarios");
  const list = $("cases");
  list.replaceChildren();
  for (const item of result.cases) {
    const card = node("article");
    card.append(node("h3",item.title));
    for (const row of item.rows) {
      const details = node("p",
        row.ref + " · " + row.status + " · " + item.left_label + ": ₹" + row.left +
        " · " + item.right_label + ": " + (row.right === null ? "Missing" : "₹" + row.right) +
        " · Difference: " + (row.difference === null ? "Unavailable" : "₹" + row.difference));
      card.append(details);
    }
    card.append(node("p",item.review_action), sourceLink(item.source));
    list.append(card);
  }
  return "Synthetic practice cases loaded.";
});

let noticeRows = [];
function filterNotices() {
  const query = $("notice-filter").value.trim().toLowerCase();
  const list = $("notice-list");
  list.replaceChildren();
  for (const item of noticeRows) {
    if (![item.ref,item.label,item.posted].join(" ").toLowerCase().includes(query)) continue;
    const card = node("article");
    card.append(node("h3",item.label),node("p","Notification " + item.ref + " · Posted " + item.posted,"meta"));
    list.append(card);
  }
  if (!list.childElementCount) list.append(node("p","No matching notices in this list."));
}
function showNotices(refresh) {
  return run(async () => {
    const result = await api("reference/notices",refresh ? {} : undefined);
    noticeRows = result.rows;
    const label = {saved:"Saved list",refreshed:"Portal refreshed",unavailable:"Refresh unavailable · Saved list"}[result.mode];
    const stamp = result.checked.length === 10 ? result.checked : new Date(result.checked).toLocaleString("en-IN",{timeZone:"Asia/Kolkata"}) + " IST";
    $("checked").textContent = label + " · Checked " + stamp + " · Checks limited to once every five minutes.";
    filterNotices();
    return label;
  });
}
$("notices").ontoggle = () => { if ($("notices").open && session) showNotices(false); };
$("fetch-notices").onclick = () => showNotices(true);
$("notice-filter").oninput = filterNotices;

let pressRows = [];
function filterPress() {
  const query = $("press-filter").value.trim().toLowerCase();
  const list = $("press-list");
  list.replaceChildren();
  for (const item of pressRows) {
    if (![item.ref,item.label,item.posted].join(" ").toLowerCase().includes(query)) continue;
    const card = node("article");
    const link = node("a",item.label);
    link.href = item.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    card.append(link,node("p","PIB release " + item.ref + " · Posted " + item.posted,"meta"));
    list.append(card);
  }
  if (!list.childElementCount) list.append(node("p","No matching announcements in this list."));
}
function showPress(refresh) {
  return run(async () => {
    const result = await api("reference/press",refresh ? {} : undefined);
    pressRows = result.rows;
    const label = {saved:"Saved selection",refreshed:"RSS refreshed",no_relevant_items:"RSS checked · No relevant items",unavailable:"Refresh unavailable · Saved selection"}[result.mode];
    const stamp = result.checked.length === 10 ? result.checked : new Date(result.checked).toLocaleString("en-IN",{timeZone:"Asia/Kolkata"}) + " IST";
    $("press-checked").textContent = label + " · Checked " + stamp + " · Updates limited to once every five minutes.";
    filterPress();
    return label;
  });
}
$("press").ontoggle = () => { if ($("press").open && session) showPress(false); };
$("fetch-press").onclick = () => showPress(true);
$("press-filter").oninput = filterPress;

async function loadMembers(change) {
  const id = $("client").value;
  const data = await api("security/assignments?client_id=" + encodeURIComponent(id),change);
  const list = $("members");
  list.replaceChildren(node("h3",$("client").selectedOptions[0].text + " · " + id));
  if (!data.users.length) list.append(node("p","No staff or reviewer accounts in this firm."));
  for (const user of data.users) {
    const row = node("div",null,"row");
    const action = node("button",user.assigned ? "Revoke access" : "Grant access",user.assigned ? "secondary" : "");
    action.setAttribute("aria-label",action.textContent + " for " + user.username);
    action.onclick = () => {
      if (id !== $("client").value) return;
      if (user.assigned && !window.confirm("Revoke " + user.username + "’s access to " + id + " and sign them out?")) return;
      run(async () => {
        await loadMembers({username:user.username,grant:!user.assigned});
        return "Access updated for " + user.username + ".";
      });
    };
    row.append(node("p",user.username + " · " + user.role + (user.assigned ? " · Assigned" : "")),action);
    list.append(row);
  }
}
$("access").ontoggle = () => {
  if ($("access").open && session?.role === "admin") run(() => loadMembers());
};

let dayBookRevision = 0;
function clearDayBook() {
  dayBookRevision++;
  $("tally-results").replaceChildren();
}
function rupees(amount) {
  if (amount === null) return "Unavailable";
  const [unit, fraction] = amount.split(".");
  return "₹" + BigInt(unit).toLocaleString("en-IN") + "." + fraction;
}
const statusLabels = {included:"Included", review:"Needs review", excluded:"Excluded"};
function voucherDetails(row) {
  const item = node("details",null,"voucher");
  const top = node("summary");
  top.append(node("span",row.number || "No number","voucher-number"),
    node("span",row.category || row.source_type || "Unclassified"),
    node("span",statusLabels[row.status],"voucher-status " + row.status));
  item.append(top, node("p","Voucher " + row.position + " · " + row.date +
    " · Source type " + (row.source_type || "Unavailable"),"meta"));
  if (row.issues.length) item.append(node("p",row.issues.join(" · "),"voucher-reasons"));
  if (row.imbalance && row.imbalance !== "0.00") {
    item.append(node("p","Out of balance by " + rupees(row.imbalance),"voucher-reasons"));
  }
  if (row.lines.length) {
    const lines = node("dl",null,"voucher-lines");
    for (const line of row.lines) {
      lines.append(node("dt",line.ledger || "Unnamed ledger"),
        node("dd",(line.side || "Unknown direction") + " · " + (line.amount || "Missing amount")));
      if (line.cheque) {
        const cheque = line.cheque;
        const note = cheque.incomplete ? "Incomplete details" :
          cheque.number + " · " + cheque.date + (cheque.reused ? " · Reused number" : "");
        lines.append(node("dt","Cheque"),node("dd",note,cheque.incomplete || cheque.reused ? "financial-warning" : ""));
      }
    }
    item.append(lines,node("p","Debit " + rupees(row.debit) + " · Credit " + rupees(row.credit)));
  }
  return item;
}
function trialSide(pair) {
  if (pair.dr !== "0.00") return financialAmount(pair.dr) + " Dr";
  if (pair.cr !== "0.00") return financialAmount(pair.cr) + " Cr";
  return financialAmount("0.00");
}

function showTrialComparison(out, data) {
  const amount = financialAmount;
  const heading = node("h4","Ledger check · " + words(data.status));
  heading.tabIndex = -1;
  out.append(heading,node("p",data.differences + " ledger differences · Statement comparison " +
    words(data.statement_check) + ". Positive gaps are debit differences. Negative gaps are credit differences."));
  for (const [name,t] of Object.entries(data.totals)) {
    out.append(node("p",words(name) + " · Dr " + amount(t.debit) + " · Cr " +
      amount(t.credit) + " · Gap " + amount(t.gap)));
  }
  const s = data.statements;
  if (s) {
    out.append(node("h4","Period result " + amount(s.period_result)),
      node("p","Result is the change in income less expenses. Closing figures include balances brought forward.","meta"));
    for (const key of ["reconstructed","reported","declared"]) {
      const r = s[key];
      if (!r) continue;
      const label = {reconstructed:"Calculated closing",reported:"CSV closing",declared:"Statement totals"}[key];
      out.append(node("p",label + " · Assets " + amount(r.assets) + " · Liabilities " +
        amount(r.liabilities) + " · Equity before result " + amount(r.equity) +
        "\nIncome " + amount(r.income) + " · Expenses " + amount(r.expense) +
        " · Result " + amount(r.result) + " · Equation gap " + amount(r.equation_gap)));
    }
    if (s.class_gaps) {
      for (const [name, gap] of Object.entries(s.class_gaps)) {
        if (gap !== "0.00") out.append(node("p",name + " statement gap " + amount(gap),"financial-warning"));
      }
    }
  } else {
    out.append(node("p","Statement totals withheld. Check opening balances and unresolved or absent vouchers.","financial-warning"));
  }
  out.append(node("p","Day Book SHA-256 " + data.daybook_sha256 + "\nCSV SHA-256 " +
    data.controls_sha256 + "\nComparison " + data.fingerprint,"meta"));
  const sorted = data.rows.slice().sort((a,b)=>Number(a.gap==="0.00")-Number(b.gap==="0.00"));
  financialPages(out,sorted,r=>{
    const row = node("article",null,"bank-proof");
    row.append(node("b",r.ledger + " · " + r.account_class + " · CSV record " + r.control_row),
      node("p","Opening " + trialSide(r.opening) + " · Dr " + amount(r.debit) + " · Cr " + amount(r.credit)),
      node("p","Calculated " + trialSide(r.reconstructed) + " · Reported " + trialSide(r.reported) +
        " · Gap " + amount(r.gap),r.gap !== "0.00" ? "financial-warning" : "meta"));
    return row;
  },"No ledger rows.");
  heading.focus();
}

function trialPanel(data) {
  const block = node("details",null,"bank-proof"), trial = data.trial;
  block.append(node("summary","Trial balance · " + trial.rows.length + " ledgers"),
    node("p","Included movements · Dr " + financialAmount(trial.debit) + " · Cr " +
      financialAmount(trial.credit) + " · Opening balances excluded."));
  if (data.counts.review || !data.counts.included) {
    block.append(node("p","Incomplete Day Book. Only included vouchers contribute to movements.","financial-warning"));
  }
  if (data.document_id) {
    block.append(node("p","Download the template and enter independent balances in INR. Use asset, liability, equity, income or expense. Enter 0 on unused sides. Add inactive ledgers with balances. The CSV is checked without saving it.","meta"),
      node("p","Optional statement check: append five rows with account_class set to statement. Use each class as the ledger name, zero openings and the statement closing figures. Review only. No entries posted.","meta"));
    const template = node("button","Download ledger template","secondary");
    template.onclick = () => {
      const lines = [data.trial_columns.join(",")];
      for (const r of trial.rows) {
        const values = [data.client_id,data.document_id,data.period,r.ledger];
        if (values.some(v=>/^[=+@-]|[\u0000-\u001f]/u.test(v.normalize("NFKC").trimStart()))) {
          message("A ledger identifier is unsafe for a spreadsheet. Prepare the CSV as plain text.",true);
          return;
        }
        lines.push(values.map(v=>'"'+v.replaceAll('"','""')+'"').join(",") + ",,,,,");
      }
      saveDownload(new Blob([lines.join("\r\n")+"\r\n"],{type:"text/csv"}),"CA360-ledgers.csv");
    };
    const form = node("form",null,"row"), out = node("section");
    const file = field(form,"Ledger balances (CSV)","input","trial_file");
    file.type = "file";
    file.accept = ".csv";
    file.required = true;
    file.oninput = () => out.replaceChildren();
    form.append(node("button","Check balances"));
    form.onsubmit = event => {
      event.preventDefault();
      const selected = file.files[0], revision = dayBookRevision;
      out.replaceChildren();
      run(async () => {
        const result = await api("tally/documents/" + encodeURIComponent(data.document_id) +
          "/trial-balance?" + new URLSearchParams({client_id:data.client_id}), selected,false,null,"text/csv");
        if (revision !== dayBookRevision || selected !== file.files[0] || data.client_id !== $("client").value ||
            result.document_id !== data.document_id || result.client_id !== data.client_id ||
            result.period !== data.period) return "Selection changed. Check balances again.";
        showTrialComparison(out,result);
        return "Trial balance checked. No entries posted.";
      });
    };
    block.append(template,form,out);
  } else block.append(node("p","Open a saved Day Book to compare opening and closing balances.","meta"));
  const ledger = node("details",null,"bank-proof");
  ledger.append(node("summary","Ledger movements and voucher lines"));
  ledger.ontoggle = () => {
    if (!ledger.open || ledger.childElementCount > 1) return;
    financialPages(ledger,trial.rows,r=>{
      const row = node("details",null,"bank-case");
      row.append(node("summary",r.ledger + " · Dr " + financialAmount(r.debit) +
        " · Cr " + financialAmount(r.credit) + " · Net " + trialSide(r.movement)));
      row.ontoggle = () => {
        if (row.open && row.childElementCount === 1) financialPages(row,r.evidence,e=>{
          const v = data.rows[e.voucher-1], line = v.lines[e.line-1];
          return node("p",v.date + " · Voucher " + e.voucher + " (" + v.number + ") · Line " + e.line +
            " · " + line.side + " " + line.amount.replace(/^-/,"") + " INR");
        },"No postings.");
      };
      return row;
    },"No included postings.");
  };
  block.append(ledger);
  return block;
}

function forensicPanel(data) {
  const review = data.forensics;
  const block = node("details",null,"bank-proof");
  block.append(node("summary","Payment and journal checks · " + review.findings.length + (review.findings.length === 1 ? " flag" : " flags")),
    node("p",review.affected_count + " distinct vouchers flagged in this Day Book. Groups may overlap. " +
      "Verify originals and bank entries before drawing conclusions. No entries changed.","financial-warning"));
  const unsupported = review.unsupported_bill_positions;
  if (unsupported.length) {
    const more = node("details",null,"bank-proof");
    more.append(node("summary",unsupported.length + " included purchases or payments without verified bill links"));
    more.ontoggle = () => {
      if (more.open && more.childElementCount === 1) {
        financialPages(more,unsupported,pos=>node("p","Voucher " + pos + " · " + data.rows[pos-1].number),"");
      }
    };
    block.append(more);
  }
  const amounts = {gross:"Purchase gross",allocated:"Allocated",excess:"Excess",
    share:"Repeated share",per_voucher:"Each journal",q1:"Lower quartile",q3:"Upper quartile",cutoff:"Review cutoff"};
  const labels = {gstin:"Supplier GSTIN",ledger:"Ledger",invoice:"Invoice",ledger_count:"Ledgers",
    supported_purchases:"Supported purchases",peer_count:"Journals in group"};
  const roles = {cycle:"Cycle",above_cutoff:"Above cutoff",peer:"Comparison",side_a:"Direction A",
    side_b:"Direction B",offset:"Offset",payment:"Payment",allocation:"Allocation",
    purchase:"Purchase",instrument:"Instrument"};
  const render = flag => {
    const group = node("details",null,"bank-case");
    const context = flag.detail.invoice ? flag.detail.invoice + " · " : "";
    const count = flag.sources.length;
    group.append(node("summary",context + flag.title + " · " + count +
      (count === 1 ? " source record" : " source records")));
    group.ontoggle = () => {
      if (!group.open || group.childElementCount > 1) return;
      group.append(node("p",flag.guidance));
      const totals = node("div",null,"bank-totals");
      const notes = [];
      for (const [key,value] of Object.entries(flag.detail)) {
        if (Object.hasOwn(amounts,key)) {
          const tile = node("div",amounts[key],["excess","cutoff","share","per_voucher"].includes(key) ? "check" : "");
          tile.append(node("strong",financialAmount(value)));
          totals.append(tile);
        } else {
          notes.push((labels[key] || words(key)) + " · " + value);
        }
      }
      if (notes.length) group.append(node("p",notes.join("  |  "),"meta"));
      if (totals.childElementCount) group.append(totals);
      // Surface outliers on page one without changing exported source order.
      const sources = flag.code === "journal_outlier"
        ? [...flag.sources.filter(s=>s.role !== "peer"),...flag.sources.filter(s=>s.role === "peer")]
        : flag.code === "journal_cycle"
          ? [...flag.sources].sort((a,b)=>a.step-b.step) : flag.sources;
      financialPages(group,sources,src=>{
        const source = node("section");
        const row = data.rows[src.position-1];
        const role = src.step ? "Step " + src.step : roles[src.role] || words(src.role);
        const label = role + " · Voucher " + src.position +
          (src.line ? " · Line " + src.line : "") + (src.allocation ? " · Bill " + src.allocation : "") +
          (src.amount ? " · " + financialAmount(src.amount) :
            row.category === "Journal" ? " · Debit " + financialAmount(row.debit) : "");
        source.append(node("b",label,src.role === "above_cutoff" ? "financial-warning" : ""));
        if (src.step) source.append(node("p",row.lines.find(l=>l.side==="Credit").ledger + " → " +
          row.lines.find(l=>l.side==="Debit").ledger,"meta"));
        const record = voucherDetails(row);
        record.className = "bank-proof";
        source.append(record);
        return source;
      },"");
    };
    return group;
  };
  const list = node("section");
  block.append(list);
  if (!review.findings.length) {
    list.append(node("p","No rule matched. Check held vouchers and unsupported references separately."));
  } else {
    const filter = field(block,"Filter payment and journal checks","select","forensic_rule");
    filter.add(new Option("All checks",""));
    const rules = new Map(review.findings.map(f=>[f.code,f.title]));
    for (const [code,title] of rules) filter.add(new Option(title,code));
    block.append(list);
    filter.onchange = () => {
      list.replaceChildren();
      financialPages(list,review.findings.filter(f=>!filter.value || filter.value===f.code),render,"");
    };
    filter.onchange();
  }
  if (data.document_id) {
    const exportButton = node("button","Export Day Book checks","secondary");
    exportButton.onclick = () => run(async () => {
      const revision = dayBookRevision;
      const query = new URLSearchParams({client_id:data.client_id,fingerprint:review.fingerprint});
      const csv = await api("tally/documents/" + encodeURIComponent(data.document_id) +
        "/forensic-report?" + query,undefined,true);
      if (revision !== dayBookRevision || data.client_id !== $("client").value) return "Selection changed.";
      saveDownload(csv,"CA360-Day-Book-checks.csv");
      return "Day Book checks exported for review.";
    });
    block.append(exportButton);
  }
  block.append(node("p","Evidence " + review.fingerprint,"meta"));
  return block;
}

function showDayBook(data, source) {
  const panel = $("tally-results");
  panel.replaceChildren();
  const preview = Boolean(source);
  const title = node("h3",(preview ? "Preview" : "Saved Day Book") + " · " + data.client_name + " · " + data.period);
  title.tabIndex = -1;
  panel.append(title);
  if (!preview) panel.append(node("p","Review " + data.review_id + " · Parser v" + data.version,"meta"));
  panel.append(node("p",data.has_company_header
    ? "Company header matches the selected client name."
    : "No company header found. Check the client against the original export.","meta"));
  const stats = node("div",null,"tally-stats");
  for (const [status,label] of Object.entries(statusLabels)) {
    const n = node("div",null,status);
    n.append(node("b",data.counts[status]),node("span",label));
    stats.append(n);
  }
  panel.append(stats,forensicPanel(data),trialPanel(data));
  if (data.totals.length) {
    const table = node("table",null,"voucher-totals");
    table.append(node("caption","Included vouchers by type"));
    const head = table.createTHead().insertRow();
    for (const heading of ["Type","Count","Amount"]) {
      const th = node("th",heading);
      th.scope = "col";
      head.append(th);
    }
    const body = table.createTBody();
    for (const total of data.totals) {
      const tr = body.insertRow();
      const th = node("th",total.category);
      th.scope = "row";
      tr.append(th,node("td",total.count),node("td",rupees(total.amount)));
    }
    panel.append(table,node("p","Each balanced voucher counts once. Amounts can include tax. Only this file is included.","meta"));
  } else {
    panel.append(node("p","No vouchers qualified for totals."));
  }

  const filters = node("div",null,"row");
  const status = field(filters,"Show vouchers","select","tally_status");
  status.add(new Option("All statuses",""));
  for (const [key,label] of Object.entries(statusLabels)) status.add(new Option(label,key));
  if (data.counts.review) status.value = "review";
  const search = field(filters,"Number, type or ledger","input","tally_search");
  search.type = "search";
  search.autocomplete = "off";
  const resultCount = node("p",null,"meta");
  resultCount.setAttribute("role","status");
  const items = node("div",null,"voucher-list");
  const nav = node("div",null,"row");
  const previous = node("button","Previous vouchers","secondary");
  const next = node("button","Next vouchers","secondary");
  nav.append(previous,next);
  let offset = 0;
  const pageSize = 20;
  function render() {
    const q = search.value.trim().toLowerCase();
    const matches = data.rows.filter(r => (!status.value || status.value === r.status) &&
      (!q || [r.number, r.source_type, r.category, ...r.lines.map(l => l.ledger)]
        .join(" ").toLowerCase().includes(q)));
    const page = matches.slice(offset,offset + pageSize);
    items.replaceChildren(...page.map(voucherDetails));
    resultCount.textContent = matches.length ?
      "Showing " + (offset + 1) + "–" + (offset + page.length) + " of " + matches.length :
      "No vouchers match these filters.";
    previous.hidden = offset === 0;
    next.hidden = offset + pageSize >= matches.length;
  }
  status.onchange = search.oninput = () => { offset = 0; render(); };
  function changePage(step) {
    offset += step;
    render();
    resultCount.tabIndex = -1;
    resultCount.focus({preventScroll:true});
    resultCount.scrollIntoView({block:"start"});
  }
  previous.onclick = () => changePage(-pageSize);
  next.onclick = () => changePage(pageSize);
  render();
  panel.append(filters,resultCount,items,nav);

  const actions = node("div",null,"row");
  if (preview) {
    panel.append(node("p","Confirm this export belongs to " + data.client_name +
      ". Saving stores the original and sends the entire file for independent review.","meta"));
    const save = node("button","Save and submit for review");
    save.id = "tally-save";
    save.onclick = () => run(async () => {
      if ($("client").value !== data.client_id || $("tally-month").value !== data.period) {
        clearDayBook();
        throw new Error("Client or period changed. Preview again.");
      }
      const result = await api("tally/import?" + new URLSearchParams({client_id:data.client_id, period:data.period}),
        source,false,data.preview_id);
      $("filter").value = result.reused ? "all" : "open";
      await refresh();
      $("report").elements.month.value = data.period;
      focusDayBookReview(result.document_id);
      return result.reused ? "Already saved. Opened existing review." : "Submitted Day Book for review.";
    });
    actions.append(save);
  }
  const clear = node("button",preview ? "Discard preview" : "Close evidence","secondary");
  clear.onclick = () => {
    clearDayBook();
    $("tally-form").reset();
    if (session.role === "reviewer") $("daybook").hidden = true;
    if (preview) $("daybook").querySelector("summary").focus();
    else focusDayBookReview(data.document_id);
  };
  actions.append(clear);
  panel.append(actions);
  title.focus({preventScroll:true});
  title.scrollIntoView({block:"start"});
}
function focusDayBookReview(id) {
  const button = $("inspect-" + id) || $("filter");
  button.focus({preventScroll:true});
  button.scrollIntoView({block:"center"});
}
async function previewDayBook(sample) {
  clearDayBook();
  const revision = dayBookRevision;
  const client = $("client").value;
  if (sample) {
    $("tally-form").reset();
    $("tally-month").value = "2026-11";
  }
  const period = $("tally-month").value;
  const file = sample ? await api("tally/sample",undefined,true) : $("tally-file").files[0];
  if (revision !== dayBookRevision) return "Preview cancelled.";
  if (!file || (!sample && !file.name.toLowerCase().endsWith(".xml")) ||
      file.size === 0 || file.size > 5 * 1024 * 1024) {
    throw new Error("Choose a non-empty XML file up to 5 MiB.");
  }
  const data = await api("tally/preview?" + new URLSearchParams({client_id:client, period}),file);
  if (revision !== dayBookRevision || $("client").value !== client) return "Preview cancelled.";
  showDayBook(data,file);
  return "Preview ready. Nothing saved.";
}
$("tally-form").oninput = clearDayBook;
$("tally-form").onsubmit = event => {
  event.preventDefault();
  run(() => previewDayBook(false));
};
$("tally-sample").onclick = () => run(() => previewDayBook(true));
function inspectDayBook(id) {
  return run(async () => {
    clearDayBook();
    $("tally-form").reset();
    const revision = dayBookRevision;
    const client = $("client").value;
    const data = await api("tally/documents/" + encodeURIComponent(id) + "?" +
      new URLSearchParams({client_id:client}));
    if (revision !== dayBookRevision || $("client").value !== client) return "Client or input changed.";
    $("daybook").hidden = false;
    $("daybook").open = true;
    showDayBook(data,null);
    return "Opened saved Day Book.";
  });
}

let financialRevision = 0;
function clearFinancial() {
  financialRevision++;
  $("financial-results").replaceChildren();
}
function financialAmount(value) {
  if (value === null) return "Unavailable";
  const negative = value.startsWith("-");
  const [unit, fraction] = value.replace(/^-/, "").split(".");
  return (negative ? "−" : "") + "₹" + BigInt(unit).toLocaleString("en-IN") + "." + fraction;
}

// Render one page at a time. Never place CSV strings into HTML.
function financialPages(parent, rows, build, emptyMessage) {
  const body = node("div");
  const summary = node("p",null,"meta");
  summary.setAttribute("role","status");
  const controls = node("div",null,"row");
  const previous = node("button","Previous rows","secondary");
  const next = node("button","Next rows","secondary");
  let start = 0;
  const size = 20;
  function render() {
    body.replaceChildren(...rows.slice(start,start + size).map(build));
    summary.textContent = rows.length ?
      "Showing " + (start + 1) + "–" + Math.min(rows.length,start + size) + " of " + rows.length :
      emptyMessage;
    previous.hidden = start === 0;
    next.hidden = start + size >= rows.length;
  }
  function page(step) {
    start += step;
    render();
    summary.tabIndex = -1;
    summary.focus({preventScroll:true});
    summary.scrollIntoView({block:"start"});
  }
  previous.onclick = () => page(-size);
  next.onclick = () => page(size);
  controls.append(previous,next);
  render();
  parent.append(summary,body,controls);
}
function showFinancial(data) {
  const out = $("financial-results");
  out.replaceChildren();
  const heading = node("h3",data.client_name + " · " + data.period);
  heading.tabIndex = -1;
  out.append(heading);
  out.append(node("p",data.scope === "partial"
    ? "Incomplete register. Totals exclude invalid or repeated IDs. Review all excluded rows."
    : data.scope === "no_valid_rows" ? "No valid records. Amounts unavailable."
    : "Totals cover this file only.","financial-warning"));
  out.append(node("p","Accepted without warning " + data.counts.included +
    " · Included with warnings " + data.counts.review + " · Excluded " + data.counts.excluded));
  out.append(node("p","SHA-256 " + data.source_sha256 + " · Engine v" + data.version,"meta"));
  const metrics = node("div",null,"financial-metrics");
  for (const m of data.metrics) {
    const item = node("details",null,"financial-metric");
    item.append(node("summary",m.label + " · " + financialAmount(m.value)),node("p",m.formula,"meta"));
    // Build detailed evidence only when requested; large imports remain responsive.
    item.ontoggle = () => {
      if (!item.open || item.querySelector(".financial-contributions")) return;
      const parts = node("div",null,"financial-contributions");
      financialPages(parts,m.contributions,p => node("p","CSV row " + p.row + " · " + financialAmount(p.amount)),
        "No nonzero contributions.");
      item.append(parts);
    };
    metrics.append(item);
  }
  out.append(metrics,node("h3","Source rows"));
  const filters = node("div",null,"row");
  const filter = field(filters,"Row status","select","financial_status");
  for (const [id,label] of [["","All rows"],["review","Included with warnings"],["excluded","Excluded"],["included","Accepted without warning"]])
    filter.add(new Option(label,id));
  filter.value = data.counts.excluded ? "excluded" : data.counts.review ? "review" : "";
  const rows = node("div");
  function draw() {
    rows.replaceChildren();
    financialPages(rows,data.rows.filter(r => !filter.value || r.status === filter.value),r => {
      const item = node("details",null,"voucher");
      item.append(node("summary","Row " + r.row + " · " + (r.id || "Invalid ID") + " · " + r.status));
      item.append(node("p",(r.kind || "Unknown type") + " · " + (r.date || "Invalid date") + " · " + (r.currency || "Unknown currency"),"meta"));
      if (r.problems.length) item.append(node("p","Excluded: " + r.problems.map(words).join(" · ")));
      if (r.warnings.length) item.append(node("p","Review: " + r.warnings.map(words).join(" · ")));
      for (const [key,value] of Object.entries(r.amounts)) item.append(node("p",key.toUpperCase() + " · " + financialAmount(value)));
      return item;
    },"No rows match this status.");
  }
  filter.onchange = draw;
  draw();
  out.append(filters,rows,node("h3","Conclusions requiring further evidence"));
  for (const [key,reason] of Object.entries(data.unavailable))
    out.append(node("p",words(key) + " unavailable · " + reason));
  out.append(node("h3","Official research references"));
  for (const source of Object.values(data.sources)) {
    const link = node("a",source.title);
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const entry = node("p");
    entry.append(link,document.createTextNode(" · " + source.authority + " · Checked " + source.checked + "\n" + source.note));
    out.append(entry);
  }
  const clear = node("button","Clear analysis","secondary");
  clear.onclick = () => {
    clearFinancial();
    $("financial-form").reset();
    $("financial-panel").querySelector("summary").focus();
  };
  out.append(clear);
  heading.focus({preventScroll:true});
  heading.scrollIntoView({block:"start"});
}
async function analyseFinancial(sample) {
  clearFinancial();
  const revision = financialRevision;
  const client = $("client").value;
  if (sample) {
    $("financial-form").reset();
    $("financial-month").value = "2026-04";
  }
  const period = $("financial-month").value;
  const file = sample ? await api("financial/sample",undefined,true) : $("financial-file").files[0];
  if (revision !== financialRevision || client !== $("client").value) return "Analysis cancelled.";
  if (!file || (!sample && !file.name.toLowerCase().endsWith(".csv")) || !file.size || file.size > 2 * 1024 * 1024)
    throw new Error("Choose a non-empty CSV up to 2 MiB.");
  const result = await api("financial/analyse?" + new URLSearchParams({client_id:client,period}),file,false,null,"text/csv");
  if (revision !== financialRevision || client !== $("client").value) return "Analysis cancelled.";
  showFinancial(result);
  return "Analysis ready. Nothing saved.";
}
$("financial-form").oninput = clearFinancial;
$("financial-form").onsubmit = event => {event.preventDefault();run(() => analyseFinancial(false));};
$("financial-sample").onclick = () => run(() => analyseFinancial(true));
$("financial-download").onclick = () => run(async () => {
  saveDownload(await api("financial/sample",undefined,true),"synthetic_financial_register_apr2026.csv");
  return "Template downloaded.";
});
