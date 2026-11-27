CREATE INDEX products_extra_category_idx ON products(category_id);
CREATE INDEX products_extra_price_idx ON products(price);
CREATE INDEX products_extra_brand_idx ON products(brand_id);
CREATE INDEX products_extra_stock_idx ON products(in_stock);
CREATE INDEX products_extra_updated_idx ON products(updated_at);
CREATE INDEX products_extra_title_idx ON products(title);
CREATE INDEX outbox_extra_processed_idx ON outbox(processed_at);
