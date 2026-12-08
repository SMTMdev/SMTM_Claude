"""Verify every figure the site publishes against an independent official source.

Check 1 (blocking). For each of ActBlue's reports, the line totals summed from the original
  filing must equal, to the cent, the totals the FEC itself computed for that report
  (OpenFEC /committee/C00401224/reports/). Lines checked:
     Sch. A 11a(i) earmarked receipts   = total_contributions_period
     Sch. B 23     forwards to committees= fed_candidate_committee_contributions_period
     Sch. B 28a    refunds to donors      = refunded_individual_contributions_period
     Sch. A 16     refunds from committees= fed_candidate_contribution_refunds_period
Check 2 (blocking). The set of filings parsed is exactly the set of ActBlue's current
  (amendment-resolved) reports for the cycle.
Check 3 (per committee). For each committee shown on the site, the bulk committee summary
  must match the OpenFEC totals for that committee within $1. Committees that fail, or that
  could not be checked, are marked and their campaign-side figures are withheld.

Usage: python verify.py DATA_DIR
"""
import json
import sys
from decimal import Decimal
from pathlib import Path

import duckdb

from fec_api import actblue_reports, all_candidate_committee_totals

LINE_MAP = {
    "SA11AI": "total_contributions_period",
    "SB23": "fed_candidate_committee_contributions_period",
    "SB28A": "refunded_individual_contributions_period",
    "SA16": "fed_candidate_contribution_refunds_period",
}
SUMMARY_MAP = {  # committee_summary_2024.csv column -> OpenFEC totals field
    "INDV_ITEM_CONTB": "individual_itemized_contributions",
    "INDV_UNITEM_CONTB": "individual_unitemized_contributions",
    "TTL_RECEIPTS": "receipts",
}


def check_actblue(parsed_dir):
    reports = {int(r["file_number"]): r for r in actblue_reports()}
    parsed = {int(p.name.split(".")[0]): json.loads(p.read_text()) for p in parsed_dir.glob("*.totals.json")}
    results, ok = [], True
    if set(reports) != set(parsed):
        ok = False
        results.append({"check": "filing set", "passed": False,
                        "missing": sorted(set(reports) - set(parsed)), "extra": sorted(set(parsed) - set(reports))})
    for num in sorted(set(reports) & set(parsed)):
        rep, tot = reports[num], parsed[num]
        for line, field in LINE_MAP.items():
            mine = Decimal(tot["lines"].get(line, {}).get("amount", "0"))
            fec = Decimal(str(rep.get(field) or 0)).quantize(Decimal("0.01"))
            passed = abs(mine - fec) < Decimal("0.01")
            ok &= passed
            results.append({"check": "ActBlue report line total", "file_number": num,
                            "report": rep.get("report_type"), "coverage_end": rep.get("coverage_end_date"),
                            "line": line, "parsed_from_filing": str(mine), "fec_processed_total": str(fec),
                            "fec_field": field, "passed": passed,
                            "source": f"https://docquery.fec.gov/dcdev/posted/{num}.fec"})
    return ok, results


def check_committees(con, cmte_ids):
    try:
        api_all = all_candidate_committee_totals()
    except Exception as e:  # network or API failure: everything unverified, never assumed correct
        return {cid: {"passed": None, "error": str(e)[:200]} for cid in cmte_ids}
    rows = con.execute(f"""SELECT CMTE_ID, {', '.join(SUMMARY_MAP)} FROM committee_summary
                           WHERE CMTE_ID IN (SELECT unnest(?))""", [list(cmte_ids)]).fetchall()
    found = {r[0]: dict(zip(SUMMARY_MAP, r[1:])) for r in rows}
    out = {}
    for cid in cmte_ids:
        api, vals = api_all.get(cid), found.get(cid)
        if api is None and vals is None:
            # Neither source has any report from this committee for the cycle. Both agree,
            # so the absence itself is verified.
            out[cid] = {"passed": True, "no_reports": True}
            continue
        if api is None or vals is None:
            out[cid] = {"passed": False, "error": "committee totals missing from " +
                        ("OpenFEC" if api is None else "the bulk committee summary")}
            continue
        diffs = {k: [float(vals[k] or 0), float(api.get(f) or 0)] for k, f in SUMMARY_MAP.items()}
        out[cid] = {"passed": all(abs(a - b) <= 1 for a, b in diffs.values()), "values": diffs}
    return out


def main(data_dir):
    data = Path(data_dir)
    ok, actblue_results = check_actblue(data / "parsed")
    con = duckdb.connect(str(data / "work.duckdb"))
    cmtes = [r[0] for r in con.execute("SELECT DISTINCT cmte_id FROM recon_committee ORDER BY 1").fetchall()]
    cmte_results = check_committees(con, cmtes)
    report = {"actblue_filings_verified": ok, "actblue_checks": actblue_results, "committee_checks": cmte_results}
    (data / "verification.json").write_text(json.dumps(report, indent=1))
    passed = sum(1 for r in actblue_results if r.get("passed"))
    print(f"ActBlue line checks: {passed}/{len(actblue_results)} passed")
    print("Committee checks:", sum(1 for v in cmte_results.values() if v["passed"]), "passed,",
          sum(1 for v in cmte_results.values() if v["passed"] is False), "failed,",
          sum(1 for v in cmte_results.values() if v["passed"] is None), "not checked")
    if not ok:
        raise SystemExit("ActBlue filings did not verify against FEC totals; refusing to publish.")


if __name__ == "__main__":
    main(*sys.argv[1:])
