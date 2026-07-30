-- 01_yoy_revenue_growth.sql
--
-- Business question: What is each company's year-over-year revenue growth
-- rate, for every fiscal year we have data for?
--
-- Technique: LAG() window function, partitioned by company and ordered by
-- fiscal year, to pull each year's prior-year revenue onto the same row.
--
-- Notes:
--   - Restricted to fiscal_period = 'FY' so we're comparing full fiscal
--     years to full fiscal years, not mixing in quarters.
--   - The first fiscal year on record for each company will have a NULL
--     prior_year_revenue / growth rate, since there's nothing to compare to
--     -- this is expected, not a data quality issue.

SELECT
    c.ticker,
    c.company_name,
    fs.fiscal_year,
    fs.revenue,
    LAG(fs.revenue) OVER (
        PARTITION BY fs.cik
        ORDER BY fs.fiscal_year
    ) AS prior_year_revenue,
    ROUND(
        100.0 * (
            fs.revenue - LAG(fs.revenue) OVER (
                PARTITION BY fs.cik ORDER BY fs.fiscal_year
            )
        ) / LAG(fs.revenue) OVER (
            PARTITION BY fs.cik ORDER BY fs.fiscal_year
        ),
        2
    ) AS yoy_revenue_growth_pct
FROM financial_statements fs
JOIN companies c ON c.cik = fs.cik
WHERE fs.fiscal_period = 'FY'
  AND fs.revenue IS NOT NULL
ORDER BY c.ticker, fs.fiscal_year;
