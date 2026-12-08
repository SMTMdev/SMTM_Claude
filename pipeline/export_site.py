"""Turn the reconciliation tables into the static files the website reads.

Writes to SITE_DIR/data/:
  summary.json       totals, sources, verification results and build date
  candidates.json    one record per candidate, with each authorized committee
  candidates.csv     the same figures as a flat spreadsheet
  verification.json  every check run by verify.py
  irs990.json        Form 990 context figures for ActBlue Charities and ActBlue Civics

Figures from the campaign's side are published only for committees whose bulk summary
matched the OpenFEC totals (verify.py, check 3). For others they are left out and the
record is marked "not verified".
Usage: python export_site.py DATA_DIR SITE_DIR
"""
import csv
import datetime as dt
import json
import shutil
import sys
from pathlib import Path

import duckdb

OFFICES = {"P": "President", "S": "Senate", "H": "House"}
PARTIES = {"DEM": "Democratic", "REP": "Republican", "IND": "Independent", "LIB": "Libertarian",
           "GRE": "Green", "DFL": "Democratic-Farmer-Labor", "NNE": "None", "UNK": "Unknown", "NPA": "No party affiliation"}
INCUMBENCY = {"I": "Incumbent", "C": "Challenger", "O": "Open seat"}


def money(x):
    return None if x is None else round(float(x), 2)


STATUS_ORDER = ["gap", "reports_missing", "no_reports", "not_verified", "partly_traced", "campaign_higher", "consistent", "none"]


def status_for(cm):
    """Plain-English result of tests 2a and 2b in reconcile.py for one committee."""
    if cm["no_reports"]:
        return "no_reports", ("ActBlue reports forwarding money to this committee, but the FEC has no "
                              "financial reports from the committee for the 2023-2024 cycle.")
    if not cm["verified"]:
        return "not_verified", "Campaign totals could not be verified against FEC records, so they are not shown."
    fwd, after = cm["ab_forwarded_covered"], cm["ab_forwarded_after_coverage"]
    item, unitem, missing, total = cm["camp_itemized"], cm["camp_unitemized"] or 0, cm["camp_detail_missing"], cm["camp_indiv_total"] or 0
    if cm["ab_forwarded"] == 0 and item == 0:
        return "none", "No ActBlue money was forwarded or reported."
    tol = lambda x: max(100.0, 0.005 * x)
    if after > tol(cm["ab_forwarded"]):
        return "reports_missing", (f"ActBlue forwarded ${after:,.0f} after the end of the period covered by the "
                                   f"campaign's last report ({cm['camp_coverage_end']}). The tests below use only "
                                   "money forwarded before that date.")
    if fwd > total + tol(fwd):
        return "gap", ("Not reconciled. ActBlue reports forwarding more to this campaign than the campaign "
                       "reports receiving from all individual donors combined.")
    if item > fwd + tol(fwd) and cm["ab_forwarded"] == 0:
        return "campaign_higher", ("The campaign's reports list contributions earmarked through ActBlue, but "
                                   "ActBlue reports forwarding nothing to this committee. This usually means a "
                                   "coding error on the campaign's reports, such as the wrong conduit ID.")
    if item > fwd + tol(fwd):
        return "campaign_higher", ("The campaign itemized more ActBlue money than ActBlue reports forwarding "
                                   "in the cycle. Common causes: money forwarded from a Democratic nominee fund, "
                                   "contributions dated across report periods, or amended reports.")
    if fwd - item <= unitem + missing + tol(fwd):
        return "consistent", ("Consistent. ActBlue money not found among the campaign's itemized contributions "
                              "fits within the contributions the campaign reported without names.")
    return "partly_traced", ("The totals fit, but not all of the ActBlue money can be traced. Some of what ActBlue "
                             "forwarded was not found among the campaign's itemized contributions and is more than "
                             "its unitemized total can hold. Name spellings, combined entries and coding "
                             "differences can cause this.")


def main(data_dir, site_dir):
    data, site = Path(data_dir), Path(site_dir)
    out = site / "data"; out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(data / "work.duckdb"), read_only=True)
    ver = json.loads((data / "verification.json").read_text())
    if not ver["actblue_filings_verified"]:
        raise SystemExit("ActBlue filings are not verified; nothing exported.")
    cver = ver["committee_checks"]

    cands = {r[0]: r for r in con.execute("SELECT * FROM candidates").fetchall()}
    ccols = [d[0] for d in con.execute("SELECT * FROM candidates LIMIT 0").description]
    rows = con.execute("SELECT * FROM recon_committee ORDER BY cand_id, ab_forwarded DESC").fetchall()
    cols = [d[0] for d in con.execute("SELECT * FROM recon_committee LIMIT 0").description]
    monthly = {}
    for cmte, month, rec, fwd in con.execute("SELECT cmte_id, month, received, forwarded FROM monthly ORDER BY 1, 2").fetchall():
        monthly.setdefault(cmte, {})[month] = [money(rec) or 0, money(fwd) or 0]
    funds = {r[0]: [money(r[1]), r[2]] for r in con.execute("SELECT * FROM nominee_funds").fetchall()}
    shared = {r[0]: r[1] for r in con.execute(
        "SELECT cmte_id, list(cand_id ORDER BY cand_id) FROM recon_committee GROUP BY 1 HAVING count(*) > 1").fetchall()}

    records = {}
    for row in rows:
        r = dict(zip(cols, row))
        c = dict(zip(ccols, cands[r["cand_id"]]))
        verified = bool(cver.get(r["cmte_id"], {}).get("passed"))
        no_reports = bool(cver.get(r["cmte_id"], {}).get("no_reports"))
        cm = {
            "id": r["cmte_id"], "name": r["cmte_name"], "designation": "Principal" if r["designation"] == "P" else "Authorized",
            "verified": verified, "no_reports": no_reports, "shared_with": [x for x in shared.get(r["cmte_id"], []) if x != r["cand_id"]],
            "ab_received": money(r["ab_received"]), "ab_received_n": r["ab_received_n"],
            "ab_forwarded": money(r["ab_forwarded"]), "ab_forwarded_n": r["ab_forwarded_n"],
            "ab_refunded": money(r["ab_refunded"]), "ab_returned": money(r["ab_returned"]),
            "ab_held": money(r["ab_received"] - r["ab_forwarded"] - r["ab_refunded"]),
            "monthly": monthly.get(r["cmte_id"], {}),
        }
        if verified and not no_reports:
            cov = r["camp_coverage_end"] or ""
            cm.update({
                "camp_coverage_end": f"{cov[4:6]}/{cov[6:8]}/{cov[:4]}" if len(cov) == 8 else None,
                "ab_forwarded_covered": money(r["ab_forwarded_covered"]),
                "ab_forwarded_after_coverage": money(r["ab_forwarded_after_coverage"]),
                "camp_itemized": money(r["camp_itemized"]), "camp_itemized_n": r["camp_itemized_n"],
                "camp_explicit": money(r["camp_explicit"]), "camp_matched": money(r["camp_matched"]),
                "camp_unclear": money(r["camp_unclear"]), "camp_detail_missing": money(r["camp_detail_missing"]),
                "camp_indiv_itemized": money(r["camp_indiv_itemized"]),
                "camp_unitemized": money(r["camp_unitemized"]), "camp_indiv_total": money(r["camp_indiv_total"]),
                "camp_total_receipts": money(r["camp_total_receipts"]),
                "donors_over_200": r["donors_over_200"], "donors_found": r["donors_found"],
            })
        cm["status"], cm["status_text"] = status_for(cm)
        rec = records.setdefault(r["cand_id"], {
            "id": c["cand_id"], "name": c["name"], "party": PARTIES.get(c["party"], c["party"] or "Unknown"),
            "office": OFFICES[c["office"]], "state": c["state"], "district": c["district"] if c["office"] == "H" else None,
            "election_year": int(c["election_year"]) if c["election_year"] else None,
            "incumbency": INCUMBENCY.get(c["incumbency"]), "committees": []})
        rec["committees"].append(cm)

    for rec in records.values():
        cms = rec["committees"]
        tot = lambda k: round(sum(x.get(k) or 0 for x in cms), 2)
        rec["ab_received"], rec["ab_forwarded"] = tot("ab_received"), tot("ab_forwarded")
        rec["ab_refunded"], rec["ab_held"] = tot("ab_refunded"), tot("ab_held")
        rec["verified"] = all(x["verified"] for x in cms)
        if rec["verified"] and not all(x["no_reports"] for x in cms):
            for k in ("camp_itemized", "camp_unitemized", "camp_explicit", "camp_matched", "camp_unclear",
                      "camp_detail_missing", "camp_indiv_total", "camp_indiv_itemized", "ab_forwarded_covered",
                      "ab_forwarded_after_coverage"):
                rec[k] = tot(k)
            d200, found = tot("donors_over_200"), tot("donors_found")
            rec["donor_match_pct"] = round(100 * found / d200, 1) if d200 else None
        rec["status"] = min((x["status"] for x in cms), key=STATUS_ORDER.index)
        if rec["office"] in ("House", "Senate") and rec["state"]:
            key = f"{rec['state']}-{'SEN' if rec['office'] == 'Senate' else rec['district']}"
            if key in funds:
                rec["nominee_fund"] = {"fund": key, "received": funds[key][0], "count": funds[key][1]}

    cand_list = sorted(records.values(), key=lambda r: -r["ab_forwarded"])
    (out / "candidates.json").write_text(json.dumps(cand_list, separators=(",", ":")))

    with open(out / "candidates.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["candidate_id", "candidate", "party", "office", "state", "district", "election_year",
                    "committee_id", "committee", "verified", "actblue_received_earmarked", "actblue_forwarded",
                    "actblue_refunded_to_donors", "actblue_held", "campaign_itemized_via_actblue",
                    "campaign_unitemized_all_sources", "campaign_itemized_missing_from_fec_detail",
                    "campaign_individual_contributions_total", "actblue_forwarded_after_campaign_coverage",
                    "donors_over_200", "donors_found_itemized", "result"])
        for rec in cand_list:
            for cm in rec["committees"]:
                w.writerow([rec["id"], rec["name"], rec["party"], rec["office"], rec["state"], rec["district"],
                            rec["election_year"], cm["id"], cm["name"], cm["verified"], cm["ab_received"],
                            cm["ab_forwarded"], cm["ab_refunded"], cm["ab_held"], cm.get("camp_itemized"),
                            cm.get("camp_unitemized"), cm.get("camp_detail_missing"), cm.get("camp_indiv_total"),
                            cm.get("ab_forwarded_after_coverage"), cm.get("donors_over_200"), cm.get("donors_found"), cm["status"]])

    overall = [dict(zip(["kind", "recipient_class", "amount", "n"], [r[0], r[1], money(r[2]), r[3]]))
               for r in con.execute("SELECT * FROM ab_overall ORDER BY kind, amount DESC").fetchall()]
    checks = ver["actblue_checks"]
    summary = {
        "built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "cycle": "2023-2024 (January 1, 2023, through December 31, 2024)",
        "candidates": len(cand_list), "committees": len(rows),
        "status_counts": {s: sum(1 for r in cand_list if r["status"] == s) for s in
                          STATUS_ORDER},
        "ab_overall": overall,
        "actblue_filings": sorted({(c["file_number"], c["report"], c["coverage_end"]) for c in checks if "file_number" in c}),
        "actblue_checks_passed": sum(1 for c in checks if c.get("passed")), "actblue_checks_total": len(checks),
        "unidentified": [dict(zip(["kind", "memo_name", "n", "amount"], [r[0], r[1], r[2], money(r[3])]))
                         for r in con.execute("SELECT * FROM unidentified").fetchall()],
        "committee_checks_passed": sum(1 for v in cver.values() if v.get("passed")), "committee_checks_total": len(cver),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    shutil.copy(data / "verification.json", out / "verification.json")
    if (data / "irs990.json").exists():
        shutil.copy(data / "irs990.json", out / "irs990.json")
    print(json.dumps({k: summary[k] for k in ("candidates", "committees", "status_counts")}, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
