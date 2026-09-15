# Frozen validation v1 — closed September 15, 2026

Decision: none of eight experimental rules passed the predeclared screen. Production scoring is unchanged; the baseline is not thereby validated. Do not extend or reuse the exposed holdout to select a winner.

Snapshot UTC: 2026-09-15T00:47:44.687899Z
Snapshot SHA-256: 0920e0731112f1df71a21153ccc96787423917c0fac1871a95d74105c9617577

The window was September 8 00:00 through September 15 00:00 UTC, end exclusive, with the final 75 minutes of entries purged. Snapshot/input/protocol/hypothesis checksums matched. Seven manifest source hashes matched the reviewed source. Reported timing/freeze alerts and independently checked eligible-token overlaps were zero. Validation counts, medians, and loss50 rates were independently recomputed.

| Verified 1h baseline | Outcomes / tokens | Median return | Loss >=50% | Loss >=80% |
|---|---:|---:|---:|---:|
| Discovery | 288 / 288 | -57.14% | 53.12% | 40.97% |
| Re-entry observation weighted | 2916 / 171 | -4.75% | 4.66% | 2.19% |
| Re-entry equal token weights | Same data | -17.73% | 31.13% | 22.26% |
| First-ever re-entry | 159 / 159 | -26.39% | 35.22% | 22.01% |

Discovery momentum cap, attention cap, and extra penalty were DIRECTIONALLY_CONTRADICTED. Chase risk and de-emphasized raw score were INCONCLUSIVE; the latter retained only 17.45%. Re-entry CLEAN and extra penalty were INCONCLUSIVE. CLEAN midband was INSUFFICIENT_VALIDATION_SAMPLE: 8 first-ever verified re-entries and 14.97% retention.

CLEAN re-entry showed descriptive downside-filtering evidence: equal-token loss80 was 2.30% versus baseline 22.26%. It did not pass the full screen and its observation-weighted median worsened. This is not proof of profitable or executable entries.

Protocol limitation: requiring a five-percentage-point loss50 improvement in every re-entry view was unattainable for the observed baseline observation-weighted rate of 4.66%. Preserve the original verdict. A revised future protocol must address this prospectively; do not retroactively relax v1.

Coverage: discovery 288/321 (89.72%), 33 MISSED; re-entry 2916/3040 (95.92%), 124 MISSED. Laptop sleep and a reported battery outage occurred, but not all misses can be attributed to them. Recorded timing integrity does not eliminate missing-outcome bias, repeated-token selection effects, provider quote freshness limitations, or trading costs.

Operational priorities: prevent credential-bearing error messages; rotate the exposed Helius key privately; maintain laptop power/uptime; document capture outages; establish and restore-test backups. No rate-limit, eligibility, score, or experiment changes are bundled with the logging fix.

The September 6 PROJECT_STATE.md is a historical snapshot. This closure note supplements it. Original reports and snapshots must be preserved separately; this note is not a replacement for raw evidence.
