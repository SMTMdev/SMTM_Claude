// ActBlue Earmark Reconciliation: static front end. Reads data/*.json built by the pipeline.
{
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const usd = (n, d = 0) => (n == null ? "—" : (n < 0 ? "−$" : "$") + Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const short = (n) => {
    if (n == null) return "—";
    const a = Math.abs(n), s = n < 0 ? "−$" : "$";
    if (a >= 1e9) return s + (a / 1e9).toFixed(2) + " billion";
    if (a >= 1e6) return s + (a / 1e6).toFixed(1) + " million";
    if (a >= 1e3) return s + Math.round(a / 1e3).toLocaleString("en-US") + "K";
    return s + Math.round(a);
  };
  const num = (n) => (n == null ? "—" : n.toLocaleString("en-US"));
  const STATUS = { consistent: "Consistent", partly_traced: "Partly traced", campaign_higher: "Campaign higher", gap: "Not reconciled", reports_missing: "Reports missing", no_reports: "No campaign reports", not_verified: "Not verified", none: "No activity" };
  const pill = (s) => `<span class="pill ${esc(s)}">${esc(STATUS[s] || s)}</span>`;
  const FEC = "https://www.fec.gov/data";
  const cycle = "?cycle=2024";
  const officeLabel = (c) => c.office === "House" ? `House, ${c.state}-${c.district}` : c.office === "Senate" ? `Senate, ${c.state}` : "President";
  const titleName = (n) => {
    // FEC names are "LAST, FIRST MIDDLE"; show "First Middle Last" in title case.
    const [last, rest = ""] = String(n).split(",");
    const tc = (s) => s.toLowerCase().replace(/\b([a-z])/g, (m) => m.toUpperCase()).replace(/\bMc([a-z])/g, (m, c) => "Mc" + c.toUpperCase());
    return (tc(rest.trim()) + " " + tc(last.trim())).trim();
  };

  let C = [], S = {}, V = {}, IRS = [];
  const state = { q: "", office: "", party: "", st: "", status: "", year: "", sort: "ab_forwarded", dir: -1, page: 0 };
  const PAGE = 50;

  async function load() {
    const get = (p) => fetch(p).then((r) => { if (!r.ok) throw new Error(p + " " + r.status); return r.json(); });
    [C, S, V] = await Promise.all([get("data/candidates.json"), get("data/summary.json"), get("data/verification.json")]);
    IRS = await get("data/irs990.json").catch(() => []);
    for (const c of C) {
      c.display = titleName(c.name);
      c.gap = c.verified ? c.ab_forwarded - (c.camp_itemized || 0) : null;
      c.hay = (c.display + " " + c.name + " " + c.id + " " + (c.state || "") + " " + c.committees.map((m) => m.id + " " + m.name).join(" ")).toLowerCase();
    }
    $("#loading").remove();
    setupHome();
    renderStatic();
    window.addEventListener("hashchange", route);
    route();
  }

  function route() {
    const h = decodeURIComponent(location.hash.slice(1));
    const views = { "": "home", method: "method", verification: "verification", sources: "sources" };
    const cand = C.find((c) => c.id === h);
    const v = cand ? "cand" : views[h] || "home";
    for (const el of document.querySelectorAll(".view")) el.hidden = el.id !== "view-" + v;
    for (const a of document.querySelectorAll(".nav a")) a.toggleAttribute("aria-current", (a.getAttribute("href").slice(1) || "") === (cand ? "" : h) ? true : false);
    for (const a of document.querySelectorAll(".nav a")) if (a.hasAttribute("aria-current")) a.setAttribute("aria-current", "page");
    if (cand) renderCand(cand);
    document.title = cand ? `${cand.display}: ActBlue Earmark Reconciliation` : "ActBlue Earmark Reconciliation";
    if (h) window.scrollTo(0, 0);
  }

  // ---------- Home ----------
  function setupHome() {
    const cand = C.filter((c) => c.status !== "none");
    const sc = S.status_counts || {};
    const checked = (sc.consistent || 0) + (sc.partly_traced || 0) + (sc.campaign_higher || 0) + (sc.gap || 0);
    const pct = checked ? Math.round((100 * (sc.consistent || 0)) / checked) : 0;
    const candClass = (S.ab_overall || []).filter((r) => r.recipient_class === "candidate committee");
    const fwd = candClass.find((r) => r.kind === "F")?.amount ?? C.reduce((a, c) => a + c.ab_forwarded, 0);
    const allFwd = (S.ab_overall || []).filter((r) => r.kind === "F").reduce((a, r) => a + r.amount, 0);
    $("#finding").textContent = `${pct}% of campaigns' reports fit ActBlue's, and ${num(sc.gap || 0)} cannot`;
    $("#lede").textContent = `ActBlue reports forwarding ${short(fwd)} in earmarked contributions to the campaigns of ${num(cand.length)} candidates for President, Senate and House in 2023–2024. Of the ${num(checked)} campaigns with complete reports, ${num(sc.consistent || 0)} are consistent with ActBlue's filings. In ${num(sc.gap || 0)}, ActBlue reports sending more than the campaign reports receiving from all individual donors combined. Another ${num((sc.reports_missing || 0) + (sc.no_reports || 0))} campaigns received ActBlue money but have reports missing for some or all of the cycle.`;
    $("#figs").innerHTML = [
      ["hl", short(fwd), "forwarded to candidate committees"],
      ["", short(allFwd), "forwarded to all federal committees"],
      ["", num(sc.consistent || 0), "campaigns consistent"],
      ["", num((sc.gap || 0) + (sc.reports_missing || 0) + (sc.no_reports || 0)), "not reconciled or reports missing"],
    ].map(([k, b, s]) => `<div class="fig1 ${k}"><b>${esc(b)}</b><span>${esc(s)}</span></div>`).join("");

    // a committee shared by two candidates (e.g. a presidential committee that changed candidates) is drawn once
    const seen = new Set(), top = [];
    for (const c of C) {
      if (!c.verified || c.camp_itemized == null || top.length >= 12) continue;
      if (c.committees.every((m) => seen.has(m.id))) continue;
      c.committees.forEach((m) => seen.add(m.id)); top.push(c);
    }
    const max = Math.max(...top.map((c) => c.ab_forwarded), 1);
    $("#topbars").innerHTML = top.map((c) => {
      const w = (100 * c.ab_forwarded) / max, iw = (100 * Math.min(c.camp_itemized || 0, c.ab_forwarded)) / max;
      return `<div class="bar"><a href="#${esc(c.id)}" title="${esc(c.display)}">${esc(c.display)}</a>
        <div class="track" role="img" aria-label="${esc(c.display)}: forwarded ${esc(usd(c.ab_forwarded))}, itemized ${esc(usd(c.camp_itemized))}"><div class="full" style="width:${w}%"></div><div class="part" style="width:${iw}%"></div></div>
        <span class="v">${esc(short(c.ab_forwarded))}</span></div>`;
    }).join("");

    const opts = (sel, vals, label = (v) => v) => { $(sel).insertAdjacentHTML("beforeend", vals.map((v) => `<option value="${esc(v)}">${esc(label(v))}</option>`).join("")); };
    const uniq = (f) => [...new Set(C.map(f).filter(Boolean))].sort();
    opts("#f-party", uniq((c) => c.party));
    opts("#f-state", uniq((c) => c.state));
    opts("#f-status", ["consistent", "partly_traced", "campaign_higher", "gap", "reports_missing", "no_reports", "not_verified"], (s) => STATUS[s]);
    opts("#f-year", uniq((c) => c.election_year).reverse());
    const bind = (id, key, ev = "change") => $(id).addEventListener(ev, (e) => { state[key] = e.target.value; state.page = 0; renderTable(); });
    bind("#q", "q", "input"); bind("#f-office", "office"); bind("#f-party", "party"); bind("#f-state", "st"); bind("#f-status", "status"); bind("#f-year", "year");
    $("#reset").addEventListener("click", () => { $("#filters").reset(); Object.assign(state, { q: "", office: "", party: "", st: "", status: "", year: "", page: 0 }); renderTable(); });
    for (const th of document.querySelectorAll("#tbl thead th")) {
      th.tabIndex = 0;
      const go = () => { const k = th.dataset.k; state.dir = state.sort === k ? -state.dir : (k === "name" || k === "office" || k === "status" ? 1 : -1); state.sort = k; renderTable(); };
      th.addEventListener("click", go);
      th.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
    }
    $("#tbl").classList.add("stack");
    renderTable();
  }

  function filtered() {
    const q = state.q.trim().toLowerCase();
    return C.filter((c) => c.status !== "none"
      && (!q || q.split(/\s+/).every((t) => c.hay.includes(t)))
      && (!state.office || c.office === state.office) && (!state.party || c.party === state.party)
      && (!state.st || c.state === state.st) && (!state.status || c.status === state.status)
      && (!state.year || String(c.election_year) === state.year));
  }

  function renderTable() {
    const rows = filtered();
    const k = state.sort === "name" ? "display" : state.sort;
    rows.sort((a, b) => {
      const x = a[k], y = b[k];
      if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
      return (typeof x === "string" ? x.localeCompare(y) : x - y) * state.dir;
    });
    for (const th of document.querySelectorAll("#tbl thead th")) th.setAttribute("aria-sort", th.dataset.k === state.sort ? (state.dir > 0 ? "ascending" : "descending") : "none");
    const pages = Math.max(1, Math.ceil(rows.length / PAGE));
    state.page = Math.min(state.page, pages - 1);
    const slice = rows.slice(state.page * PAGE, state.page * PAGE + PAGE);
    $("#count").textContent = `${num(rows.length)} candidate${rows.length === 1 ? "" : "s"}` + (rows.length > PAGE ? `, showing ${num(state.page * PAGE + 1)}–${num(state.page * PAGE + slice.length)}` : "");
    const heads = [...document.querySelectorAll("#tbl thead th")].map((th) => th.textContent);
    $("#tbl tbody").innerHTML = slice.map((c) => `<tr>
      <td data-l="${esc(heads[0])}"><a href="#${esc(c.id)}"><strong>${esc(c.display)}</strong></a><span class="sub">${esc(c.party)}${c.incumbency ? " · " + esc(c.incumbency) : ""}</span></td>
      <td data-l="${esc(heads[1])}">${esc(officeLabel(c))}<span class="sub">${esc(c.election_year)} election</span></td>
      <td data-l="${esc(heads[2])}" class="num">${esc(usd(c.ab_forwarded))}</td>
      <td data-l="${esc(heads[3])}" class="num">${esc(usd(c.camp_itemized))}</td>
      <td data-l="${esc(heads[4])}" class="num">${esc(usd(c.gap))}</td>
      <td data-l="${esc(heads[5])}" class="num">${esc(usd(c.camp_unitemized))}</td>
      <td data-l="${esc(heads[6])}">${pill(c.status)}</td></tr>`).join("") || `<tr><td colspan="7">No candidates match these filters.</td></tr>`;
    $("#pager").innerHTML = pages > 1 ? `<button type="button" class="ghost" data-p="${state.page - 1}" ${state.page ? "" : "disabled"}>Previous</button>
      <span>Page ${state.page + 1} of ${pages}</span>
      <button type="button" class="ghost" data-p="${state.page + 1}" ${state.page < pages - 1 ? "" : "disabled"}>Next</button>` : "";
    for (const b of document.querySelectorAll("#pager button")) b.addEventListener("click", () => { state.page = +b.dataset.p; renderTable(); $("#count").scrollIntoView({ block: "start" }); });
  }

  // ---------- Candidate ----------
  let chartObs = null;
  function renderCand(c) {
    $("#cand-head").innerHTML = `<a class="back" href="#">← All candidates</a>
      <h1>${esc(c.display)}</h1>
      <p class="meta"><span>${esc(officeLabel(c))}</span><span>${esc(c.party)}</span><span>${esc(c.election_year)} election</span>${c.incumbency ? `<span>${esc(c.incumbency)}</span>` : ""}<span>FEC ID <a href="${FEC}/candidate/${esc(c.id)}/${cycle}">${esc(c.id)}</a></span></p>
      ${pill(c.status)}`;
    const cms = c.committees;
    const one = cms.length === 1 ? cms[0] : null;
    const held = c.ab_held;
    const L = (lab, sub, amt, cls = "") => `<div class="lrow ${cls}"><div class="lab">${esc(lab)}${sub ? `<small>${esc(sub)}</small>` : ""}</div><div class="amt">${esc(usd(amt, 2))}</div></div>`;
    const abLedger = L("Contributions ActBlue received, earmarked for this campaign", "ActBlue Schedule A, line 11a(i)", c.ab_received)
      + L("Less: refunded to donors by ActBlue", "ActBlue Schedule B, line 28a", -c.ab_refunded, "indent")
      + L("Timing difference", held >= 0 ? "Received but not yet forwarded by December 31, 2024" : "Forwarded or refunded in the cycle, received earlier (for example, refunds of 2022 gifts)", -held, "indent")
      + L("Forwarded to the campaign", "ActBlue Schedule B, line 23", c.ab_forwarded, "total");
    let campLedger = `<p class="note">The campaign's totals could not be verified against the FEC's API, so they are not shown.</p>`;
    if (c.committees.every((m) => m.no_reports)) campLedger = `<p class="note">The FEC has no financial reports from this campaign for the 2023–2024 cycle, in either its bulk files or its API.</p>`;
    else if (c.verified && c.camp_itemized != null) {
      const fc = c.ab_forwarded_covered, gap = fc - c.camp_itemized;
      const cov = one && one.camp_coverage_end ? ` through ${one.camp_coverage_end}` : "";
      campLedger = (c.ab_forwarded_after_coverage > 0 ? L("Forwarded by ActBlue after the campaign's last report", "Not testable until the campaign files", c.ab_forwarded_after_coverage) : "")
        + L(`Forwarded by ActBlue${cov}`, "Period covered by the campaign's reports", fc)
        + L("Less: itemized by the campaign, ActBlue named as conduit", "Campaign Schedule A, transaction type 15E", -c.camp_explicit, "indent")
        + L("Less: itemized by the campaign, traced to an ActBlue record", "Same donor, ZIP code and amount within 5 days; coded without ActBlue", -c.camp_matched, "indent")
        + L("ActBlue money not found by name", "Must fit in the two lines below", gap, "total")
        + L("Campaign's unitemized individual contributions, all sources", "Campaign summary, line 11a(ii)", c.camp_unitemized)
        + (c.camp_detail_missing > 0 ? L("Itemized by the campaign but missing from the FEC detail file", "Campaign summary line 11a(i) minus FEC detail records", c.camp_detail_missing) : "")
        + L("All individual contributions the campaign reported", "Campaign summary, line 11a(iii); ActBlue's forwards cannot exceed this", c.camp_indiv_total);
      if (c.camp_unclear > 0) campLedger += `<p class="note">The campaign also itemized ${esc(usd(c.camp_unclear))} of earmarked contributions with no conduit named that match no ActBlue record.</p>`;
    }
    const verdictText = one ? one.status_text : (cms.find((m) => m.status === c.status) || cms[0]).status_text;
    const d200 = cms.reduce((a, m) => a + (m.donors_over_200 || 0), 0), dfound = cms.reduce((a, m) => a + (m.donors_found || 0), 0);
    const shared = cms.filter((m) => m.shared_with.length);
    $("#cand-body").innerHTML = `
      <div class="verdict ${esc(c.status)}"><strong>${esc(STATUS[c.status])}.</strong> ${esc(verdictText.replace(/^(Consistent|Not reconciled)\.\s*/, ""))}</div>
      <div class="cols">
        <div><h2>ActBlue's reports</h2><div class="ledger">${abLedger}</div></div>
        <div><h2>The campaign's reports</h2><div class="ledger">${campLedger}</div></div>
      </div>
      ${c.verified && d200 ? `<h2>Donors over $200</h2><p class="narrow">${num(d200)} donors gave this campaign more than $200 in total through ActBlue during the cycle, so the law requires the campaign to list them by name. <strong>${num(dfound)} (${esc(c.donor_match_pct)}%)</strong> were found on the campaign's reports by last name, first name and ZIP code. Spelling differences, nicknames and changes of address account for some misses.</p>` : ""}
      <h2>Month by month</h2>
      <figure class="panel" style="margin:0"><figcaption>Earmarked contributions ActBlue received (line) and forwarded (bars) for this campaign, by month of transaction.</figcaption><div class="chart" id="chart"></div></figure>
      ${c.nominee_fund ? `<h2>Democratic nominee fund</h2><p class="narrow">Separately, donors gave ${esc(usd(c.nominee_fund.received, 2))} (${num(c.nominee_fund.count)} contributions) to ActBlue's fund for the eventual Democratic nominee in ${esc(c.nominee_fund.fund)}. ActBlue pays this to the nominee's campaign after the primary, where it appears as forwarded money. It is shown for context and is not added to the figures above.</p>` : ""}
      <h2>Committees</h2>
      ${shared.length ? `<p class="note">${shared.map((m) => `${esc(m.name)} is also linked to ${m.shared_with.map((id) => { const o = C.find((x) => x.id === id); return o ? `<a href="#${esc(id)}">${esc(o.display)}</a>` : esc(id); }).join(", ")}`).join(". ")}. Its figures appear under each linked candidate.</p>` : ""}
      <div class="scroll"><table class="grid stack"><thead><tr><th scope="col">Committee</th><th scope="col" class="num">ActBlue received</th><th scope="col" class="num">ActBlue forwarded</th><th scope="col" class="num">Refunded</th><th scope="col" class="num">Campaign itemized via ActBlue</th><th scope="col" class="num">Unitemized</th><th scope="col">Result</th></tr></thead>
      <tbody>${cms.map((m) => `<tr><td><a href="${FEC}/committee/${esc(m.id)}/${cycle}">${esc(m.name)}</a><span class="sub">${esc(m.id)} · ${esc(m.designation)}</span></td>
        <td data-l="ActBlue received" class="num">${esc(usd(m.ab_received))}<span class="sub">${num(m.ab_received_n)} gifts</span></td>
        <td data-l="ActBlue forwarded" class="num">${esc(usd(m.ab_forwarded))}<span class="sub">${num(m.ab_forwarded_n)} transfers</span></td>
        <td data-l="Refunded" class="num">${esc(usd(m.ab_refunded))}</td>
        <td data-l="Campaign itemized" class="num">${esc(usd(m.camp_itemized))}${m.camp_itemized_n != null ? `<span class="sub">${num(m.camp_itemized_n)} entries</span>` : ""}</td>
        <td data-l="Unitemized" class="num">${esc(usd(m.camp_unitemized))}</td>
        <td data-l="Result">${pill(m.status)}</td></tr>`).join("")}</tbody></table></div>
      <h2>Check it yourself</h2>
      <ul class="narrow">
        <li><a href="${FEC}/candidate/${esc(c.id)}/${cycle}">Candidate's FEC page</a></li>
        ${cms.map((m) => `<li><a href="${FEC}/committee/${esc(m.id)}/${cycle}&tab=filings">Reports filed by ${esc(m.name)}</a></li>`).join("")}
        <li><a href="${FEC}/committee/C00401224/${cycle}&tab=filings">ActBlue's reports (FEC ID C00401224)</a></li>
        ${cms.map((m) => `<li><a href="https://api.open.fec.gov/v1/schedules/schedule_b/?committee_id=C00401224&recipient_committee_id=${esc(m.id)}&two_year_transaction_period=2024&api_key=DEMO_KEY">ActBlue's transfers to ${esc(m.name)}</a> (FEC API, JSON)</li>`).join("")}
      </ul>`;
    drawChart(c);
  }

  function drawChart(c) {
    const box = $("#chart");
    const months = [];
    for (let y = 2023; y <= 2024; y++) for (let m = 1; m <= 12; m++) months.push(`${y}-${String(m).padStart(2, "0")}`);
    const val = (mo, i) => c.committees.reduce((a, m) => a + ((m.monthly[mo] || [0, 0])[i] || 0), 0);
    const rec = months.map((m) => val(m, 0)), fwd = months.map((m) => val(m, 1));
    const draw = () => {
      const W = box.clientWidth, H = box.clientHeight, ml = 64, mr = 12, mt = 12, mb = 28;
      const max = Math.max(...rec, ...fwd, 1);
      const step = Math.pow(10, Math.floor(Math.log10(max))), top = Math.ceil(max / step) * step;
      const x = (i) => ml + ((W - ml - mr) * (i + 0.5)) / months.length, bw = Math.max(2, ((W - ml - mr) / months.length) * 0.7);
      const y = (v) => mt + (H - mt - mb) * (1 - v / top);
      let s = "";
      for (let t = 0; t <= 4; t++) { const v = (top * t) / 4; s += `<line x1="${ml}" x2="${W - mr}" y1="${y(v)}" y2="${y(v)}" stroke="var(--rule)"/><text x="${ml - 8}" y="${y(v) + 4}" text-anchor="end">${esc(short(v).replace(" million", "M").replace(" billion", "B"))}</text>`; }
      fwd.forEach((v, i) => { s += `<rect x="${x(i) - bw / 2}" y="${y(v)}" width="${bw}" height="${Math.max(0, y(0) - y(v))}" fill="var(--slate)" opacity=".75"><title>${esc(months[i])}: forwarded ${esc(usd(v))}</title></rect>`; });
      s += `<polyline fill="none" stroke="var(--ink)" stroke-width="2" points="${rec.map((v, i) => `${x(i)},${y(v)}`).join(" ")}"/>`;
      months.forEach((m, i) => { if (m.endsWith("-01") || (W > 520 && m.endsWith("-07"))) s += `<text x="${x(i)}" y="${H - 8}" text-anchor="middle">${m.endsWith("-01") ? m.slice(0, 4) : "Jul"}</text>`; });
      box.innerHTML = `<svg role="img" aria-label="Monthly earmarked contributions received and forwarded">${s}</svg>`;
    };
    if (chartObs) chartObs.disconnect();
    chartObs = new ResizeObserver(draw);
    chartObs.observe(box);
  }

  // ---------- Verification and sources ----------
  function renderStatic() {
    const checks = V.actblue_checks || [];
    const lines = { SA11AI: "Receipts, line 11a(i)", SB23: "Forwarded, line 23", SB28A: "Refunds, line 28a", SA16: "Returned, line 16" };
    const cc = Object.values(V.committee_checks || {});
    $("#ver-summary").innerHTML = [
      ["hl", `${num(S.actblue_checks_passed)} of ${num(S.actblue_checks_total)}`, "ActBlue line totals match the FEC to the cent"],
      ["", num((S.actblue_filings || []).length), "ActBlue reports parsed in full"],
      ["", `${num(cc.filter((v) => v.passed).length)} of ${num(cc.length)}`, "campaign committees verified"],
    ].map(([k, b, s]) => `<div class="fig1 ${k}"><b>${esc(b)}</b><span>${esc(s)}</span></div>`).join("");
    $("#ver-tbl tbody").innerHTML = checks.filter((r) => r.file_number).map((r) => `<tr>
      <td><a href="${esc(r.source)}">${esc(r.report)} (file ${esc(r.file_number)})</a></td><td>${esc((r.coverage_end || "").slice(0, 10))}</td><td>${esc(lines[r.line] || r.line)}</td>
      <td class="num">${esc(usd(+r.parsed_from_filing, 2))}</td><td class="num">${esc(usd(+r.fec_processed_total, 2))}</td>
      <td>${r.passed ? '<span class="pill consistent">Match</span>' : '<span class="pill gap">Mismatch</span>'}</td></tr>`).join("");
    const failed = cc.filter((v) => v.passed === false).length, unchecked = cc.filter((v) => v.passed == null).length;
    $("#ver-cmte").textContent = `For each campaign committee, the itemized, unitemized and total receipts in the FEC's bulk committee summary were compared with the FEC API's totals for the same committee. ${num(cc.length - failed - unchecked)} matched within $1. ${num(failed)} did not match and ${num(unchecked)} could not be checked; campaign figures for those committees are withheld and the candidate is marked Not verified.`;
    const kinds = { R: "Received", F: "Forwarded", X: "Refunded", C: "Returned" };
    $("#unid-tbl tbody").innerHTML = (S.unidentified || []).map((u) => `<tr><td>${esc(u.memo_name || "(no memo text)")}</td><td>${esc(kinds[u.kind] || u.kind)}</td><td class="num">${esc(num(u.n))}</td><td class="num">${esc(usd(u.amount, 2))}</td></tr>`).join("") || `<tr><td colspan="4">None.</td></tr>`;
    $("#src-filings").innerHTML = (S.actblue_filings || []).map(([n, rpt, end]) => `<a href="https://docquery.fec.gov/dcdev/posted/${esc(n)}.fec">${esc(rpt)} ${esc((end || "").slice(0, 7))}</a>`).join(", ");
    $("#src-build").textContent = `Data last built ${S.built}. Cycle: ${S.cycle}.`;
    $("#irs-tbl tbody").innerHTML = IRS.map((r) => `<tr><td>${esc(r.organization)}<span class="sub">EIN ${esc(r.ein.slice(0, 2) + "-" + r.ein.slice(2))}</span></td><td>${esc(r.tax_period.slice(0, 4))}</td>
      <td class="num">${esc(usd(r.total_revenue))}</td><td class="num">${esc(usd(r.contributions_and_grants_received))}</td><td class="num">${esc(usd(r.grants_paid))}</td><td class="num">${esc(usd(r.total_expenses))}</td></tr>`).join("") || `<tr><td colspan="6">Not available.</td></tr>`;
  }

  load().catch((e) => { $("#loading").textContent = "The data could not be loaded. Please try again later. (" + e.message + ")"; });
}
