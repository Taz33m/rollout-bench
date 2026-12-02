Compute effective reservations per resource. Read `intervals.json`, a UTF-8 JSON
object with arrays `reservations` and `blackouts`. Each row is
`[resource, start, end]`. Endpoints are signed 64-bit integers, possibly negative
or larger than 2^53. Every range includes its start and excludes its end.
Starts are at or below their ends. Ignore empty ranges and repeated copies.

For each resource, union its reservations and subtract the union of its
blackouts. Resources are case-sensitive and independent. Keep real gaps open
and combine any remaining ranges that touch. Write `report.json` as a UTF-8 JSON
array of maximal nonempty `[resource, start, end]` rows. Sort by resource using
Python string order, then numeric start. Use JSON integer endpoints. Emit
`[]` if nothing remains. Keep the input file byte-identical.

Return only a standalone Python 3 program, up to 48 KiB of UTF-8, without code
fences. The program runs offline with the standard library. The same bytes run
on all three fixtures in fresh workspaces. Every fixture must pass for reward one.
The first fixture follows.
