"""Run the series of PLAN.md, one process after another.

Usage: python run.py SETUP.json OUTPUT_FOLDER [--once] SERIES ...

SETUP.json names the versions, the Pythons and the pages:
{"versions": {"main": ["/path/to/built/checkout/src", "commit"], ...}, "pythons": {"3.14": "/path/to/python", ...}, "pages": {"articles": "articles.jsonl", "wikis": "wikis.jsonl"}}
A version whose path is null is the one installed in that Python. Every process of a series runs alone, and the order of the versions changes with each repetition.
A process during which the computer was more than 5% slower than usual is repeated at the end of its series, unless --once is given. Both stay in the file.
"""

import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BENCH = Path(__file__).with_name("bench.py")
STEPS = ["main", "crash-fixes", "faster-python", "tokens-in-c", "tree-in-c", "c-tree"]
THREE = ["main", "faster-python", "c-tree"]
TWO = ["main", "c-tree"]
SERIES = {  # name: (job, Pythons, versions, repetitions, pages, options)
    "parse": ("parse", ["3.14"], ["0.7.3", *STEPS], 3, "articles", ["--rounds", "2"]),
    "parse-without-gc": ("parse", ["3.14"], ["main", "crash-fixes", "faster-python", "c-tree"], 3, "articles", ["--rounds", "2", "--no-gc", "--totals"]),
    "parse-pythons": ("parse", ["3.12", "3.14t", "3.15", "3.15t"], THREE, 3, "articles", ["--rounds", "2", "--totals"]),
    "wikis": ("parse", ["3.14"], TWO, 3, "wikis", ["--rounds", "5"]),
    "split": ("split", ["3.14"], ["main", "faster-python"], 3, "articles", ["--rounds", "1"]),
    "tokenize": ("tokenize", ["3.14"], ["main", "crash-fixes", "c-tree"], 3, "articles", ["--rounds", "2", "--totals"]),
    "search": ("search", ["3.14"], THREE, 3, "articles", ["--rounds", "1"]),
    "edit": ("edit", ["3.14"], THREE, 3, "articles", ["--rounds", "1", "--every", "10"]),
    "bot": ("bot", ["3.14"], THREE, 3, "articles", ["--rounds", "2", "--totals"]),
    "traced": ("traced", ["3.14"], THREE, 1, "articles", []),
    "keep": ("keep", ["3.14"], TWO, 3, "articles", []),
}


def slow(rows):
    """For each row: was the computer more than 5% slower than usual, judged by the fixed work before and after the run, for the same Python?

    With threads only the work before the run counts: many of them slow the processor down for a moment, so the work after it says nothing.
    """
    work = [row["control_s"][:1] if row["job"] == "threads" else row["control_s"] for row in rows]
    usual = {python: statistics.median(value for row, values in zip(rows, work, strict=True) if row["python"] == python for value in values) for python in {row["python"] for row in rows}}
    return [max(values) > 1.05 * usual[row["python"]] for row, values in zip(rows, work, strict=True)]


def run(setup, file, python, version, job, pages, options):
    source, commit = setup["versions"][version]
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")} | {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0"}
    if source:
        environment["PYTHONPATH"] = source
    command = [setup["pythons"][python], str(BENCH), job, setup["pages"][pages], str(file), "--label", version, "--commit", commit, *options]
    subprocess.run(command, env=environment, check=True)


def run_all(setup, file, jobs, once):
    """Run the jobs one after another, then those again that met a slow computer, up to three times."""
    for job in jobs:
        run(setup, file, *job)
    done, tries = list(jobs), 0
    while not once and tries < 3:
        rows = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()][-len(done) :]
        again = [job for job, bad in zip(done, slow(rows), strict=True) if bad]
        good = {}
        for job, bad in zip(done, slow(rows), strict=True):
            good[json.dumps(job)] = good.get(json.dumps(job), 0) + (not bad)
        again = [job for job in dict.fromkeys(map(json.dumps, again)) for _ in range(jobs.count(json.loads(job)) - good[job])]
        if not again:
            break
        print(f"the computer was slow during {len(again)} runs; running them again", flush=True)
        for job in map(json.loads, again):
            run(setup, file, *job)
            done.append(job)
        tries += 1


def turns(versions, repetitions):
    for number in range(repetitions):
        start = number % len(versions)
        yield from (versions[start:] + versions[:start])


def threads(python, counts, versions=TWO):
    return [[python, version, "threads", "articles", ["--rounds", "1", "--threads", count]] for count in counts for version in turns(versions, 3)]


def time_import(setup, file):
    rows = []
    for number in range(21):
        for version in ["nothing", *TWO]:
            source = setup["versions"][version][0] if version != "nothing" else ""
            environment = {**os.environ, "PYTHONPATH": source, "PYTHONDONTWRITEBYTECODE": "1"}
            started = time.perf_counter_ns()
            subprocess.run([setup["pythons"]["3.14"], "-c", "" if version == "nothing" else "import mwparserfromhell"], env=environment, check=True)
            if number:
                rows.append({"job": "import", "label": version, "ns": time.perf_counter_ns() - started})
    with file.open("a", encoding="utf-8") as output:
        output.writelines(json.dumps(row) + "\n" for row in rows)


SPECIAL = {
    "threads": lambda: threads("3.14t", ["1", "2", "4", "6", "8", "12", "18"]),
    "threads-3.15": lambda: threads("3.15t", ["1", "8"]),
    "threads-faster-python": lambda: threads("3.14t", ["1", "2", "4", "6", "8", "12", "18"], ["faster-python"]),
    "threads-ordinary": lambda: threads("3.14", ["1", "4"], THREE),
    "threads-few": lambda: threads("3.14t", ["1", "2", "4"]),  # For GitHub's machines, which have three or four cores.
    "peak": lambda: [["3.14", version, "peak", f"longest-{number}", []] for number in range(30) for version in turns(TWO, 2)],
}


def separate_files(setup, folder):
    """Give each of the 30 longest articles a file of its own, for the series peak."""
    lines = Path(setup["pages"]["articles"]).read_text(encoding="utf-8").splitlines(keepends=True)
    for number, line in enumerate(sorted(lines, key=lambda line: -len(json.loads(line)["text"]))[:30]):
        file = Path(folder, f"{number}.jsonl")
        file.write_text(line, encoding="utf-8")
        setup["pages"][f"longest-{number}"] = str(file)


def main():
    arguments = sys.argv[1:]
    once = "--once" in arguments
    setup, output, *wanted = [argument for argument in arguments if argument != "--once"]
    setup, output = json.loads(Path(setup).read_text(encoding="utf-8")), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    for name in wanted:
        begin, file = time.monotonic(), output / f"{name}.jsonl"
        if name == "import":
            time_import(setup, file)
        elif name in SPECIAL:
            with tempfile.TemporaryDirectory() as folder:
                if name == "peak":
                    separate_files(setup, folder)
                run_all(setup, file, SPECIAL[name](), once)
        else:
            job, pythons, versions, repetitions, pages, options = SERIES[name]
            versions = [version for version in versions if version in setup["versions"]]
            for python in pythons:
                if python in setup["pythons"]:
                    run_all(setup, file, [[python, version, job, pages, options] for version in turns(versions, repetitions)], once)
        print(f"== {name} took {time.monotonic() - begin:.0f} s", flush=True)


if __name__ == "__main__":
    main()
