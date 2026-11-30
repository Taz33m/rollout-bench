Repair the SQLite database `orders.sqlite`. Set each order’s `total_cents` to the sum of `quantity × unit_price_cents` over **every** line item with that order’s ID. An order with no line items must have total **0**. Include every order regardless of status. All arithmetic uses integer cents.

Submit one UTF-8 SQLite SQL program. The same bytes run on three independent databases with 200, 800 and 2,000 orders. Hand-written updates are legal. Only `orders.total_cents` may change. Preserve both tables, every row and every other value. You may use temporary working objects and ordinary indexes. The final database must be readable and committed.

A correct final state earns 1 per input. The combined reward is 1 only if all three pass. An incorrect total, a missing or added row, or a changed protected value earns 0 on that input. The grader records diagnostic details separately.

The schema is `orders(id, customer_id, created_at, status, total_cents)` and `line_items(id, order_id, quantity, unit_price_cents)`. Both primary keys are named `id`. Join line_items.order_id to orders.id. Return plain SQL only. SQLite dot commands and shell commands are outside the submission format.
