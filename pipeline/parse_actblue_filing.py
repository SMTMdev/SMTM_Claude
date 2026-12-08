"""Stream-parse one of ActBlue's original FEC electronic filings (.fec, Form 3X).

The file is read directly from the FEC's document server (docquery.fec.gov) and
never stored whole on disk. For every earmark-related line item it writes one
slim row to a Parquet file. It also writes a JSON file with control totals
(the sum of every line number), which verify.py compares against the FEC's own
processed report totals.

Row kinds written to Parquet:
  R  receipt:  a contribution ActBlue received, earmarked for a committee (Sch. A line 11a(i))
  F  forward:  an earmarked contribution ActBlue passed to a committee (Sch. B line 23)
  X  refund:   a contribution ActBlue refunded to the donor (Sch. B line 28a)
  C  returned: money a recipient committee sent back to ActBlue (Sch. A line 16)

Usage: python parse_actblue_filing.py FILE_NUMBER OUT_DIR
"""
import json
import re
import sys
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import requests

FS = b"\x1c"  # the FEC electronic format separates fields with ASCII 28
CMTE_RE = re.compile(rb"\((C\d{8})\)")
NOMINEE_RE = re.compile(
    rb"Earmark(?:ed)? for (?:([A-Z]{2}-(?:\d{1,2}|SEN|AL)) Democratic Nominee Fund|Democratic Nominee for ([A-Z]{2}-(?:\d{1,2}|SEN|AL)?))", re.I)
SCHEMA = pa.schema([
    ("kind", pa.string()), ("target", pa.string()), ("nominee_fund", pa.string()), ("target_name", pa.string()),
    ("date", pa.string()), ("amount", pa.float64()), ("last", pa.string()),
    ("first", pa.string()), ("zip5", pa.string()), ("state", pa.string()),
    ("tran_id", pa.string()), ("file_num", pa.int64()),
])
URL = "https://docquery.fec.gov/dcdev/posted/{}.fec"


def stream_lines(url, attempts=8):
    """Yield the lines of a remote file. A dropped connection resumes from the exact
    byte where it broke (HTTP Range), so no line is lost or read twice."""
    pos, buf, tries = 0, b"", 0
    while True:
        try:
            hdr = {"Range": f"bytes={pos}-"} if pos else {}
            with requests.get(url, headers=hdr, stream=True, timeout=(30, 300)) as r:
                if pos and r.status_code != 206:
                    raise IOError(f"server ignored the resume request (HTTP {r.status_code})")
                r.raise_for_status()
                for chunk in r.iter_content(1 << 22):
                    pos += len(chunk)
                    buf += chunk
                    *lines, buf = buf.split(b"\n")
                    yield from lines
            if buf:
                yield buf
            return
        except (requests.RequestException, IOError) as e:
            tries += 1
            if tries > attempts:
                raise
            print(f"connection problem at byte {pos}: {e}; resuming", file=sys.stderr)
            time.sleep(5 * tries)


def f(p, i):
    return p[i] if len(p) > i else b""


def main(file_num, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    line_totals = defaultdict(lambda: [0, Decimal(0)])   # every line, for control totals
    cols = {k: [] for k in SCHEMA.names}
    tmp_path = out_dir / f"{file_num}.parquet.partial"   # renamed only after a complete read
    writer = pq.ParquetWriter(tmp_path, SCHEMA, compression="zstd")
    header = {}
    unparsed_earmarks = 0
    memo_lines = defaultdict(int)

    def flush():
        if cols["kind"]:
            writer.write_table(pa.table(cols, schema=SCHEMA))
            for v in cols.values():
                v.clear()

    def add(kind, target, fund, p, last, first, zip5, state, target_name=None):
        cols["kind"].append(kind); cols["target"].append(target); cols["nominee_fund"].append(fund)
        cols["target_name"].append(target_name)
        cols["date"].append(f(p, 19).decode()); cols["amount"].append(float(f(p, 20) or 0))
        cols["last"].append(last); cols["first"].append(first); cols["zip5"].append(zip5)
        cols["state"].append(state); cols["tran_id"].append(f(p, 2).decode()); cols["file_num"].append(file_num)
        if len(cols["kind"]) >= 500_000:
            flush()

    for raw in stream_lines(URL.format(file_num)):
        p = raw.rstrip(b"\r").split(FS)
        form = p[0].strip(b'"')
        if form.startswith(b"F3X"):
            header = {"form": form.decode(), "coverage_from": f(p, 13).decode(),
                      "coverage_to": f(p, 14).decode(), "report_type": f(p, 9).decode()}
            continue
        if not (form.startswith(b"SA") or form.startswith(b"SB")):
            continue
        amt = f(p, 20)
        # Memo entries (memo code X) explain other entries and are not counted in report totals.
        if f(p, 42 if form.startswith(b"SA") else 41).upper() == b"X":
            memo_lines[form.decode()] += 1
            continue
        lt = line_totals[form.decode()]
        lt[0] += 1
        lt[1] += Decimal(amt.decode() or "0")
        if form.startswith(b"SA11"):
            memo = f(p, 43)
            if not memo.lower().startswith(b"earmark"):
                continue
            m = CMTE_RE.search(memo)
            n = None if m else NOMINEE_RE.search(memo)
            fund = (n.group(1) or n.group(2) or b"").decode().upper() if n else None
            name = None
            if not m and not n:
                unparsed_earmarks += 1   # memo cut off at 100 characters: keep the name for matching
                name = memo[memo.lower().find(b" for ") + 5:].decode(errors="replace").strip().upper()
            add("R", m.group(1).decode() if m else None, fund, p,
                f(p, 7).decode(errors="replace").upper(), f(p, 8).decode(errors="replace").upper(),
                f(p, 16)[:5].decode(), f(p, 15).decode(), name)
        elif form == b"SB23":
            memo = f(p, 42)
            if not (memo.lower().startswith(b"earmark of") or f(p, 22).lower().startswith(b"earmark")):
                continue
            target = f(p, 24).decode() or None
            if not target:
                m = CMTE_RE.search(memo)
                target = m.group(1).decode() if m else None
            donor = memo[len(b"earmark of "):].decode(errors="replace").upper() if memo.lower().startswith(b"earmark of ") else ""
            last, _, first = donor.partition(",")
            add("F", target, None, p, last.strip(), first.strip(), "", "")
        elif form.startswith(b"SB28"):
            memo = f(p, 42)
            m = CMTE_RE.search(memo)
            if m:
                add("X", m.group(1).decode(), None, p, f(p, 7).decode(errors="replace").upper(),
                    f(p, 8).decode(errors="replace").upper(), f(p, 16)[:5].decode(), f(p, 15).decode())
        elif form == b"SA16":
            target = f(p, 25).decode()
            if target:
                add("C", target, None, p, "", "", "", "")
    flush()
    writer.close()
    tmp_path.replace(out_dir / f"{file_num}.parquet")
    (out_dir / f"{file_num}.totals.json").write_text(json.dumps({
        "file_number": file_num, **header, "unparsed_earmarks": unparsed_earmarks,
        "memo_lines_skipped": dict(memo_lines),
        "lines": {k: {"count": c, "amount": str(a)} for k, (c, a) in sorted(line_totals.items())},
    }, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
