"""Summarize a benchmark run.

Reads the Locust CSVs written by ``run_benchmark.sh`` and prints a comparison
table. The warm-up stage is excluded: the numbers come from the per-second
history, not from the aggregate, so JIT and connection-pool effects do not end
up in the comparison.

Usage::

    python3 loadtest/summarize.py loadtest/results/20261213-180000

The script is deliberately small. Locust already writes the statistics; this
only reshapes them into a table that can be read across implementations and
across load levels. It is not a dashboard.
"""

from __future__ import annotations

import csv
import pathlib
import sys

#: Seconds of the first stage that are warm-up. Must match ``WARMUP_SECONDS`` in
#: the locustfile.
WARMUP_SECONDS = 30


def read_history(path: pathlib.Path) -> list[dict]:
    """Per-second samples of one run."""
    if not path.is_file():
        return []
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def read_stats(path: pathlib.Path) -> list[dict]:
    """Aggregate rows of one run, one per request name."""
    if not path.is_file():
        return []
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _float(row: dict, key: str) -> float:
    try:
        return float(row.get(key) or 0)
    except ValueError:
        return 0.0


def _int(row: dict, key: str) -> int:
    try:
        return int(float(row.get(key) or 0))
    except ValueError:
        return 0


def measured_rows(history: list[dict]) -> list[dict]:
    """History rows after the warm-up, one per second.

    Locust writes one row per second per request name, with cumulative counters.
    The warm-up is the first ``WARMUP_SECONDS`` seconds, so the measured window
    is everything after it. Only the aggregate rows are kept and they are
    de-duplicated by timestamp: the per-name rows would repeat the same second
    many times and inflate the window.
    """
    if not history:
        return []

    samples = [row for row in history if row.get("Name") == "Aggregated"]
    if not samples:
        samples = history

    seen: set[str] = set()
    unique: list[dict] = []
    for row in samples:
        stamp = row.get("Timestamp") or ""
        if stamp in seen:
            continue
        seen.add(stamp)
        unique.append(row)

    return unique[WARMUP_SECONDS:]


def summarize_run(label: str, stats_path: pathlib.Path, history_path: pathlib.Path) -> list[str]:
    """One block of the summary for one run."""
    stats = read_stats(stats_path)
    history = measured_rows(read_history(history_path))

    lines = [f"=== {label} ==="]

    if not stats:
        lines.append("  no statistics (the run did not produce a CSV)")
        return lines

    # The aggregate row is the one with an empty Name.
    aggregate = next((row for row in stats if not row.get("Name")), None)
    if aggregate is not None:
        lines.append(
            f"  requests={_int(aggregate, 'Request Count')} "
            f"failures={_int(aggregate, 'Failure Count')} "
            f"avg={_float(aggregate, 'Average Response Time'):.1f} ms "
            f"p95={_float(aggregate, '95%'):.1f} ms"
        )

    if history:
        # The measured window, from the per-second samples. This is what the
        # comparison uses: the aggregate above still contains the warm-up.
        last = history[-1]
        lines.append(
            f"  measured window: {len(history)} s, "
            f"{_float(last, 'Requests/s'):.1f} rps at the end, "
            f"{_float(last, 'Failures/s'):.1f} fps at the end"
        )

    # Per request name, so the three implementations can be compared row by row.
    lines.append("")
    lines.append(f"  {'request':<58} {'reqs':>7} {'fails':>6} {'avg ms':>8} {'p95 ms':>8}")
    for row in sorted(stats, key=lambda entry: entry.get("Name") or ""):
        name = row.get("Name") or "(aggregate)"
        if not name or name == "(aggregate)":
            continue
        lines.append(
            f"  {name:<58} {_int(row, 'Request Count'):>7} "
            f"{_int(row, 'Failure Count'):>6} "
            f"{_float(row, 'Average Response Time'):>8.1f} "
            f"{_float(row, '95%'):>8.1f}"
        )

    return lines


def summarize(results: pathlib.Path) -> str:
    """The whole summary of one results directory."""
    lines: list[str] = []
    lines.append(f"benchmark results: {results.name}")
    lines.append(f"warm-up excluded: first {WARMUP_SECONDS} s of every run")
    lines.append("")

    parallel_stats = results / "parallel_stats.csv"
    parallel_history = results / "parallel_stats_history.csv"
    if parallel_stats.is_file():
        lines.extend(summarize_run("parallel", parallel_stats, parallel_history))
        lines.append("")

    for name in ("python", "dotnet", "rust"):
        stats = results / f"sequential_{name}_stats.csv"
        history = results / f"sequential_{name}_stats_history.csv"
        if stats.is_file():
            lines.extend(summarize_run(f"sequential {name}", stats, history))
            lines.append("")

    if len(lines) <= 3:
        lines.append("no CSV found; did the run finish?")

    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: summarize.py <results-directory>", file=sys.stderr)
        return 2

    results = pathlib.Path(argv[1])
    if not results.is_dir():
        print(f"error: {results} is not a directory", file=sys.stderr)
        return 2

    text = summarize(results)
    print(text)

    # Written next to the CSVs so a run is self-describing.
    (results / "summary.txt").write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
