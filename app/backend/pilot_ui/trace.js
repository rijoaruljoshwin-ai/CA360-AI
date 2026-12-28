"use strict";

const traceDesk = (() => {
  const panel = $("trace-panel"), form = $("trace-form"), note = $("trace-note");
  const bank = $("trace-bank"), gst = $("trace-gst"), results = $("trace-results");
  let sources = [], revision = 0;

  function clear() {
    revision++;
    results.replaceChildren();
  }
  function reset() {
    clear();
    sources = [];
    bank.replaceChildren();
    gst.replaceChildren();
    note.textContent = "";
    form.hidden = panel.hidden = true;
    panel.open = false;
  }
  function pairs() {
    clear();
    const month = bank.selectedOptions[0]?.dataset.month;
    gst.replaceChildren(new Option("Choose a saved comparison", ""));
    for (const s of sources.filter(s => s.period === month)) {
      gst.add(new Option(s.id + " · " + s.register_name + " · " + s.portal_name, s.id));
    }
    note.textContent = month ? "Confirm both GST files and the bank review for " + month + "." :
      "Choose a bank review to see GST files from the same month.";
  }
  bank.onchange = pairs;
  gst.onchange = clear;
  $("trace-load").onclick = () => run(async () => {
    clear();
    form.hidden = true;
    note.textContent = "";
    bank.replaceChildren();
    gst.replaceChildren();
    const version = revision, client_id = $("client").value;
    const query = "?" + new URLSearchParams({client_id});
    const {runs} = await api("invoice-trace/sources" + query);
    const {reviews} = await api("reviews" + query);
    if (revision !== version || client_id !== $("client").value) return "Selection changed.";
    sources = runs;
    bank.add(new Option("Choose an approved review",""));
    const months = new Set(runs.map(r => r.period));
    for (const r of reviews) {
      if (!r.bank_version || r.status !== "APPROVED" || !months.has(r.period)) continue;
      const option = new Option(r.period + " · " + r.id, r.id);
      option.dataset.month = r.period;
      bank.add(option);
    }
    if (bank.length === 1) {
      note.textContent = "No common month found. Run a GST comparison with two CSVs and obtain independent approval for the Day Book and bank review. Only the latest 100 eligible GST comparisons are listed.";
      return "Check the source months and approvals.";
    }
    pairs();
    form.hidden = false;
    return "Source choices ready.";
  });

  function appendRows(parent, rows, build) {
    if (rows.length > 20) financialPages(parent, rows, build, "");
    else parent.append(...rows.map(build));
  }
  function voucher(v) {
    const section = node("div", null, "bank-proof");
    section.append(node("p", v.kind + " " + v.voucher + " · Day Book row " + v.row + " · " + v.date +
      " · " + financialAmount(v.amount) + (v.supported ? " · " + v.party : " · Check bill allocation")));
    if (v.problem) section.append(node("p",v.problem,"financial-warning"));
    if (v.allocations) {
      section.append(node("p",v.supported ? "Declared bill amounts" : "Declared amounts withheld from all linked totals","meta"));
      appendRows(section,v.allocations,a => node("p","Bill " + a.position + " · " + a.invoice +
        " · " + a.gstin + " · " + financialAmount(a.amount)));
    }
    if (v.bank_status) {
      section.append(node("p", (v.case ? "Bank case " + v.case + " · " : "") + words(v.bank_status), "meta"));
      appendRows(section, v.bank, b => node("p","Statement row " + b.row + " · " + b.id + " · " +
        b.date + " · " + financialAmount(b.amount) + " · " + (b.refs || "No reference"), "meta"));
    }
    return section;
  }
  function sharedEvidence(data) {
    const byRow = new Map(data.shared_payments.map(v => [v.row,v]));
    const held = data.unlinked.filter(v => v.problem);
    if (!byRow.size && !held.length) return;
    const panel = node("section",null,"trace-payments");
    const detail = node("div");
    const title = node("h4","Multi-bill payments");
    const choice = field(panel,"Payment voucher","select","trace_payment");
    choice.append(new Option("Choose a voucher",""));
    for (const v of data.shared_payments) {
      choice.append(new Option(v.voucher + " · " + financialAmount(v.amount) + " · " +
        v.allocations.length + " bills",String(v.row)));
    }
    choice.parentElement.hidden = !byRow.size;
    choice.onchange = () => {
      const record = byRow.get(Number(choice.value));
      detail.replaceChildren(...(record ? [voucher(record)] : []));
    };
    panel.prepend(title,node("p",byRow.size + " linked · " + financialAmount(data.shared_total) +
      " across linked payments · " + held.length + " withheld"));
    const download = node("button","Download allocation worksheet","secondary");
    download.type = "button";
    download.onclick = () => run(async () => {
      const current = revision;
      const query = new URLSearchParams({client_id:data.client_id,review_id:data.review_id,
        run_id:data.run_id,fingerprint:data.fingerprint});
      const csv = await api("invoice-trace/allocations?" + query,undefined,true);
      if (revision !== current || data.client_id !== $("client").value) return "Selection changed.";
      saveDownload(csv,"CA360-bill-allocations-" + data.period + ".csv");
      return "Allocation worksheet downloaded for review.";
    });
    panel.append(detail,download,node("p","The CSV separates payment totals, bank rows and invoice shares. Do not sum across record types.","meta"));
    results.append(panel);
    return v => {
      if (!v.allocation) return voucher(v);
      const section = node("div",null,"bank-proof");
      const button = node("button","Inspect payment " + v.voucher,"secondary");
      button.type = "button";
      button.onclick = () => {
        choice.value = String(v.row);
        choice.onchange();
        const back = node("button","Return to invoice","secondary");
        back.type = "button";
        back.onclick = () => {
          if (button.isConnected) button.focus();
          else choice.focus();
          back.remove();
        };
        detail.prepend(back);
        back.focus();
        panel.scrollIntoView({block:"start"});
      };
      section.append(node("p","Invoice share " + financialAmount(v.amount) + " · Day Book row " +
        v.row + " · Bill " + v.allocation + " · " + v.date),button);
      return section;
    };
  }
  function card(item, payment) {
    const el = node("details", null, "bank-case");
    el.append(node("summary",item.invoice + " · " + item.gstin + " · " +
      (item.status === "review" ? "Review" : "Selected evidence agrees")));
    el.ontoggle = () => {
      if (!el.open || el.childElementCount > 1) return;
      for (const issue of item.issues) el.append(node("p", issue, "financial-warning"));
      if (item.conflicting_rows.length) {
        el.append(node("p","Check Day Book rows " + item.conflicting_rows.join(", "),"meta"));
      }
      for (const [label, rows] of [["Register", item.register], ["GSTR-2B", item.gstr2b]]) {
        appendRows(el, rows, row => node("p", label + " row " + row.row + " · " + row.invoice + " · " + row.date +
          " · Taxable " + financialAmount(row.base) + " · Tax " + financialAmount(row.tax) + " · Gross " + financialAmount(row.gross)));
      }
      el.append(node("p", "Register less GSTR-2B · Taxable " + financialAmount(item.base_difference) +
        " · Tax " + financialAmount(item.tax_difference)));
      appendRows(el, item.purchases, voucher);
      appendRows(el, item.payments, payment);
      el.append(node("p", "Linked debits " + financialAmount(item.linked_amount) +
        " · Gross less linked debits " + financialAmount(item.gross_less_linked)));
    };
    return el;
  }
  function show(data) {
    const proof = node("details",null,"bank-proof");
    proof.append(node("summary","Source IDs and SHA-256 fingerprints"),
      node("p","GST " + data.run_id + " · Bank " + data.review_id + " · " + data.bank_fingerprint,"meta"));
    for (const [key,source] of Object.entries(data.sources)) {
      proof.append(node("p",key + " · " + source.id + " · " + source.sha256,"meta"));
    }
    proof.append(node("p","Trace v" + data.version + " · " + data.fingerprint,"meta"));
    results.append(node("h3",data.client_name + " · " + data.period + " · " + data.ledger),
      node("p",(data.counts.review || 0) + " to review · " + (data.counts.consistent || 0) +
        " with consistent evidence · " + data.bank_exceptions + " bank exceptions across the statement"),
      node("p","Read-only comparison. Check advances, withholding, adjustments and other months. A difference alone cannot establish debt, payment clearance or tax credit eligibility.","meta"),proof);
    const payment = sharedEvidence(data) || voucher;
    if (data.unlinked.length) {
      const unmatched = node("details",null,"bank-proof");
      unmatched.append(node("summary",data.unlinked.length + " vouchers requiring manual allocation","financial-warning"));
      appendRows(unmatched,data.unlinked,voucher);
      results.append(unmatched);
    }
    const rows = node("div");
    const select = field(results, "Invoice evidence", "select", "trace_status");
    select.append(new Option("All invoices",""),new Option("Review","review"),new Option("Consistent","consistent"));
    results.append(rows);
    select.onchange = () => {
      rows.replaceChildren();
      financialPages(rows,data.items.filter(i => !select.value || i.status === select.value),i => card(i,payment),"No invoices in this filter.");
    };
    select.onchange();
    const close = node("button","Clear trace","secondary");
    close.onclick = clear;
    results.append(close);
  }
  form.onsubmit = event => {
    event.preventDefault();
    run(async () => {
      clear();
      const version = revision, client_id = $("client").value, review_id = bank.value, run_id = gst.value;
      const data = await api("invoice-trace/compare?" + new URLSearchParams({client_id,review_id,run_id}));
      if (revision !== version || client_id !== $("client").value || data.client_id !== client_id ||
          data.review_id !== bank.value || data.run_id !== gst.value) return "Selection changed.";
      show(data);
      return "Trace ready. No records changed.";
    });
  };
  return {reset};
})();
