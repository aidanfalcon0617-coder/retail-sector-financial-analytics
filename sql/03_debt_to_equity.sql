-- 03_debt_to_equity.sql
--
-- Business question: What is each company's leverage (debt-to-equity ratio)
-- in each reporting period? This feeds the Tableau leverage comparison bar
-- chart (most recent period, one bar per company).
--
-- Technique: simple derived ratio per row.
--
-- Notes:
--   - Intentionally includes both FY and quarterly rows, since leverage is
--     a balance-sheet snapshot (point in time), not a flow metric -- it's
--     meaningful to look at on a quarterly cadence, unlike revenue growth.
--   - Filters out rows where stockholders_equity is zero or NULL to avoid
--     divide-by-zero and nonsensical ratios.

SELECT
    c.ticker,
    c.company_name,
    fs.fiscal_year,
    fs.fiscal_period,
    fs.period_end_date,
    fs.total_liabilities,
    fs.stockholders_equity,
    ROUND(fs.total_liabilities / fs.stockholders_equity, 2) AS debt_to_equity_ratio
FROM financial_statements fs
JOIN companies c ON c.cik = fs.cik
WHERE fs.total_liabilities IS NOT NULL
  AND fs.stockholders_equity IS NOT NULL
  AND fs.stockholders_equity != 0
ORDER BY c.ticker, fs.fiscal_year, fs.fiscal_period;
