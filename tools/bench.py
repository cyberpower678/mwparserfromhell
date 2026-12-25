"""Measure one version of mwparserfromhell: one process, one job, one line of JSON added to a file.

Usage: python bench.py JOB PAGES.jsonl OUTPUT.jsonl --label NAME --commit HASH [--rounds N] [--every N] [--threads N] [--page N] [--no-gc] [--totals]

PYTHONPATH says which version is measured. PAGES.jsonl has one page per line, an object with "wiki", "id" and "text" (see fetch_pages.py).

parse     parse(text) for every page, one after another; each tree is thrown away at once
tokenize  CTokenizer().tokenize(text) for every page
split     the two halves of parse() apart: the C tokenizer, then the Python builder
search    what programs do with a page: turn it back into text, search it, read arguments; each step timed on its own
edit      what programs change in a page; each step timed on its own, on a new tree
bot       one whole job: parse, add an archive link to every citation that has none, turn it back into text
threads   parse() for every page by --threads threads that share the pages
traced    memory of every page, counted by tracemalloc: at the peak of parse(), and of the finished tree
peak      memory of the process while it parses page number --page of the longest ones
keep      memory of the process with the trees of all pages in it
"""

import argparse
import contextlib
import gc
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import mwparserfromhell
from mwparserfromhell.parser import CTokenizer

clock = time.perf_counter_ns


def control():
    """Seconds for a fixed piece of work that has nothing to do with the library. It shows if the computer was slower during a run."""
    best = None
    for _ in range(3):
        begin, value = clock(), 0
        for number in range(1_000_000):
            value ^= number * 7
        best = min(best or 1 << 62, clock() - begin)
    return best / 1e9


def timed_rounds(call, items, options):
    """The nanoseconds of every call. What it returns is freed within the measured time, as in a program that has no more use for it."""
    for item in items[:200]:
        call(item)
    result = []
    for _ in range(options.rounds):
        times = []
        for item in items:
            begin = clock()
            call(item)
            times.append(clock() - begin)
        result.append(times)
    return summed(result, options)


def summed(rounds, options):
    """The nanoseconds of each round, and unless --totals was given the median of each page."""
    row = {"rounds_ns": list(map(sum, rounds))}
    return row if options.totals else row | {"pages_ns": [int(statistics.median(times)) for times in zip(*rounds, strict=True)]}


def parse(texts, options):
    return timed_rounds(mwparserfromhell.parse, texts, options)


def tokenize(texts, options):
    return timed_rounds(lambda text: CTokenizer().tokenize(text), texts, options)


def split(texts, options):
    from mwparserfromhell.parser.builder import Builder

    result = {"C tokenizer": [], "Python builder": []}
    for number in range(options.rounds + 1):
        first = second = 0
        for text in texts if number else texts[:200]:
            begin = clock()
            tokens = CTokenizer().tokenize(text)
            middle = clock()
            Builder().build(tokens)
            first, second = first + middle - begin, second + clock() - middle
        if number:
            result["C tokenizer"].append(first)
            result["Python builder"].append(second)
    return {"steps_ns": result}


def outermost(code):
    return code.filter_templates(recursive=code.RECURSE_OTHERS)


def read_arguments(code):
    return [str(template.get("url").value) for template in code.filter_templates() if template.has("url")]


def add_argument(code):
    for template in code.filter_templates():
        if template.has("url") and not template.has("archive-url"):
            template.add("archive-url", "https://web.archive.org/web/2026/" + str(template.get("url").value).strip())
            template.add("archive-date", "2026-12-25")


def replace(code):
    for template in outermost(code):
        code.replace(template, "{{x}}")


def replace_string(code):
    for string in list(dict.fromkeys(map(str, outermost(code))))[:20]:
        with contextlib.suppress(ValueError):  # Gone when it held a template that was replaced before it.
            code.replace(string, "{{x}}")


def insert(code):
    for template in outermost(code):
        code.insert_after(template, "{{dead link}}")


def remove(code):
    for tag in code.filter_tags(recursive=code.RECURSE_OTHERS, matches=lambda node: node.tag == "ref"):
        code.remove(tag)


SEARCHES = {
    "str(code)": str,
    "filter_templates()": lambda code: code.filter_templates(),
    "filter_wikilinks()": lambda code: code.filter_wikilinks(),
    "filter_external_links()": lambda code: code.filter_external_links(),
    "filter_tags()": lambda code: code.filter_tags(),
    "filter_text()": lambda code: code.filter_text(),
    'find every {{cite web}} with name.matches()': lambda code: code.filter_templates(matches=lambda node: node.name.matches("cite web")),
    'read the "url" of every template': read_arguments,
    "get_sections()": lambda code: code.get_sections(),
    "strip_code()": lambda code: code.strip_code(),
}
EDITS = {
    "add() two arguments to every citation without them": add_argument,
    "replace() every outer template": replace,
    "replace() up to 20 templates by their text": replace_string,
    "insert_after() every outer template": insert,
    "remove() every <ref>": remove,
}


def add_result(results, name, found):
    text = found if isinstance(found, str) else str(len(found)) + "".join(map(str, found))
    results.update((name + text).encode("utf-8", "surrogatepass"))


def search(texts, options):
    """The nanoseconds of each step for all pages. Parsing is not counted."""
    totals, results = {name: [] for name in SEARCHES}, hashlib.sha256()
    for number in range(options.rounds + 1):
        times = dict.fromkeys(SEARCHES, 0)
        for text in texts if number else texts[:200]:
            code = mwparserfromhell.parse(text)
            for name, call in SEARCHES.items():
                begin = clock()
                found = call(code)
                times[name] += clock() - begin
                if number == 1:
                    add_result(results, name, found)
                del found
        if number:
            for name, value in times.items():
                totals[name].append(value)
    return {"steps_ns": totals, "sha256_of_all_results": results.hexdigest()}


def edit(texts, options):
    """The nanoseconds of each step for all pages. Each step gets a new tree. Parsing is not counted."""
    totals, results = {name: [] for name in EDITS}, hashlib.sha256()
    for number in range(options.rounds + 1):
        times = dict.fromkeys(EDITS, 0)
        for text in texts if number else texts[:20]:
            for name, call in EDITS.items():
                code = mwparserfromhell.parse(text)
                begin = clock()
                call(code)
                times[name] += clock() - begin
                if number == 1:
                    add_result(results, name, str(code))
        if number:
            for name, value in times.items():
                totals[name].append(value)
    return {"steps_ns": totals, "sha256_of_all_results": results.hexdigest()}


def bot(texts, options):
    def job(text):
        code = mwparserfromhell.parse(text)
        add_argument(code)
        return str(code)

    return timed_rounds(job, texts, options) | {"sha256_of_all_results": hashlib.sha256("".join(map(job, texts)).encode("utf-8", "surrogatepass")).hexdigest()}


def threads(texts, options):
    for text in texts[:200]:
        mwparserfromhell.parse(text)
    totals = []
    for _ in range(options.rounds):
        pending, lock, start = iter(texts), threading.Lock(), threading.Barrier(options.threads + 1)

        def work():
            start.wait()
            while True:
                with lock:
                    text = next(pending, None)
                if text is None:
                    return
                mwparserfromhell.parse(text)

        workers = [threading.Thread(target=work) for _ in range(options.threads)]
        for worker in workers:
            worker.start()
        start.wait()
        begin = clock()
        for worker in workers:
            worker.join()
        totals.append(clock() - begin)
    return {"threads": options.threads, "rounds_ns": totals}


def traced(texts, options):
    import tracemalloc

    mwparserfromhell.parse("{{a|b=c}} [[d|e]] <ref name=f>[http://g h]</ref> ''i'' &amp; <!-- j -->\n== k ==\n")
    peaks, trees = [], []
    for text in texts:
        tracemalloc.start()
        code = mwparserfromhell.parse(text)
        now, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peaks.append(peak)
        trees.append(now)
        del code
    return {"peak_bytes": peaks, "tree_bytes": trees}


def process_peak():
    """The most memory this process ever had in use, in bytes. Not on Windows."""
    import resource

    used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return used if sys.platform == "darwin" else used * 1024


def peak(texts, options):
    (text,) = texts
    mwparserfromhell.parse(text[:2000])
    before, begin = process_peak(), clock()
    code = mwparserfromhell.parse(text)
    took, after = clock() - begin, process_peak()
    return {"page": options.page, "characters": len(text), "ns": took, "before_bytes": before, "peak_bytes": after, "nodes": len(code.nodes)}


def keep(texts, options):
    mwparserfromhell.parse(texts[0][:2000])
    before = process_peak()
    trees = [mwparserfromhell.parse(text) for text in texts]
    return {"before_bytes": before, "peak_bytes": process_peak(), "trees": len(trees)}


def read_pages(options):
    """The texts, and the SHA-256 of the file. For the job peak only the one page, or the memory for the others would hide what it needs."""
    digest, texts, lengths = hashlib.sha256(), [], []
    with options.pages.open("rb") as file:
        for number, line in enumerate(file):
            digest.update(line)
            text = json.loads(line)["text"]
            lengths.append((len(text), number))
            if options.job != "peak" and number % options.every == 0:
                texts.append(text)
    if options.job == "peak":
        wanted = sorted(lengths)[-1 - options.page][1]
        with options.pages.open("rb") as file:
            texts = [json.loads(line)["text"] for number, line in enumerate(file) if number == wanted]
    return texts, digest.hexdigest()


JOBS = {job.__name__: job for job in (parse, tokenize, split, search, edit, bot, threads, traced, peak, keep)}


def processor():
    try:
        if sys.platform == "darwin":
            return subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, check=True).stdout.strip()
        if sys.platform == "linux":
            lines = Path("/proc/cpuinfo").read_text().splitlines()
            return next((line.split(":", 1)[1].strip() for line in lines if line.startswith("model name")), platform.machine())
    except (OSError, subprocess.CalledProcessError):
        pass
    return platform.processor()


def main():
    arguments = argparse.ArgumentParser(usage=__doc__)
    arguments.add_argument("job", choices=JOBS)
    arguments.add_argument("pages", type=Path)
    arguments.add_argument("output", type=Path)
    arguments.add_argument("--label", required=True)
    arguments.add_argument("--commit", required=True)
    arguments.add_argument("--rounds", type=int, default=3)
    arguments.add_argument("--threads", type=int, default=1)
    arguments.add_argument("--page", type=int, default=0)
    arguments.add_argument("--every", type=int, default=1)
    arguments.add_argument("--no-gc", action="store_true")
    arguments.add_argument("--totals", action="store_true")
    options = arguments.parse_args()
    if CTokenizer is None:
        raise SystemExit("this version has no C tokenizer")
    texts, digest = read_pages(options)
    if options.no_gc:
        gc.disable()
    started, before = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), control()
    result = JOBS[options.job](texts, options)
    row = {
        "job": options.job, "label": options.label, "commit": options.commit, "pages": len(texts),
        "characters": sum(map(len, texts)), "pages_sha256": digest, "rounds": options.rounds,
        "garbage_collection": gc.isenabled(), "python": sys.version, "gil": getattr(sys, "_is_gil_enabled", lambda: True)(),
        "system": f"{platform.system()} {platform.release()} {platform.machine()}", "processor": processor(), "cores": os.cpu_count(),
        "started": started, "control_s": [before, control()], "load": getattr(os, "getloadavg", tuple)(), **result,
    }
    options.output.parent.mkdir(parents=True, exist_ok=True)
    with options.output.open("a", encoding="utf-8") as output:
        output.write(json.dumps(row, separators=(",", ":")) + "\n")
    shown = {"seconds": row["rounds_ns"]} if "rounds_ns" in row else row.get("steps_ns", {})
    shown = {name: round(statistics.median(values) / 1e9, 3) for name, values in shown.items()}
    print(options.job, options.label, shown or {name: value for name, value in result.items() if isinstance(value, int)}, flush=True)


if __name__ == "__main__":
    main()
