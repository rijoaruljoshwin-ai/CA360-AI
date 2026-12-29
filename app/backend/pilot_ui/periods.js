"use strict";

// Keep source selections, previews and opened reviews scoped to this desk session.
const periodDesk = (() => {
  const panel = $("period-panel"), choices = $("period-choices"), results = $("period-results");
  const inputs = $("period-inputs"), form = $("period-form");
  const labels = {open:"Open",candidate:"Possible settlement",partial:"Partly covered",
    conflict:"Amount conflict",ambiguous:"Check reference",discontinuity:"Balance gap"};
  let version = 0;
  function clear() {
    version++;
    results.replaceChildren();
  }
  function reset() {
    clear();
    choices.replaceChildren();
    inputs.hidden = true;
    panel.open = false;
    panel.hidden = true;
    inputs.querySelector("details").open = false;
  }
  function populate(rows) {
    if (session.role === "reviewer") return;
    panel.hidden = inputs.hidden = false;
    const available = rows.filter(r => r.bank_version === 2 && r.status === "APPROVED")
      .sort((a,b) => a.period.localeCompare(b.period) || a.id.localeCompare(b.id));
    for (const r of available) {
      const label = node("label",null,"period-choice");
      const check = node("input");
      check.type = "checkbox";
      check.value = r.id;
      check.dataset.month = r.period;
      label.append(check,node("b",r.period),node("span",r.id,"meta"));
      choices.append(label);
    }
    const enough = new Set(available.map(r => r.period)).size >= 2;
    $("period-preview").hidden = !enough;
    $("period-empty").hidden = enough;
  }
  function selected() {
    return [...choices.querySelectorAll("input:checked")];
  }
  form.oninput = clear;
  form.onsubmit = event => {
    event.preventDefault();
    run(async () => {
      clear();
      const checked = selected();
      if (checked.length < 2 || checked.length > 6 || new Set(checked.map(x => x.dataset.month)).size !== checked.length)
        throw new Error("Select two to six months with one comparison per month.");
      const current = version;
      const selection = {client_id:$("client").value,review_ids:checked.map(v => v.value)};
      const report = await api("bank/periods/preview",selection);
      if (current !== version || report.client_id !== $("client").value) return "Selection changed.";
      show(report,selection);
      return "Cross-month preview ready. No items cleared.";
    });
  };
  for (const [button,kind,ext] of [["period-xml","book","xml"],["period-csv","bank","csv"]]) {
    $(button).onclick = () => run(async () => {
      const month = $("period-example").value;
      const data = await api("bank/periods/sample/" + month + "/" + kind,undefined,true);
      saveDownload(data,"CA360-synthetic-" + kind + "-" + month + "." + ext);
      return "Practice file ready.";
    });
  }
  function route(id,exporting=false) {
    return "bank/periods/" + encodeURIComponent(id) + (exporting ? "/report" : "") +
      "?" + new URLSearchParams({client_id:$("client").value});
  }
  function focusCard(id) {
    const button = $("period-inspect-" + id) || $("filter");
    button.focus({preventScroll:true});
    button.scrollIntoView({block:"center"});
  }
  function addReview(card,r) {
    const inspect = node("button","Inspect cross-month evidence","secondary");
    inspect.id = "period-inspect-" + r.id;
    inspect.onclick = () => run(async () => {
      clear();
      const current = version;
      const report = await api(route(r.id));
      if (current !== version || report.client_id !== $("client").value) return "Selection changed.";
      inputs.hidden = true;
      panel.hidden = false;
      panel.open = true;
      show(report,null);
      return "Cross-month evidence reopened.";
    });
    card.append(inspect);
    if (r.status === "APPROVED") {
      const download = node("button","Download outstanding items CSV");
      download.onclick = () => run(async () => {
        saveDownload(await api(route(r.id,true),undefined,true),"CA360-outstanding-" + r.period + "-" + r.id + ".csv");
        return "Cross-month report ready.";
      });
      card.append(download);
    }
  }
  function bankRow(r) {
    const line = node("div",null,"bank-line");
    line.append(node("b",r.id),node("b",financialAmount(r.amount)),
      node("span",r.date + " · CSV row " + r.row + " · Case " + r.case + " · " +
        words(r.source_status) + " · " + (r.refs || "No reference"),"meta"));
    if (r.reversal_of) line.append(node("span","Reversal of " + r.reversal_of,"financial-warning"));
    return line;
  }
  function lines(parent,title,rows) {
    if (!rows.length) return;
    parent.append(node("h4",title));
    if (rows.length > 20) financialPages(parent,rows,bankRow,"");
    else parent.append(...rows.map(bankRow));
  }
  function itemCard(item) {
    const card = node("details",null,"bank-case");
    const summary = node("summary");
    summary.append(node("span",labels[item.status],"bank-status " + (item.status === "candidate" ? "pending-check" : "open-item")),
      node("span",item.cheque ? "Cheque " + item.cheque.number : item.voucher + (item.instrument_check ? " · Check cheque" : "")),
      node("span",financialAmount(item.outstanding)),node("span",item.age_days + " days","meta"));
    card.append(summary);
    card.ontoggle = () => {
      if (!card.open || card.childElementCount > 1) return;
      card.append(node("p",item.reason));
      if (item.candidate_balance !== null) card.append(node("p","Remaining if confirmed · " + financialAmount(item.candidate_balance)));
      card.append(node("p",item.date + " · Voucher " + item.voucher + " · " + financialAmount(item.amount) +
        "\nDay Book row " + item.row + " · Ledger line " + item.line + " · Case " + item.case +
        (item.cheque ? "\nCheque " + item.cheque.number + " · Instrument date " + item.cheque.date : ""),"meta"));
      if (item.reversal_groups) card.append(node("p","Reversal groups · " + item.reversal_groups.join(", "),"financial-warning"));
      if (item.earlier) lines(card,"Earlier statement evidence",item.earlier);
      lines(card,"Original statement entries",item.original_bank);
      lines(card,"Later statement evidence",item.later);
    };
    return card;
  }
  function referenceCard(warning) {
    const card = node("details",null,"bank-proof reference-card");
    card.append(node("summary",warning.voucher + " · Matched " + warning.period + " · " + financialAmount(warning.amount)));
    card.ontoggle = () => {
      if (!card.open || card.childElementCount > 1) return;
      card.append(node("p",warning.reason),
        node("p",warning.date + " · Day Book row " + warning.row + " · Ledger line " + warning.line + " · Case " + warning.case,"meta"));
      lines(card,"Matched statement evidence",warning.matched_bank);
      lines(card,"Other months",warning.outside);
    };
    return card;
  }
  function addMovementControls(bridge,report) {
    const options = node("div",null,"row");
    const detail = node("div");
    for (const month of report.months) {
      const explain = node("button","Explain " + month.period,"secondary");
      explain.type = "button";
      explain.onclick = () => run(async () => {
        detail.replaceChildren();
        const current = version;
        const evidence = await bankDesk.movement(report,month);
        if (version !== current || !results.contains(bridge) || report.client_id !== $("client").value)
          return "Selection changed.";
        const close = node("button","Close monthly explanation","secondary");
        close.onclick = () => {
          detail.replaceChildren();
          explain.focus();
          message("Monthly explanation closed.");
        };
        detail.append(evidence,close);
        if (bridge.open) {
          const heading = evidence.querySelector("h4");
          heading.focus({preventScroll:true});
          heading.scrollIntoView({block:"start"});
        }
        return "Rechecked " + month.period + " against the saved monthly comparison.";
      });
      options.append(explain);
    }
    bridge.append(options,detail);
  }
  function show(report,selection) {
    const heading = node("h3",report.ledger + " · " + report.months[0].period + " to " + report.months.at(-1).period);
    heading.tabIndex = -1;
    results.replaceChildren(heading,node("p",report.client_name + " · " + (selection ? "Preview" : words(report.status)) +
      " · As of " + report.as_of,"meta"));
    const totals = node("div",null,"bank-totals");
    for (const [label,value] of [["Book items",report.items.length],["Identified cheques",report.cheque_count],
        ["Possible settlements",report.counts.candidate || 0]]) {
      const cell = node("div");
      cell.append(node("span",label),node("strong",String(value)));
      totals.append(cell);
    }
    results.append(totals,node("p",report.continuity ? "Bank and book balances continue between all selected months." :
      "Approval blocked. Check each opening balance against the previous closing balance.",report.continuity ? "period-ok" : "financial-warning"));
    const b = report.bridge;
    const bridge = node("details",null,"bank-proof");
    bridge.append(node("summary","Closing difference · " + financialAmount(b.closing) + " (bank less books)"),
      node("p","Opening difference " + financialAmount(b.opening) + "\nMovement difference " + financialAmount(b.movements) +
        "\nNet gaps between months " + financialAmount(b.net_gaps) + "\nClosing difference " + financialAmount(b.closing)));
    addMovementControls(bridge,report);
    results.append(bridge);
    const age = node("details",null,"bank-proof bank-balances");
    age.append(node("summary","Ageing of original outstanding amounts"));
    const table = node("table");
    table.append(node("caption","Original amounts before any suggested settlements"));
    const head = table.createTHead().insertRow();
    for (const label of ["Days","Items","Payments","Receipts"]) {
      const cell = node("th",label);
      cell.scope = "col";
      head.append(cell);
    }
    const body = table.createTBody();
    for (const bucket of report.ageing) {
      const row = body.insertRow();
      const band = node("th",bucket.days);
      band.scope = "row";
      row.append(band,node("td",bucket.count),node("td",financialAmount(bucket.payments)),node("td",financialAmount(bucket.receipts)));
    }
    age.append(table);
    results.append(age);
    const proof = node("details",null,"bank-proof");
    proof.open = !report.continuity;
    proof.append(node("summary","Monthly balances and source reviews"));
    for (const m of report.months) {
      proof.append(node("h4",m.period),node("p","Bank " + financialAmount(m.bank_opening) + " → " +
        financialAmount(m.bank_closing) + " · Books " + financialAmount(m.books_opening) + " → " + financialAmount(m.books_closing)));
      proof.append(node("p","Movement difference · " + financialAmount(m.movement_difference),"meta"));
      if (m.bank_gap !== null) proof.append(node("p","Opening less previous closing · Bank " + financialAmount(m.bank_gap) +
        " · Books " + financialAmount(m.books_gap), m.bank_gap !== "0.00" || m.books_gap !== "0.00" ? "financial-warning" : "meta"));
      proof.append(node("p","Review " + m.review_id + " · " + m.exceptions + " transaction exceptions\nDay Book " + m.daybook_id +
        "\nStatement " + m.statement_id + "\nEvidence SHA-256 " + m.fingerprint,"meta"));
    }
    proof.append(node("p","Comparison v" + report.version + " · " + report.fingerprint,"meta"));
    results.append(proof);
    bankDesk.returnsPanel(results,report.reversal_groups);
    if (report.reference_alerts?.length) {
      const alerts = node("details",null,"bank-proof");
      alerts.append(node("summary","References outside matched months · " + report.reference_alerts.length,"financial-warning"),
        node("p","Check these entries separately. A shared reference alone cannot prove duplicate payment. These vouchers do not add to outstanding balances.","meta"));
      financialPages(alerts,report.reference_alerts,referenceCard,"");
      results.append(alerts);
    }
    if (report.repeated_ids.length) {
      const alerts = node("details",null,"bank-proof");
      alerts.append(node("summary",report.repeated_ids.length + " transaction IDs recur across months","financial-warning"));
      financialPages(alerts,report.repeated_ids.flat(),bankRow,"");
      results.append(alerts);
    }
    results.append(node("p","Signed amounts show the original outstanding portion. Age runs from the voucher date to the last month-end. " +
      "Check the original evidence before treating any item as settled. This review never clears entries.","meta"));
    const filters = node("div",null,"row");
    const status = field(filters,"Book items","select","period_status");
    status.add(new Option("All items","all"));
    status.add(new Option("Cheques only","cheques"));
    const incomplete = report.items.filter(i => i.instrument_check).length;
    if (incomplete) {
      status.add(new Option("Incomplete cheque details (" + incomplete + ")","instrument"));
      results.append(node("p","Check incomplete cheque details before assessing settlement. Affected vouchers · " + incomplete,"financial-warning"));
    }
    for (const [key,label] of Object.entries(labels)) if (report.counts[key])
      status.add(new Option(label + " (" + report.counts[key] + ")",key));
    const ageBand = field(filters,"Voucher age","select","period_age");
    ageBand.add(new Option("All ages","all"));
    for (const bucket of report.ageing) if (bucket.count) ageBand.add(new Option(bucket.days + " days",bucket.days));
    const query = field(filters,"Voucher or cheque number","input","period_query");
    query.type = "search";
    query.autocomplete = "off";
    const list = node("div");
    function draw() {
      const q = query.value.trim().toLowerCase();
      const matches = report.items.filter(i => (ageBand.value === "all" || i.age_band === ageBand.value) && (status.value === "all" || status.value === i.status ||
        (status.value === "cheques" && i.cheque) || (status.value === "instrument" && i.instrument_check)) && (i.voucher + " " + (i.cheque?.number || "")).toLowerCase().includes(q));
      list.replaceChildren();
      financialPages(list,matches,itemCard,"No single-voucher book items match these filters.");
    }
    ageBand.onchange = status.onchange = query.oninput = draw;
    draw();
    const actions = node("div",null,"row");
    results.append(filters,list,actions);
    if (selection) {
      const submit = node("button","Submit cross-month review");
      submit.onclick = () => run(async () => {
        if (selection.client_id !== $("client").value || !results.contains(submit)) throw new Error("Select the months again.");
        const saved = await api("bank/periods/submit",{...selection,preview_id:report.preview_id});
        $("filter").value = saved.reused ? "all" : "open";
        await refresh();
        focusCard(saved.review_id);
        return saved.reused ? "Opened existing review." : "Cross-month review submitted.";
      });
      actions.append(submit);
    }
    const close = node("button",selection ? "Discard cross-month preview" : "Close cross-month evidence","secondary");
    close.onclick = () => {
      clear();
      if (selection) $("period-preview").focus();
      else {
        inputs.hidden = panel.hidden = session.role === "reviewer";
        focusCard(report.review_id);
      }
      message("Comparison closed.");
    };
    actions.append(close);
    heading.focus({preventScroll:true});
    heading.scrollIntoView({block:"start"});
  }
  return {reset,populate,addReview};
})();
