CREATE INDEX products_category_price_idx ON products (category_id, price, id);
CREATE INDEX products_category_stock_price_idx ON products (category_id, price, id) WHERE in_stock;
CREATE INDEX products_category_brand_price_idx ON products (category_id, brand_id, price, id);
CREATE INDEX outbox_pending_idx ON outbox (id) WHERE processed_at IS NULL;
