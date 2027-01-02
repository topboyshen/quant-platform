-- psql -X -v ON_ERROR_STOP=1 -v day=YYYY-MM-DD -d qp -f tools/check_holiday_receipts.sql
-- Both rows must say 'verified'. A manual job never satisfies either timer.
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY;
SET LOCAL TIME ZONE 'Asia/Shanghai';
WITH target AS (
    SELECT :'day'::date AS day
), expected(job, scheduled, field) AS (
    VALUES ('signals.chain_snapshot', time '15:55', 'business_date'),
           ('signals.acceptance', time '17:50', 'date')
), receipts AS (
    SELECT day, job, scheduled, d.is_open,
           count(j.id) AS timer_count, array_agg(j.id ORDER BY j.id) FILTER (WHERE j.id IS NOT NULL) AS timer_ids,
           bool_and(j.status = 'succeeded'
                    AND j.started_at >= day + scheduled
                    AND j.finished_at BETWEEN j.started_at AND now()
                    AND j.result @> '{"ok":true,"skipped":"non_trading_day","calendar_source":"qp_calendar"}'::jsonb
                    AND j.result->>field = to_char(day, 'YYYY-MM-DD')) AS matches
    FROM target
    CROSS JOIN expected
    LEFT JOIN market.trading_day d ON d.origin = 'qp' AND d.date = day
    LEFT JOIN ops.job_run j ON j.job_name = job AND j.trigger = 'timer'
                            AND j.started_at >= day AND j.started_at < day + 1
    GROUP BY day, job, scheduled, d.is_open
)
SELECT day, job, scheduled, timer_count, timer_ids,
       CASE WHEN is_open IS DISTINCT FROM false OR extract(isodow FROM day) > 5 THEN 'not_confirmed_weekday_closure'
            WHEN timer_count = 0 AND now() < day + scheduled THEN 'waiting'
            WHEN timer_count = 1 AND matches THEN 'verified'
            WHEN timer_count = 0 THEN 'not_seen'
            ELSE 'review' END AS verdict
FROM receipts ORDER BY scheduled;
ROLLBACK;
