-- Rolling seven-day operational review, without credentials, destinations or notification bodies.
\set ON_ERROR_STOP on
BEGIN READ ONLY;
SET LOCAL TIME ZONE 'Asia/Shanghai';
WITH t AS (
    SELECT at,ok,value,detail,lag(at) OVER (ORDER BY at) AS previous_at
    FROM ops.health_check
    WHERE "check" = 'telegram.egress' AND at >= now() - interval '7 days'
)
SELECT min(at) AS first_sample, max(at) AS latest_sample, count(*) AS samples,
       count(*) FILTER (WHERE NOT ok) AS failures,
       count(*) FILTER (WHERE detail->>'switched' IS NOT NULL) AS switches,
       count(*) FILTER (WHERE (detail->>'healthy_routes')::int < 2) AS below_two_routes,
       count(*) FILTER (WHERE detail->>'control_error' IS NOT NULL) AS control_errors,
       count(*) FILTER (WHERE detail->>'event' = 'warning') AS warnings,
       count(*) FILTER (WHERE detail->>'event' = 'critical') AS escalations,
       count(*) FILTER (WHERE detail->>'event' = 'recovered') AS recoveries,
       count(*) FILTER (WHERE at - previous_at > interval '90 seconds') AS sample_gaps,
       round(percentile_cont(.95) WITHIN GROUP (ORDER BY value) FILTER (WHERE ok)) AS p95_ms
FROM t;
SELECT item->>'name' AS route, count(*) AS samples,
       count(*) FILTER (WHERE item->>'ok' = 'true') AS healthy,
       count(*) FILTER (WHERE item->>'attempts' = '2') AS retries
FROM ops.health_check CROSS JOIN LATERAL jsonb_array_elements(detail->'routes') AS item
WHERE "check" = 'telegram.egress' AND at >= now() - interval '7 days'
GROUP BY 1 ORDER BY 1;
SELECT status,send_result,count(*) AS messages FROM notify.outbox
WHERE mode='live' AND channel='telegram' AND created_at>=now()-interval '7 days'
GROUP BY 1,2 ORDER BY 1,2;
SELECT key,state,severity,created_at,last_seen_at FROM ops.alert
WHERE key IN ('telegram:probe_stale','egress:telegram_api') AND state='firing';
COMMIT;
