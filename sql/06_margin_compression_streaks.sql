-- 06_margin_compression_streaks.sql
--
-- Business question: Which companies had gross margin compression --
-- declining gross margin -- for 2 or more consecutive fiscal years?
--
-- Technique: this is the classic "gaps and islands" pattern, done in three
-- CTE stages:
--   1. margins: compute gross margin % per company per fiscal year.
--   2. margin_changes: use LAG() to flag each year as a decline (1) or not
--      (0) relative to the prior year.
--   3. streak_groups: the key trick -- for each company, subtract a
--      ROW_NUMBER() (computed within cik + is_decline groups, ordered by
--      year) from the fiscal_year itself. Consecutive years that share the
--      same is_decline value produce the same constant, which groups them
--      into one "island" (streak_id) that GROUP BY can collapse.
--   4. streaks: keep only decline-islands with 2+ years, then join back to
--      companies for readable output.
--
-- Notes:
--   - This assumes one FY row per company per calendar/fiscal year with no
--     year gaps. If a company is missing a fiscal year in the middle of
--     its history (e.g. a merger or a filing gap), the fiscal_year-minus-
--     row_number trick can misjoin two separate streaks that happen to
--     land on the same constant. Worth a manual sanity check against the
--     underlying gross_margin_trend output (query 02) before citing a
--     result from this query in the README or an interview.
--   - "Decline" is strictly less-than the prior year; a flat (unchanged)
--     margin does not count as compression.

WITH margins AS (
    SELECT
        fs.cik,
        fs.fiscal_year,
        ROUND(100.0 * fs.gross_profit / fs.revenue, 4) AS gross_margin_pct
    FROM financial_statements fs
    WHERE fs.fiscal_period = 'FY'
      AND fs.revenue IS NOT NULL
      AND fs.gross_profit IS NOT NULL
      AND fs.revenue != 0
),
margin_changes AS (
    SELECT
        cik,
        fiscal_year,
        gross_margin_pct,
        LAG(gross_margin_pct) OVER (PARTITION BY cik ORDER BY fiscal_year) AS prior_margin_pct,
        CASE
            WHEN gross_margin_pct < LAG(gross_margin_pct) OVER (PARTITION BY cik ORDER BY fiscal_year)
            THEN 1 ELSE 0
        END AS is_decline
    FROM margins
),
streak_groups AS (
    SELECT
        cik,
        fiscal_year,
        gross_margin_pct,
        prior_margin_pct,
        is_decline,
        fiscal_year - ROW_NUMBER() OVER (
            PARTITION BY cik, is_decline ORDER BY fiscal_year
        ) AS streak_id
    FROM margin_changes
),
streaks AS (
    SELECT
        cik,
        streak_id,
        MIN(fiscal_year) AS streak_start_year,
        MAX(fiscal_year) AS streak_end_year,
        COUNT(*) AS consecutive_decline_years
    FROM streak_groups
    WHERE is_decline = 1
    GROUP BY cik, streak_id
    HAVING COUNT(*) >= 2
)
SELECT
    c.ticker,
    c.company_name,
    s.streak_start_year,
    s.streak_end_year,
    s.consecutive_decline_years
FROM streaks s
JOIN companies c ON c.cik = s.cik
ORDER BY s.consecutive_decline_years DESC, c.ticker;
