-- 02_gross_margin_trend.sql
--
-- Business question: How has each company's gross margin (gross profit /
-- revenue) trended over time? This is the query that feeds the Tableau
-- margin trend line chart (one line per company).
--
-- Technique: simple derived ratio per row, no window function needed here
-- -- the "trend" is produced by Tableau plotting fiscal_year on the x-axis,
-- not by anything computed in SQL.
--
-- Notes:
--   - Restricted to fiscal_period = 'FY' to keep the trend line reading as
--     one point per year rather than a noisy mix of annual and quarterly
--     figures.
--   - Filters out rows where revenue is zero to avoid a divide-by-zero;
--     this shouldn't occur in practice but is a defensive guard.

SELECT
    c.ticker,
    c.company_name,
    fs.fiscal_year,
    fs.revenue,
    fs.gross_profit,
    ROUND(100.0 * fs.gross_profit / fs.revenue, 2) AS gross_margin_pct
FROM financial_statements fs
JOIN companies c ON c.cik = fs.cik
WHERE fs.fiscal_period = 'FY'
  AND fs.revenue IS NOT NULL
  AND fs.gross_profit IS NOT NULL
  AND fs.revenue != 0
ORDER BY c.ticker, fs.fiscal_year;
