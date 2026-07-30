"""
build_db.py

Loads the cleaned CSVs produced by clean_data.py (companies.csv,
financial_statements.csv, filings_metadata.csv) into a SQLite database at
db/financials.db, matching the schema defined in the project spec.

Re-running this script drops and recreates all tables, so it's always safe
to re-run after clean_data.py produces fresh CSVs.

Usage:
    python build_db.py
"""

import csv
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROCESSED_DATA_DIR = PROJECT_ROOT / "data" / "processed"
DB_DIR = PROJECT_ROOT / "db"
DB_PATH = DB_DIR / "financials.db"

SCHEMA_SQL = """
DROP TABLE IF EXISTS filings_metadata;
DROP TABLE IF EXISTS financial_statements;
DROP TABLE IF EXISTS companies;

CREATE TABLE companies (
    cik           TEXT PRIMARY KEY,
    ticker        TEXT NOT NULL,
    company_name  TEXT NOT NULL,
    sector        TEXT
);

CREATE TABLE financial_statements (
    id                   INTEGER PRIMARY KEY,
    cik                  TEXT NOT NULL REFERENCES companies(cik),
    fiscal_year          INTEGER NOT NULL,
    fiscal_period        TEXT NOT NULL,   -- 'FY', 'Q1', 'Q2', 'Q3', 'Q4'
    period_end_date      TEXT,
    revenue              REAL,
    cost_of_revenue      REAL,
    gross_profit         REAL,
    net_income           REAL,
    total_assets         REAL,
    total_liabilities    REAL,
    stockholders_equity  REAL,
    operating_income     REAL,
    filing_date          TEXT
);

CREATE TABLE filings_metadata (
    id                 INTEGER PRIMARY KEY,
    cik                TEXT NOT NULL REFERENCES companies(cik),
    form_type          TEXT,
    filing_date        TEXT,
    accession_number   TEXT
);

CREATE INDEX idx_fs_cik ON financial_statements(cik);
CREATE INDEX idx_fs_cik_year_period ON financial_statements(cik, fiscal_year, fiscal_period);
CREATE INDEX idx_fm_cik ON filings_metadata(cik);
"""


def read_csv_rows(path: Path) -> list:
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found. Run fetch_data.py then clean_data.py first."
        )
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def to_float_or_none(value):
    if value is None or value == "":
        return None
    return float(value)


def to_int_or_none(value):
    if value is None or value == "":
        return None
    return int(float(value))


def load_companies(conn: sqlite3.Connection):
    rows = read_csv_rows(PROCESSED_DATA_DIR / "companies.csv")
    conn.executemany(
        "INSERT INTO companies (cik, ticker, company_name, sector) VALUES (?, ?, ?, ?)",
        [(r["cik"], r["ticker"], r["company_name"], r["sector"]) for r in rows],
    )
    return len(rows)


def load_financial_statements(conn: sqlite3.Connection):
    rows = read_csv_rows(PROCESSED_DATA_DIR / "financial_statements.csv")
    payload = []
    for r in rows:
        payload.append((
            to_int_or_none(r["id"]),
            r["cik"],
            to_int_or_none(r["fiscal_year"]),
            r["fiscal_period"],
            r["period_end_date"] or None,
            to_float_or_none(r["revenue"]),
            to_float_or_none(r["cost_of_revenue"]),
            to_float_or_none(r["gross_profit"]),
            to_float_or_none(r["net_income"]),
            to_float_or_none(r["total_assets"]),
            to_float_or_none(r["total_liabilities"]),
            to_float_or_none(r["stockholders_equity"]),
            to_float_or_none(r["operating_income"]),
            r["filing_date"] or None,
        ))
    conn.executemany(
        """INSERT INTO financial_statements (
               id, cik, fiscal_year, fiscal_period, period_end_date,
               revenue, cost_of_revenue, gross_profit, net_income,
               total_assets, total_liabilities, stockholders_equity,
               operating_income, filing_date
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        payload,
    )
    return len(payload)


def load_filings_metadata(conn: sqlite3.Connection):
    rows = read_csv_rows(PROCESSED_DATA_DIR / "filings_metadata.csv")
    payload = [
        (to_int_or_none(r["id"]), r["cik"], r["form_type"], r["filing_date"], r["accession_number"])
        for r in rows
    ]
    conn.executemany(
        """INSERT INTO filings_metadata (id, cik, form_type, filing_date, accession_number)
           VALUES (?, ?, ?, ?, ?)""",
        payload,
    )
    return len(payload)


def sanity_check(conn: sqlite3.Connection):
    """Print a couple of quick counts/spot-checks after load, so a bad load
    fails loudly instead of silently producing an empty or partial DB."""
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) FROM companies")
    n_companies = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM financial_statements")
    n_fs = cur.fetchone()[0]

    cur.execute("""
        SELECT c.ticker, COUNT(*) 
        FROM financial_statements fs
        JOIN companies c ON c.cik = fs.cik
        GROUP BY c.ticker
        ORDER BY c.ticker
    """)
    per_company = cur.fetchall()

    cur.execute("""
        SELECT c.ticker, fs.fiscal_year, fs.revenue
        FROM financial_statements fs
        JOIN companies c ON c.cik = fs.cik
        WHERE fs.fiscal_period = 'FY' AND fs.revenue IS NOT NULL
        ORDER BY fs.fiscal_year DESC
        LIMIT 5
    """)
    sample_rows = cur.fetchall()

    print(f"\nSanity check:")
    print(f"  companies:             {n_companies}")
    print(f"  financial_statements:  {n_fs}")
    print(f"  rows per company:")
    for ticker, count in per_company:
        print(f"    {ticker}: {count}")
    print(f"  sample FY revenue rows:")
    for ticker, fy, revenue in sample_rows:
        print(f"    {ticker} FY{fy}: {revenue:,.0f}")


def main():
    DB_DIR.mkdir(parents=True, exist_ok=True)

    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")

    try:
        conn.executescript(SCHEMA_SQL)

        n_companies = load_companies(conn)
        n_fs = load_financial_statements(conn)
        n_fm = load_filings_metadata(conn)

        conn.commit()

        print(f"Loaded {n_companies} companies, {n_fs} financial_statements rows, "
              f"{n_fm} filings_metadata rows into {DB_PATH}")

        sanity_check(conn)

    finally:
        conn.close()


if __name__ == "__main__":
    main()
