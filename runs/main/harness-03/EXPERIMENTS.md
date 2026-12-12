# Experiment log

Append-only memory of optimisation attempts. Read it fully at the start of a
session. One entry per experiment; record failures as carefully as successes.

Template:

```
## E<n>: <short name>        status: planned | kept | reverted
Hypothesis: what cost it removes and why behaviour is unchanged
Change: files/functions touched (commit hash if kept)
check.sh: pass/fail (+ first mismatch if any)
bench (capped geomean / uncapped / slowest workload): before -> after
Reviewer findings: ...
Lesson: ...
```

## Baseline (original code)

dev bench: 1.00x by definition. Run `devtools/bench.sh` once to see absolute times.

## Experiments
