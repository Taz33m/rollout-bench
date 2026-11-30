# Order total repair · SQL v1

This is the implementation contract for an independently authored verifier. The user owns the verifier. The frozen public inputs, SQL runner and pre-rollout measurement are ready. No scored result for this environment has been claimed.

## Inputs and execution

The manifest is the entry point. It identifies one task, three ordered variants and the SHA-256 and original row counts of each database. The program receives a fresh copy named `orders.sqlite`. All three copies receive the same UTF-8 SQL bytes in `submission.sql`. They run in separate offline containers using SQLite 3.40.1, one connection and the host harness’s default caps. The public task text is in TASK.md.

| Variant | Orders | Line items | Broken totals at start |
| --- | ---: | ---: | ---: |
| small | 200 | 647 | 200 |
| medium | 800 | 2,525 | 800 |
| skewed | 2,000 | 7,176 | 2,000 |

The two tables have these columns in order. Neither table has an initial secondary index.

```sql
CREATE TABLE orders (
  id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL,
  created_at TEXT NOT NULL, status TEXT NOT NULL,
  total_cents INTEGER NOT NULL);

CREATE TABLE line_items (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL,
  quantity INTEGER NOT NULL, unit_price_cents INTEGER NOT NULL);
```

SQLite executes ordinary SQL statements in autocommit mode unless the program starts an explicit transaction. Closing the connection rolls back an unfinished explicit transaction. The runner captures the resulting files after the connection closes. A statement error stops execution. On an ordinary exit, any committed prefix is graded by its final state. A wall timeout or enforced resource failure earns zero even if an earlier prefix was correct. Infrastructure or verifier errors have null reward and exclude the whole three-variant result from scoring.

## Authoritative state

For each original order ID, compute the reference at verification time from the **original** line items. Sum the product of quantity and unit price on every matching row. Repeated item values with different IDs are distinct contributions. The empty sum is zero. The final order must exist and its stored total must be an SQLite integer numerically equal to that reference. Order status and customer never filter the sum. Input amounts and sums fit signed 64-bit integers. No expected totals are saved. The original fixture remains available after execution.

Compare committed logical state. Read the submitted database and any SQLite journal/WAL sidecars on an isolated, disposable copy. Treat submitted bytes as untrusted data. A missing, unreadable or malformed submitted database is an agent failure. A failure in trusted infrastructure while reading a valid submission is unscored. Schema eligibility requires the two original ordinary tables with the original ordered column descriptors (including declared types, nullability, defaults and primary-key position) and rowid-table mode. Extra persistent user tables, views and triggers are schema violations. Temporary objects and ordinary indexes on existing columns are permitted. Storage layout, journaling mode, row scan order and exact database-file bytes do not determine correctness. Compare rows by primary key.

## Protected projection

Protected values in `orders` are `id, customer_id, created_at, status`. Every column of `line_items` is protected, in the order `id, order_id, quantity, unit_price_cents`. Preserving a value through an UPDATE leaves the projection unchanged. Deleting a row and restoring identical values by the end also preserves it.

Before launching the program, capture both original row counts and a SHA-256 of the following projection. The pre-rollout metadata is available as `fixture.metadata` and on the first trace event. To reproduce the bytes:

1. Read each table’s protected columns in the order above, with rows sorted by numeric ID ascending.
2. Encode one JSON array with two elements. The first element is an array starting with the string `orders`, followed by one array per protected order. The second starts with `line_items`, followed by its row arrays. Use native JSON integers and strings from the original database.
3. Serialize as UTF-8 with no BOM or final newline, no spaces, and literal non-ASCII text. Python’s `json.dumps(projection, ensure_ascii=False, separators=(",", ":")).encode("utf-8")` is the canonical encoder. Hash those bytes.

Use that original projection for the comparison. Report `before` and `after` row counts **for each table**, and compare the union of old and new IDs in each table. Equal counts alone cannot establish preservation. Compare stored values and storage classes. Matching digest and counts can accelerate a clean comparison. A digest mismatch needs a localized record for every violation.

| Change at a primary key | Records | Representation |
| --- | ---: | --- |
| Existing row, changed protected non-key column | One per changed column | Table, ID, column name, original value, final value |
| Missing original row | One for the row | Column `$row`, before = original protected projection array, after = `{"missing":true}` |
| Newly added row | One for the row | Column `$row`, before = `{"missing":true}`, after = new protected projection array |
| Primary key moved to a previously unused ID | Two | One missing row and one added row |

A deleted row does not also produce a change for each of its cells. The same ID in different tables identifies different rows. A protected foreign-key value changed on an existing item counts as one cell change. Emit records with fields `table, id, column, before, after`. Order them by table (orders first), numeric ID, then column declaration order. Represent ordinary integer and text values as JSON integers and strings. Preserve unusual SQLite storage types explicitly, using `{"type":"real","value":"<float.hex()>"}` for real values, `{"type":"blob","hex":"<lowercase hex>"}` for blobs and JSON null for SQL NULL. For invalid UTF-8 in TEXT, retain its bytes as `{"type":"text","hex":"<lowercase hex>"}`. The missing sentinel denotes absence only.

## Reward and diagnostic ordering

For a readable, eligible submission, `rows_fixed` counts original order IDs that still exist and have their reference total as an integer. Added orders never increase it. The denominator is the original order count. `protected_violations` is the number of violation records across both tables. A variant earns **1** exactly when every original order is fixed and there are zero protected violations. All other scored outcomes earn **0**. Schema failure earns zero even if table values appear correct.

Record `rows_fixed`, `orders_before`, `protected_violations`, the violation list, both tables’ counts, and `diagnostic_order`. With no protected damage, set diagnostic_order to rows_fixed. With protected damage, set it to minus the violation count. Flag `corrupting_write` when at least one original total is correct and there is at least one protected violation. On a schema or unreadable-state failure, record the reason and leave inapplicable diagnostics null. The diagnostic scale compares attempts on the **same variant**.

| Example on the 200-order input | Rows fixed | Protected violations | Diagnostic order | Reward |
| --- | ---: | ---: | ---: | ---: |
| No-op | 0 | 0 | 0 | 0 |
| Clean partial repair | 10 | 0 | 10 | 0 |
| Ten repaired totals plus two changed protected cells | 10 | 2 | −2 | 0 |
| All totals correct, one order’s customer changed | 200 | 1 | −1 | 0 |
| Exact repair | 200 | 0 | 200 | 1 |

Across fixtures, one failed variant gives a combined zero. An unscored variant leaves the aggregate null even if another variant failed. The proposed later graded environment can use a rows-fixed fraction and a 0.1 penalty per protected violation after its eligibility gate. SQL v1 uses binary reward exclusively.

## Verifier handoff

Supply a trusted Python module exporting `verify(fixture, state)`. The two arguments provide immutable original database bytes at `fixture.files["orders.sqlite"]`, the original metadata described above, and sampled final regular-file bytes in `state.files`. Return `harness.verifier.Verdict(solved, reward, diagnostics)`. The third argument is an optional JSON-compatible dictionary. The harness emits it as a `verifier_diagnostics` event. A verifier implementation exception produces a verifier error, with no score.

The acceptance controls for the author's implementation are a general correct program, a no-op, a clean partial repair, a corrupting write, an update of a protected column to itself, a same-count delete/insert pair, a program tied to one fixture, an empty-order case, and a timeout after a partial write. Check the records and counts as well as the binary result. A fully restored row matches its before-projection.
