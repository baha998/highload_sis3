\set id 1+permute(random_zipfian(1,:products,1.10)-1,:products,99053)
BEGIN;
WITH p AS (
 UPDATE products SET description=left(description,-1)||CASE WHEN right(description,1)='.' THEN '!' ELSE '.' END,
 version=version+1,updated_at=statement_timestamp() WHERE id=:id RETURNING *
)
INSERT INTO outbox(product_id,product_version,event_type,payload)
SELECT id,version,'product.upserted',to_jsonb(p) FROM p;
COMMIT;
