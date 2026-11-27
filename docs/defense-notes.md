# SIS #3 study notes

Use these prompts to prepare independently. Lecture 1 slide 10 reserves assessed oral defenses for the student.

- Trace a lookup from client to Redis or PostgreSQL. Derive database traffic from request mix, hit ratio and search routing. Show where fresh reads go.
- Start with the constraint-only migration. Walk a category plan from the leaf node to the root, explain why ordered index access can stop at the limit, and discuss when a bitmap path or sequential scan is rational.
- Compare a price update with a description update. Explain how HOT depends on indexed columns and room on the heap page. Explain why index maintenance and outbox writes both affect WAL.
- Show a single PATCH race. Describe how UPDATE rechecks a predicate after a concurrent commit and why the version predicate prevents a lost update.
- Walk through an indexer crash before ack and a slow lease holder. Explain external version ordering and the role of the claim token.
- Draw the two sequence-allocation and transaction-commit orders in the unsafe-watermark test.
- Explain why the pending-event query may touch all time partitions, why pruning works for range queries, and why guarded DROP waits for a writer.
- Use observed backend counts and wait tails to justify a connection budget. Calculate concurrent busy connections from throughput multiplied by time in the database.
- Pause replay and show a stale read. Explain what fresh routing guarantees and what still happens on primary loss with asynchronous replication.
- For every reported gain, state the dataset, parameter values, duration, any error or dropped work, and the relevant physical evidence in a raw plan. Treat unmeasured changes as hypotheses.
