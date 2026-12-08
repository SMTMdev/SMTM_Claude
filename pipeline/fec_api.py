"""Minimal OpenFEC API client (https://api.open.fec.gov/developers/).

Reads the key from the FEC_API_KEY environment variable (free from https://api.data.gov/signup/).
Falls back to DEMO_KEY, which works but is heavily rate-limited.
"""
import os
import time

import requests

API = "https://api.open.fec.gov/v1"
ACTBLUE = "C00401224"
CYCLE = 2024
_s = requests.Session()


def get(path, **params):
    key = os.environ.get("FEC_API_KEY") or "DEMO_KEY"
    for attempt in range(6):
        r = _s.get(f"{API}{path}", params=params, headers={"X-Api-Key": key}, timeout=120)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(min(60, 5 * 2 ** attempt))
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()


def actblue_reports():
    """ActBlue's most recent (amendment-resolved) Form 3X reports for the two-year cycle."""
    d = get(f"/committee/{ACTBLUE}/reports/", cycle=CYCLE, per_page=100)
    return [r for r in d["results"] if r.get("most_recent")]


def committee_totals(cmte_id):
    d = get(f"/committee/{cmte_id}/totals/", cycle=CYCLE, per_page=5)
    return next((r for r in d["results"] if r.get("cycle") == CYCLE), None)


def all_candidate_committee_totals():
    """Two-year totals for every House, Senate and presidential committee (about 40 API calls)."""
    out = {}
    for kind in ("house-senate", "presidential"):
        page = 1
        while True:
            # a unique sort key keeps page-number paging from skipping or repeating rows
            d = get(f"/totals/{kind}/", cycle=CYCLE, per_page=100, page=page, sort="committee_id")
            for r in d["results"]:
                out[r["committee_id"]] = r
            if page >= d["pagination"]["pages"]:
                break
            page += 1
    return out
