# Catalog HTTP API

Successful product reads and writes return a product object. Category trees and lists return an object with `items`. Prices are signed 64-bit integers in minor currency units with a nonnegative value. The catalog assumes one currency. IDs and versions are positive integers.

| Method and path | Behavior |
|---|---|
| `GET /v1/products/{id}` | Product by ID. Add `?fresh=true` for a primary read that bypasses Redis. |
| `GET /v1/categories` | Root categories with nested `children` and stable ID ordering. |
| `GET /v1/categories/{id}/products` | Direct members of a category. Parent categories do not include descendants. |
| `GET /v1/search` | Elasticsearch search with optional text and exact attribute values. |
| `POST /v1/products` | Create, returning 201, the product and a Location header. |
| `PATCH /v1/products/{id}` | Compare-and-set a partial update, returning the new version. |
| `GET /healthz` | Process liveness. |
| `GET /readyz` | Primary database reachability. |
| `GET /metrics` | Prometheus exposition format. |

## Create and update

```sh
curl -i http://localhost:8080/v1/products \
  -H 'Content-Type: application/json' \
  --data '{"sku":"LIGHT-001","title":"Desk Lamp","description":"Steel shade","price":2599,"category_id":9,"brand_id":2,"attributes":{"color":"black","material":"steel"},"images":[],"in_stock":true}'

curl -i -X PATCH http://localhost:8080/v1/products/10001 \
  -H 'Content-Type: application/json' \
  --data '{"version":1,"price":2499}'
```

Replace `10001` with the ID from Location. The PATCH version must match the latest committed version. A stale version or duplicate SKU returns 409. PATCH replaces any supplied attributes object or images array. Send an empty object or array to clear the corresponding field. Both methods accept a single JSON object up to 64 KiB. Null fields and unknown fields return 400. Supply SKU, title, price, category ID, brand ID, and stock on POST.

## Lists and search

```sh
curl -f 'http://localhost:8080/v1/categories/9/products?brand_id=2&in_stock=true&min_price=500&max_price=10000&sort=price_desc&limit=20'
curl -f 'http://localhost:8080/v1/search?q=wireless&attr.color=black&attr.material=steel&in_stock=true&limit=2'
```

Both endpoints accept `brand_id`, `min_price`, `max_price`, `in_stock`, `sort`, `limit`, and `cursor`. The default sort is `price_asc`. The other supported sort is `price_desc`. Limit defaults to 20 and accepts 1–100. Price bounds are inclusive. Search also accepts `category_id`, `q` and up to 16 `attr.<key>` filters. Multiple attribute filters are combined with AND. Search matches text in title, description or SKU and sorts by price.

A response can include `next_cursor`. Pass it unchanged with the same filters and sort. Lists order by price and ID and may reflect concurrent price changes across pages. Search uses a point-in-time snapshot with a 45-second renewed expiry. An expired search cursor returns 400 and pagination can restart. Search is eventually consistent. Use a fresh product lookup for the current price.

An error uses a consistent envelope.

```json
{"error":{"code":"not_found","message":"resource not found"}}
```

400 covers invalid input, 404 a missing resource, 405 an unsupported method, 409 an optimistic conflict or duplicate SKU, 413 a body beyond the limit, 415 unsupported content type, 503 overload or an unavailable dependency, and 504 a downstream deadline.
