\set product_id 7*random(1,:products/7)
UPDATE outbox_lab.events SET attempts=attempts+1
WHERE product_id=:product_id AND product_version=1
AND created_at=timestamptz '2026-02-02' - (:product_id%60)*interval '1 day' - (:product_id%86400)*interval '1 second';
