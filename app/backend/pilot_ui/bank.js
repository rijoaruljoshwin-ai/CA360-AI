"use strict";

// Uses the authenticated desk's request, focus, money and paging helpers.
const bankDesk = (() => {
  const panel = $("bank-panel"), form = $("bank-form"), results = $("bank-results");
  const book = $("bank-book"), file = $("bank-file");
  const labels = {
    matched:"Matched", split:"Split or combined", partial:"Partial payment", excess:"Excess amount",
    reversal:"Check reversal",duplicate:"Possible duplicate", candidate:"Possible match", ambiguous:"Ambiguous",
    conflict:"Conflict", book_review:"Check Day Book", bank_only:"Bank only", books_only:"Books only"
  };
  const mappedType = "application/vnd.ca360.statement";
  const mapper = $("bank-mapping");
  const labelsForColumns = {
    transaction_id:"Transaction ID",date:"Posting date",debit:"Debit / withdrawal",credit:"Credit / deposit",
    running_balance:"Running balance",currency:"Currency",voucher_refs:"Tally voucher numbers",
    reversal_of:"Reversal of · Original transaction ID"
  };
  let mapping = null;
  function forgetMapping() {
    mapper.replaceChildren();
    mapper.hidden = true;
    mapping = null;
  }
  function mapFields(info) {
    const title = node("h3","Check statement columns");
    title.tabIndex = -1;
    const choices = node("div",null,"row");
    const ledger = field(choices,"Bank ledger from Tally","select","map_ledger");
    ledger.add(new Option("Choose the exact ledger",""));
    for (const name of info.ledgers) ledger.add(new Option(name,name));
    const format = field(choices,"Statement date format","select","map_format");
    format.add(new Option("Choose the printed format",""));
    for (const fmt of ["DD/MM/YYYY","DD-MM-YYYY","YYYY-MM-DD"]) format.add(new Option(fmt,fmt));
    ledger.required = format.required = true;
    const columns = {};
    for (const [key,label] of Object.entries(labelsForColumns)) {
      const column = field(choices,label,"select","map_" + key);
      column.required = !["running_balance","currency","voucher_refs","reversal_of"].includes(key);
      column.add(new Option(column.required ? "Choose a column" : "Not supplied",""));
      info.columns.forEach((name,index) => column.add(new Option((index+1) + " · " + name,String(index))));
      if (info.suggestions[key] !== undefined) column.value = String(info.suggestions[key]);
      if (key === "reversal_of" && info.suggestions[key] !== undefined) {
        column.required = true;
        column.options[0].text = "Select the original transaction ID column";
      }
      columns[key] = column;
    }
    const balances = node("div",null,"row"), controls = {};
    for (const [key,label] of Object.entries({bank_opening:"Bank opening",bank_closing:"Bank closing",
        books_opening:"Books opening",books_closing:"Books closing"})) {
      const input = field(balances,label + " (INR)","input","map_" + key);
      input.maxLength = 40;
      input.autocomplete = "off";
      controls[key] = input;
    }
    function balanceMode() {
      balances.hidden = columns.running_balance.value === "";
      for (const input of Object.values(controls)) input.required = !balances.hidden;
    }
    columns.running_balance.onchange = balanceMode;
    balanceMode();
    const confirm = node("label",null,"map-confirm");
    const check = node("input");
    check.type = "checkbox";
    check.required = true;
    confirm.append(check,node("span","I checked the client, INR account, ledger, date format and column choices against the original."));
    const cancel = node("button","Use CA360 template instead","secondary");
    cancel.type = "button";
    cancel.onclick = () => {
      forgetMapping();
      discard();
      file.focus();
      message("Mapping removed. Choose a CA360 template CSV.");
    };
    mapper.replaceChildren(title,node("p",info.period + " · " + info.row_count + " statement rows · " +
      "Check all suggestions. Use only explicit Tally voucher numbers. Use Reversal Of only for an explicit original bank transaction ID. Never use narration or a cheque number as a voucher reference.","meta"),
      choices,balances,confirm,cancel);
    mapper.hidden = false;
    mapping = {info,ledger,format,columns,controls,check};
    title.focus({preventScroll:true});
    title.scrollIntoView({block:"start"});
  }
  function mappedSource(raw) {
    const {info,ledger,format,columns,controls,check} = mapping;
    if (!check.checked) throw new Error("Confirm the statement and column choices.");
    const spec = {source_sha256:info.source_sha256,version:info.version,currency:"INR",
      ledger:ledger.value,date_format:format.value,columns:{},balances:{}};
    for (const [key,select] of Object.entries(columns))
      if (select.value !== "") spec.columns[key] = Number(select.value);
    if (spec.columns.running_balance !== undefined)
      for (const [key,input] of Object.entries(controls)) spec.balances[key] = input.value.trim();
    return new Blob([JSON.stringify(spec),"\n",raw],{type:mappedType});
  }
  $("bank-map").onclick = () => run(async () => {
    discard();
    forgetMapping();
    const current = revision, raw = file.files[0];
    const client_id = $("client").value, daybook_id = book.value;
    if (!daybook_id) throw new Error("Choose a saved Day Book first.");
    if (!raw || !raw.size || raw.size > 2*1024*1024 || !raw.name.toLowerCase().endsWith(".csv"))
      throw new Error("Select a non-empty CSV up to 2 MiB.");
    const info = await api("bank/columns?" + new URLSearchParams({client_id,daybook_id}),raw,false,null,"text/csv");
    if (current !== revision || client_id !== $("client").value || daybook_id !== book.value || file.files[0] !== raw)
      return "Selection changed.";
    mapFields(info);
    return "Review the column choices. Nothing saved.";
  });
  $("bank-return-files").onclick = () => run(async () => {
    saveDownload(await api("bank/sample?returns=true",undefined,true),"CA360-return-exercise.zip");
    return "Extract the ZIP and start with RETURN-EXERCISE.md.";
  });
  $("bank-mapped-template").onclick = () => run(async () => {
    saveDownload(await api("bank/sample?mapped=true",undefined,true),"synthetic_statement_export_nov2026.csv");
    return "Practice statement ready.";
  });
  function mappingProof(info) {
    const proof = node("details",null,"bank-proof");
    proof.open = true;
    proof.append(node("summary","Statement column mapping · " + info.date_format),
      node("p","Verify the INR ledger and the debit and credit columns. Unused columns · " + info.ignored_columns,"meta"));
    for (const [key,column] of Object.entries(info.columns)) {
      proof.append(node("p",labelsForColumns[key] + " ← " + column.index + " · " + column.heading));
    }
    if (!info.columns.currency) proof.append(node("p","INR confirmed by preparer. No currency column.","financial-warning"));
    if (!info.columns.voucher_refs) proof.append(node("p","No voucher references. Amount-only candidates need manual verification.","financial-warning"));
    proof.append(node("p","Mapping v" + info.version + " · SHA-256 " + info.mapping_sha256 +
      "\nConverted CSV SHA-256 " + info.normalized_sha256,"meta"));
    return proof;
  }
  let revision = 0;
  function discard() {
    revision++;
    results.replaceChildren();
  }
  function reset() {
    discard();
    forgetMapping();
    form.reset();
    book.replaceChildren();
    panel.open = false;
    panel.hidden = true;
  }
  function populate(rows) {
    panel.hidden = session.role === "reviewer";
    form.hidden = panel.hidden;
    const books = rows.filter(r => r.tally_document_id && r.status !== "REJECTED");
    $("bank-empty").hidden = Boolean(books.length);
    $("bank-inputs").hidden = !books.length;
    if (books.length > 1) book.add(new Option("Select the source Day Book",""));
    for (const r of books) {
      book.add(new Option(r.period + " · " + words(r.status) + " · " + r.tally_document_id,r.tally_document_id));
    }
  }
  function route(rid, report=false) {
    return "bank/runs/" + encodeURIComponent(rid) + (report ? "/report" : "") +
      "?" + new URLSearchParams({client_id:$("client").value});
  }
  function focusCard(id) {
    const button = $("bank-" + id) || $("filter");
    button.focus({preventScroll:true});
    button.scrollIntoView({block:"center"});
  }
  function addReview(card,r) {
    const inspect = node("button","Inspect reconciliation","secondary");
    inspect.id = "bank-" + r.id;
    inspect.onclick = () => run(async () => {
      discard();
      const current = revision;
      const data = await api(route(r.id));
      if (current !== revision || data.client_id !== $("client").value) return "Selection changed.";
      form.hidden = true;
      panel.hidden = false;
      panel.open = true;
      show(data,null);
      return "Reopened bank evidence.";
    });
    card.append(inspect);
    if (r.status === "APPROVED") {
      const download = node("button","Download bank report");
      download.onclick = () => run(async () => {
        const csv = await api(route(r.id,true),undefined,true);
        saveDownload(csv,"CA360-bank-" + r.period + "-" + r.id + ".csv");
        return "Bank report ready.";
      });
      card.append(download);
    }
  }
  function returnsPanel(parent, groups, references = false) {
    if (!groups?.length) return;
    const proof = node("details", null, "bank-proof return-evidence");
    proof.open = true;
    const heading = references ? "References across months" : "Declared reversals";
    const note = references ?
      "Check the source rows before allocating a payment. A repeated reference alone does not establish a duplicate or reversal." :
      "Both movements remain in the statement. A zero net amount does not confirm clearance. Check the original, any return and any replacement payment.";
    proof.append(node("summary",heading + " · " + groups.length + " to check","financial-warning"),node("p",note,"meta"));
    const names = {repeated_id:"Repeated transaction ID",outside_voucher:"Voucher in another month",
      offset:"Amounts offset",partial:"Partial offset",excess:"Excess return",
      missing:"Original missing",ambiguous:"Ambiguous reference",conflict:"Direction or date conflict"};
    const list = node("div");
    const query = field(proof,references ? "Find a repeated reference" : "Find a return by transaction or voucher",
      "input",references ? "reference_search" : "reversal_search");
    query.type = "search";
    query.autocomplete = "off";
    query.parentElement.hidden = groups.length === 1;
    function line(r) {
      const row = node("div",null,"bank-line");
      row.append(node("b",r.id),node("b",financialAmount(r.amount)),
        node("span",r.date + " · CSV row " + r.row + " · Case " + r.case + " · " +
          (r.reversal_of ? "Reversal of " + r.reversal_of : "Statement transaction") +
          (r.refs ? " · Voucher " + r.refs : ""),"meta"));
      return row;
    }
    function groupCard(group) {
      const card = node("details",null,references ? "bank-proof reference-group" : "bank-proof return-group");
      card.append(node("summary",(references ? "Check " : "Group ") + group.group + " · " + names[group.status] +
        (references ? "" : " · Net " + financialAmount(group.net)) + " · " + group.rows.length + " rows"));
      card.ontoggle = () => {
        if (!card.open || card.childElementCount > 1) return;
        card.append(node("p",group.reason));
        if (group.rows.length > 20) financialPages(card,group.rows,line,"");
        else card.append(...group.rows.map(line));
      };
      return card;
    }
    function draw() {
      const key = query.value.trim().toLowerCase();
      const matches = key ? groups.filter(g => g.rows.some(r =>
        [r.id,r.reversal_of,r.refs].some(x => x && x.toLowerCase().includes(key)))) : groups;
      list.replaceChildren();
      financialPages(list,matches,groupCard,"No matching references found.");
    }
    query.oninput = draw;
    draw();
    proof.append(list);
    parent.append(proof);
  }
  function resultCase(item) {
    const entry = node("details",null,"bank-case");
    const summary = node("summary");
    const good = item.status === "matched" || item.status === "split";
    summary.append(node("span",labels[item.status],"bank-status " + (good ? "settled" : "open-item")),
      node("span",item.bank[0]?.id || item.books[0]?.id || "No reference"),
      node("span","Difference " + financialAmount(item.difference)));
    entry.append(summary,node("p",item.reason));
    if (item.reversal_groups) entry.append(node("p","Reversal groups · " + item.reversal_groups.join(", "),"financial-warning"));
    entry.ontoggle = () => {
      if (!entry.open || entry.querySelector(".bank-lines")) return;
      const evidence = node("div",null,"bank-lines");
      for (const [name,rows] of [["Statement",item.bank],["Tally",item.books]]) {
        if (!rows.length) continue;
        evidence.append(node("h4",name));
        const render = row => {
          const ref = row.lines ? "Voucher " + row.row + " · Ledger line " + row.lines.join(", ") :
            "CSV row " + row.row + " · " + (row.refs || "No voucher reference");
          const line = node("div",null,"bank-line");
          line.append(node("b",row.id || "No number"),node("b",financialAmount(row.amount)),
            node("span",row.date + " · " + ref,"meta"));
          if (row.reversal_of) line.append(node("span","Reversal of " + row.reversal_of,"financial-warning"));
          if (row.running_balance != null) line.append(node("span","Running balance " + financialAmount(row.running_balance),"meta"));
          return line;
        };
        if (rows.length > 20) financialPages(evidence,rows,render,"");
        else evidence.append(...rows.map(render));
      }
      entry.append(evidence);
    };
    return entry;
  }
  // Reopen one independently approved monthly source. The range review can have
  // multiple versions of a month available, so date or ledger alone is insufficient.
  async function movement(report,month) {
    const data = await api(route(month.review_id));
    const b = data.balances;
    const mismatch = "Monthly evidence changed. Refresh the comparison before inspecting it.";
    if (data.client_id !== report.client_id || data.ledger !== report.ledger ||
        data.version !== 2 || data.status !== "APPROVED" || data.daybook_status !== "APPROVED" ||
        b?.status !== "consistent" || data.difference !== month.movement_difference ||
        ["period","review_id","statement_id","daybook_id","fingerprint","exceptions"].some(k => data[k] !== month[k]) ||
        ["bank_opening","books_opening","bank_closing","books_closing"].some(k => b[k] !== month[k]))
      throw new Error(mismatch);

    function paise(value) {
      if (typeof value !== "string" || !/^-?\d+\.\d{2}$/.test(value)) throw new Error(mismatch);
      return BigInt(value.replace(".",""));
    }
    let positive = 0n, negative = 0n, bankNet = 0n, bookNet = 0n;
    const bankRows = new Set(), bookRows = new Set();
    const affected = [];
    function sum(rows,seen) {
      let amount = 0n;
      for (const r of rows) {
        if (!Number.isSafeInteger(r.row) || r.row < 1 || seen.has(r.row)) throw new Error(mismatch);
        seen.add(r.row);
        amount += paise(r.amount);
      }
      return amount;
    }
    for (const [index,item] of data.cases.entries()) {
      const statement = sum(item.bank,bankRows), books = sum(item.books,bookRows);
      bankNet += statement;
      bookNet += books;
      const delta = statement - books;
      if (delta !== paise(item.difference)) throw new Error(mismatch);
      if (delta > 0n) positive += delta;
      if (delta < 0n) negative += delta;
      if (delta !== 0n || !["matched","split"].includes(item.status))
        affected.push({item,number:index + 1,size:delta < 0n ? -delta : delta});
    }
    if (bankRows.size !== month.bank_rows || bookRows.size !== month.book_rows ||
        bankNet !== paise(data.bank_net) || bookNet !== paise(data.books_net) ||
        paise(b.bank_opening) + bankNet !== paise(b.bank_closing) ||
        paise(b.books_opening) + bookNet !== paise(b.books_closing) ||
        positive !== paise(b.positive_case_total) || negative !== paise(b.negative_case_total) ||
        positive + negative !== paise(data.difference) || affected.length !== data.exceptions ||
        paise(b.bank_opening) - paise(b.books_opening) !== paise(b.opening_difference) ||
        paise(b.bank_closing) - paise(b.books_closing) !== paise(b.closing_difference) ||
        paise(b.opening_difference) + positive + negative !== paise(b.closing_difference))
      throw new Error(mismatch);
    affected.sort((a,b) => a.size === b.size ? a.number - b.number : a.size > b.size ? -1 : 1);

    const evidence = node("section",null,"monthly-evidence");
    const title = node("h4",month.period + " · Bank less books");
    title.tabIndex = -1;
    evidence.append(title,
      node("p","Opening gap " + financialAmount(b.opening_difference) + " → Closing gap " + financialAmount(b.closing_difference)),
      node("p","Bank movement " + financialAmount(data.bank_net) + " · Book movement " + financialAmount(data.books_net)),
      node("p","Positive differences " + financialAmount(b.positive_case_total) +
        "\nNegative differences " + financialAmount(b.negative_case_total) +
        "\nNet movement " + financialAmount(data.difference)));
    evidence.append(node("p","Each difference is the signed bank amount less the signed book amount. " +
      "Exceptions appear largest first, including possible duplicates and zero differences. No proposed settlement is deducted.","meta"));
    financialPages(evidence,affected,({item,number}) => {
      const entry = resultCase(item);
      entry.querySelector("summary").prepend(node("span","Case " + number));
      return entry;
    },"No transaction exceptions. Check any opening gap against prior records.");
    evidence.append(node("p","Monthly review " + data.review_id + "\nEvidence SHA-256 " + data.fingerprint,"meta"));
    return evidence;
  }
  function showBalances(data) {
    const b = data.balances;
    const section = node("section",null,"bank-balances");
    section.setAttribute("aria-label","Balance comparison");
    const table = node("table");
    table.append(node("caption","Balance comparison"));
    const thead = table.createTHead().insertRow();
    for (const title of ["Period","Bank","Books","Bank less books"]) {
      const col = node("th",title);
      col.scope = "col";
      thead.append(col);
    }
    const body = table.createTBody();
    for (const [label,bankValue,booksValue,gap] of [
      ["Opening",b.bank_opening,b.books_opening,b.opening_difference],
      ["Movement",data.bank_net,data.unvalued ? null : data.books_net,data.difference],
      ["Closing",b.bank_closing,b.books_closing,b.closing_difference]
    ]) {
      const row = body.insertRow();
      const head = node("th",label);
      head.scope = "row";
      row.append(head);
      for (const amount of [bankValue,booksValue,gap]) row.append(node("td",financialAmount(amount)));
      if (gap !== "0.00") row.lastElementChild.className = "balance-gap";
    }
    section.append(table);
    if (b.status === "incomplete") {
      section.append(node("p","Approval blocked. Some book postings have no reliable value. Check the vouchers before relying on the supplied closing balances.","financial-warning"));
    } else if (b.status === "books_mismatch") {
      section.append(node("p","Approval blocked. Book opening plus Day Book movement gives " +
        financialAmount(b.books_expected_closing) + ". The supplied book closing differs by " +
        financialAmount(b.books_control_difference) + ". Request evidence or submit a corrected comparison.","financial-warning"));
    } else {
      section.append(node("p","All running balances agree. The book opening plus Day Book movement agrees with the supplied book closing.","balance-ok"));
    }
    if (b.positive_case_total !== null) {
      section.append(node("p","Positive case differences total " + financialAmount(b.positive_case_total) +
        " and negative differences total " + financialAmount(b.negative_case_total) + ".","meta"));
    }
    if (b.opening_difference !== "0.00") section.append(node("p","Check the opening difference against the previous month’s reconciliation.","financial-warning"));
    if (b.closing_difference !== "0.00") section.append(node("p","The supplied closing balances differ by " +
      financialAmount(b.closing_difference) + " (bank less books).","financial-warning"));
    section.append(node("p","Verify the four supplied balances on CSV row 2 against the original records. Arithmetic checks cannot establish completeness.","meta"));
    results.append(section);
  }
  function showMovements(data) {
    const totals = node("div",null,"bank-totals");
    for (const [title,value] of [["Bank movement",data.bank_net],
        [data.unvalued ? "Known book entries" : "Book movement",data.books_net],["Bank less books",data.difference]]) {
      const cell = node("div");
      cell.append(node("span",title),node("strong",financialAmount(value)));
      totals.append(cell);
    }
    if (data.exceptions) totals.lastElementChild.classList.add("check");
    results.append(totals,node("p","Movements only. Use the balance template to check opening and closing balances.","meta"));
  }
  function show(data,source) {
    const heading = node("h3",data.ledger + " · " + data.period);
    heading.tabIndex = -1;
    results.replaceChildren(heading);
    results.append(node("p",data.client_name + " · " + (source ? "Preview" : words(data.status)) +
      " · " + data.bank_rows + " statement rows · " + data.book_rows + " vouchers","meta"));
    if (data.statement_import) results.append(mappingProof(data.statement_import));
    returnsPanel(results,data.reversal_groups);
    if (data.balances) showBalances(data);
    else showMovements(data);
    if (data.exceptions) {
      const zero = data.balances ? data.balances.closing_difference === "0.00" : data.difference === "0.00";
      results.append(node("p",data.exceptions + (data.exceptions === 1 ? " exception needs" : " exceptions need") +
        (zero ? " review despite a zero net difference." : " review."),"financial-warning"));
    }
    results.append(node("p","Incoming amounts are positive. Statement totals include possible duplicates.","meta"));
    if (data.unvalued) results.append(node("p","Check " + data.unvalued +
      " unvalued voucher(s) before comparing totals.","financial-warning"));
    if (!data.has_company_header) results.append(node("p","No company header in the Day Book. Check both sources against the selected client.","financial-warning"));
    const info = node("details",null,"bank-proof");
    info.append(node("summary","Source records and review status"),
      node("p","Day Book " + data.daybook_id + " · " + words(data.daybook_status) +
        "\nAcross all ledgers, " + data.daybook_counts.review + " vouchers need review and " +
        data.daybook_counts.excluded + " are excluded.\nStatement SHA-256 " + data.statement_sha256 +
        "\nDay Book SHA-256 " + data.daybook_sha256 + "\nEngine v" + data.version + " · " + data.fingerprint,"meta"));
    if (data.statement_id) info.append(node("p","Statement " + data.statement_id + "\nReview " + data.review_id,"meta"));
    results.append(info);
    if (data.daybook_status !== "APPROVED") results.append(node("p",
      "The Day Book needs independent approval before the bank review can be approved."));
    const filters = node("div",null,"row");
    const status = field(filters,"Cases","select","bank_status");
    status.add(new Option("All cases (" + data.cases.length + ")","all"));
    status.add(new Option("Exceptions (" + data.exceptions + ")","exceptions"));
    for (const [key,label] of Object.entries(labels)) {
      if (data.counts[key]) status.add(new Option(label + " (" + data.counts[key] + ")",key));
    }
    if (data.exceptions) status.value = "exceptions";
    const search = field(filters,"Transaction or voucher number","input","bank_search");
    search.type = "search";
    search.autocomplete = "off";
    const list = node("div");
    function render() {
      const q = search.value.trim().toLowerCase();
      const filtered = data.cases.filter(c => {
        if (status.value === "exceptions" && ["matched","split"].includes(c.status)) return false;
        if (!["all","exceptions",c.status].includes(status.value)) return false;
        return !q || [...c.bank,...c.books].some(r => (r.id + " " + (r.refs || "") + " " + (r.reversal_of || "")).toLowerCase().includes(q));
      });
      list.replaceChildren();
      financialPages(list,filtered,resultCase,"No cases match these filters.");
    }
    status.onchange = search.oninput = render;
    render();
    results.append(filters,list);
    const actions = node("div",null,"row");
    if (source) {
      results.append(node("p","Check the bank ledger and client. Saving retains the original and submits all cases, including hidden ones.","meta"));
      const submit = node("button","Submit bank reconciliation");
      submit.onclick = () => run(async () => {
        if (data.client_id !== $("client").value || data.daybook_id !== book.value) {
          discard();
          throw new Error("Select the correct sources and preview again.");
        }
        const saved = await api("bank/submit?" + new URLSearchParams({client_id:data.client_id,daybook_id:data.daybook_id}),
          source,false,data.preview_id,data.statement_import ? mappedType : "text/csv");
        $("filter").value = saved.reused ? "all" : "open";
        await refresh();
        focusCard(saved.review_id);
        return saved.reused ? "Opened existing comparison." : "Bank reconciliation submitted.";
      });
      actions.append(submit);
    }
    const clear = node("button",source ? "Discard bank preview" : "Close reconciliation","secondary");
    clear.onclick = () => {
      discard();
      forgetMapping();
      file.value = "";
      if (source) panel.querySelector("summary").focus();
      else {
        form.hidden = panel.hidden = session.role === "reviewer";
        focusCard(data.review_id);
      }
      message("Reconciliation closed.");
    };
    actions.append(clear);
    results.append(actions);
    heading.focus({preventScroll:true});
    heading.scrollIntoView({block:"start"});
  }
  async function preview(samplePath) {
    discard();
    const current = revision;
    const client_id = $("client").value, daybook_id = book.value;
    if (!daybook_id) throw new Error("Choose a saved Day Book first.");
    if (samplePath) { forgetMapping(); file.value = ""; }
    const raw = samplePath ? await api(samplePath,undefined,true) : file.files[0];
    if (revision !== current) return "Selection changed.";
    if (!raw || !raw.size || raw.size > 2 * 1024 * 1024 || (!samplePath && !raw.name.toLowerCase().endsWith(".csv")))
      throw new Error("Select a non-empty CSV up to 2 MiB.");
    const source = mapping ? mappedSource(raw) : raw;
    const result = await api("bank/preview?" + new URLSearchParams({client_id,daybook_id}),source,false,null,mapping ? mappedType : "text/csv");
    if (revision !== current || client_id !== $("client").value || daybook_id !== book.value) return "Selection changed.";
    show(result,source);
    return "Bank preview ready. Nothing saved.";
  }
  form.oninput = event => {
    discard();
    if (event.target === file || event.target === book) forgetMapping();
    else if (mapping && event.target !== mapping.check) mapping.check.checked = false;
  };
  form.onsubmit = event => { event.preventDefault(); run(() => preview()); };
  for (const [prefix,path,filename] of [
    ["bank","bank/sample","synthetic_bank_nov2026.csv"],
    ["bank-balance","bank/sample?balances=true","synthetic_bank_balances_nov2026.csv"]
  ]) {
    $(prefix + "-sample").onclick = () => run(() => preview(path));
    $(prefix + "-template").onclick = () => run(async () => {
      saveDownload(await api(path,undefined,true),filename);
      return "Bank template ready.";
    });
  }
  return {reset,populate,addReview,movement,returnsPanel};
})();
