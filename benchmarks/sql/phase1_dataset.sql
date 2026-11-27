SET statement_timeout=0;
WITH product_profile AS (
    SELECT id, in_stock, pg_column_size(p) AS tuple_bytes,
           octet_length(to_jsonb(p)::text) AS json_bytes,
           hashtextextended(p::text,0) AS row_hash
    FROM products p
)
SELECT json_build_object(
    'products',count(*),'first_id',min(id),'last_id',max(id),
    'in_stock',count(*) FILTER(WHERE in_stock),'out_of_stock',count(*) FILTER(WHERE NOT in_stock),
    'product_fingerprint',sum(row_hash)::text,
    'categories',(SELECT count(*) FROM categories),
    'brands',(SELECT count(*) FROM brands),
    'outbox',(SELECT count(*) FROM outbox),
    'pending',(SELECT count(*) FROM outbox WHERE processed_at IS NULL),
    'outbox_fingerprint',(SELECT sum(hashtextextended(q::text,0))::text FROM outbox q),
    'tuple_bytes_total',sum(tuple_bytes),'json_bytes_total',sum(json_bytes),
    'tuple_bytes_min',min(tuple_bytes),'tuple_bytes_max',max(tuple_bytes),
    'tuple_bytes_mean',round(avg(tuple_bytes),2),
    'tuple_bytes_p50_p95_p99',percentile_disc(ARRAY[.5,.95,.99]) WITHIN GROUP(ORDER BY tuple_bytes),
    'json_bytes_min',min(json_bytes),'json_bytes_max',max(json_bytes),
    'json_bytes_mean',round(avg(json_bytes),2),
    'json_bytes_p50_p95_p99',percentile_disc(ARRAY[.5,.95,.99]) WITHIN GROUP(ORDER BY json_bytes),
    'category_distribution',(SELECT json_agg(d ORDER BY id) FROM (
        SELECT c.id,c.name,count(p.id) AS products,count(p.id) FILTER(WHERE p.in_stock) AS in_stock
        FROM categories c LEFT JOIN products p ON p.category_id=c.id GROUP BY c.id
    ) d),
    'brand_distribution',(SELECT json_agg(d ORDER BY id) FROM (
        SELECT brand_id AS id,count(*) AS products FROM products GROUP BY brand_id
    ) d)
) FROM product_profile;
