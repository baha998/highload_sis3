\set id 1+permute(random_zipfian(1,:products,1.15)-1,:products,77141)
SELECT * FROM products WHERE id=:id;
