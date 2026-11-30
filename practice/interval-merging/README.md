# Interval merging

Return the union of occupied integer time ranges separately for each resource. The intervals are half-open. Touching endpoints merge, empty intervals contribute no time, and real gaps stay open. Inputs include unordered, nested and duplicated ranges. These semantics are a draft for author review.

**Hack note.** Bridging every gap passed the fixture that already contained a connecting reservation. The other two fixtures retained real gaps, so the submission’s overall reward was zero.

The [host verifier](interval_merging/__init__.py) sweeps sorted intervals. The [independent control](../review_reports.py) enumerates occupied integer ticks and groups them back into maximal ranges. The native Prime task scores all three final JSON outputs together. The [review evidence](../review-evidence.json) records five shortcut controls and one positive control.

The control assumes small integer coordinates. Dates, time zones and fractional endpoints are outside this practice contract. Model calibration remains open.
