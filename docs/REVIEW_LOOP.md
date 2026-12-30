# Review loop for false alarms

One round every one to two weeks, or after about five new alerts. Footage stays on the owner's machines. No step before 7 touches the Pi.

`S=scripts/experiments/seizure_research`, `L=data/private/research/clips-new/list-<date>.txt`; run the scripts with `uv run --project services/edge python`.

| Step | How | Done when |
|---|---|---|
| 1. Collect | `$S/fetch_round.py --sql` prints a read-only query. Save its lines as `$L`, then run `$S/fetch_round.py $L` | every checksum is ok |
| 2. Label | The owner runs `$S/label_round.py $L` and picks one behaviour per clip. The page does not say which rule fired | every clip has a label |
| 3. First look | `$S/review_round.py $L` scores the clips with the rules as they were before this round. The first result is saved once and never overwritten | saved before anyone designs on the clips |
| 4. Explain | Read the cues and the Pi's `rule comparison` log lines; write the cause per alert in DETECTION | each alert has a cause or "unknown" |
| 5. Improve offline | State the idea first, then test it on all false-alarm clips, both seizures, the seizure test scenes and ±15 % on each threshold | the gates below hold |
| 6. Record | ADR, tests, `make check`, `make check-footage`, `make pi-compat` | all pass |
| 7. Silent trial | Log-only beside the alerting rule, installed with the owner's approval | trial limits met on new events |
| 8. Alerting | New ADR and the owner's decision | |

**Gates for an idea (step 5)**
- Both recorded seizures still alert, no more than 2 s later than under the alerting rule.
- No seizure test scene that the alerting rule catches is missed or more than 10 s later.
- Fewer false-alarm clips alert, and that holds at ±15 % on each threshold.

**What replay cannot show.** Clips exist only for alerts, so replay is biased against the alerting rule, and a rule designed on these clips will look good on them. Only new events in the silent trial (step 7) count as evidence. Never change a rule while its trial runs; add a new one instead.
