"""Context data from IRS Form 990 for ActBlue's nonprofit affiliates.

ActBlue's federal political committee files with the FEC, not the IRS. ActBlue
Charities (501(c)(3)) and ActBlue Civics (501(c)(4)) file Form 990. Money that
flows through them cannot legally be contributed to candidates, so these
figures appear only as context and play no part in the candidate reconciliation.

Source: IRS Tax Exempt Organization Search (TEOS) e-file data, apps.irs.gov.
Only the one XML return is read from each multi-gigabyte batch zip, using HTTP
range requests.
"""
import csv
import io
import json
import sys
import zipfile

import zipfile_deflate64  # noqa: F401  (adds Deflate64, which the IRS zips use)
import xml.etree.ElementTree as ET

import requests

BASE = "https://apps.irs.gov/pub/epostcard/990/xml"
ENTITIES = {"473739141": "ActBlue Charities Inc", "455097038": "ActBlue Civics Inc"}
TAX_PERIODS = {"202312", "202412"}           # tax years 2023 and 2024 = the 2023-2024 cycle
FIELDS = {
    "total_revenue": "CYTotalRevenueAmt",
    "contributions_and_grants_received": "CYContributionsGrantsAmt",
    "grants_paid": "CYGrantsAndSimilarPaidAmt",
    "total_expenses": "CYTotalExpensesAmt",
    "net_assets_end_of_year": "NetAssetsOrFundBalancesEOYAmt",
}


class RangeFile(io.RawIOBase):
    """A read-only, seekable file over HTTP, so zipfile can read one member."""
    def __init__(self, url):
        self.url, self.pos, self.s = url, 0, requests.Session()
        self.size = int(self.s.head(url, allow_redirects=True).headers["Content-Length"])
    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos
    def seek(self, off, whence=0):
        self.pos = {0: off, 1: self.pos + off, 2: self.size + off}[whence]
        return self.pos
    def readinto(self, b):
        if self.pos >= self.size:
            return 0
        end = min(self.pos + len(b), self.size) - 1
        r = self.s.get(self.url, headers={"Range": f"bytes={self.pos}-{end}"}, timeout=120)
        r.raise_for_status()
        n = len(r.content); b[:n] = r.content; self.pos += n
        return n


def find_returns():
    out = []
    for year in (2023, 2024, 2025, 2026):
        r = requests.get(f"{BASE}/{year}/index_{year}.csv", timeout=300)
        if r.status_code != 200:
            continue
        for row in csv.DictReader(io.StringIO(r.text)):
            if row["EIN"] in ENTITIES and row["TAX_PERIOD"] in TAX_PERIODS and row["RETURN_TYPE"].startswith("990"):
                out.append({**row, "index_year": year})
    # keep the latest submission for each organization and tax period
    best = {}
    for r in out:
        k = (r["EIN"], r["TAX_PERIOD"])
        if k not in best or r["OBJECT_ID"] > best[k]["OBJECT_ID"]:
            best[k] = r
    return list(best.values())


def read_return(row):
    batch = row.get("XML_BATCH_ID")
    if not batch:
        return None
    url = f"{BASE}/{row['index_year']}/{batch}.zip"
    zf = zipfile.ZipFile(io.BufferedReader(RangeFile(url), buffer_size=1 << 20))
    name = next(n for n in zf.namelist() if n.endswith(f"{row['OBJECT_ID']}_public.xml"))
    root = ET.fromstring(zf.read(name))
    vals = {}
    for key, tag in FIELDS.items():
        el = next((e for e in root.iter() if e.tag.split("}")[-1] == tag), None)
        vals[key] = float(el.text) if el is not None and el.text else None
    return {"ein": row["EIN"], "organization": ENTITIES[row["EIN"]], "tax_period": row["TAX_PERIOD"],
            "return_type": row["RETURN_TYPE"], "object_id": row["OBJECT_ID"], "source_zip": url,
            "source_member": name, **vals}


def main(out_path):
    results = [r for r in (read_return(x) for x in find_returns()) if r]
    results.sort(key=lambda r: (r["organization"], r["tax_period"]))
    json.dump(results, open(out_path, "w"), indent=1)
    print(json.dumps(results, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
