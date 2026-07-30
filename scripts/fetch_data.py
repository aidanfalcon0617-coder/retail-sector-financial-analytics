"""
fetch_data.py

Pulls raw "company facts" JSON from the SEC EDGAR XBRL API for a fixed list of
retail companies and caches each response locally so the script can be re-run
without re-hitting the API.

SEC fair-access requirements:
  - A descriptive User-Agent header identifying the requester is required on
    every request (see https://www.sec.gov/os/webmaster-faq#developers).
  - Requests are rate-limited on the client side to stay comfortably under
    SEC's guidance of no more than ~10 requests/second.

Usage:
    python fetch_data.py
    python fetch_data.py --force        # re-download even if cached
    python fetch_data.py --ticker WMT   # fetch a single company only
"""

import argparse
import json
import sys
import time
from pathlib import Path

import requests

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

# Update this to your own name/email per SEC's fair-access policy before
# running this script for real. SEC will block/throttle generic or missing
# User-Agent strings.
USER_AGENT = "Aidan Falcon, student project, aidanfalcon0617@gmail.com"

# Client-side rate limit. SEC asks for <=10 req/sec; we stay well under that
# to leave margin and avoid tripping any burst-based throttling.
REQUESTS_PER_SECOND = 5
SLEEP_BETWEEN_REQUESTS = 1.0 / REQUESTS_PER_SECOND

BASE_URL = "https://data.sec.gov/api/xbrl/companyfacts/{cik}.json"

RAW_DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"

# Company universe: retail sector, 10 companies.
# CIKs are zero-padded to 10 digits, matching EDGAR's CIK########## format.
COMPANIES = [
    {"ticker": "WMT",  "company_name": "Walmart Inc.",             "cik": "0000104169"},
    {"ticker": "COST", "company_name": "Costco Wholesale Corp",    "cik": "0000909832"},
    {"ticker": "TGT",  "company_name": "Target Corp",              "cik": "0000027419"},
    {"ticker": "KR",   "company_name": "Kroger Co",                "cik": "0000056873"},
    {"ticker": "BBY",  "company_name": "Best Buy Co Inc",          "cik": "0000764478"},
    {"ticker": "DG",   "company_name": "Dollar General Corp",      "cik": "0000029534"},
    {"ticker": "TJX",  "company_name": "TJX Companies Inc",        "cik": "0000109198"},
    {"ticker": "ROST", "company_name": "Ross Stores Inc",          "cik": "0000745732"},
    {"ticker": "M",    "company_name": "Macy's, Inc.",             "cik": "0000794367"},
    {"ticker": "DDS",  "company_name": "Dillard's, Inc.",          "cik": "0000028917"},
]


def fetch_company_facts(cik: str, session: requests.Session) -> dict:
    """Fetch the raw company facts JSON for a single CIK from EDGAR."""
    url = BASE_URL.format(cik=f"CIK{cik}")
    response = session.get(url, timeout=30)
    response.raise_for_status()
    return response.json()


def cache_path_for(ticker: str) -> Path:
    return RAW_DATA_DIR / f"{ticker}_companyfacts.json"


def main():
    parser = argparse.ArgumentParser(description="Fetch and cache SEC EDGAR company facts.")
    parser.add_argument("--force", action="store_true", help="Re-download even if a cached file exists.")
    parser.add_argument("--ticker", type=str, default=None, help="Fetch only this ticker (e.g. WMT).")
    args = parser.parse_args()

    RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)

    companies = COMPANIES
    if args.ticker:
        companies = [c for c in COMPANIES if c["ticker"].upper() == args.ticker.upper()]
        if not companies:
            print(f"Ticker '{args.ticker}' not found in COMPANIES list.", file=sys.stderr)
            sys.exit(1)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    fetched, skipped, failed = 0, 0, 0

    for company in companies:
        ticker = company["ticker"]
        cik = company["cik"]
        out_path = cache_path_for(ticker)

        if out_path.exists() and not args.force:
            print(f"[skip]  {ticker}: cached at {out_path}")
            skipped += 1
            continue

        print(f"[fetch] {ticker} (CIK {cik}) ...", end=" ", flush=True)
        try:
            data = fetch_company_facts(cik, session)
        except requests.exceptions.HTTPError as e:
            print(f"FAILED ({e})")
            failed += 1
            continue
        except requests.exceptions.RequestException as e:
            print(f"FAILED ({e})")
            failed += 1
            continue

        with open(out_path, "w") as f:
            json.dump(data, f)

        print(f"saved ({out_path.stat().st_size / 1024:.0f} KB)")
        fetched += 1

        # Client-side rate limiting between requests.
        time.sleep(SLEEP_BETWEEN_REQUESTS)

    print(f"\nDone. fetched={fetched} skipped={skipped} failed={failed}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
