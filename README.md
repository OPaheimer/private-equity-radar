[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/opaheimer/private-equity-radar?utm_source=readme&utm_medium=badge)
# Private Equity Radar

A local-first Lightflow workflow that automatically downloads WhoisDS's publicly linked daily domains-only ZIP, screens newly registered `.com` names across website-heavy local trades, enriches matches with RDAP/site status and free public-news discovery, assigns an explainable 1–10 heuristic score, pauses for review, then writes dated CSV/JSON snapshots and cumulative history.

This is a signal screen, not proof of a PE transaction or investment advice. Whois privacy, missing RDAP records, imperfect name matching, and incomplete news coverage create false negatives and false positives. People/LinkedIn attribution remains manual. No outreach is performed.

## Data input

The workflow fetches the newest daily domains-only list from the public [WhoisDS page](https://www.whoisds.com/newly-registered-domains) automatically and saves it under `input/`; no account or subscription credentials are used. The source list contains domains only, not registrant WHOIS data. It is a monitored snapshot, so the newest date available on the page may lag the current date. `.com` lookups use Verisign's [authoritative RDAP service](https://www.verisign.com/news-insights/registration-data-access-protocol/help/) listed by IANA; transient rate limits are retried.

The trade scope follows public U.S. Google Maps listing statistics from [67Leads](https://67leads.com/tools/small-business-website-statistics), refreshed 16 Dec 2026 (free/no account; directional, not a census). Its listed-website shares include law 95.6%, physical therapy 95.3%, veterinary 94.7%, med spa 94.6%, real estate 92.9%, dental 91.8%, remodeling 91.1%, chiropractic 90.9%, fitness 90.0%, moving 88.7%, fencing 88.4%, garage doors 87.2%, pool services 86.2%, insurance 85.8%, pest control 85.6%, roofing 83.5%, flooring 82.0%, concrete 81.4%, plumbing 78.8%, painting 77.4%, accounting 77.2%, landscaping/cleaning 76.9%, HVAC 75.3%, insulation 75.2%, junk removal 74.2%, electrical 73.5%, tree service 67.3%, and auto repair 66.3%. Website coverage only reflects a non-empty listing field; it is not a deal signal. Names with explicit consolidation terms are prioritized first, followed by sectors with higher measured website prevalence; names without a roll-up term remain lower-confidence candidates.

## Free corroborating evidence

The workflow queries public Google News RSS for each candidate and looks for recent acquisition/merger/investment coverage (90-day lookback by default). It records headlines, publisher, date, and link. Results are discovery leads, not proof: click through and verify against the original company, buyer/sponsor, or press-release source before treating a deal as confirmed. No paid news or company-data service is used. Transient rate limits are retried with backoff and any remaining lookup errors are reported separately from zero results; no coverage does not mean no acquisition activity.

The 1–10 rating is an explainable heuristic, not a calibrated probability: 1 baseline point for a tracked trade-name match; +1 for an explicit consolidation term; +1 for multiple consolidation terms; +1 if RDAP confirms registration within 30 days of the feed date; +1 responding site; +2 candidate-name-matched acquisition-language news; +1 for at least two distinct publishers; +1 for three or more matching stories; +1 if the name matches multiple tracked trades. Levels: weak 1–3, moderate 4–6, strong 7–10. Missing RDAP/news is neutral, not negative. Each row includes a short reason for every score point.

## Run

From this directory:

```sh
export LIGHTFLOW_REPO="/path/to/google/lightflow"
export PYTHONPATH="$LIGHTFLOW_REPO${PYTHONPATH:+:$PYTHONPATH}"
python3 -m lightflow dry_run --lightflow=lightflow.yaml
python3 -m lightflow start --lightflow=lightflow.yaml --log_id=radar_latest
```

The workflow is capped at 25 candidates per run by default; pass `--payload='{"max_candidates":25}'` to `start` to set the cap. Enrichment checks candidate RDAP registration date/registrar and whether its website responds; missing values are not negative evidence.

Lightflow pauses at `review_report`. Review the ranked candidates and resume only after your review:

```sh
python3 -m lightflow resume --log_id=radar_latest --stage=review_report --resolution=APPROVE --payload='{"reviewed":true,"review_note":"Reviewed; entity matches remain provisional."}'
```

Reports are written to `output/radar-YYYY-MM-DD.csv`, `.json`, and an idempotent cumulative `output/radar-history.csv` keyed by source date and domain. Review before external use. A run using the same date overwrites that date's report and upserts the corresponding history row.

The default candidate cap is 25 for both RDAP/site checks and news searches. Raise it with `--payload='{"max_candidates":100}'` only when a broader, slower scan is wanted; Google News RSS coverage is incomplete, and results still require source verification. Homepage checks read at most the first 32 KiB to flag obvious parking/“coming soon” placeholders; HTTP error responses do not earn the responding-site point.

## What the removed SEC step did

The previous version searched SEC EDGAR Form D filings for fund/LLC names resembling each candidate, as a possible clue to capital raised, filing date, and named people. Name matches were not identity proof and could be false. That query and its score/report fields are removed; no SEC requests are made.

The closest free/public corroboration is an acquisition announcement, official company/buyer/sponsor page, or reputable trade/business press release. The workflow uses Google News RSS only to discover those stories; a reviewer must verify the original source. This can corroborate announced acquisitions or PE backing, but it does not reproduce Form D's fundraising amount/date or reliably reveal a private capital raise. State business registries may show a new LLC, but they are fragmented and formation alone is not funding evidence, so they are not scored. Founder/management PE-background research remains manual.

## Tests

```sh
python3 -m unittest -v test_actions.py
PYTHONPATH="${LIGHTFLOW_REPO:-/path/to/google/lightflow}${PYTHONPATH:+:$PYTHONPATH}" python3 -m lightflow dry_run --lightflow=lightflow.yaml
```
