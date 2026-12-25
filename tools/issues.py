"""Time the examples of four open issues with one version.

Usage: python issues.py OUTPUT.jsonl --label NAME --commit HASH [--pages FOLDER]

FOLDER holds the two pages that the issues name, as text: 286.txt is revision 69784 of simple.wikipedia.org, 195.txt is revision 537209 of
wiki.archlinux.org, "Wireless network configuration" as it was on the day of the issue. Without it only issues 364 and 128 are tried.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import mwparserfromhell
from bench import control, process_peak


def expand(code):
    """The first code of issue 195: replace every template with its first argument."""
    for template in code.ifilter_templates(recursive=code.RECURSE_OTHERS):
        if template.has(1):
            replacement = template.get(1).value
            expand(replacement)
        else:
            replacement = ""
        code.replace(template, replacement)


def insert_near_the_end(code):
    """Issue 128 is about finding the place for an insertion in a long list of nodes: 200 insertions, all near the end of 8,000 nodes."""
    for node in list(code.nodes)[-200:]:
        code.insert_after(node, "x")


def best(call, prepare=lambda: None, tries=3):
    """The best of three. A call that takes more than two seconds is made only once."""
    result = None
    for _ in range(tries):
        argument = prepare()
        begin = time.perf_counter()
        call(argument)
        took = time.perf_counter() - begin
        result = min(result or took, took)
        if took > 2:
            break
    return round(result, 5)


def main():
    arguments = argparse.ArgumentParser(usage=__doc__)
    arguments.add_argument("output", type=Path)
    arguments.add_argument("--label", required=True)
    arguments.add_argument("--commit", required=True)
    arguments.add_argument("--pages", type=Path)
    options = arguments.parse_args()
    row = {"job": "issues", "label": options.label, "commit": options.commit, "python": sys.version, "control_s": [control()]}
    if options.pages:
        text = (options.pages / "286.txt").read_text(encoding="utf-8")
        before = process_peak()
        row["286"] = {"characters": len(text), "seconds": best(mwparserfromhell.parse, lambda: text, 1), "more_memory_mb": round((process_peak() - before) / 1e6, 1)}
        text = (options.pages / "195.txt").read_text(encoding="utf-8")
        row["195"] = {copies: {"templates": len(mwparserfromhell.parse(text * copies).filter_templates(recursive=False)), "seconds": best(expand, lambda copies=copies: mwparserfromhell.parse(text * copies))} for copies in (1, 4)}
    row["364"] = {f"{size} KB": best(mwparserfromhell.parse, lambda size=size: "{{a|" * (size * 256)) for size in (4, 8, 16, 32)}
    row["128"] = best(insert_near_the_end, lambda: mwparserfromhell.parse("{{a}}b" * 4000))
    row["control_s"].append(control())
    with options.output.open("a", encoding="utf-8") as output:
        output.write(json.dumps(row) + "\n")
    print(row["label"], {key: row[key] for key in ("286", "195", "364", "128") if key in row})


if __name__ == "__main__":
    main()
