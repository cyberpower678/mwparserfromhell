"""Work out the tables of README.md from the results.

Usage: python tables.py RESULTS_FOLDER            print them
       python tables.py RESULTS_FOLDER README.md  write each between its markers, <!-- table NAME --> and <!-- end -->

RESULTS_FOLDER is results, or a folder that run.py wrote to.
"""

import json
import re
import statistics
import sys
from functools import cache
from pathlib import Path

from run import slow

PAGES = Path(__file__).parents[1] / "pages.json"
FOLDER = PAGES.with_name("results")
LINES_OF_C = {"0.7.3": 6288, "main": 6289, "crash-fixes": 6325, "faster-python": 6289, "tokens-in-c": 6065, "tree-in-c": 6848, "c-tree": 7345}  # All .c and .h files in src at that commit.
COMPUTERS = {"linux-x86-64": "Linux, x86-64", "linux-arm": "Linux, ARM", "windows": "Windows", "macos-intel": "Mac, Intel"}


def python_of(row):
    return row["python"].split()[0] + ("t" if "free-threading" in row["python"] else "")


@cache
def rows(name):
    """The runs of one series on the main computer, without those that met a slow computer (see PLAN.md)."""
    folder = FOLDER / "mac" if (FOLDER / "mac").is_dir() else FOLDER
    found = [json.loads(line) for line in (folder / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
    if "control_s" in found[0]:
        found = [row for row, bad in zip(found, slow(found), strict=True) if not bad]
    return found


def pick(found, label, python=None, threads=None):
    found = [row for row in found if row["label"] == label and python in (None, python_of(row)) and threads in (None, row.get("threads"))]
    assert found, (label, python, threads)
    return found


def seconds(found, step=None):
    """The median of the processes, each the median of its rounds; and the lowest and highest process."""
    values = [statistics.median(row["steps_ns"][step] if step else row["rounds_ns"]) / 1e9 for row in found]
    return statistics.median(values), min(values), max(values)


def differs(old, new):
    """No overlap, and medians at least 3% apart."""
    return (new[2] < old[1] or old[2] < new[1]) and abs(new[0] / old[0] - 1) >= 0.03


def times(old, new):
    """How many times as fast, or that the runs do not show a difference."""
    if not differs(old, new):
        return "no difference"
    factor = old[0] / new[0]
    return f"{factor:.1f}" if factor < 9.95 else f"{factor:.0f}"


def show(value):
    return f"{value[0]:.{2 if value[0] >= 0.1 else 3}f}"


def as_code(step):
    """The name of a step with its code marked as such."""
    return re.sub(r'"(\w+)"|(\{\{[\w ]+\}\}|<\w+>|[\w.]+\(\w*\))', lambda match: f"`{match[1] or match[2]}`", step)


def table(head, lines):
    align = ["---", *["---:"] * (len(head) - 1)]
    return "\n".join("| " + " | ".join(map(str, line)) + " |" for line in [head, align, *lines])


def page_times(name, pages):
    """For main and c-tree: a function that adds up the times of some pages for each process, and gives the median of the processes in milliseconds.

    pages.json has the lengths and languages of the pages, in the same order.
    """
    found = {label: pick(rows(name), label) for label in ("main", "c-tree")}
    assert all(len(row["pages_ns"]) == len(pages) for processes in found.values() for row in processes), "some pages of pages.json were not measured"
    return lambda label, chosen: statistics.median(sum(row["pages_ns"][number] for number in chosen) for row in found[label]) / 1e6


def steps():
    names = {
        "0.7.3": "0.7.3 from PyPI", "main": "**main** (`8375823`)", "crash-fixes": "`crash-fixes`", "faster-python": "`faster-python`",
        "tokens-in-c": "`c-tree`, first step: text and tokens in C", "tree-in-c": "`c-tree`, second step: the tree in C too", "c-tree": "**`c-tree`**, with the last step: tree to text in C",
    }
    main, lines, there = seconds(pick(rows("parse"), "main")), [], {row["label"] for row in rows("parse")}
    for label, name in names.items():
        if label not in there:  # prepare.py does not install the package from PyPI.
            continue
        value = seconds(pick(rows("parse"), label))
        lines.append([name, show(value), f"{value[0] / 3:.2f} ms", "" if label == "main" else times(main, value), f"{LINES_OF_C[label]:,}" if label in LINES_OF_C else ""])
    return table(["Version", "3,000 articles, seconds", "One article, on average", "Times as fast as main", "Lines of C"], lines)


def pythons():
    lines = []
    for python in ("3.12.14", "3.14.8", "3.14.8t", "3.15.0rc3", "3.15.0rc3t"):
        found = rows("parse" if python == "3.14.8" else "parse-pythons")
        old, middle, new = (seconds(pick(found, label, python)) for label in ("main", "faster-python", "c-tree"))
        lines.append([python.replace("t", " free-threaded") if python.endswith("t") else python, show(old), show(middle), show(new), times(old, new)])
    return table(["Python", "main", "`faster-python`", "`c-tree`", "`c-tree`: times as fast"], lines)


def operations():
    lines = []
    for title, name in (("One whole job: parse, add missing archive links, back to text", "bot"), ("search", "search"), ("edit", "edit")):
        found = rows(name)
        for step in found[0]["steps_ns"] if name != "bot" else [None]:
            old, middle, new = (seconds(pick(found, label), step) for label in ("main", "faster-python", "c-tree"))
            lines.append([title if step is None else as_code(step), show(old), show(middle), show(new), times(old, middle), times(old, new)])
    return table(["What", "main", "`faster-python`", "`c-tree`", "`faster-python`: times as fast", "`c-tree`: times as fast"], lines)


def threads():
    lines = []
    for name, python, counts in (("threads", "3.14.8t", (1, 2, 4, 6, 8, 12, 18)), ("threads-3.15", "3.15.0rc3t", (1, 8)), ("threads-ordinary", "3.14.8", (1, 4))):
        for count in counts:
            old, new = (seconds(pick(rows(name), label, python, count)) for label in ("main", "c-tree"))
            middle = "" if name == "threads-3.15" else f"{3000 / seconds(pick(rows('threads-faster-python' if name == 'threads' else name), 'faster-python', python, count))[0]:,.0f}"
            lines.append([python.replace("t", " free-threaded") if python.endswith("t") else python, count, f"{3000 / old[0]:,.0f}", middle, f"{3000 / new[0]:,.0f}", times(old, new)])
    return table(["Python", "Threads", "main", "`faster-python`", "`c-tree`", "`c-tree`: times as fast"], lines)


def lengths():
    texts = json.loads(PAGES.read_text(encoding="utf-8"))["articles"]
    size, added, lines = [entry["characters"] for entry in texts], page_times("parse", texts), []
    limits = [0, 2_000, 5_000, 10_000, 20_000, 50_000, 10**9]
    for low, high in zip(limits, limits[1:]):
        chosen = [number for number, characters in enumerate(size) if low <= characters < high]
        old, new = (added(label, chosen) / len(chosen) for label in ("main", "c-tree"))
        name = f"under {high:,}" if not low else f"{low:,} and more" if high == 10**9 else f"{low:,} to {high:,}"
        lines.append([name, len(chosen), f"{old:.2f}", f"{new:.3f}", f"{old / new:.1f}"])
    return table(["Characters", "Articles", "main, ms per article", "`c-tree`, ms per article", "Times as fast"], lines)


def wikis():
    pages = json.loads(PAGES.read_text(encoding="utf-8"))["wikis"]
    added, lines = page_times("wikis", pages), []
    for wiki in dict.fromkeys(entry["wiki"] for entry in pages):
        chosen = [number for number, entry in enumerate(pages) if entry["wiki"] == wiki]
        old, new = (added(label, chosen) for label in ("main", "c-tree"))
        lines.append([wiki.split(".")[0], f"{sum(pages[number]['characters'] for number in chosen):,}", f"{old:.1f}", f"{new:.1f}", f"{old / new:.1f}"])
    return table(["Wikipedia", "Characters in 20 articles", "main, ms", "`c-tree`, ms", "Times as fast"], lines)


def memory():
    def line(title, old, new):
        return [title, f"{old:,.0f} MB", f"{new:,.0f} MB", f"{100 * (new / old - 1):+.1f}%"]

    def process(found, label):
        """What the process needs beyond what it had before: per article the median of the runs, then the sum over the articles."""
        found = pick(found, label)
        return sum(statistics.median(row["peak_bytes"] - row["before_bytes"] for row in found if row["pages_sha256"] == pages) for pages in {row["pages_sha256"] for row in found}) / 1e6

    asked = [pick(rows("traced"), label)[0]["peak_bytes"] for label in ("main", "c-tree")]
    size = [page["characters"] for page in json.loads(PAGES.read_text(encoding="utf-8"))["articles"]]
    longest = sorted(range(len(size)), key=size.__getitem__)[-30:]
    lines = [line("Parsing, what the code asks for: every article, added up", *(sum(values) / 1e6 for values in asked))]
    lines.append(line("Parsing, what the code asks for: the 30 longest, added up", *(sum(values[number] for number in longest) / 1e6 for values in asked)))
    for name, title in (("peak", "Parsing, what the process needs: the 30 longest, added up"), ("keep", "All finished trees, what the process needs")):
        found = [json.loads(row) for row in (FOLDER / "github" / "memory-linux-x86-64" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
        for computer, series in (("on the Mac", rows(name)), ("on Linux" + " (2,999 articles)" * (name == "keep"), found)):
            lines.append(line(f"{title}, {computer}", *(process(series, label) for label in ("main", "c-tree"))))
    return table(["Memory", "main", "`c-tree`", "Difference"], lines)


def github():
    lines = []
    for folder, name in COMPUTERS.items():
        def found(series, folder=folder):
            return [json.loads(line) for line in (FOLDER / "github" / folder / f"{series}.jsonl").read_text(encoding="utf-8").splitlines()]

        parse, bot, many = found("parse"), found("bot"), found("threads-few")
        old, middle, new = (seconds(pick(parse, label)) for label in ("main", "faster-python", "c-tree"))
        four = [seconds(pick(many, label, threads=4)) for label in ("main", "c-tree")]
        lines.append([name, show(old), show(middle), show(new), times(old, new), times(*(seconds(pick(bot, label)) for label in ("main", "c-tree"))), times(*four)])
    return table(["GitHub's machine", "main, s", "`faster-python`, s", "`c-tree`, s", "Times as fast: `parse()`", "Times as fast: whole bot job", "Times as fast: `parse()` in four threads, free-threaded"], lines)


TABLES = {function.__name__: function for function in (steps, pythons, operations, threads, lengths, wikis, memory, github)}


def main():
    global FOLDER
    FOLDER = Path(sys.argv[1]).resolve()
    text = Path(sys.argv[2]).read_text(encoding="utf-8") if len(sys.argv) > 2 else None
    for name, function in TABLES.items():
        if text is None:
            try:
                print(f"\n## {name}\n\n{function()}")
            except (FileNotFoundError, AssertionError) as error:
                print(f"\n## {name}: not measured ({error})")
        elif f"<!-- table {name} -->" in text:
            text, count = re.subn(rf"(<!-- table {name} -->\n).*?(<!-- end -->)", lambda match, made=function(): f"{match[1]}{made}\n{match[2]}", text, flags=re.S)
            assert count == 1, name
    if text is not None:
        Path(sys.argv[2]).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
