"""
clean_data.py

Parses cached SEC EDGAR "company facts" JSON (produced by fetch_data.py) into
the flat financial_statements schema used by build_db.py, applying the data
cleaning rules from the project spec:

  1. Tag fallback: some companies report a concept under a different XBRL tag
     than others (e.g. Revenues vs. RevenueFromContractWithCustomer...). For
     each field we try a list of tags, in order, and use the first tag that
     has any usable data for that company.

  2. Restatements: if the same period_end_date appears more than once (e.g.
     a prior-year figure repeated in a later 10-K, sometimes revised), we
     keep the value from the most recently *filed* document and log the
     discrepancy if the value actually changed.

  3. Missing concepts: if a company has no data at all for a field (no tag
     in the fallback list ever appears), the field is left NULL for every
     period for that company -- nothing is fabricated or interpolated.

  4. Q4 derivation: EDGAR's XBRL data does not usually include a directly
     tagged Q4 flow figure (10-Ks report the full fiscal year, not Q4 alone).
     For flow items (revenue, cost of revenue, net income, operating income)
     we derive Q4 = FY - (Q1 + Q2 + Q3) when all four values are available,
     and log every derivation so it's fully auditable. For point-in-time
     items (assets, liabilities, equity), Q4's value is just the fiscal
     year-end balance, since Q4 ends on the same date as the fiscal year.

Outputs (all under data/processed/):
  - companies.csv
  - financial_statements.csv
  - filings_metadata.csv
  - data_quality_log.csv   (not part of the DB -- a human-readable audit
                             trail of every fallback, restatement, and
                             derivation decision made by this script)

Usage:
    python clean_data.py
"""

import csv
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"
PROCESSED_DATA_DIR = PROJECT_ROOT / "data" / "processed"

# Must match the COMPANIES list in fetch_data.py.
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
SECTOR = "Retail"

# field_name -> ordered list of XBRL tags to try, first match wins (per company)
CONCEPT_TAGS = {
    "revenue": [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
    ],
    "cost_of_revenue": [
        "CostOfRevenue",
        "CostOfGoodsAndServicesSold",
        "CostOfGoodsSold",
        "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization",
    ],
    "net_income": [
        "NetIncomeLoss",
    ],
    "total_assets": [
        "Assets",
    ],
    "total_liabilities": [
        "Liabilities",
    ],
    "stockholders_equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "operating_income": [
        "OperatingIncomeLoss",
    ],
}

FLOW_FIELDS = {"revenue", "cost_of_revenue", "net_income", "operating_income"}
POINT_FIELDS = {"total_assets", "total_liabilities", "stockholders_equity"}

ANNUAL_FORMS = {"10-K", "10-K/A"}
QUARTERLY_FORMS = {"10-Q", "10-Q/A"}
QUARTERLY_PERIODS = {"Q1", "Q2", "Q3"}

# Accumulates human-readable audit rows across the whole run.
QUALITY_LOG = []


def log_event(ticker, field, issue_type, period_end_date, details):
    QUALITY_LOG.append(
        {
            "ticker": ticker,
            "field": field,
            "issue_type": issue_type,
            "period_end_date": period_end_date or "",
            "details": details,
        }
    )


# --------------------------------------------------------------------------
# Loading raw data
# --------------------------------------------------------------------------

def load_companyfacts(ticker: str) -> dict | None:
    path = RAW_DATA_DIR / f"{ticker}_companyfacts.json"
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def get_tag_facts(cf_json: dict, tag: str) -> list:
    """Return the list of USD fact entries for a given us-gaap tag, or []."""
    try:
        return cf_json["facts"]["us-gaap"][tag]["units"]["USD"]
    except KeyError:
        return []


def collect_tag_facts(cf_json: dict, tags: list, ticker: str, field: str) -> list:
    """Gather facts for a field across its whole fallback tag list, filling
    gaps in the highest-priority tag from lower-priority ones on a
    per-period basis.

    Companies frequently change which XBRL tag they report a concept under
    partway through their filing history -- most commonly around the 2018
    ASC 606 revenue-recognition transition, where many switched from
    "Revenues" or "SalesRevenueNet" to
    "RevenueFromContractWithCustomerExcludingAssessedTax". Stopping at the
    first tag with *any* data (an earlier version of this function) would
    silently truncate that company's history at whatever year it switched
    tags. But a company can also tag *two different concepts* under two of
    these names for the *same* period -- e.g. Walmart tags both "Revenues"
    (its headline total) and the narrower ASC 606
    "RevenueFromContractWithCustomerExcludingAssessedTax" for the same
    fiscal year -- so blindly merging every tag's facts risks mixing two
    different numbers for one period.

    The fix: for each period end date, use facts only from the
    highest-priority tag that reports anything for that date; a
    lower-priority tag only fills in dates the higher-priority tag never
    covers at all.
    """
    per_tag_facts = {tag: get_tag_facts(cf_json, tag) for tag in tags}
    used_tags = [tag for tag in tags if per_tag_facts[tag]]
    if not used_tags:
        log_event(ticker, field, "missing_concept", None,
                   f"No data found under any of {tags}; field left NULL for all periods.")
        return []

    covered_ends = set()
    merged = []
    fallback_tags_used = []
    for tag in tags:
        facts = per_tag_facts[tag]
        if not facts:
            continue
        new_facts = [f for f in facts if f.get("end") not in covered_ends]
        if new_facts and tag != tags[0]:
            fallback_tags_used.append(tag)
        merged.extend(new_facts)
        covered_ends |= {f.get("end") for f in facts}

    if fallback_tags_used:
        log_event(
            ticker, field, "tag_fallback", None,
            f"Primary tag '{tags[0]}' didn't cover every period; filled gaps "
            f"from {fallback_tags_used} (period-by-period, only for dates "
            f"the higher-priority tag never reports).",
        )
    return merged


def fact_duration_days(fact: dict) -> int | None:
    """Length of the fact's reporting period in days, or None if start/end
    are missing or malformed."""
    start, end = fact.get("start"), fact.get("end")
    if not start or not end:
        return None
    try:
        return (date.fromisoformat(end) - date.fromisoformat(start)).days
    except ValueError:
        return None


# XBRL filings occasionally carry stray facts (footnote tables, divested-
# segment disclosures, etc.) that are mistakenly tagged with fp='FY' or a
# quarterly fp despite spanning a much shorter period than an actual annual
# or quarterly duration. Sanity-checking the duration -- not just form/fp --
# keeps these from silently overwriting the real value for that period.
# This only applies to flow fields: point-in-time balance-sheet facts
# (Assets, Liabilities, StockholdersEquity) are XBRL "instant" concepts with
# no 'start' date at all, so they're exempt from the duration check.
ANNUAL_DURATION_DAYS = (330, 400)
QUARTERLY_DURATION_DAYS = (70, 100)


def is_annual_fact(fact: dict, is_point_in_time: bool = False) -> bool:
    if fact.get("form") not in ANNUAL_FORMS or fact.get("fp") != "FY":
        return False
    if is_point_in_time:
        return True
    duration = fact_duration_days(fact)
    return duration is not None and ANNUAL_DURATION_DAYS[0] <= duration <= ANNUAL_DURATION_DAYS[1]


def is_quarterly_fact(fact: dict, is_point_in_time: bool = False) -> bool:
    if fact.get("form") not in QUARTERLY_FORMS or fact.get("fp") not in QUARTERLY_PERIODS:
        return False
    if is_point_in_time:
        return True
    duration = fact_duration_days(fact)
    return duration is not None and QUARTERLY_DURATION_DAYS[0] <= duration <= QUARTERLY_DURATION_DAYS[1]


def dedupe_by_end_date(facts: list, ticker: str, field: str) -> dict:
    """Collapse facts to one-per-period_end_date.

    The same period_end_date is frequently reported more than once: first as
    a filing's own current-period figure, then again as a prior-year
    comparative embedded in one or more later filings. Those two concerns
    need different tie-breaks:

      - The *value* should come from the most recently filed occurrence, so
        a true restatement is picked up.
      - The fy/fp label should come from the *earliest* filed occurrence,
        since that's the filing in which this period was originally the
        primary reported period -- its dei:DocumentFiscalYearFocus /
        DocumentFiscalPeriodFocus is the company's own authoritative label
        for this period. A later filing's comparative table carries *that
        filing's* fy/fp, not this period's, and blindly trusting the latest
        filer here corrupts fiscal_year grouping (skipped or duplicated
        fiscal years across companies).
    """
    groups = defaultdict(list)
    for fact in facts:
        end = fact.get("end")
        val = fact.get("val")
        if end is None or val is None or not fact.get("filed"):
            continue
        groups[end].append(fact)

    by_end = {}
    for end, group in groups.items():
        group.sort(key=lambda f: f["filed"])
        earliest, latest = group[0], group[-1]

        distinct_vals = {f["val"] for f in group}
        if len(distinct_vals) > 1:
            log_event(
                ticker, field, "restatement", end,
                f"Value changed across filings: {earliest['val']} "
                f"(filed {earliest['filed']}) -> {latest['val']} "
                f"(filed {latest['filed']}). Keeping the later filing's value.",
            )

        by_end[end] = {**latest, "fy": earliest.get("fy"), "fp": earliest.get("fp")}
    return by_end


# --------------------------------------------------------------------------
# Building the financial_statements records
# --------------------------------------------------------------------------

def blank_record(cik, fiscal_year, fiscal_period):
    return {
        "cik": cik,
        "fiscal_year": fiscal_year,
        "fiscal_period": fiscal_period,
        "period_end_date": None,
        "revenue": None,
        "cost_of_revenue": None,
        "gross_profit": None,
        "net_income": None,
        "total_assets": None,
        "total_liabilities": None,
        "stockholders_equity": None,
        "operating_income": None,
        "filing_date": None,
    }


def build_records_for_company(cf_json: dict, ticker: str, cik: str) -> dict:
    """Returns dict keyed by (fiscal_year, fiscal_period) -> record dict."""
    records = {}

    def get_or_create(fy, fp):
        key = (fy, fp)
        if key not in records:
            records[key] = blank_record(cik, fy, fp)
        return records[key]

    def get_or_create_for_period(field, fy, fp, end):
        """Resolve (fy, fp) to a record, guarding against a raw fy label
        that's already claimed by a *different* real period.

        This happens when a tag's very first XBRL appearance bundles
        several historical years of comparatives into one filing and
        whoever tagged it left every comparative period pointing at that
        filing's own dei:DocumentFiscalYearFocus, rather than each period's
        own. Unlike the cross-filing case dedupe_by_end_date() handles
        (where an earlier, correctly-labeled filing exists to prefer),
        there's no earlier occurrence to fall back on here -- the tag never
        appeared before. Silently reusing the key would let one period's
        values overwrite another's; a provisional per-period key keeps them
        apart. normalize_fiscal_years() relabels fiscal_year from
        period_end_date afterward regardless, so the provisional key's
        exact value doesn't matter.
        """
        existing = records.get((fy, fp))
        if existing is not None and existing.get("period_end_date") not in (None, end):
            log_event(
                ticker, field, "fy_label_collision", end,
                f"Raw fy={fy} fp={fp} collides with an existing record for "
                f"period ending {existing.get('period_end_date')} (same raw "
                f"fy/fp label, different real period ending {end}); using a "
                f"provisional per-period key instead.",
            )
            return get_or_create(f"raw:{end}", fp)
        return get_or_create(fy, fp)

    for field, tags in CONCEPT_TAGS.items():
        facts = collect_tag_facts(cf_json, tags, ticker, field)
        if not facts:
            continue

        is_point_in_time = field in POINT_FIELDS
        annual_facts = [f for f in facts if is_annual_fact(f, is_point_in_time)]
        quarterly_facts = [f for f in facts if is_quarterly_fact(f, is_point_in_time)]

        annual_by_end = dedupe_by_end_date(annual_facts, ticker, field)
        for end, fact in annual_by_end.items():
            fy = fact.get("fy")
            if fy is None:
                continue
            rec = get_or_create_for_period(field, fy, "FY", end)
            rec[field] = fact.get("val")
            rec["period_end_date"] = end
            filed = fact.get("filed")
            if filed and (rec["filing_date"] is None or filed > rec["filing_date"]):
                rec["filing_date"] = filed

        quarterly_by_end = dedupe_by_end_date(quarterly_facts, ticker, field)
        for end, fact in quarterly_by_end.items():
            fy = fact.get("fy")
            fp = fact.get("fp")
            if fy is None or fp is None:
                continue
            rec = get_or_create_for_period(field, fy, fp, end)
            rec[field] = fact.get("val")
            rec["period_end_date"] = end
            filed = fact.get("filed")
            if filed and (rec["filing_date"] is None or filed > rec["filing_date"]):
                rec["filing_date"] = filed

    derive_q4(records, ticker)
    compute_gross_profit(records)
    derive_total_liabilities(records, ticker)
    return normalize_fiscal_years(records, ticker)


def normalize_fiscal_years(records: dict, ticker: str) -> dict:
    """Replace each company's self-reported fiscal_year label with one
    derived purely from period_end_date, so the same real-world period gets
    the same fiscal_year across every company.

    Companies label fiscal years inconsistently in their own XBRL: some
    (e.g. Walmart) label a fiscal year by the calendar year it *ends* in;
    others (e.g. Dollar General) label by the year it mostly falls in /
    starts in. Left alone, "fiscal_year 2025" refers to different real
    12-month windows depending on the company, which silently breaks any
    cross-company comparison (revenue growth ranking, leverage snapshots by
    period). Redefining fiscal_year here as a function of period_end_date
    and this company's typical fiscal year-end month makes it consistent
    and deterministic -- at the cost of occasionally reading one year off
    from the number a given company quotes in its own press releases.

    Rule:
      - FY and Q4 rows *are* a fiscal year-end point by definition, so their
        normalized_year is simply the calendar year of their own
        period_end_date. (Retailers commonly use a 52/53-week fiscal
        calendar, so the exact end date can wobble a few days year to year
        -- e.g. Costco's floats between Aug 28 and Sep 3 -- but whichever
        calendar year it lands in that year *is* the fiscal year.)
      - Q1-Q3 aren't a year-end themselves, so they're projected forward
        using this company's typical fiscal year-end month M: a quarter
        ending after month M is still in the same calendar year the fiscal
        year *started* in, so it belongs to the fiscal year that closes out
        the *following* calendar year; ending at or before M means that
        closing year has already arrived. This holds whether M is early in
        the year (Jan, most of this list) or mid-year (Aug, Costco),
        including the calendar-year wraparound for Costco's Q2/Q3.
    """
    end_months = [
        date.fromisoformat(rec["period_end_date"]).month
        for (_, fp), rec in records.items()
        if fp == "FY" and rec.get("period_end_date")
    ]
    if not end_months:
        return records
    typical_end_month = max(set(end_months), key=end_months.count)

    merge_fields = [f for f in blank_record(None, None, None) if f not in ("cik", "fiscal_year", "fiscal_period")]

    normalized = {}
    for (fy_raw, fp), rec in records.items():
        end = rec.get("period_end_date")
        if end is None:
            continue
        end_date = date.fromisoformat(end)
        if fp in ("FY", "Q4"):
            normalized_year = end_date.year
        else:
            normalized_year = end_date.year + (1 if end_date.month > typical_end_month else 0)

        rec["fiscal_year"] = normalized_year
        key = (normalized_year, fp)
        existing = normalized.get(key)
        if existing is None:
            normalized[key] = rec
            continue

        # Two records normalized onto the same (fiscal_year, fiscal_period).
        # Different fields can end up in different records after upstream
        # fy-label-collision handling (get_or_create_for_period() gives each
        # colliding raw period its own record so no field silently
        # overwrites another's), so merge field-by-field here rather than
        # keeping one record and discarding the other's data outright.
        newer, older = (rec, existing) if end >= existing["period_end_date"] else (existing, rec)
        if end != existing["period_end_date"]:
            log_event(
                ticker, "fiscal_year", "normalization_collision",
                end, f"Raw fiscal year {fy_raw} {fp} normalized to {normalized_year}, "
                f"colliding with an existing record for that (fiscal_year, fiscal_period) "
                f"from period_end_date {existing['period_end_date']}; merging field-by-"
                f"field, preferring the later period's value where both report one.",
            )
        merged = dict(newer)
        for f in merge_fields:
            if merged.get(f) is None and older.get(f) is not None:
                merged[f] = older[f]
        merged["fiscal_year"] = normalized_year
        normalized[key] = merged

    return normalized


QUARTER_TO_YEAREND_GAP_DAYS = (50, 110)


def _quarters_precede_year_end(fy_rec: dict, q1, q2, q3) -> bool:
    """True if Q1-Q3's period_end_dates are chronologically consistent with
    actually being this fiscal year's first three quarters.

    A raw fy label is company-self-reported and, as this whole module's
    other guards attest, not always reliable -- notably, some companies use
    a different fy convention on their 10-K than on their 10-Qs, so an FY
    record and a Q1/Q2/Q3 record can share a raw fy key while describing
    two entirely unrelated real fiscal years. Blindly computing
    FY - (Q1+Q2+Q3) in that case produces a number that isn't Q4 for
    anything. Requiring Q1 < Q2 < Q3 < fiscal year-end, with Q3 landing a
    normal quarter's length before the year-end, catches that mismatch
    before it corrupts a Q4 figure.
    """
    fy_end = fy_rec.get("period_end_date")
    if fy_end is None:
        return False
    fy_end_date = date.fromisoformat(fy_end)
    prev_end_date = None
    for q in (q1, q2, q3):
        end = q.get("period_end_date") if q else None
        if end is None:
            return False
        end_date = date.fromisoformat(end)
        if end_date >= fy_end_date:
            return False
        if prev_end_date is not None and end_date <= prev_end_date:
            return False
        prev_end_date = end_date
    gap = (fy_end_date - prev_end_date).days
    return QUARTER_TO_YEAREND_GAP_DAYS[0] <= gap <= QUARTER_TO_YEAREND_GAP_DAYS[1]


def derive_q4(records: dict, ticker: str):
    """Derive Q4 = FY - (Q1+Q2+Q3) for flow fields, and copy the fiscal
    year-end balance into Q4 for point-in-time fields, wherever possible.

    Only real (integer) fy keys are considered: the provisional "raw:<end>"
    keys get_or_create_for_period() uses to keep a fy-label collision from
    overwriting a different period aren't shared by that period's quarters
    (which keep their own, unrelated raw fy), so there's no sibling Q1-Q3
    to match against under that key anyway.
    """
    fiscal_years = sorted({fy for (fy, fp) in records if fp == "FY" and isinstance(fy, int)})

    for fy in fiscal_years:
        fy_rec = records.get((fy, "FY"))
        if fy_rec is None:
            continue
        q1 = records.get((fy, "Q1"))
        q2 = records.get((fy, "Q2"))
        q3 = records.get((fy, "Q3"))
        q4_key = (fy, "Q4")
        quarters_ok = _quarters_precede_year_end(fy_rec, q1, q2, q3)
        if not quarters_ok and any(q is not None for q in (q1, q2, q3)):
            log_event(
                ticker, "revenue", "q4_derivation_skipped", fy_rec.get("period_end_date"),
                f"FY{fy}: Q1-Q3 period_end_dates aren't chronologically "
                f"consistent with this fiscal year-end (raw fy label likely "
                f"means something different on the FY filing than on the "
                f"10-Qs); skipping Q4 derivation for all fields.",
            )

        for field in FLOW_FIELDS:
            if q4_key in records and records[q4_key].get(field) is not None:
                continue  # already directly reported; don't overwrite
            if not quarters_ok:
                continue
            fy_val = fy_rec.get(field)
            q_vals = [q.get(field) if q else None for q in (q1, q2, q3)]
            if fy_val is None or any(v is None for v in q_vals):
                continue
            q4_val = fy_val - sum(q_vals)
            rec = records.setdefault(q4_key, blank_record(fy_rec["cik"], fy, "Q4"))
            rec[field] = q4_val
            rec["period_end_date"] = fy_rec["period_end_date"]
            rec["filing_date"] = fy_rec["filing_date"]
            log_event(
                ticker, field, "q4_derived", fy_rec["period_end_date"],
                f"FY{fy} Q4 {field} derived as FY - (Q1+Q2+Q3) = "
                f"{fy_val} - {sum(q_vals)} = {q4_val}.",
            )

        for field in POINT_FIELDS:
            if q4_key in records and records[q4_key].get(field) is not None:
                continue
            fy_val = fy_rec.get(field)
            if fy_val is None:
                continue
            rec = records.setdefault(q4_key, blank_record(fy_rec["cik"], fy, "Q4"))
            rec[field] = fy_val
            if rec["period_end_date"] is None:
                rec["period_end_date"] = fy_rec["period_end_date"]
            if rec["filing_date"] is None:
                rec["filing_date"] = fy_rec["filing_date"]


def compute_gross_profit(records: dict):
    for rec in records.values():
        rev = rec.get("revenue")
        cor = rec.get("cost_of_revenue")
        rec["gross_profit"] = (rev - cor) if (rev is not None and cor is not None) else None


def derive_total_liabilities(records: dict, ticker: str):
    """Fill in total_liabilities from the balance-sheet identity
    (Assets = Liabilities + Equity) wherever it's missing but total_assets
    and stockholders_equity are both available.

    Several companies in this dataset (Best Buy, Target, TJX, Ross, Macy's,
    Dillard's) never directly tag a "Liabilities" concept in XBRL -- they
    only tag the combined "LiabilitiesAndStockholdersEquity" total and let
    the liabilities-only figure be implied. Rather than leaving
    total_liabilities NULL for those companies' entire history (which would
    drop 6 of 10 companies from the leverage/debt-to-equity analysis), it's
    derived here from the two components we already have. This is
    arithmetic on reported figures, not a fabricated value.
    """
    for rec in records.values():
        if rec.get("total_liabilities") is not None:
            continue
        assets = rec.get("total_assets")
        equity = rec.get("stockholders_equity")
        if assets is None or equity is None:
            continue
        rec["total_liabilities"] = assets - equity
        log_event(
            ticker, "total_liabilities", "derived", rec.get("period_end_date"),
            f"No directly-tagged Liabilities concept for this period; derived as "
            f"total_assets - stockholders_equity = {assets} - {equity} = {assets - equity}.",
        )


# --------------------------------------------------------------------------
# Filings metadata
# --------------------------------------------------------------------------

def extract_filings_metadata(cf_json: dict, cik: str) -> list:
    """Collect the distinct (form, filing_date, accession_number) tuples that
    appear anywhere in this company's facts."""
    seen = set()
    rows = []
    us_gaap = cf_json.get("facts", {}).get("us-gaap", {})
    for tag_data in us_gaap.values():
        for fact in tag_data.get("units", {}).get("USD", []):
            form = fact.get("form")
            filed = fact.get("filed")
            accn = fact.get("accn")
            key = (form, filed, accn)
            if form and filed and accn and key not in seen:
                seen.add(key)
                rows.append({
                    "cik": cik,
                    "form_type": form,
                    "filing_date": filed,
                    "accession_number": accn,
                })
    return rows


# --------------------------------------------------------------------------
# CSV writers
# --------------------------------------------------------------------------

def write_companies_csv(path: Path):
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["cik", "ticker", "company_name", "sector"])
        writer.writeheader()
        for c in COMPANIES:
            writer.writerow({
                "cik": c["cik"],
                "ticker": c["ticker"],
                "company_name": c["company_name"],
                "sector": SECTOR,
            })


def write_financial_statements_csv(path: Path, all_records: list):
    fieldnames = [
        "id", "cik", "fiscal_year", "fiscal_period", "period_end_date",
        "revenue", "cost_of_revenue", "gross_profit", "net_income",
        "total_assets", "total_liabilities", "stockholders_equity",
        "operating_income", "filing_date",
    ]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for i, rec in enumerate(all_records, start=1):
            row = {"id": i, **rec}
            writer.writerow(row)


def write_filings_metadata_csv(path: Path, all_filings: list):
    fieldnames = ["id", "cik", "form_type", "filing_date", "accession_number"]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for i, row in enumerate(all_filings, start=1):
            writer.writerow({"id": i, **row})


def write_quality_log_csv(path: Path):
    fieldnames = ["ticker", "field", "issue_type", "period_end_date", "details"]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in QUALITY_LOG:
            writer.writerow(row)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    PROCESSED_DATA_DIR.mkdir(parents=True, exist_ok=True)

    all_records = []
    all_filings = []
    missing_tickers = []

    for company in COMPANIES:
        ticker = company["ticker"]
        cik = company["cik"]
        cf_json = load_companyfacts(ticker)
        if cf_json is None:
            missing_tickers.append(ticker)
            print(f"[skip]  {ticker}: no cached raw JSON found (run fetch_data.py first)")
            continue

        print(f"[clean] {ticker} ...", end=" ")
        records = build_records_for_company(cf_json, ticker, cik)
        n = len(records)
        all_records.extend(records.values())
        all_filings.extend(extract_filings_metadata(cf_json, cik))
        print(f"{n} periods")

    # Sort for a stable, readable output: by CIK, then fiscal year, then period.
    period_order = {"FY": 0, "Q1": 1, "Q2": 2, "Q3": 3, "Q4": 4}
    all_records.sort(key=lambda r: (r["cik"], r["fiscal_year"] or 0, period_order.get(r["fiscal_period"], 9)))

    write_companies_csv(PROCESSED_DATA_DIR / "companies.csv")
    write_financial_statements_csv(PROCESSED_DATA_DIR / "financial_statements.csv", all_records)
    write_filings_metadata_csv(PROCESSED_DATA_DIR / "filings_metadata.csv", all_filings)
    write_quality_log_csv(PROCESSED_DATA_DIR / "data_quality_log.csv")

    print(f"\nDone. {len(all_records)} financial_statements rows, "
          f"{len(all_filings)} filings_metadata rows, "
          f"{len(QUALITY_LOG)} data quality log entries.")
    if missing_tickers:
        print(f"Missing raw data for: {', '.join(missing_tickers)} (run fetch_data.py)")


if __name__ == "__main__":
    main()
