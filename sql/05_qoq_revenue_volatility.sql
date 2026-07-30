-- 05_qoq_revenue_volatility.sql
--
-- Business question: Which companies have the most volatile quarter-over-
-- quarter revenue (as opposed to the most stable, steadily-growing ones)?
--
-- Technique:
--   1. quarterly CTE builds a sortable period_index (fiscal_year * 4 +
--      quarter number) so LAG() can walk quarters in true chronological
--      order even across a fiscal year boundary (e.g. FY2023 Q4 -> FY2024
--      Q1).
--   2. qoq CTE computes the quarter-over-quarter % change using LAG().
--   3. The final aggregation computes the standard deviation of those %
--      changes per company. SQLite has no built-in STDDEV aggregate, so
--      it's computed manually from first principles:
--          stddev = sqrt( E[x^2] - (E[x])^2 )
--      using AVG() of the value and of its square.
--
-- Notes:
--   - A higher qoq_revenue_volatility_stddev means bigger swings quarter to
--     quarter; a low value means smoother, more predictable revenue.
--   - Companies need at least 2 quarter-over-quarter changes (3 quarters of
--     data) to produce a meaningful standard deviation; single-datapoint
--     companies are naturally excluded since AVG/variance over 1 value is
--     degenerate (stddev = 0), which would misleadingly look "stable".
--     We guard against this with the HAVING clause below.

WITH quarterly AS (
    SELECT
        fs.cik,
        fs.fiscal_year,
        fs.fiscal_period,
        fs.revenue,
        (fs.fiscal_year * 4) + CASE fs.fiscal_period
            WHEN 'Q1' THEN 1
            WHEN 'Q2' THEN 2
            WHEN 'Q3' THEN 3
            WHEN 'Q4' THEN 4
        END AS period_index
    FROM financial_statements fs
    WHERE fs.fiscal_period IN ('Q1', 'Q2', 'Q3', 'Q4')
      AND fs.revenue IS NOT NULL
),
qoq AS (
    SELECT
        cik,
        fiscal_year,
        fiscal_period,
        revenue,
        LAG(revenue) OVER (PARTITION BY cik ORDER BY period_index) AS prior_quarter_revenue,
        100.0 * (
            revenue - LAG(revenue) OVER (PARTITION BY cik ORDER BY period_index)
        ) / LAG(revenue) OVER (PARTITION BY cik ORDER BY period_index) AS qoq_pct_change
    FROM quarterly
)
SELECT
    c.ticker,
    c.company_name,
    COUNT(q.qoq_pct_change) AS num_qoq_changes_measured,
    ROUND(AVG(q.qoq_pct_change), 2) AS avg_qoq_pct_change,
    ROUND(
        SQRT(
            AVG(q.qoq_pct_change * q.qoq_pct_change) - AVG(q.qoq_pct_change) * AVG(q.qoq_pct_change)
        ),
        2
    ) AS qoq_revenue_volatility_stddev
FROM qoq q
JOIN companies c ON c.cik = q.cik
WHERE q.qoq_pct_change IS NOT NULL
GROUP BY c.ticker, c.company_name
HAVING COUNT(q.qoq_pct_change) >= 2
ORDER BY qoq_revenue_volatility_stddev DESC;
