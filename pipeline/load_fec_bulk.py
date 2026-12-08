"""Load the FEC bulk files the reconciliation needs into a DuckDB database.

All files come from the FEC's official bulk-data site (www.fec.gov/data/browse-data/?tab=bulk-data):
  cn24     candidate master             (who is running for which office)
  ccl24    candidate-committee linkage  (which committees are each candidate's authorized committees)
  cm24     committee master             (committee names; used to match truncated memo names)
  committee_summary_2024.csv            (each committee's two-year totals, including itemized and
                                         unitemized individual contributions)
  indiv24  itemized individual contributions. Only contributions (transaction types 15 and 15E)
           received by candidates' authorized committees are kept. The 11 GB file is streamed out
           of the zip and never fully extracted.

Usage: python load_fec_bulk.py DATA_DIR
"""
import csv
import io
import subprocess
import sys
import zipfile
from pathlib import Path

import duckdb
import requests

CYCLE = "2024"
ACTBLUE = "C00401224"
BASE = "https://www.fec.gov/files/bulk-downloads"
FILES = {"cn": f"{CYCLE}/cn{CYCLE[2:]}.zip", "ccl": f"{CYCLE}/ccl{CYCLE[2:]}.zip",
         "cm": f"{CYCLE}/cm{CYCLE[2:]}.zip", "indiv": f"{CYCLE}/indiv{CYCLE[2:]}.zip",
         "committee_summary": f"{CYCLE}/committee_summary_{CYCLE}.csv"}
HEADERS = {
    "cn": "CAND_ID,CAND_NAME,CAND_PTY_AFFILIATION,CAND_ELECTION_YR,CAND_OFFICE_ST,CAND_OFFICE,CAND_OFFICE_DISTRICT,CAND_ICI,CAND_STATUS,CAND_PCC,CAND_ST1,CAND_ST2,CAND_CITY,CAND_ST,CAND_ZIP",
    "ccl": "CAND_ID,CAND_ELECTION_YR,FEC_ELECTION_YR,CMTE_ID,CMTE_TP,CMTE_DSGN,LINKAGE_ID",
    "cm": "CMTE_ID,CMTE_NM,TRES_NM,CMTE_ST1,CMTE_ST2,CMTE_CITY,CMTE_ST,CMTE_ZIP,CMTE_DSGN,CMTE_TP,CMTE_PTY_AFFILIATION,CMTE_FILING_FREQ,ORG_TP,CONNECTED_ORG_NM,CAND_ID",
    "indiv": "CMTE_ID,AMNDT_IND,RPT_TP,TRANSACTION_PGI,IMAGE_NUM,TRANSACTION_TP,ENTITY_TP,NAME,CITY,STATE,ZIP_CODE,EMPLOYER,OCCUPATION,TRANSACTION_DT,TRANSACTION_AMT,OTHER_ID,TRAN_ID,FILE_NUM,MEMO_CD,MEMO_TEXT,SUB_ID",
}


def download(rel, dest):
    if dest.exists():
        return dest
    with requests.get(f"{BASE}/{rel}", stream=True, timeout=600) as r:
        r.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in r.iter_content(1 << 22):
                fh.write(chunk)
    return dest


def pipe_file_to_csv(zip_path, header, out_csv, keep=None):
    """Copy a pipe-delimited member of an FEC zip to a CSV, optionally filtering rows."""
    member = next(n for n in zipfile.ZipFile(zip_path).namelist() if "/" not in n)
    cols = header.split(",")
    proc = subprocess.Popen(["unzip", "-p", str(zip_path), member], stdout=subprocess.PIPE, bufsize=1 << 22)
    with open(out_csv, "w", newline="") as out:
        w = csv.writer(out)
        w.writerow(cols)
        for raw in proc.stdout:
            if keep and not keep(raw):
                continue
            p = raw.rstrip(b"\r\n").decode("utf-8", "replace").split("|")
            w.writerow((p + [""] * len(cols))[: len(cols)])
    if proc.wait() != 0:
        raise SystemExit(f"unzip failed for {zip_path}")


def campaign_receipt_filter(cmte_ids):
    ids = {c.encode() for c in cmte_ids}

    def keep(raw):
        p = raw.split(b"|", 6)            # only the first fields are needed for the test
        return len(p) > 6 and p[0] in ids and p[5] in (b"15", b"15E")
    return keep


def main(data_dir):
    data = Path(data_dir)
    raw = data / "raw"; raw.mkdir(parents=True, exist_ok=True)
    stage = data / "stage"; stage.mkdir(exist_ok=True)
    for key, rel in FILES.items():
        download(rel, raw / Path(rel).name)
    for key in ("cn", "ccl", "cm"):
        pipe_file_to_csv(raw / Path(FILES[key]).name, HEADERS[key], stage / f"{key}.csv")
    con = duckdb.connect(str(data / "work.duckdb"))
    for key in ("cn", "ccl", "cm"):
        con.execute(f"CREATE OR REPLACE TABLE {key} AS SELECT * FROM read_csv('{stage / (key + '.csv')}', all_varchar=true)")
    authorized = [r[0] for r in con.execute(
        "SELECT DISTINCT CMTE_ID FROM ccl WHERE CMTE_DSGN IN ('P', 'A') AND CMTE_TP IN ('H', 'S', 'P')").fetchall()]
    pipe_file_to_csv(raw / Path(FILES["indiv"]).name, HEADERS["indiv"], stage / "campaign_receipts.csv",
                     keep=campaign_receipt_filter(authorized))
    con.execute(f"""CREATE OR REPLACE TABLE committee_summary AS
        SELECT * FROM read_csv('{raw / 'committee_summary_2024.csv'}', all_varchar=true)""")
    # Memo entries (memo code X) are not counted in report totals, so they are left out.
    con.execute(f"""CREATE OR REPLACE TABLE campaign_receipts AS
        SELECT CMTE_ID, TRANSACTION_TP AS tran_type, nullif(trim(OTHER_ID), '') AS conduit_id,
               upper(trim(split_part(NAME, ',', 1))) AS last,
               split_part(upper(trim(split_part(NAME, ',', 2))), ' ', 1) AS first1,
               left(ZIP_CODE, 5) AS zip5, STATE,
               TRY_STRPTIME(nullif(TRANSACTION_DT, ''), '%m%d%Y')::DATE AS dt,
               TRY_CAST(TRANSACTION_AMT AS DECIMAL(14,2)) AS amount, IMAGE_NUM, FILE_NUM, SUB_ID
        FROM read_csv('{stage / 'campaign_receipts.csv'}', all_varchar=true)
        WHERE coalesce(MEMO_CD, '') <> 'X'""")
    for t in ("cn", "ccl", "cm", "committee_summary", "campaign_receipts"):
        print(t, con.execute(f"SELECT count(*) FROM {t}").fetchone()[0])


if __name__ == "__main__":
    main(sys.argv[1])
