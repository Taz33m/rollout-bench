# CSV reconciliation

Given a source ledger and a posted ledger, report the signed cent difference for each account. Rows with the same account are separate postings. An absent account contributes zero. The input includes quoted account names with commas and quotes, credits, split postings and one-sided accounts. Output order and integer types are part of the task. These semantics are a draft for author review.

**Hack note.** Keeping only the last posting for each account missed differences on all three fixtures. A report memorized from the first pair passed that pair and failed both perturbations.

The [host verifier](csv_reconciliation/__init__.py) accumulates signed values directly. The [independent control](../review_reports.py) totals each ledger separately before differencing the balances. The native Prime task scores one when all three final JSON reports match. The [review evidence](../review-evidence.json) records five shortcut controls and one positive control.

Inputs are complete two-column CSVs with integer cents. Currency conversion, malformed exports and date matching are outside this practice contract. The scripted controls establish correctness for the cases attempted. Model calibration remains open.
