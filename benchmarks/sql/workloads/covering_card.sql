\set category CASE WHEN random(1,100)<=60 THEN random(9,32) ELSE random(33,128) END
SELECT id,price,title,brand_id,in_stock FROM products WHERE category_id=:category ORDER BY price,id LIMIT 21;
