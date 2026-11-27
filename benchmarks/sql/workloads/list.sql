\set category CASE WHEN random(1,100)<=60 THEN random(9,32) ELSE random(33,128) END
SELECT * FROM products WHERE category_id=:category ORDER BY price,id LIMIT 21;
