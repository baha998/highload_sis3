WITH batch AS (
 SELECT id,product_id,product_version,payload FROM outbox WHERE id>:checkpoint ORDER BY id LIMIT 100
)
SELECT coalesce(max(id),0) AS checkpoint, count(*) AS events,
       coalesce(sum(octet_length(payload::text)),0) AS payload_bytes FROM batch \gset
