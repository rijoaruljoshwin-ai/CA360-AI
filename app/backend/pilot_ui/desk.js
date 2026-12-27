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
  $("members").replaceChildren();
  $("ask").reset();
  $("guidance").replaceChildren();
  $("research").reset();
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
async function api(path, body, download = false) {
  const current = generation;
  const headers = session ? {"X-CA360-Session":session.context} : {};
  const options = {headers, cache:"no-store"};
  if (body !== undefined) {
    options.method = "POST";
    if (body instanceof FormData) options.body = body;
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
    if (r.reviewer_comment) card.append(node("p","Reviewer comment · " + r.reviewer_comment));
    if (r.updated_by) card.append(node("p","Last updated by " + r.updated_by,"meta"));
    if (!final(r) && session.role !== "staff" && r.submitted_by && r.submitted_by !== session.username) {
      const form = node("form");
      const action = field(form,"Decision","select","action");
      for (const value of ["","REQUEST_MORE_EVIDENCE","RETURN_FOR_CORRECTION","REJECT","APPROVE_DRAFT"]) {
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
  $("export").hidden = !id;
  $("source-files").hidden = !id;
  if (!id) return "No active clients assigned. Ask your administrator, then select Refresh.";
  if (session.role === "admin" && $("access").open) await loadMembers();
  const query = "?client_id=" + encodeURIComponent(id);
  const rows = await api("reviews" + query);
  const results = await api("findings" + query);
  reviews = rows.reviews;
  findings = results.findings.filter(f => f.reconciliation_run_id);
  renderReviews();
  renderFindings();
  if ($("source-files").open) await loadDocuments();
  if (session.role === "admin" && $("audit").open) await audit();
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
    panel.append(node("h3", result.mode === "grounded" ? "Source-grounded answer" :
      result.mode === "research_only" ? "Research leads — not a conclusion" : "No answer"));
    if (result.answer) panel.append(node("p", result.answer));
    panel.append(node("p", result.note, "meta"));
    for (const item of result.evidence) {
      const card = node("article");
      card.append(node("h3", item.title));
      if (!result.answer) card.append(node("p", item.passage));
      if (item.effective_note) card.append(node("p", item.effective_note, "meta"));
      card.append(sourceLink(item.source), node("p", item.source.kind + " · Checked " + item.source.checked, "meta"));
      panel.append(card);
    }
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
