# PostgreSQL design

```mermaid
erDiagram
    CATEGORIES o|--o{ CATEGORIES : parents
    CATEGORIES ||--o{ PRODUCTS : classifies
    BRANDS ||--o{ PRODUCTS : identifies
    PRODUCTS ||--o{ OUTBOX : changes
```

Product IDs use bigint identities. SKU is a unique business key. Price uses bigint minor units and a nonnegative check. Category and brand are non-null references, so product writes cannot create orphaned rows. Product metadata uses a JSONB object for attributes and a bounded array of image URLs. The service restricts attribute keys and string values to keep Elasticsearch filtering predictable. Timestamps use timestamptz. The version starts at 1 and increments atomically in the update.

A category is an adjacency-list entry. Child names are unique within their parent, including roots. The schema rejects self-parenting. There is no API for category mutation. An administrative import must preserve an acyclic hierarchy. The read endpoint collects the tree with one query and assembles it from ID-to-node links in Go.

Outbox rows retain the product ID, product version, event type and snapshot. The uniqueness constraint on product and version gives one durable event per update in the regular table. `processed_at` records successful delivery. `available_at`, `leased_until`, `lease_token`, `attempts` and `last_error` track retry eligibility and recovery. The claim query filters processed rows before taking locks.

## Index candidates

| Index | Intended effect | Cost and evidence |
|---|---|---|
| Product primary key and SKU uniqueness | Point lookup and integrity | Present in all configurations. Verify point access remains comparable. |
| `(category_id, price, id)` | Match category equality and ordered keyset range | Writes to price affect the index. Check sorted access, buffer reads, and update WAL. |
| Same key with `WHERE in_stock` | Avoid scanning unavailable rows for in-stock pages | Stock prevalence may make the size and query win small. Compare plans and write cost with the full key. |
| `(category_id, brand_id, price, id)` | Push brand equality down to ordered index access | Writes to brand and price incur maintenance. Confirm benefit at representative brand selectivity. |
| `outbox(id) WHERE processed_at IS NULL` | Bound candidate search to pending events | Acknowledgement removes an entry. Check performance with sparse and concentrated backlogs. |
| Experimental single-column, title and updated-at indexes | Expose redundant storage, WAL and HOT trade-offs | The over-indexed variant is for comparison. Several duplicate left prefixes or serve no API query. |
| PostgreSQL GIN on attributes | No covered production SQL workload | Elasticsearch handles attribute filters. Avoid extra write and storage cost. |

The optimized migration is a starting candidate. Evidence from the full benchmark determines which performance indexes to keep. The illustrative index-only plan selects just indexed fields and requires visibility-map coverage. Production pages return full rows and usually visit the heap. A bitmap plan is a planner choice based on estimated matching heap pages. Record what the planner chose at the documented data volume.

## Partitioning and retention

The default is a regular product table. Creation time does not match point lookup, keyset listing or current-product lifecycle. Time partitions could increase fan-out and complicate SKU uniqueness. ID hash partitioning is optional future work.

The lab compares identical outbox rows in a regular table, daily UTC range partitions, and Monday-aligned weekly UTC partitions. PostgreSQL requires the partition key in partitioned uniqueness constraints, so the lab partitioned keys include `created_at`. Those keys cannot enforce global product-version uniqueness across windows. Moving the production outbox to partitions requires preserving that invariant, for example through a separate uniqueness registry with explicit lifecycle semantics.

The retention function locks the parent, verifies the registered child and its bound, locks the child, checks unprocessed rows, then drops in one transaction. Routing an old timestamp after the drop fails because no default partition accepts it. A 28-day policy can remove a whole partition only after its upper bound expires. A daily or weekly window can retain processed rows beyond 28 days until its whole interval expires. The default ordinary table can remove eligible processed rows in small batches via `catalogctl prune`. Partition operations are deliberately kept in the lab while the measurement report is open.
