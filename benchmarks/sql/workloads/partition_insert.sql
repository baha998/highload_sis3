WITH p AS (
 INSERT INTO products(sku,title,description,price,category_id,brand_id,attributes,images,in_stock)
 VALUES(gen_random_uuid()::text,'Bench backpack','Benchmark item',1000,9,2,'{"color":"blue"}','{}',true) RETURNING *
)
INSERT INTO outbox_lab.events(product_id,product_version,event_type,payload,created_at)
SELECT id,version,'product.upserted',to_jsonb(p),'2026-02-02 00:00:00+00' FROM p;
