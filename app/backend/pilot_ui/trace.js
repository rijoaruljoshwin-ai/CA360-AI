"use strict";

const traceDesk = (() => {
  const panel = $("trace-panel"), form = $("trace-form"), note = $("trace-note");
  const bank = $("trace-bank"), gst = $("trace-gst"), results = $("trace-results");
  const range = $("trace-range");
  let sources = [], ranges = [], revision = 0;
  const rollPanel = $("rollforward-panel"), rollRange = $("rollforward-range");
  const rollPairs = $("rollforward-pairs"), rollResults = $("rollforward-results");
  const prior = $("rollforward-prior");
  let rollRevision = 0;
  function clearRoll() { rollRevision++; rollResults.replaceChildren(); }
  function resetRoll() {
    clearRoll();
    rollRange.replaceChildren();
    prior.replaceChildren(new Option("Opening not verified",""));
    rollPairs.replaceChildren();
    rollPanel.hidden = true;
    rollPanel.open = false;
  }
  function rollChoices(reviews) {
    resetRoll();
    const byId = new Map(reviews.map(r => [r.id,r.period]));
    const usable = ranges.filter(r => r.monthly_ids.every(id => sources.some(s => s.period === byId.get(id))));
    if (!usable.length) return;
    rollPanel.hidden = false;
    rollRange.add(new Option("Choose approved range",""));
    for (const r of usable) rollRange.add(new Option(r.from + " – " + r.through + " · " + r.id,r.id));
    prior.onchange = clearRoll;
    rollRange.onchange = () => {
      prior.replaceChildren(new Option("Opening not verified",""));
      clearRoll();
      rollPairs.replaceChildren();
      const choice = usable.find(r => r.id === rollRange.value);
      if (!choice) return;
      const [year,month] = choice.from.split("-").map(Number);
      const preceding = month === 1 ? (year - 1) + "-12" : year + "-" + String(month - 1).padStart(2,"0");
      for (const r of reviews) {
        if (r.period === preceding && r.status === "APPROVED" && r.bank_version === 2)
          prior.add(new Option(preceding + " · " + r.id,r.id));
      }
      for (const id of choice.monthly_ids) {
        const month = byId.get(id);
        const input = field(rollPairs,month + " GST comparison","select","roll_run");
        input.required = true;
        input.add(new Option("Choose source pair",""));
        for (const s of sources.filter(s => s.period === month))
          input.add(new Option(s.id + " · " + s.register_name + " · " + s.portal_name,s.id));
        input.onchange = clearRoll;
      }
    };
  }

  function clear() {
    revision++;
    results.replaceChildren();
  }
  function reset() {
    clear();
    resetRoll();
    sources = [];
    ranges = [];
    bank.replaceChildren();
    gst.replaceChildren();
    range.replaceChildren();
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
    const choices = ranges.filter(r => r.monthly_ids.includes(bank.value));
    range.replaceChildren();
    if (choices.length) range.add(new Option("Choose the months to check", ""));
    range.add(new Option("Selected month only", "monthly"));
    for (const r of choices) range.add(new Option(r.from + " – " + r.through + " · " + r.id,r.id));
    note.textContent = month ? "Confirm both GST files and the bank review for " + month + "." :
      "Choose a bank review to see GST files from the same month.";
    if (month) note.textContent += choices.length ?
      " Choose a reviewed range to include later returns and repeated references." :
      " No matching range in the latest 100 approved comparisons. This check covers the selected month only.";
  }
  bank.onchange = pairs;
  gst.onchange = range.onchange = clear;
  $("trace-load").onclick = () => run(async () => {
    clear();
    resetRoll();
    form.hidden = true;
    note.textContent = "";
    bank.replaceChildren();
    gst.replaceChildren();
    range.replaceChildren();
    const version = revision, client_id = $("client").value;
    const query = "?" + new URLSearchParams({client_id});
    const available = await api("invoice-trace/sources" + query);
    const {reviews} = await api("reviews" + query);
    if (revision !== version || client_id !== $("client").value) return "Selection changed.";
    sources = available.runs;
    ranges = available.ranges;
    rollChoices(reviews);
    bank.add(new Option("Choose an approved review",""));
    const months = new Set(sources.map(r => r.period));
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
    if (v.withholding) {
      const t = v.withholding;
      section.append(
        node("p","Supplier debit (line " + t.supplier_line + ") " + financialAmount(v.amount) +
          " = bank credit (line " + t.bank_line + ") " + financialAmount(t.bank_credit) +
          " + " + t.ledger + " (line " + t.tds_line + ") " + financialAmount(t.tds_credit)),
        node("p","These are Day Book postings. Verify the bank rows and any deposit separately.","financial-warning"));
    }
    if (v.return_check) section.append(node("p","Withheld for reversal review. Inspect the return group above.","financial-warning"));
    if (v.reference_check) section.append(node("p","Check repeated references across months above.","financial-warning"));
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
  function sharedEvidence(data, held) {
    const byRow = new Map(data.shared_payments.map(v => [v.row,v]));
    for (const v of data.withholding_payments || []) byRow.set(v.row,v);
    for (const [row,v] of held) byRow.set(row,v);
    if (!byRow.size) return;
    const panel = node("section",null,"trace-payments");
    const detail = node("div");
    const title = node("h4","Payment allocations");
    const choice = field(panel,"Payment voucher","select","trace_payment");
    choice.append(new Option("Choose a voucher",""));
    for (const v of byRow.values()) {
      const label = v.problem ? "Withheld · Row " + v.row : (v.withholding ? "TDS review" : v.allocations.length + " bills");
      choice.append(new Option(v.voucher + " · " + financialAmount(v.amount) + " · " + label,String(v.row)));
    }
    choice.onchange = () => {
      const record = byRow.get(Number(choice.value));
      detail.replaceChildren(...(record ? [voucher(record)] : []));
    };
    panel.prepend(title);
    if (data.shared_payments.length || held.size) {
      panel.insertBefore(node("p",data.shared_payments.length + " bank-only · " + financialAmount(data.shared_total) +
        " across linked payments · " + held.size + " withheld"),choice.parentElement);
    }
    if (data.withholding_totals) {
      const totals = data.withholding_totals;
      panel.insertBefore(node("p","TDS review · Supplier debit " + financialAmount(totals.supplier_debit) +
        " · Bank debit on statement " + financialAmount(totals.bank_credit) +
        " · TDS Payable credit " + financialAmount(totals.tds_credit),"financial-warning"),choice.parentElement);
    }
    const download = node("button","Download allocation worksheet","secondary");
    download.type = "button";
    download.onclick = () => run(async () => {
      const current = revision;
      const query = new URLSearchParams({client_id:data.client_id,review_id:data.review_id,
        run_id:data.run_id,fingerprint:data.fingerprint});
      if (data.return_window) query.set("range_id",data.return_window.review_id);
      const csv = await api("invoice-trace/allocations?" + query,undefined,true);
      if (revision !== current || data.client_id !== $("client").value) return "Selection changed.";
      saveDownload(csv,"CA360-bill-allocations-" + data.period + ".csv");
      return "Allocation worksheet downloaded for review.";
    });
    panel.append(detail,download,node("p","The CSV separates payment totals, bank rows and invoice shares. Do not sum across record types.","meta"));
    results.append(panel);
    return v => {
      if (!v.allocation && !held.has(v.row)) return voucher(v);
      const section = node("div",null,"bank-proof");
      const caption = held.has(v.row) ? "Inspect withheld payment " : "Inspect payment ";
      const button = node("button",caption + v.voucher,"secondary");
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
      if (v.allocation) section.append(node("p","Invoice share " + financialAmount(v.amount) +
        " · Day Book row " + v.row + " · Bill " + v.allocation + " · " + v.date));
      section.append(button);
      return section;
    };
  }
  function card(item, payment, held) {
    const el = node("details", null, "bank-case");
    el.append(node("summary",item.invoice + " · " + item.gstin + " · " +
      (item.status === "review" ? "Review" : "Selected evidence agrees")));
    el.ontoggle = () => {
      if (!el.open || el.childElementCount > 1) return;
      for (const issue of item.issues) el.append(node("p", issue, "financial-warning"));
      if (item.conflicting_rows.length) {
        el.append(node("p","Check Day Book rows " + item.conflicting_rows.join(", "),"meta"));
        const rows = item.conflicting_rows.filter(n => held.has(n));
        appendRows(el, rows, n => payment(held.get(n)));
      }
      for (const [label, rows] of [["Register", item.register], ["GSTR-2B", item.gstr2b]]) {
        appendRows(el, rows, row => node("p", label + " row " + row.row + " · " + row.invoice + " · " + row.date +
          " · Taxable " + financialAmount(row.base) + " · Tax " + financialAmount(row.tax) + " · Gross " + financialAmount(row.gross)));
      }
      el.append(node("p", "Register less GSTR-2B · Taxable " + financialAmount(item.base_difference) +
        " · Tax " + financialAmount(item.tax_difference)));
      appendRows(el, item.purchases, voucher);
      appendRows(el, item.payments, payment);
      el.append(node("p", item.supplier_allocated != null ? "Supplier allocations " + financialAmount(item.supplier_allocated) +
        " · Gross less allocations " + financialAmount(item.gross_less_allocated) :
        "Linked debits " + financialAmount(item.linked_amount) +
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
    if (data.return_window) {
      const scope = data.return_window;
      proof.append(node("p","Reversal review " + scope.review_id + " · " + scope.fingerprint,"meta"));
      results.append(node("p","Declared returns checked from " + scope.from + " through " + scope.through +
        ". Cross-month reference checks are included. Purchase and payment amounts cover " + data.period + " only.","meta"));
    } else {
      results.append(node("p","Monthly evidence only. Returns in other months are outside this comparison.","financial-warning"));
    }
    bankDesk.returnsPanel(results,data.reversal_groups);
    bankDesk.returnsPanel(results,data.reference_checks,true);
    const held = new Map(data.unlinked.filter(v => v.problem).map(v => [v.row,v]));
    const payment = sharedEvidence(data,held) || voucher;
    const manual = data.unlinked.filter(v => !v.problem);
    if (manual.length) {
      const unmatched = node("details",null,"bank-proof");
      unmatched.append(node("summary",manual.length + " vouchers requiring manual allocation","financial-warning"));
      appendRows(unmatched,manual,voucher);
      results.append(unmatched);
    }
    const rows = node("div");
    const select = field(results, "Invoice evidence", "select", "trace_status");
    select.append(new Option("All invoices",""),new Option("Review","review"),new Option("Consistent","consistent"));
    results.append(rows);
    select.onchange = () => {
      rows.replaceChildren();
      financialPages(rows,data.items.filter(i => !select.value || i.status === select.value),i => card(i,payment,held),"No invoices in this filter.");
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
      const query = new URLSearchParams({client_id,review_id,run_id});
      if (range.value !== "monthly") query.set("range_id",range.value);
      const data = await api("invoice-trace/compare?" + query);
      if (revision !== version || client_id !== $("client").value || data.client_id !== client_id ||
          data.review_id !== bank.value || data.run_id !== gst.value ||
          (data.return_window?.review_id || "monthly") !== range.value) return "Selection changed.";
      show(data);
      return "Trace ready. No records changed.";
    });
  };
  function rollQuery() {
    const query = new URLSearchParams({client_id:$("client").value,range_id:rollRange.value,
      run_ids:Array.from(rollPairs.querySelectorAll("select"),el=>el.value).join(",")});
    if (prior.value) query.set("prior_review_id",prior.value);
    return query;
  }
  function showRoll(data, query, version) {
    rollResults.append(node("h3",data.from + " – " + data.through + " · " + data.ledger),
      node("p","Supplier debit " + financialAmount(data.totals.supplier_debit) +
        " · Bank debit " + financialAmount(data.totals.bank_debit) +
        " · TDS credit " + financialAmount(data.totals.tds_credit)),
      node("p",(data.counts.review || 0) + " invoices to review · " + data.unlinked.length +
        " unallocated vouchers · " + data.adjustments.length + " adjustments · " + data.bank_exceptions + " bank exceptions"),
      node("p","Selected evidence only. A gap is not an outstanding liability or tax conclusion.","financial-warning"));
    const proof = node("details",null,"bank-proof");
    proof.append(node("summary","Sources and fingerprints"),node("p",data.range_fingerprint,"meta"));
    for (const src of data.sources) for (const kind of ["register","gstr2b","daybook","statement"])
      proof.append(node("p",src.period + " · " + kind + " · " + src[kind].id + " · " + src[kind].sha256,"meta"));
    const opening = data.opening_check;
    rollResults.append(node("h4","Opening check · " + words(opening.status)),
      node("p",opening.period + " · Bank opening " + financialAmount(opening.bank_opening) +
        " · Books opening " + financialAmount(opening.books_opening)));
    if (opening.prior_period) {
      rollResults.append(node("p",opening.prior_period + " · Bank closing " + financialAmount(opening.bank_closing) +
        " · Bank gap " + financialAmount(opening.bank_gap) + " · Books closing " + financialAmount(opening.books_closing) +
        " · Books gap " + financialAmount(opening.books_gap),opening.status === "difference" ? "financial-warning" : "meta"));
      proof.append(node("p","Prior review " + opening.review_id + " · " + opening.fingerprint,"meta"),
        node("p","Prior statement " + opening.statement_sha256 + " · Prior Day Book " + opening.daybook_sha256,"meta"));
    } else {
      rollResults.append(node("p","Select the preceding approved bank review to check both openings.","meta"));
    }
    rollResults.append(proof);
    const showList = (title, records, render) => {
      const panel = node("details",null,"bank-proof");
      panel.append(node("summary",title + " (" + records.length + ")"));
      panel.ontoggle = () => {
        if (panel.open && panel.childElementCount === 1) appendRows(panel,records,render);
      };
      rollResults.append(panel);
    };
    if (data.return_controls.length) {
      showList("Returned payment checks",data.return_controls,check=>{
        const block = node("section",null,"bank-case");
        block.append(node("h4",check.voucher + " · " + check.period + " · Day Book row " + check.row),
          node("p",check.reason,"financial-warning"));
        if (check.status !== "cash_only") return block;
        block.append(node("p","Supplier debit " + financialAmount(check.supplier_debit) +
          " = bank debit " + financialAmount(check.bank_debit) + " + recorded TDS " + financialAmount(check.tds_credit)),
          node("p","Returned " + financialAmount(check.returned) + " · Net cash outflow " +
            financialAmount(check.net_outflow) + " · Excluded from accepted totals"));
        for (const e of check.events) {
          block.append(node("p",e.date + " · Statement row " + e.row + " · " + e.id +
            (e.reversal_of ? " against " + e.reversal_of : "") + " · " + financialAmount(e.amount),"meta"));
        }
        return block;
      });
    }
    if (data.adjustment_scenarios.length) {
      rollResults.append(node("p","Adjustment scenarios are for review only. They do not change the totals above or post entries.","financial-warning"));
      showList("Adjustment scenarios",data.adjustment_scenarios,bill=>{
        const section = node("details",null,"bank-case");
        section.append(node("summary",bill.invoice + " · " + bill.gstin + " · " + words(bill.status)));
        section.ontoggle = () => {
          if (!section.open || section.childElementCount > 1) return;
          if (bill.status === "withheld") {
            section.append(node("p","Conflicting evidence. Review the linked vouchers and bank cases."));
            return;
          }
          section.append(node("p","Gross " + financialAmount(bill.gross) + " − notes " + financialAmount(bill.reductions) +
            " − supplier shares " + financialAmount(bill.shares) + " + returned cash " + financialAmount(bill.returned)),
            node("p","Scenario uncovered " + financialAmount(bill.uncovered) + " · Excess " + financialAmount(bill.excess)));
          appendRows(section,bill.events,e=>node("p",e.date + " · " + words(e.kind) + " · " + e.reference +
            (e.original ? " against " + e.original + " · Statement" : " · Day Book") + " row " + e.row +
            (e.line ? " · Position " + e.line : "") + " · " + financialAmount(e.amount)));
        };
        return section;
      });
    }
    const controls = data.controls;
    rollResults.append(node("h4","Purchase coverage at " + controls.as_of),
      node("p","Uncovered gross " + financialAmount(controls.uncovered) +
        " · Excess allocations " + financialAmount(controls.excess) +
        " · " + controls.included + " included · " + controls.excluded + " excluded"),
      node("p","Only register purchases corroborated by the Day Book with no conflicting links are included. " +
        "Missing payment evidence leaves gross uncovered. Age runs from the invoice date and does not indicate overdue days.","meta"));
    if (controls.excess_history.length) {
      showList("Excess allocation history",controls.excess_history,bill=>{
        const section = node("details",null,"bank-case");
        section.append(node("summary",bill.invoice + " · " + bill.gstin + " · Excess " +
          financialAmount(bill.excess) + " · First exceeded " + bill.first_excess_date));
        section.ontoggle = () => {
          if (!section.open || section.childElementCount > 1) return;
          section.append(node("p","Purchase " + bill.purchase_period + " · Day Book row " + bill.purchase_row +
            " · Gross " + financialAmount(bill.gross)),
            node("p","Grouped by voucher date. Same-day rows have no assumed order. " +
              "Shares can include withholding. Check the parent vouchers for bank evidence.","meta"));
          appendRows(section,bill.events,event=>{
            const day = node("section");
            day.append(node("b",event.date + " · Allocated " + financialAmount(event.subtotal) +
              " · Running total " + financialAmount(event.cumulative)),
              node("p","New excess " + financialAmount(event.increase),
                event.increase === "0.00" ? "meta" : "financial-warning"));
            appendRows(day,event.sources,link=>node("p",link.voucher + " · Day Book row " + link.row +
              " · Bill " + link.allocation + " · Share " + financialAmount(link.amount) +
              (link.has_withholding ? " · Voucher includes withholding" : ""),"meta"));
            return day;
          });
        };
        return section;
      });
    }
    showList("Monthly movements",controls.monthly,m=>node("p",
      m.period + " · Prior uncovered " + financialAmount(m.opening) + " + purchases " + financialAmount(m.gross) +
      " − applied " + financialAmount(m.applied) + " = uncovered " + financialAmount(m.closing) +
      " · Excess " + financialAmount(m.excess) + " · Supplier debit " + financialAmount(m.supplier_debit) +
      " · Bank debit " + financialAmount(m.bank_debit) + " · TDS credit " + financialAmount(m.tds_credit)));
    showList("Supplier age analysis",controls.suppliers,s=>node("p",
      s.gstin + " · " + s.included + " included · " + s.excluded + " excluded · Uncovered " + financialAmount(s.uncovered) +
      " · 0–30 days " + financialAmount(s.age_0_30) + " · 31–60 days " + financialAmount(s.age_31_60) +
      " · 61+ days " + financialAmount(s.age_61_plus) + " · Excess " + financialAmount(s.excess)));
    showList("Invoice evidence",data.items,item=>{
      const section = node("details",null,"bank-case");
      section.append(node("summary",item.invoice + " · " + item.gstin + " · " + words(item.status)));
      section.ontoggle = () => {
        if (!section.open || section.childElementCount > 1) return;
        const c = item.control;
        section.append(node("p",c ? c.age_days + " days since invoice · Uncovered " + financialAmount(c.uncovered) +
          " · Excess " + financialAmount(c.excess) + (c.has_payment_evidence ? "" : " · No payment evidence") :
          "Excluded from purchase coverage."));
        section.append(node("p","Supplier allocations " + financialAmount(item.supplier_allocated) +
          " · Gross less allocations " + financialAmount(item.gross_less_allocated) +
          " · GST difference " + financialAmount(item.tax_difference)));
        for (const issue of item.issues) section.append(node("p",issue,"financial-warning"));
        for (const kind of ["register","gstr2b","purchases","payments","conflicting_rows"])
          appendRows(section,item[kind],r=>node("p",kind + " · " + r.period + " · row " + r.row +
            (r.amount ? " · " + financialAmount(r.amount) : r.gross ? " · " + financialAmount(r.gross) : "")));
      };
      return section;
    });
    showList("Corroborated payment vouchers",data.payments,r=>{
      const section = voucher(r); section.prepend(node("h4",r.period)); return section;
    });
    showList("Unallocated vouchers",data.unlinked,r=>{
      const section = voucher(r); section.prepend(node("h4",r.period)); return section;
    });
    showList("Adjustments requiring review",data.adjustments,r=>node("p",
      r.period + " · " + r.kind + " " + r.voucher + " · Day Book row " + r.row + " · " + r.reason));
    const download = node("button","Download supplier evidence CSV","secondary");
    download.onclick = () => run(async () => {
      const params = new URLSearchParams(query);
      params.set("fingerprint",data.fingerprint);
      const blob = await api("invoice-trace/rollforward-report?" + params,undefined,true);
      if (rollRevision !== version || rollQuery().toString() !== query.toString()) return "Selection changed.";
      saveDownload(blob,"CA360-supplier-rollforward.csv");
      return "Supplier evidence downloaded for review.";
    });
    rollResults.append(download);
  }
  $("rollforward-form").onsubmit = event => {
    event.preventDefault();
    run(async () => {
      clearRoll();
      const version = rollRevision, query = rollQuery();
      const data = await api("invoice-trace/rollforward?" + query);
      if (version !== rollRevision || query.toString() !== rollQuery().toString()) return "Selection changed.";
      showRoll(data,query,version);
      return "Supplier evidence ready. No entries posted.";
    });
  };
  return {reset};
})();
