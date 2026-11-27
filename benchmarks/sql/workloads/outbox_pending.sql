SELECT id,product_id,product_version,payload
FROM outbox
WHERE processed_at IS NULL AND available_at<=statement_timestamp()
  AND (leased_until IS NULL OR leased_until<=statement_timestamp())
ORDER BY id LIMIT 4;
