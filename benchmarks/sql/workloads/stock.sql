\set category random(9,128)
SELECT * FROM products WHERE category_id=:category AND in_stock ORDER BY price,id LIMIT 21;
