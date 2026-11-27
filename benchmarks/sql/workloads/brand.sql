\set category random(9,128)
\set brand random(1,100)
SELECT * FROM products WHERE category_id=:category AND brand_id=:brand AND in_stock AND price BETWEEN 500 AND 100000 ORDER BY price,id LIMIT 21;
