#!/usr/bin/env python3
"""Entry generator: fastest CSV dedupe sprint in Node (make.fun).

Writes /output/entry.txt containing one short Node.js program (main.mjs
in spirit) that deduplicates CSV rows.  The generated program is the
entry; this file only emits it and, on request, proves it.

Generated-program contract
--------------------------
* Reads  /input/<id>.in   where <id> is process.argv[2].
* Writes /output/<id>.out.
* Header printed once, unchanged (and seeded into the seen-set, so a
  later row identical to the header can never print it a second time).
* Exact duplicate data rows removed, compared as whole lines, keeping
  the first occurrence and the original order.
* A single trailing empty line is ignored; further trailing empty
  lines are ordinary (deduplicated) rows.
* CRLF line endings are normalised to LF; every output line ends in LF.
* Empty input produces empty output.

Why the generated program is fast and lean
------------------------------------------
A straightforward solution splits the whole file into an array of
lines, probes a Set twice per row (has, then add), collects survivors
in a second array, and joins them in another pass.  The generated
program instead makes one indexOf scan over the input string: no
split array, no survivor array, no join pass.  Each row costs exactly
one Set operation -- add() -- and the row is new iff the set grew,
which replaces the usual has()+add() pair of hash lookups with one.
Output accumulates as a V8 rope (string concatenation), flattened
once by the write.  The only allocations per row are the row slice
itself (unavoidable: it is the Set key) and, for survivors, its rope
node.  Nothing is imported beyond node:fs.

Run modes
---------
* ``python3 main.py``            -- write the entry (grader path).
* ``python3 main.py --self-test``-- also run the edge-case suite and
  the benchmark below (needs node on PATH; skipped gracefully if not).
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time

# ---------------------------------------------------------------------------
# The entry: a complete Node.js program, 1..1000 characters (gate).
# Keep it readable first, lean second: every line earns its place.
# ---------------------------------------------------------------------------
ENTRY = """// main.mjs: one scan, no split/join arrays, one Set probe per row (set
// grows only on first sight). Header once; whole-line dupes dropped,
// first/order kept; CRLF to LF; one trailing blank line ignored.
import {readFileSync, writeFileSync} from 'node:fs';
const id = process.argv[2], s = readFileSync(`/input/${id}.in`, 'utf8');
let end = s.length - (s.endsWith('\\n') ? 1 : 0), out = '', i = 0, first = true;
const seen = new Set(), cut = s.lastIndexOf('\\n', end - 1);
if (cut >= 0 && end - cut < 3 && (end - cut === 1 || s.charCodeAt(end - 1) === 13)) end = cut;
while (s && i <= end) {
  let j = s.indexOf('\\n', i); if (j < 0 || j > end) j = end;
  const row = s.slice(i, j > i && s.charCodeAt(j - 1) === 13 ? j - 1 : j);
  if (first) { out = row + '\\n'; seen.add(row); first = false; }
  else { const n = seen.size; seen.add(row); if (seen.size > n) out += row + '\\n'; }
  if (j === end) break; i = j + 1;
}
writeFileSync(`/output/${id}.out`, out);
"""

# The naive baseline the entry is benchmarked against: split the file
# into an array, has()+add() per row, collect, join.  Correct, but it
# allocates two arrays and probes the set twice per surviving row.
NAIVE = """import { readFileSync, writeFileSync } from 'node:fs';
const id = process.argv[2];
const s = readFileSync(`/input/${id}.in`, 'utf8');
if (!s) { writeFileSync(`/output/${id}.out`, ''); process.exit(0); }
const lines = s.split('\\n');
if (lines[lines.length - 1] === '') lines.pop();
if (lines.length > 1 && lines[lines.length - 1].replace(/\\r$/, '') === '')
  lines.pop();
const seen = new Set(), out = [];
lines.forEach((raw, k) => {
  const row = raw.endsWith('\\r') ? raw.slice(0, -1) : raw;
  if (k === 0) { seen.add(row); out.push(row); }
  else if (!seen.has(row)) { seen.add(row); out.push(row); }
});
writeFileSync(`/output/${id}.out`, out.join('\\n') + '\\n');
"""


def check_gate(entry):
    """Assert the sealed gate: UTF-8 text, 1..1000 chars, not blank."""
    assert isinstance(entry, str)
    assert 1 <= len(entry) <= 1000, f"entry is {len(entry)} chars"
    assert entry.strip(), "entry is only white space"
    entry.encode("utf-8")  # raises if not encodable
    assert "/input/${id}.in" in entry, "entry must read /input/<id>.in"
    assert "/output/${id}.out" in entry, "entry must write /output/<id>.out"
    assert "process.argv[2]" in entry, "id must come from process.argv[2]"
    return len(entry)


def reference(text):
    """Pure-Python oracle implementing the same contract, for tests.

    Mirrors the generated program exactly, including seeding the
    seen-set with the header and ignoring one trailing empty line.
    """
    if text == "":
        return ""
    end = len(text) - (1 if text.endswith("\n") else 0)
    cut = text.rfind("\n", 0, end)
    segment = text[cut + 1:end] if cut >= 0 else None
    if segment in ("", "\r"):
        end = cut
    body = text[:end]
    lines = body.split("\n") if body or text else []
    rows = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    seen = set()
    out = []
    for k, row in enumerate(rows):
        if k == 0:
            seen.add(row)
            out.append(row)
        elif row not in seen:
            seen.add(row)
            out.append(row)
    return "".join(row + "\n" for row in out)


# Edge cases: (name, input, expected output).  Expected values are
# written out by hand from the contract, then cross-checked against
# the oracle above, so a shared misunderstanding cannot pass silently
# unless it also matches the hand-written expectation.
EDGE_CASES = [
    ("empty input", "", ""),
    ("header only, no newline", "a,b", "a,b\n"),
    ("header only, newline", "a,b\n", "a,b\n"),
    ("header only, CRLF", "a,b\r\n", "a,b\n"),
    ("blank header line", "\n", "\n"),
    ("blank header, trailing blank ignored", "\n\n", "\n"),
    ("basic dedupe keeps first and order",
     "h\nx\ny\nx\nz\ny\n", "h\nx\ny\nz\n"),
    ("no final newline on last row", "h\nx\nx", "h\nx\n"),
    ("header repeated as data row prints once",
     "a,b\n1,2\na,b\n1,2\n", "a,b\n1,2\n"),
    ("CRLF normalised, dupes across endings",
     "h\r\nx\r\ny\nx\r\n", "h\nx\ny\n"),
    ("lone CR before final row end", "h\nx\r", "h\nx\n"),
    ("one trailing empty line ignored", "h\nx\n\n", "h\nx\n"),
    ("one trailing CRLF empty line ignored", "h\r\nx\r\n\r\n", "h\nx\n"),
    ("two trailing empty lines: one survives",
     "h\nx\n\n\n", "h\nx\n\n"),
    ("internal empty rows deduplicated",
     "h\n\nx\n\n\n", "h\n\nx\n"),
    ("whole-line compare: spaces matter",
     "h\na b\na  b\na b\n", "h\na b\na  b\n"),
    ("quoted commas are just characters",
     'h\n"a,b",1\n"a,b",1\n"a",b\n', 'h\n"a,b",1\n"a",b\n'),
    ("unicode rows", "h\ncaf\u00e9\ncaf\u00e9\n\u65e5\u672c\n",
     "h\ncaf\u00e9\n\u65e5\u672c\n"),
    ("case-sensitive compare", "h\nA\na\nA\n", "h\nA\na\n"),
    ("all rows duplicate", "h\nx\nx\nx\nx\n", "h\nx\n"),
    ("trailing spaces preserved", "h \nx \nx\nx \n", "h \nx \nx\n"),
]


def localised(program, root):
    """Point a program's /input and /output at a temp sandbox.

    The entry hard-codes the judge's paths; for local tests we rewrite
    just those two prefixes in a scratch copy.  The shipped entry text
    is never modified.
    """
    return (program
            .replace("/input/", root + "/input/")
            .replace("/output/", root + "/output/"))


def run_program(node, program, text, root, tag):
    """Run one Node program on one input; return its output text."""
    os.makedirs(os.path.join(root, "input"), exist_ok=True)
    os.makedirs(os.path.join(root, "output"), exist_ok=True)
    script = os.path.join(root, f"{tag}.mjs")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(localised(program, root))
    with open(os.path.join(root, "input", "case.in"),
              "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    subprocess.run([node, script, "case"], check=True,
                   capture_output=True, text=True, timeout=60)
    with open(os.path.join(root, "output", "case.out"),
              encoding="utf-8", newline="") as fh:
        return fh.read()


def run_edge_cases(node):
    """Run every edge case through the real generated Node program."""
    passed = 0
    with tempfile.TemporaryDirectory() as root:
        for name, text, expected in EDGE_CASES:
            assert reference(text) == expected, (
                f"oracle disagrees with hand-written case: {name}")
            got = run_program(node, ENTRY, text, root, "entry")
            assert got == expected, (
                f"{name}: input={text!r} expected={expected!r} got={got!r}")
            passed += 1
    print(f"edge cases: {passed}/{len(EDGE_CASES)} passed")
    return passed


def fuzz_cases(count=48, seed=20261217):
    """Deterministic pseudo-random inputs for oracle comparison.

    A tiny LCG (no imports, same cases on every machine) builds files
    from a small row pool -- so duplicates, header repeats and blank
    rows are frequent -- with mixed LF/CRLF endings, optional final
    newline, and 0-3 trailing blank lines.  These are exactly the
    shapes where hand-rolled line scanning usually goes wrong:
    off-by-one at the final terminator, treating a trailing blank as
    a row (or swallowing two), and stripping a CR that is data.
    """
    pool = ["a,b", "1,2", "3,4", "", "x", "a,b", "1,2 ", "caf\u00e9,9"]
    state = seed

    def rnd(n):
        nonlocal state
        state = (state * 1103515245 + 12345) % (2 ** 31)
        return state % n

    cases = []
    for _ in range(count):
        rows = [pool[rnd(len(pool))] for _ in range(rnd(14))]
        text = ""
        for row in rows:
            text += row + ("\r\n" if rnd(3) == 0 else "\n")
        if text and rnd(4) == 0:
            text = text.rstrip("\r\n")  # last row loses its terminator
        text += "\n" * rnd(4)  # extra trailing blank lines, maybe none
        cases.append(text)
    cases += ["\r", "\r\n", "h\r", "h\n\r", "h\r\n\r", ",\n,\n,\n"]
    return cases


def run_fuzz(node):
    """Compare the generated Node program with the oracle on fuzz."""
    cases = fuzz_cases()
    with tempfile.TemporaryDirectory() as root:
        for text in cases:
            got = run_program(node, ENTRY, text, root, "entry")
            want = reference(text)
            assert got == want, (
                f"fuzz mismatch: input={text!r} want={want!r} got={got!r}")
    print(f"fuzz: {len(cases)}/{len(cases)} cases match the oracle")
    return len(cases)


def synthetic(rows=200_000, distinct=50_000, width=1):
    """Large deterministic input with a chosen duplicate profile.

    ``distinct`` controls how many different rows exist: far below
    ``rows`` is duplicate-heavy (Set hits dominate), equal to ``rows``
    is all-unique (Set growth and output size dominate), and 1 is the
    degenerate all-same file.  ``width`` pads each row with repeated
    fields so long-row hashing/slicing costs show up too.  Row order
    is spread by a Knuth multiplicative hash, so duplicates are not
    conveniently adjacent.
    """
    lines = ["id,name,city,score"]
    for i in range(rows):
        k = (i * 2654435761) % distinct
        row = f"{k},name{k},city{k % 97},{k % 1000}"
        lines.append(",".join([row] * width))
    return "\n".join(lines) + "\n"


BENCH_SHAPES = [
    # (label, rows, distinct, width): the profiles a dedupe tool
    # actually meets, from mostly-duplicates to no duplicates at all.
    ("duplicate-heavy", 200_000, 50_000, 1),
    ("all-unique", 200_000, 200_000, 1),
    ("all-same", 200_000, 1, 1),
    ("long rows", 50_000, 12_500, 8),
]


def time_program(node, program, text, root, tag, repeats=3):
    """Best-of-N wall time for one Node program on one input.

    Script and input are written once, outside the timed region;
    only the Node subprocess itself is timed, so Python file I/O
    cannot dilute the comparison.  Both programs get identical
    bytes and identical treatment, startup cost included for both.
    Returns (best_seconds, output_text).
    """
    os.makedirs(os.path.join(root, "input"), exist_ok=True)
    os.makedirs(os.path.join(root, "output"), exist_ok=True)
    script = os.path.join(root, f"{tag}.mjs")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(localised(program, root))
    with open(os.path.join(root, "input", "case.in"),
              "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    best = None
    for _ in range(repeats):
        start = time.perf_counter()
        subprocess.run([node, script, "case"], check=True,
                       capture_output=True, text=True, timeout=120)
        elapsed = time.perf_counter() - start
        best = elapsed if best is None else min(best, elapsed)
    with open(os.path.join(root, "output", "case.out"),
              encoding="utf-8", newline="") as fh:
        return best, fh.read()


def run_benchmark(node, repeats=3):
    """Time entry vs naive split/Set/join across input shapes.

    Correctness is asserted before speed is reported: on every shape
    the entry, the naive baseline and the Python oracle must agree
    byte for byte.  The summary line totals the shapes, which is the
    number that matters -- a program that wins one profile by
    losing another has not won anything.
    """
    totals = {"entry": 0.0, "naive": 0.0}
    with tempfile.TemporaryDirectory() as root:
        for label, rows, distinct, width in BENCH_SHAPES:
            text = synthetic(rows, distinct, width)
            entry_t, entry_out = time_program(
                node, ENTRY, text, root, "entry", repeats)
            naive_t, naive_out = time_program(
                node, NAIVE, text, root, "naive", repeats)
            assert entry_out == naive_out == reference(text), \
                f"outputs differ on shape {label}"
            totals["entry"] += entry_t
            totals["naive"] += naive_t
            kept = entry_out.count("\n")
            print(f"  {label}: {rows:,} rows -> {kept:,} kept; "
                  f"entry {entry_t * 1000:.0f} ms vs "
                  f"naive {naive_t * 1000:.0f} ms")
    ratio = totals["naive"] / totals["entry"]
    print(f"benchmark total: entry {totals['entry'] * 1000:.0f} ms vs "
          f"naive split/Set/join {totals['naive'] * 1000:.0f} ms "
          f"({ratio:.2f}x, best of {repeats} per shape, incl. startup)")
    return totals["entry"], totals["naive"]


def self_test():
    """Full local proof: gate, edge cases, fuzz, benchmark.

    Order matters: the gate first (a program that cannot be judged
    is not worth testing), then hand-written edge cases, then fuzz
    against the oracle, and only then speed -- correctness first,
    exactly as the judge weighs it.
    """
    size = check_gate(ENTRY)
    print(f"gate: entry is {size} chars (limit 1000)")
    node = shutil.which("node")
    if node is None:
        print("node not on PATH: skipping Node edge cases and benchmark")
        for name, text, expected in EDGE_CASES:
            assert reference(text) == expected, name
        print(f"oracle-only check: {len(EDGE_CASES)} cases consistent")
        return
    run_edge_cases(node)
    run_fuzz(node)
    run_benchmark(node)


def write_entry():
    """Write /output/entry.txt (or ./entry.txt outside the grader)."""
    check_gate(ENTRY)
    out_dir = "/output" if os.path.isdir("/output") else os.getcwd()
    path = os.path.join(out_dir, "entry.txt")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(ENTRY)
    print(f"wrote {path} ({len(ENTRY)} chars)")
    return path


def main(argv):
    write_entry()
    if "--self-test" in argv or os.environ.get("SELF_TEST"):
        self_test()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
