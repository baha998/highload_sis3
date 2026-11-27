\set ON_ERROR_STOP on
\if :{?products}
\else
  \set products 1000000
\endif
\if :{?index_seed}
\else
  \set index_seed false
\endif
SET statement_timeout=0;
SET lock_timeout='10s';
SET TIME ZONE 'UTC';
BEGIN;
SELECT pg_advisory_xact_lock(183578306);
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM products) OR EXISTS (SELECT 1 FROM categories) OR EXISTS (SELECT 1 FROM brands) THEN
        RAISE EXCEPTION 'Seed requires empty catalog tables';
    END IF;
END
$$;
INSERT INTO categories(id,parent_id,name) SELECT g,NULL,'Department '||g FROM generate_series(1,8) g;
INSERT INTO categories(id,parent_id,name) SELECT g,1+(g-9)%8,'Collection '||g FROM generate_series(9,128) g;
SELECT setval(pg_get_serial_sequence('categories','id'),128);
INSERT INTO brands(id,name) SELECT g,'Brand '||g FROM generate_series(1,100) g;
SELECT setval(pg_get_serial_sequence('brands','id'),100);
INSERT INTO products(id,sku,title,description,price,category_id,brand_id,attributes,images,in_stock,created_at,updated_at)
OVERRIDING SYSTEM VALUE
SELECT i, 'CAT-'||lpad(i::text,8,'0'),
       (ARRAY['Wireless Headphones','Portable Speaker','Running Shoes','Canvas Backpack','Desk Lamp',
              'Travel Mug','Kitchen Scale','Tool Kit','Linen Shirt','USB Cable'])[1+(i%10)]
          ||' Series '||(1+(i%50)),
       (ARRAY['Compact everyday design with durable materials and a protective finish.',
              'Designed for travel and storage with a lightweight build and easy care.',
              'A versatile essential with clear controls and a two-year limited warranty.',
              'Designed for everyday use with replaceable parts and recyclable packaging.'])[1+(i%4)]
          ||' Model '||i||' is part of our catalog collection.',
       499+(i*19937)%149500,
       CASE WHEN (i*6793)%100<60 THEN 9+(i*571)%24 ELSE 33+(i*571)%96 END,
       1+(i*7907+i/123)%100,
       jsonb_build_object('color',(ARRAY['black','blue','green','silver','red','white'])[1+((i/17)%6)],
                          'material',(ARRAY['steel','cotton','polymer','aluminum'])[1+((i/71)%4)],
                          'size',(ARRAY['small','medium','large'])[1+((i/31)%3)]),
       ARRAY['https://example.test/catalog/'||i||'.jpg'],
       (i*167)%101<78,
       timestamptz '2026-02-02 00:00:00+00'-(i%8640000)*interval '1 second',
       timestamptz '2026-02-02 00:00:00+00'-(i%8640000)*interval '1 second'
FROM generate_series(1,(:products)::bigint) i;
SELECT setval(pg_get_serial_sequence('products','id'),max(id)) FROM products;
INSERT INTO outbox(product_id,product_version,event_type,payload,created_at,processed_at)
SELECT id,version,'product.upserted',to_jsonb(p),
       timestamptz '2026-02-02 00:00:00+00'-(id%60)*interval '1 day'-(id%86400)*interval '1 second',
       CASE WHEN :'index_seed'::boolean OR id%97=0 THEN NULL ELSE timestamptz '2026-02-02 00:00:00+00' END
FROM products p WHERE :'index_seed'::boolean OR id%7=0 OR id%97=0;
COMMIT;
VACUUM (ANALYZE) products;
VACUUM (ANALYZE) outbox;
VACUUM (ANALYZE) categories;
VACUUM (ANALYZE) brands;
