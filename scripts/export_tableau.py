"""
export_tableau.py

Exports tidy, long-format CSVs from financials.db for the three Tableau
charts described in the project spec:
  - margin_trend.csv          -> margin trend line chart, one line per company
  - leverage_most_recent.csv  -> debt-to-equity bar chart, most recent period per company
  - revenue_growth_ranking.csv -> revenue growth ranking chart, most recent fiscal year

Also exports the full financial_statements table (joined with company info)
as a general-purpose long-format CSV, for any ad hoc exploration in Tableau
beyond the three charts above.

Usage:
    python export_tableau.py
"""

import csv
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "db" / "financials.db"
TABLEAU_DIR = PROJECT_ROOT / "tableau"

MARGIN_TREND_SQL = (PROJECT_ROOT / "sql" / "02_gross_margin_trend.sql").read_text()
REVENUE_GROWTH_RANKING_SQL = (PROJECT_ROOT / "sql" / "04_rank_by_revenue_growth.sql").read_text()

LEVERAGE_MOST_RECENT_SQL = """
-- Debt-to-equity ratio for each company's single most recently reported
-- period (annual or quarterly, whichever is freshest) -- feeds the Tableau
-- leverage comparison bar chart.
WITH ranked AS (
    SELECT
        c.ticker,
        c.company_name,
        fs.fiscal_year,
        fs.fiscal_period,
        fs.period_end_date,
        fs.total_liabilities,
        fs.stockholders_equity,
        ROUND(fs.total_liabilities / fs.stockholders_equity, 2) AS debt_to_equity_ratio,
        ROW_NUMBER() OVER (
            PARTITION BY fs.cik ORDER BY fs.period_end_date DESC
        ) AS recency_rank
    FROM financial_statements fs
    JOIN companies c ON c.cik = fs.cik
    WHERE fs.total_liabilities IS NOT NULL
      AND fs.stockholders_equity IS NOT NULL
      AND fs.stockholders_equity != 0
)
SELECT ticker, company_name, fiscal_year, fiscal_period, period_end_date,
       total_liabilities, stockholders_equity, debt_to_equity_ratio
FROM ranked
WHERE recency_rank = 1
ORDER BY debt_to_equity_ratio DESC;
"""

FULL_STATEMENTS_SQL = """
SELECT
    c.ticker,
    c.company_name,
    c.sector,
    fs.fiscal_year,
    fs.fiscal_period,
    fs.period_end_date,
    fs.revenue,
    fs.cost_of_revenue,
    fs.gross_profit,
    fs.net_income,
    fs.total_assets,
    fs.total_liabilities,
    fs.stockholders_equity,
    fs.operating_income,
    fs.filing_date
FROM financial_statements fs
JOIN companies c ON c.cik = fs.cik
ORDER BY c.ticker, fs.fiscal_year, fs.fiscal_period;
"""


def export_query(conn: sqlite3.Connection, sql: str, out_path: Path) -> int:
    cur = conn.cursor()
    cur.execute(sql)
    rows = cur.fetchall()
    columns = [d[0] for d in cur.description]
    with open(out_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        writer.writerows(rows)
    return len(rows)


def main():
    TABLEAU_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    try:
        exports = [
            (MARGIN_TREND_SQL, TABLEAU_DIR / "margin_trend.csv"),
            (LEVERAGE_MOST_RECENT_SQL, TABLEAU_DIR / "leverage_most_recent.csv"),
            (REVENUE_GROWTH_RANKING_SQL, TABLEAU_DIR / "revenue_growth_ranking.csv"),
            (FULL_STATEMENTS_SQL, TABLEAU_DIR / "financial_statements_full.csv"),
        ]
        for sql, out_path in exports:
            n = export_query(conn, sql, out_path)
            print(f"[export] {out_path.name}: {n} rows")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
