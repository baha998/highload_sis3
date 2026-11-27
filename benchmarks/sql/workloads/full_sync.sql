SELECT count(*),sum(octet_length(to_jsonb(p)::text)) FROM products p;
