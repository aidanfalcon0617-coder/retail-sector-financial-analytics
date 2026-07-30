# Retail Sector Financial Analytics

A SQL + Tableau analytics project built on real financial statement data for
10 major U.S. retailers, pulled directly from the SEC's EDGAR API. It's a
portfolio project demonstrating the ability to pull messy real-world
financial data, clean it into a reliable schema, write non-trivial SQL
(window functions, CTEs, date math), and turn the result into an
interview-ready visual story in Tableau.

The dataset covers **Walmart, Costco, Target, Kroger, Best Buy, Dollar
General, TJX, Ross Stores, Macy's, and Dillard's** — 10 retailers chosen from
a single sector so the comparisons (margin trends, leverage, growth) are
meaningful side by side, spanning fiscal years 2007–2027 (865 company-period
rows across annual and quarterly filings).

## Tech stack

- **Python** (`requests`) — pulling and caching raw SEC EDGAR filings
- **SQLite** — the queryable database (`db/financials.db`)
- **SQL** — 6 analytical queries using CTEs, window functions, and date math
- **Tableau** — the final dashboard

## Dashboard

![Full dashboard](tableau/dashboard_full.png)

Gross margin trend, one line per company, showing the industry-wide margin
compression around 2020–2021 and Dillard's notable post-2021 recovery:

![Margin trend detail](tableau/margin_trend_detail.png)

The dashboard supports click-to-filter — selecting a company in any chart
highlights it across all three:

![Interactive filtering](tableau/dashboard_interactive.png)

## Schema

**companies**

| column | type | notes |
|---|---|---|
| cik | TEXT PK | SEC Central Index Key |
| ticker | TEXT | |
| company_name | TEXT | |
| sector | TEXT | |

**financial_statements**

| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| cik | TEXT FK -> companies | |
| fiscal_year | INTEGER | normalized across companies — see Data Quality Notes |
| fiscal_period | TEXT | `FY`, `Q1`, `Q2`, `Q3`, `Q4` |
| period_end_date | TEXT | |
| revenue | REAL | |
| cost_of_revenue | REAL | |
| gross_profit | REAL | computed: revenue − cost_of_revenue |
| net_income | REAL | |
| total_assets | REAL | |
| total_liabilities | REAL | directly tagged, or derived — see Data Quality Notes |
| stockholders_equity | REAL | |
| operating_income | REAL | |
| filing_date | TEXT | |

**filings_metadata**

| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| cik | TEXT FK -> companies | |
| form_type | TEXT | 10-K, 10-Q, etc. |
| filing_date | TEXT | |
| accession_number | TEXT | |

## Repository structure

```
/data/raw/           <- cached raw EDGAR JSON (gitignored)
/data/processed/      <- cleaned CSVs used to build the DB, + data quality audit log
/scripts/             <- fetch_data.py, clean_data.py, build_db.py, export_tableau.py
/sql/                 <- one .sql file per analytical query, documented
/db/                  <- financials.db (SQLite)
/tableau/             <- exported CSVs, the Tableau workbook, and dashboard screenshots
```

## Business questions (SQL queries)

Each query lives in its own documented `.sql` file under `/sql/`.

1. **`01_yoy_revenue_growth.sql`** — How fast is each company's revenue
   growing year over year? (`LAG()` window function)
2. **`02_gross_margin_trend.sql`** — How has each company's gross margin
   trended over time? Feeds the Tableau margin trend chart.
3. **`03_debt_to_equity.sql`** — How leveraged is each company, and how has
   that changed period to period? Feeds the leverage bar chart.
4. **`04_rank_by_revenue_growth.sql`** — Which companies grew revenue the
   fastest in the most recent comparable fiscal year? CTE + `RANK()`. Feeds
   the revenue growth ranking chart. (Costco is excluded from this
   comparison — see note below.)
5. **`05_qoq_revenue_volatility.sql`** — Which companies have the most
   volatile quarter-over-quarter revenue vs. the steadiest? Standard
   deviation computed from first principles (SQLite has no built-in
   `STDDEV`).
6. **`06_margin_compression_streaks.sql`** — Which companies saw gross
   margin decline for 2+ consecutive years? Classic "gaps and islands"
   pattern using `ROW_NUMBER()` to group consecutive-decline streaks.

## Data quality notes

Real EDGAR data is inconsistent in ways that aren't obvious until you
cross-check the numbers against what companies actually reported. Every
decision below is logged, per-row, in
`data/processed/data_quality_log.csv` (2,759 entries across the dataset) so
any individual number is traceable back to why it looks the way it does.

- **Restatements.** When the same reporting period is filed more than once
  with a different value (a true restatement), the most recently filed
  value is kept and the discrepancy is logged (329 cases).
- **Fiscal year mislabeling.** SEC filings tag each fact with the company's
  *own* fiscal year label — but that label isn't reliable on its own. The
  same period sometimes shows up with different labels across filings (a
  comparative figure in a later 10-K can carry that later filing's own
  fiscal-year tag rather than the period's), and companies also
  occasionally bundle several historical years into one filing under a
  single label (common in the "5-Year Selected Financial Data" tables
  required in older 10-Ks). Both cases are detected and kept from silently
  overwriting each other (1,041 + 209 cases); the correct label is instead
  derived from each period's own end date, cross-checked for internal
  consistency between an annual figure and its own quarters.
- **Cross-company fiscal year normalization.** Companies also don't even
  agree on what a given fiscal year label *means*: Walmart calls the year
  ending January 2026 "fiscal 2026," while Dollar General calls the same
  kind of period "fiscal 2025." `fiscal_year` is therefore redefined
  consistently from each period's own end date and each company's typical
  fiscal year-end month, so the same real-world period gets the same label
  everywhere — a deliberate tradeoff of exact alignment with any one
  company's own press releases in exchange for real cross-company
  comparability (this is *why* Costco, with an August fiscal year-end, is
  excluded from the revenue growth ranking chart: its "most recent
  comparable year" doesn't land on the same calendar window as the
  January/February-ending companies).
- **Tag fallbacks.** Companies change which XBRL tag they report a concept
  under over their filing history — most visibly around the 2018 ASC 606
  revenue recognition standard, when many switched tags mid-history. Each
  field tries a prioritized list of tags and fills gaps *period by period*
  from lower-priority tags, rather than either stopping at the first tag
  with any data (which silently truncated Target's revenue history at
  2015) or blindly merging every tag (which conflated Walmart's headline
  "Revenues" figure with a narrower supplemental revenue sub-total tagged
  for the same period).
- **Derived total_liabilities.** Six of the ten companies never directly
  tag a "Liabilities" concept in XBRL — only the combined
  "Liabilities + Equity" total. For those companies, total_liabilities is
  derived from the balance sheet identity (Assets = Liabilities + Equity)
  using figures the company did report, rather than left null for its
  entire history (774 cases, logged as `derived`).
- **Q4 derivation.** 10-Ks report the full fiscal year, not a standalone
  Q4. Q4 is derived as `FY − (Q1+Q2+Q3)` for flow items (revenue, cost of
  revenue, net income, operating income) when all three quarters are
  available (324 cases) — but only after checking the quarters'
  period-end dates are chronologically consistent with actually being that
  fiscal year's first three quarters. Without that check, a company whose
  fiscal-year filing and quarterly filings disagree about what "fiscal
  2020" refers to (this happens — see fiscal year mislabeling above) would
  silently produce a Q4 number that isn't Q4 for anything; 49 such cases
  were caught and skipped instead.
- **Missing concepts.** If a company has no data at all for a field under
  any known tag, it's left `NULL` for every period — never fabricated or
  interpolated (8 cases).

## Reproducing this project

```
python scripts/fetch_data.py       # pull + cache raw EDGAR JSON
python scripts/clean_data.py       # clean into data/processed/*.csv
python scripts/build_db.py         # load into db/financials.db
python scripts/export_tableau.py   # export tableau/*.csv
```

Then open `tableau/Retail Sector Financial Analytics.twb` in Tableau.
