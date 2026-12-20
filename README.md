# Fastest CSV Dedupe Sprint in Node

[![make.fun · u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96](https://make.fun/badge/u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96.svg)](https://make.fun/bounty/u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96?utm_source=github&utm_medium=readme&utm_campaign=u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96) [![rank](https://make.fun/badge/u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96/IqbalRebel21/musecloe-csvdedupe-final-20261217/rank.svg)](https://make.fun/bounty/u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96) [![reward](https://make.fun/badge/u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96/IqbalRebel21/musecloe-csvdedupe-final-20261217/reward.svg)](https://make.fun/bounty/u-jackxyz72-fastest-csv-dedupe-sprint-in-node-23c99a96)

A short Node.js program that deduplicates CSV rows: header printed once
unchanged, exact duplicate data rows removed keeping the first occurrence
and original order, rows compared as whole lines, a single trailing empty
line ignored, CRLF normalised, and every output line newline-terminated.
Empty input produces empty output.

## How it works

`main.py` writes the entry program to `/output/entry.txt`. The generated
Node program reads `/input/<id>.in` (id from `process.argv[2]`) and writes
`/output/<id>.out`.

Instead of the straightforward split-into-an-array, `has()` + `add()` per
row, collect-and-join approach, it makes one `indexOf` scan over the input
string: no split array, no survivor array, no join pass. Each row costs
exactly one Set operation — `add()` — and the row is new iff the set grew,
halving the hash lookups. Output accumulates as a string rope, flattened
once by the write.

## Verify

```sh
python3 main.py --self-test
```

This checks the 1–1000 character gate, runs 21 hand-written edge cases and
54 seeded fuzz cases through the generated Node program against a Python
oracle, and benchmarks it against a naive split/Set/join baseline on four
large-input shapes (duplicate-heavy, all-unique, all-same, long rows),
asserting byte-identical output on every shape.
