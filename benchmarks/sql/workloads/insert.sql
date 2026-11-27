BEGIN;
WITH p AS (
  INSERT INTO products(sku,title,description,price,category_id,brand_id,attributes,images,in_stock)
  VALUES(gen_random_uuid()::text,'Bench backpack','Benchmark item',1000,9,2,'{"color":"blue"}','{}',true)
  RETURNING *
)
INSERT INTO outbox(product_id,product_version,event_type,payload)
SELECT id,version,'product.upserted',to_jsonb(p) FROM p;
COMMIT;
