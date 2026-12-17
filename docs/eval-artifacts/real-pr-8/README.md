# real-pr-8 pilot artifact

This is an n=8, one-trial, real-PR negative pilot for false-positive analysis.
It is not a recall benchmark and has no baseline/repeats.

`manifest.json` records the dataset sha256, PR URLs, diff sha256, token use,
finding counts and severity/category breakdown. The diffs and traces stay
outside git because `reports/` is ignored; the manifest plus public PR URLs
are the reproducible index.

Caveat: the 8 PRs were labeled negative by the project owner; the run still
produced 17 findings (11 style, 6 bug/security, only 1 major), so the
negative label is coarse. Do not report 5/8 as a hallucination rate.
