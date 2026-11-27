SELECT count(*) FROM outbox_lab.events
WHERE created_at>='2026-01-30 00:00:00+00' AND created_at<'2026-02-01 00:00:00+00';
