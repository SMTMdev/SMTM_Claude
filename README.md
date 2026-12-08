# ActBlue Earmark Reconciliation, 2023–2024

A free public website that traces contributions made through ActBlue to candidates for
President, Senate and House in the 2023–2024 federal election cycle, and checks them against
what each candidate's campaign reported to the Federal Election Commission (FEC).

Every figure comes from official U.S. government records (the FEC and the IRS), and is checked
against a second official source before it is published. If the check fails, the site is not updated.

## What a visitor can do

- Search candidates by name, state or FEC ID, and filter by office, party, state, election year and result.
- Open a candidate to see a ledger: what ActBlue received for the campaign, refunded and forwarded,
  set beside what the campaign itself reported, with a month-by-month chart.
- See whether donors who gave more than $200 through ActBlue appear by name on the campaign's reports.
- Follow a link from every figure to the FEC record it came from.
- Download all figures as a CSV file.

## How the reconciliation works

ActBlue (FEC ID C00401224) reports every earmarked contribution twice: once when it receives
the money (Schedule A, line 11a(i), with a memo naming the recipient committee) and once when it
passes it on (Schedule B, line 23, naming the committee and the donor). The campaign then reports
receiving it, itemized by donor name (transaction type 15E, conduit ActBlue) when the donor's
total exceeds $200, and otherwise inside one unitemized total.

Campaigns code ActBlue money inconsistently: some name ActBlue as conduit, some leave the conduit
blank, and some record it as an ordinary contribution. So the campaign side is found by tracing
records: every itemized contribution is matched against ActBlue's own records for that committee
(same donor last name, first name, ZIP code and amount, dated within 5 days).

For each authorized committee of each candidate, the site runs these tests, using only money
forwarded during the period the campaign's reports cover:

1. **ActBlue's own books.** Received = forwarded + refunded ± a timing difference.
2. **Totals.** ActBlue's forwards cannot exceed all individual contributions the campaign reports.
   This uses only official totals. Failing it: *Not reconciled*.
3. **Detail.** ActBlue money not found by name must fit within the campaign's unitemized total plus
   anything itemized but missing from the FEC detail file. Failing only this: *Partly traced*.
4. **Donors over $200.** Donors whose earmarked gifts passed $200 should appear by name on the
   campaign's reports; the share found is shown.

Other results: *Campaign higher*, *Reports missing* (ActBlue forwarded money after the campaign's
last report), *No campaign reports*, and *Not verified*.

The full explanation, with limits and caveats, is on the site's **How it works** page.

### Why the original filings are parsed

The FEC's bulk individual-contributions file holds only part of ActBlue's line items. For example,
it has about 14,000 rows for ActBlue's final 2024 report, while the filing itself has 2.78 million
receipt lines. The forwarding entries on line 23 are not in any bulk file. The pipeline therefore
streams ActBlue's 14 original electronic filings (about 50 GB) from the FEC document server
and sums them line by line.

## Verification

| Check | Compared with | If it fails |
|---|---|---|
| Each ActBlue report: receipts (11a(i)), forwards (23), refunds (28a), returns (16), summed from the original filing | The FEC's own processed totals for that report (OpenFEC `/committee/C00401224/reports/`), to the cent | Build stops; nothing is published |
| The set of ActBlue reports parsed | ActBlue's current, amendment-resolved reports in OpenFEC | Build stops |
| Each campaign committee's itemized, unitemized and total receipts (FEC bulk summary) | OpenFEC `/totals/house-senate/` and `/totals/presidential/` (within $1) | That committee's campaign figures are withheld and marked *Not verified* |

Every check and its result is published on the site's Verification page and in `data/verification.json`.

## Data sources

- **FEC original electronic filings:** ActBlue's Form 3X reports, `https://docquery.fec.gov/dcdev/posted/{file_number}.fec`
- **FEC bulk data, 2024 cycle:** `cn24`, `ccl24`, `cm24`, `indiv24`, `committee_summary_2024.csv` from https://www.fec.gov/data/browse-data/?tab=bulk-data
- **OpenFEC API:** https://api.open.fec.gov/developers/
- **IRS Form 990 e-file data:** for ActBlue Charities (EIN 47-3739141) and ActBlue Civics
  (EIN 45-5097038), https://apps.irs.gov/pub/epostcard/990/xml/. These are shown for context only.
  Money given through these nonprofits cannot go to candidates, so it is not part of the reconciliation.

## Running it

```bash
pip install -r requirements.txt
```

```bash
export FEC_API_KEY=your-free-key   # from https://api.data.gov/signup/ ; DEMO_KEY works but is slow
```

```bash
./build.sh data site
```

```bash
python -m http.server -d site 8000
```

Then open http://localhost:8000. The build needs about 15 GB of free disk and takes 45–90 minutes,
mostly spent downloading ActBlue's filings. A filing that was already parsed completely is skipped
on the next run.

| Step | Script | Output |
|---|---|---|
| List ActBlue's current reports | `pipeline/list_filings.py` | `data/filings.txt` |
| Parse each original filing | `pipeline/parse_actblue_filing.py` | `data/parsed/*.parquet`, `*.totals.json` |
| Load FEC bulk files | `pipeline/load_fec_bulk.py` | `data/work.duckdb` |
| Reconcile | `pipeline/reconcile.py` | tables in `data/work.duckdb` |
| Verify | `pipeline/verify.py` | `data/verification.json` |
| Form 990 context | `pipeline/irs990.py` | `data/irs990.json` |
| Export the site data | `pipeline/export_site.py` | `site/data/*` |

## Hosting: free, and scales on demand

The website is static: HTML, CSS, JavaScript and JSON/CSV data files, with no server or
database. Any static host serves it. The included GitHub Actions workflow
(`.github/workflows/build.yml`) publishes to GitHub Pages:

- **On every push to `main`** it publishes the site and the verified data already committed in
  `site/data/`. This takes about a minute and needs no API key.
- **Weekly, and when run by hand** from the Actions tab, it first rebuilds every figure from
  official sources, so late amendments are picked up. If verification fails, nothing is published.

One-time setup:

1. In **Settings → Pages**, set **Source** to **GitHub Actions**.
2. In **Settings → Secrets and variables → Actions**, add `FEC_API_KEY` (needed by the rebuild).

GitHub Pages and Actions are free for public repositories. Pages serves through a global content
delivery network, so traffic spikes need no action. The same `site/` folder can also be hosted on
Cloudflare Pages, Netlify or any web server.

## Limits

- The site reports what filings say and where they disagree. It makes no finding of wrongdoing.
  A *Not reconciled* result is a flag for a closer look; late amendments are the most common cause.
- Joint fundraising committees, leadership PACs and party committees are not candidate committees and are not reconciled.
- Donor matching uses last name, first given name and ZIP code, so spelling and address changes cause some false misses.
- Memos in ActBlue's filings are limited to 100 characters, which cuts off the committee ID for a
  few long committee names. Those are matched by name, by the part of the ID that remains, or by a
  candidate ID in the memo, when exactly one committee fits. In the 2023–2024 data about $673,000 of
  receipts (out of $3.65 billion) stays unattributed and is listed on the Verification page. One
  entry, "Sylvester Turner Campaign ()" (65 gifts, $35,503), has no ID and may belong to a candidate.
- Campaign figures come from the FEC's detail file, which omits some small itemized entries. The
  amount missing is computed for each committee and allowed for in the detail test.

## License

GNU General Public License, version 2. See `LICENSE`.
