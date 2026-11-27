\set category CASE WHEN random(1,100)<=60 THEN random(9,32) ELSE random(33,128) END
\set floor random(500,105000)
\set after_id random(1,:products)
SELECT * FROM products WHERE category_id=:category AND (price,id)>(:floor,:after_id) ORDER BY price,id LIMIT 21;
