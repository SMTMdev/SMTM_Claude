"""Reconcile ActBlue's reports with each candidate committee's reports.

Inputs (in DATA_DIR): parsed/*.parquet (ActBlue's filings, from parse_actblue_filing.py) and
work.duckdb (FEC bulk tables, from load_fec_bulk.py).

For each authorized committee of each candidate for President, Senate or House:
  A  ab_received    contributions ActBlue reports receiving, earmarked for the committee
  B  ab_forwarded   earmarked contributions ActBlue reports passing to the committee
  C  ab_refunded    contributions ActBlue refunded to donors that were earmarked for it
  D  ab_returned    money the committee sent back to ActBlue
  E  camp_itemized  contributions the committee itemized that came through ActBlue: those it coded
                    with ActBlue as conduit, plus any other itemized contribution (however coded)
                    that matches an ActBlue record for the same committee: same donor last name,
                    first name, ZIP code and amount, dated within 5 days
     camp_unclear   earmarked contributions with no conduit named that match no ActBlue record
  G  camp_indiv_total  all individual contributions on the campaign's summary pages
  F  camp_unitemized  all the committee's unitemized individual contributions (any source)

Tests:
  1. ActBlue's own books for the committee: held = A - B - C. Money received late in
     December 2024 and forwarded in January 2025 shows up here.
  2a. Totals: B must not exceed G. This needs no line-item matching at all.
  2b. Detail: ActBlue money not found among the campaign's itemized contributions (B - E) can
     only be in its unitemized total, so it must not exceed F.
  3. Donors whose earmarked gifts to the committee total more than $200 in the cycle must be
     itemized by name on the campaign's reports (52 U.S.C. 30104(b)(3)(A)). The share
     found is reported.
Usage: python reconcile.py DATA_DIR
"""
import sys
from pathlib import Path

import duckdb

SQL = r"""
CREATE OR REPLACE TABLE ab AS
SELECT kind, target, nominee_fund, target_name, strptime(nullif(date, ''), '%Y%m%d')::DATE AS dt,
       amount::DECIMAL(14,2) AS amount, last, first, zip5, state, tran_id, file_num
FROM read_parquet('{parsed}/*.parquet');

-- Memos cut off at 100 characters lose the committee ID. Match the name that is left to a
-- unique committee name in the FEC committee master.
CREATE OR REPLACE TABLE truncated_name_match AS
SELECT t.target_name, any_value(cm.CMTE_ID) AS cmte_id
FROM (SELECT DISTINCT target_name FROM ab WHERE target IS NULL AND target_name IS NOT NULL) t
JOIN cm ON upper(cm.CMTE_NM) LIKE replace(replace(t.target_name, '%', ''), '_', '\_') || '%' ESCAPE '\'
GROUP BY t.target_name HAVING count(DISTINCT cm.CMTE_ID) = 1;

-- A cut-off committee ID such as "(C0036553" is matched when exactly one committee ID starts with it.
INSERT INTO truncated_name_match
SELECT t.target_name, any_value(cm.CMTE_ID)
FROM (SELECT DISTINCT target_name, regexp_extract(target_name, '\((C\d{{3,8}})$', 1) AS frag FROM ab
      WHERE target IS NULL AND target_name IS NOT NULL) t
JOIN cm ON cm.CMTE_ID LIKE t.frag || '%'
WHERE t.frag <> '' AND t.target_name NOT IN (SELECT target_name FROM truncated_name_match)
GROUP BY t.target_name HAVING count(DISTINCT cm.CMTE_ID) = 1;

-- A memo naming a candidate ID instead of a committee ID goes to that candidate's principal committee.
INSERT INTO truncated_name_match
SELECT DISTINCT t.target_name, cn.CAND_PCC
FROM (SELECT DISTINCT target_name, regexp_extract(target_name, '\(([HSP]\d[A-Z0-9]{{2}}\d{{5}})\)', 1) AS cid FROM ab
      WHERE target IS NULL AND target_name IS NOT NULL) t
JOIN cn ON cn.CAND_ID = t.cid
WHERE t.cid <> '' AND coalesce(cn.CAND_PCC, '') <> ''
  AND t.target_name NOT IN (SELECT target_name FROM truncated_name_match);

UPDATE ab SET target = m.cmte_id FROM truncated_name_match m
WHERE ab.target IS NULL AND ab.target_name = m.target_name;

CREATE OR REPLACE TABLE unidentified AS
SELECT kind, target_name, count(*) AS n, sum(amount) AS amount
FROM ab WHERE target IS NULL AND nominee_fund IS NULL GROUP BY ALL ORDER BY amount DESC;

CREATE OR REPLACE TABLE candidates AS
SELECT CAND_ID AS cand_id, CAND_NAME AS name, CAND_PTY_AFFILIATION AS party, CAND_ELECTION_YR AS election_year,
       CAND_OFFICE AS office, CAND_OFFICE_ST AS state, CAND_OFFICE_DISTRICT AS district,
       CAND_ICI AS incumbency, CAND_PCC AS principal_committee
FROM cn WHERE CAND_OFFICE IN ('P', 'S', 'H');

-- authorized committees: principal (P) and other authorized (A)
CREATE OR REPLACE TABLE cand_cmte AS
SELECT DISTINCT l.CAND_ID AS cand_id, l.CMTE_ID AS cmte_id, l.CMTE_DSGN AS designation
FROM ccl l JOIN candidates c ON c.cand_id = l.CAND_ID
WHERE l.CMTE_DSGN IN ('P', 'A');

CREATE OR REPLACE TABLE ab_by_cmte AS
SELECT target AS cmte_id,
  sum(amount) FILTER (kind = 'R') AS ab_received,  count(*) FILTER (kind = 'R') AS ab_received_n,
  sum(amount) FILTER (kind = 'F') AS ab_forwarded, count(*) FILTER (kind = 'F') AS ab_forwarded_n,
  sum(amount) FILTER (kind = 'X') AS ab_refunded,  count(*) FILTER (kind = 'X') AS ab_refunded_n,
  sum(amount) FILTER (kind = 'C') AS ab_returned,  count(*) FILTER (kind = 'C') AS ab_returned_n
FROM ab WHERE target IN (SELECT cmte_id FROM cand_cmte) GROUP BY 1;

-- Earmarked receipts the campaign reported with no conduit ID: trace each to an ActBlue record.
CREATE OR REPLACE TABLE abr AS
SELECT target AS cmte_id, upper(trim(last)) AS last, split_part(upper(trim(first)), ' ', 1) AS first1, zip5, dt, amount
FROM ab WHERE kind = 'R' AND target IN (SELECT cmte_id FROM cand_cmte);

-- Every itemized contribution not already coded to a conduit is tested against ActBlue's records.
CREATE OR REPLACE TABLE camp_matched AS
SELECT DISTINCT c.SUB_ID
FROM campaign_receipts c JOIN abr a
  ON a.cmte_id = c.CMTE_ID AND a.last = c.last AND a.first1 = c.first1 AND a.zip5 = c.zip5 AND a.amount = c.amount
 AND a.dt BETWEEN c.dt - INTERVAL 5 DAY AND c.dt + INTERVAL 5 DAY
WHERE c.conduit_id IS NULL;

CREATE OR REPLACE TABLE camp_by_cmte AS
SELECT CMTE_ID AS cmte_id,
  sum(amount) FILTER (tran_type = '15E' AND conduit_id = 'C00401224') AS camp_explicit,
  count(*)    FILTER (tran_type = '15E' AND conduit_id = 'C00401224') AS camp_explicit_n,
  sum(amount) FILTER (conduit_id IS NULL AND m.SUB_ID IS NOT NULL) AS camp_matched,
  count(*)    FILTER (conduit_id IS NULL AND m.SUB_ID IS NOT NULL) AS camp_matched_n,
  sum(amount) AS camp_detail_total,
  sum(amount) FILTER (tran_type = '15E' AND conduit_id IS NULL AND m.SUB_ID IS NULL) AS camp_unclear,
  count(*)    FILTER (tran_type = '15E' AND conduit_id IS NULL AND m.SUB_ID IS NULL) AS camp_unclear_n
FROM campaign_receipts c LEFT JOIN camp_matched m USING (SUB_ID)
GROUP BY 1;

-- Test 3: donors over the $200 itemization threshold, matched on last name, first given
-- name and five-digit ZIP code.
CREATE OR REPLACE TABLE ab_donors AS
SELECT cmte_id, last, first1, zip5, sum(amount) AS total
FROM abr GROUP BY ALL HAVING sum(amount) > 200;

-- A donor counts as itemized if named anywhere among the campaign's itemized contributions.
CREATE OR REPLACE TABLE camp_donors AS
SELECT DISTINCT CMTE_ID AS cmte_id, last, first1, zip5 FROM campaign_receipts;

CREATE OR REPLACE TABLE donor_match AS
SELECT d.cmte_id, count(*) AS donors_over_200, count(c.cmte_id) AS donors_found
FROM ab_donors d LEFT JOIN camp_donors c USING (cmte_id, last, first1, zip5)
GROUP BY 1;

-- Money ActBlue forwarded within the period the campaign's reports cover. A campaign that
-- stopped filing cannot show money forwarded after its last report.
CREATE OR REPLACE TABLE fwd_covered AS
SELECT ab.target AS cmte_id, sum(ab.amount) AS fwd_covered
FROM ab JOIN (SELECT CMTE_ID, max(TRY_STRPTIME(CVG_END_DT, '%Y%m%d'))::DATE AS cov_end
              FROM committee_summary GROUP BY 1) s ON s.CMTE_ID = ab.target
WHERE ab.kind = 'F' AND ab.dt <= s.cov_end
GROUP BY 1;

CREATE OR REPLACE TABLE recon_committee AS
SELECT cc.cand_id, cc.cmte_id, cc.designation, coalesce(cm.CMTE_NM, s.CMTE_NM) AS cmte_name,
  coalesce(a.ab_received, 0) AS ab_received,   coalesce(a.ab_received_n, 0) AS ab_received_n,
  coalesce(a.ab_forwarded, 0) AS ab_forwarded, coalesce(a.ab_forwarded_n, 0) AS ab_forwarded_n,
  coalesce(a.ab_refunded, 0) AS ab_refunded,   coalesce(a.ab_returned, 0) AS ab_returned,
  coalesce(k.camp_explicit, 0) + coalesce(k.camp_matched, 0) AS camp_itemized,
  coalesce(k.camp_explicit_n, 0) + coalesce(k.camp_matched_n, 0) AS camp_itemized_n,
  coalesce(k.camp_explicit, 0) AS camp_explicit, coalesce(k.camp_matched, 0) AS camp_matched,
  coalesce(k.camp_unclear, 0) AS camp_unclear, coalesce(k.camp_unclear_n, 0) AS camp_unclear_n,
  coalesce(k.camp_detail_total, 0) AS camp_detail_total,
  -- itemized on the campaign's summary pages but missing from the FEC detail file
  greatest(0, coalesce(TRY_CAST(s.INDV_ITEM_CONTB AS DECIMAL(14,2)), 0) - coalesce(k.camp_detail_total, 0)) AS camp_detail_missing,
  coalesce(fc.fwd_covered, 0) AS ab_forwarded_covered,
  coalesce(a.ab_forwarded, 0) - coalesce(fc.fwd_covered, 0) AS ab_forwarded_after_coverage,
  TRY_CAST(s.INDV_ITEM_CONTB AS DECIMAL(14,2))   AS camp_indiv_itemized,
  TRY_CAST(s.INDV_UNITEM_CONTB AS DECIMAL(14,2)) AS camp_unitemized,
  TRY_CAST(s.INDV_CONTB AS DECIMAL(14,2))        AS camp_indiv_total,
  TRY_CAST(s.TTL_RECEIPTS AS DECIMAL(14,2))      AS camp_total_receipts,
  s.CVG_END_DT AS camp_coverage_end,
  coalesce(dm.donors_over_200, 0) AS donors_over_200, coalesce(dm.donors_found, 0) AS donors_found
FROM cand_cmte cc
LEFT JOIN cm ON cm.CMTE_ID = cc.cmte_id
-- the summary file repeats a committee once per linked candidate; keep one row
LEFT JOIN (SELECT * FROM committee_summary QUALIFY row_number() OVER (PARTITION BY CMTE_ID ORDER BY CAND_ID) = 1) s
       ON s.CMTE_ID = cc.cmte_id
LEFT JOIN ab_by_cmte a ON a.cmte_id = cc.cmte_id
LEFT JOIN camp_by_cmte k ON k.cmte_id = cc.cmte_id
LEFT JOIN donor_match dm ON dm.cmte_id = cc.cmte_id
LEFT JOIN fwd_covered fc ON fc.cmte_id = cc.cmte_id
WHERE coalesce(a.ab_received, 0) <> 0 OR coalesce(a.ab_forwarded, 0) <> 0 OR coalesce(k.camp_explicit, 0) <> 0;

CREATE OR REPLACE TABLE monthly AS
SELECT target AS cmte_id, strftime(dt, '%Y-%m') AS month,
       sum(amount) FILTER (kind = 'R') AS received, sum(amount) FILTER (kind = 'F') AS forwarded
FROM ab WHERE target IN (SELECT cmte_id FROM recon_committee) AND kind IN ('R', 'F')
GROUP BY ALL;

CREATE OR REPLACE TABLE nominee_funds AS
SELECT nominee_fund, sum(amount) AS received, count(*) AS n
FROM ab WHERE kind = 'R' AND nominee_fund IS NOT NULL GROUP BY 1;

CREATE OR REPLACE TABLE ab_overall AS
SELECT kind,
       CASE WHEN target IN (SELECT cmte_id FROM cand_cmte) THEN 'candidate committee'
            WHEN target IS NULL AND nominee_fund IS NOT NULL THEN 'Democratic nominee fund'
            WHEN target IS NULL THEN 'unidentified (memo cut off)'
            ELSE 'other committee (PAC, party, joint fundraising)' END AS recipient_class,
       sum(amount) AS amount, count(*) AS n
FROM ab GROUP BY ALL;
"""


def main(data_dir):
    data = Path(data_dir)
    con = duckdb.connect(str(data / "work.duckdb"))
    con.execute("SET memory_limit='10GB'")
    for stmt in SQL.format(parsed=data / "parsed").split(";\n"):
        if stmt.strip():
            con.execute(stmt)
    print(con.execute("SELECT count(DISTINCT cand_id), count(DISTINCT cmte_id), sum(ab_forwarded), sum(camp_explicit), sum(camp_matched), sum(camp_unclear) FROM recon_committee").fetchall())
    for row in con.execute("SELECT * FROM ab_overall ORDER BY kind, amount DESC").fetchall():
        print(*row, sep="\t")


if __name__ == "__main__":
    main(sys.argv[1])
