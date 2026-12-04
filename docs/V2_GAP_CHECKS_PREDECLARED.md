# Gap checks for frozen validation v2 (stated in advance, committed after the headline results)

These checks and their two numbers (30 minutes, 2 hours) were stated in conversation while the v2 window was
still open. This note and the script were committed after the window closed and after the headline v2 results
(the decisions table) had been viewed, so the checks are stated-in-advance, not formally pre-registered: the
advance statement is not independently timestamped. The numbers and the script were not changed after the
results were seen. The git commit time is the record. The official v2 verdict does not depend on this note.

## Why

Collection ran on a laptop, so there were gaps: stretches when the system was off or could not reach its
data source. The v2 screen already reports coverage for every rule. These two checks ask whether the gaps
could still have tilted the comparison. They are descriptive. They never change the pre-registered v2
verdict, never let a rule pass or fail, and are run once, on the saved final snapshot.

## Check A: coverage by hour of the day

For every UTC hour, count the eligible signals (first-time and returning coins together) and the share with
a verified 1h result. "Thin hours" are hours with fewer than half the average number of signals.

Read: even coverage means the gaps did not skew the time of day. Uneven coverage means the result mostly
describes the hours the system was running, and the write-up will say so.

## Check B: leave out the aftermath of gaps

- A gap is 30 minutes or more with no recorded signal.
- The aftermath is the 2 hours that start when the first signal after a gap is recorded.
- Any coin whose first-ever retained signal falls in an aftermath is dropped entirely, including its later
  returning-coin results. Coins first seen after a gap can be older than usual, because the system missed
  their launch.
- The same screen as the official run is then applied to what is left, rule by rule.

Read: the same verdicts mean the gaps did not drive the result. A rule that is DIRECTIONALLY_SUPPORTED in the
official run but not here is reported as "supported but fragile". A rule that passes only without the
aftermath is not a pass; the official verdict stands.

## Fixed numbers

30 minutes, 2 hours, UTC hours, one run. These are not command-line options and are not tuned afterwards.

## Files

- `diagnostics/v2_gap_checks.py`: the script.
- `tests/test_v2_gap_checks.py`: its tests.
- this note.

None is on the v2 fingerprint list, so no locked file changes.

## Run (once, after the final v2 run, on its saved snapshot)

```sh
docker exec meme_outcome_worker python -B -m diagnostics.v2_gap_checks \
  --snapshot-in /app/reports/<final snapshot file>.json
```

The script refuses to run on a snapshot taken before the window has closed and settled.

## Limits

Gaps are inferred from missing signals, so an unusually quiet market looks like a gap. That only drops a
little more data. Dropping coins is a stress test, not a better estimate.
