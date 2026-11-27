# Million-product fixture

The existing deterministic generator inserted exactly **1,000,000** products with contiguous IDs 1–1,000,000. It also inserted 128 categories, 100 brands and 151,694 outbox events. Of those events, 10,309 were pending and 141,385 were processed. The three formal variants shared one seeded snapshot. The benchmark compared whole-product and outbox data fingerprints after applying each index variant and compared ordered-page and filter result sets on the plan fixture.

## Distribution

| Dimension | Observed |
|---|---|
| Category hierarchy | 8 departments and 120 populated leaf categories. The seed assigns products to leaves. |
| Hot leaves, IDs 9–32 | 600,000 products, 60.00% of the catalog, 24,999–25,002 per leaf |
| Other leaves, IDs 33–128 | 400,000 products, 40.00% of the catalog, 4,165–4,168 per leaf |
| In stock | 772,277 products, 77.23% |
| Out of stock | 227,723 products, 22.77% |
| Brands | 9,916–10,084 products per brand |
| Outbox pending | 10,309 events, 6.80% of outbox rows |

The load generator accesses popular products with a deterministic, permuted Zipf distribution. Category pages and cursor pages use popular categories 60% of the time. Stock and brand probes sample all leaves uniformly. The histories and attributes exercise real column types and index keys. The narrow size distribution, almost uniform brands, single image per product and simplified grouping make this a synthetic catalog. The fixture does not estimate tails for large individual documents, heavily skewed brands or remote application traffic.

## Logical size and allocated storage

| Per-product size | Min | p50 | p95 | p99 | Max | Mean | Sum |
|---|---:|---:|---:|---:|---:|---:|---:|
| UTF-8 bytes of the PostgreSQL JSON snapshot | 488 | 509 | 517 | 519 | 524 | 509.30 | 509,297,558 |
| PostgreSQL composite value bytes, `pg_column_size(p)` | 360 | 376 | 384 | 384 | 384 | 373.02 | 373,017,304 |

The logical size is the serialization the benchmark uses for product snapshots. It excludes HTTP transport overhead and is distinct from the storage allocated for PostgreSQL pages, auxiliary forks, TOAST, indexes and catalogs.

| Variant | Catalog table bytes including auxiliary storage | Catalog index bytes | Total PostgreSQL database bytes |
|---|---:|---:|---:|
| Mandatory only | 503,242,752 | 62,349,312 | 573,658,803 |
| Workload indexes | 503,242,752 | 184,221,696 | 695,555,763 |
| Over-indexed | 503,242,752 | 246,947,840 | 758,281,907 |

Totals include the four catalog tables. The total database size also includes PostgreSQL system catalogs. The baseline product heap used 390,045,696 bytes, and the outbox heap used 112,893,952 bytes. The [dataset profile](raw/dataset.json), [category distribution](raw/category_distribution.csv), [brand distribution](raw/brand_distribution.csv) and the three raw fixture snapshots contain exact counts and allocated bytes.
