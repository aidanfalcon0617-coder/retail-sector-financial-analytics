-- 04_rank_by_revenue_growth.sql
--
-- Business question: Which companies grew revenue the fastest in the most
-- recent fiscal year we have data for? This feeds the Tableau revenue
-- growth ranking chart.
--
-- Technique: a CTE computes year-over-year growth for every company/year
-- (same logic as query 01), a second CTE finds the most recent fiscal year
-- that actually has a growth rate to rank on, and RANK() orders companies
-- within that single year.
--
-- Notes:
--   - "Most recent fiscal year" is derived from the data itself (MAX of
--     fiscal years that have a valid growth rate), not hardcoded, so this
--     query keeps working as new fiscal years are added.
--   - RANK() (not ROW_NUMBER()) is used deliberately so that companies
--     tied on growth rate share the same rank, which is the more honest
--     representation for a ranking chart.

WITH yoy AS (
    SELECT
        c.ticker,
        c.company_name,
        fs.cik,
        fs.fiscal_year,
        fs.revenue,
        LAG(fs.revenue) OVER (
            PARTITION BY fs.cik ORDER BY fs.fiscal_year
        ) AS prior_year_revenue
    FROM financial_statements fs
    JOIN companies c ON c.cik = fs.cik
    WHERE fs.fiscal_period = 'FY'
      AND fs.revenue IS NOT NULL
),
most_recent_year AS (
    SELECT MAX(fiscal_year) AS fy
    FROM yoy
    WHERE prior_year_revenue IS NOT NULL
)
SELECT
    ticker,
    company_name,
    fiscal_year,
    revenue,
    prior_year_revenue,
    ROUND(100.0 * (revenue - prior_year_revenue) / prior_year_revenue, 2) AS revenue_growth_pct,
    RANK() OVER (
        ORDER BY (revenue - prior_year_revenue) / prior_year_revenue DESC
    ) AS growth_rank
FROM yoy
WHERE fiscal_year = (SELECT fy FROM most_recent_year)
  AND prior_year_revenue IS NOT NULL
ORDER BY growth_rank;
