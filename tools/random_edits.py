"""Do two versions behave the same when a page is searched and changed? Random steps on random small pages, through the public methods.

Usage: python random_edits.py OUTPUT.jsonl --label NAME --commit HASH [--pages N] [--jobs N] [--rows FILE] [--fix-main]

After every step the text of the page and of its sections is written down, and what the step returned or which error it raised. The output gets one line with a SHA-256 of all that.
--fix-main repairs the two bugs that faster-python fixes, by exchanging two search functions of main. With it, every version has to give the same SHA-256.
"""

import argparse
import hashlib
import json
import random
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mwparserfromhell
from mwparserfromhell import nodes, wikicode
from mwparserfromhell.wikicode import Wikicode

FEW = ["{{a}}", "[[z]]", "x", "{{a}}", "[[z]]", "{{b|{{a}}[[z]]{{a}}}}", "<b>[[z]]{{a}}{{a}}[[z]]</b>", "\n== h ==\n", " "]  # Repeats a lot, which is hard for a search by text.
MANY = [*FEW, "foo", "bar ", "\n", "{{b|c}}", "{{b|c|d=e}}", "{{a|{{b}}{{a}}}}", "[[z|y]]", "[[z|{{a}}]]", "''i''", "'''b'''", "<ref name=n>r {{a}}</ref>", "<br/>", "&amp;", "<!-- c -->",
        "\n=== k ===\n", "\n= one =\n", "\n* li\n", "\n{|\n| t\n|}\n", "http://u.org", "[http://u.org v]", "{{{arg|def}}}", "{{b|1=c|c}}", "|", "=", "]]", "{{"]
VALUES = ["", "new", "{{n}}", "{{n|1}}x", "[[z]]", "a {{b|c}} d", None, 7, "\n== new ==\n", ["p", "{{q}}"]]
TYPES = [None, nodes.Template, nodes.Text, nodes.Tag, nodes.Wikilink, nodes.Heading, nodes.Node, (nodes.Template, nodes.Text), (nodes.Tag, nodes.Comment), nodes.ExternalLink]
RECURSIVE = [True, False, Wikicode.RECURSE_OTHERS]


def fix_main():
    """main's two search functions, with the smallest change that repairs each bug."""
    strong = Wikicode._do_strong_search

    def do_strong_search(self, obj, recursive=True):
        if not isinstance(obj, nodes.Node) or not recursive:
            return strong(self, obj, recursive)
        for node in self.nodes:
            for context, child in self._get_children(node, contexts=True):
                if obj is child:
                    if context is None:  # It was "not context", which is also true for a context without text.
                        context = self
                    index = context.index(child)
                    return context, slice(index, index + 1)
        raise ValueError(obj)

    def do_weak_search(self, obj, recursive):
        obj = wikicode.parse_anything(obj)
        if not obj or obj not in self:
            raise ValueError(obj)
        results, contexts = [], [self]
        while contexts:
            context = contexts.pop()
            i = len(context.nodes) - 1
            while i >= 0:
                node = context.get(i)
                if obj.get(-1) == node:
                    for j in range(-len(obj.nodes), -1):
                        if i + j + 1 < 0 or obj.get(j) != context.get(i + j + 1):  # The first half is new. Without it, the index goes on at the end of the list.
                            break
                    else:
                        i -= len(obj.nodes) - 1
                        results.append((True, context, slice(i, i + len(obj.nodes))))
                elif recursive and obj in node:
                    contexts.extend(node.__children__())
                i -= 1
        if not results:
            if not recursive:
                raise ValueError(obj)
            results.append((False, self, slice(0, len(self.nodes))))
        return results

    Wikicode._do_strong_search, Wikicode._do_weak_search = do_strong_search, do_weak_search


def everything(code):
    """All nodes of a tree, and all lists of nodes."""
    found, contexts = [], [code]
    for node in list(code.nodes):
        found.append(node)
        for child in node.__children__():
            more_nodes, more_contexts = everything(child)
            found += more_nodes
            contexts += more_contexts
    return found, contexts


def target(rng, code, held):
    """Something to look for: a node, a list of nodes, or a text that is there, partly there, or not there."""
    found, contexts = everything(code)
    kind = rng.random()
    if kind < 0.45 and found:
        node = rng.choice(found)
        return node if kind < 0.3 else str(node)
    if kind < 0.6:
        siblings = rng.choice(contexts).nodes
        if siblings:
            start = rng.randrange(len(siblings))
            return "".join(str(siblings[(start + step) % len(siblings)]) for step in range(min(rng.randint(1, 3), len(siblings))))  # Neighbors, also around the end.
    if kind < 0.7 and str(code):
        start = rng.randrange(len(str(code)))
        return str(code)[start : start + rng.randint(1, 6)]
    if kind < 0.8:
        return rng.choice(MANY)
    return rng.choice(contexts if kind < 0.9 else held)


def value(rng, code):
    found, _ = everything(code)
    return mwparserfromhell.parse(str(rng.choice(found))) if found and rng.random() < 0.15 else rng.choice(VALUES)


def loop(code, start, recursive, forcetype, change, most):
    """Change the page while going through it."""
    seen = []
    for node in start.ifilter(recursive=recursive, forcetype=forcetype):
        seen.append(str(node))
        if len(seen) > 40:
            break
        if change == "remove":
            code.remove(node)
        elif len(seen) <= most:
            code.replace(node, "{{n}}y") if change == "replace" else code.insert_after(node, "w{{n}}")
    return seen


def change_list(items, how, index, start, stop, step):
    if how == "get":
        return items[index]
    if how == "pop":
        return items.pop(index)
    if how == "delete":
        del items[index]
    elif how == "set":
        items[index] = nodes.Text("T")
    elif how == "reverse":
        items.reverse()
    elif how == "slice":
        return items[start:stop:step]
    elif how == "delete slice":
        del items[start:stop:step]
    elif how == "set slice":
        items[start:stop:step] = [nodes.Text(str(number)) for number in range(abs(index))]
    elif how == "append to slice":
        items = items[start:stop:step]
        items.append(nodes.Text("S"))
        return [len(items), items[0], items[-1]]
    return list(items)


def change_template(template, how, name, new):
    if how == "add":
        return template.add(name, new)
    if how == "get":
        return template.get(name)
    if how == "update":
        return template.update({name: new, "z": 1})
    return template.remove(name, keep_field=how == "remove, keep field")


def one_step(rng, code, held):
    """The name of a random step, and a function that does it."""
    start = rng.choice(held) if rng.random() < 0.4 else code
    name = rng.choice(["replace", "replace", "remove", "remove", "insert_before", "insert_after", "append", "insert", "set", "index", "contains", "get_ancestors",
                       "filter", "filter", "loop", "list", "list", "sections", "template", "text"])
    if name in ("replace", "insert_before", "insert_after"):
        arguments, options = (target(rng, code, held), value(rng, code)), {"recursive": rng.random() < 0.8}
        return name, lambda: getattr(start, name)(*arguments, **options)
    if name in ("remove", "index"):
        wanted, recursive = target(rng, code, held), rng.random() < 0.8
        return name, lambda: getattr(start, name)(wanted, recursive=recursive)
    if name in ("contains", "get_ancestors"):
        wanted = target(rng, code, held)
        return name, lambda: getattr(start, name)(wanted)
    if name == "append":
        new = value(rng, code)
        return name, lambda: start.append(new)
    if name in ("insert", "set"):
        index, new = rng.randint(-3, 5), value(rng, code)
        return name, lambda: getattr(start, name)(index, new)
    if name == "filter":
        options = {"recursive": rng.choice(RECURSIVE), "forcetype": rng.choice(TYPES), "matches": rng.choice([None, None, "a", re.compile("Z|b"), lambda node: len(str(node)) > 3])}
        return name, lambda: start.filter(**options)
    if name == "loop":
        arguments = rng.choice(RECURSIVE), rng.choice([nodes.Template, nodes.Text, nodes.Tag, None, nodes.Wikilink]), rng.choice(["remove", "replace", "insert"]), rng.randint(1, 4)
        return name, lambda: loop(code, start, *arguments)
    if name == "list":
        how = rng.choice(["get", "pop", "delete", "set", "reverse", "slice", "delete slice", "set slice", "append to slice"])
        arguments = rng.randint(-4, 5), rng.choice([None, -2, 0, 1, 2]), rng.choice([None, -1, 1, 3, 9]), rng.choice([None, None, 1, 2])
        return f"{name}: {how}", lambda: change_list(start.nodes, how, *arguments)
    if name == "sections":
        options = {"levels": rng.choice([None, [2], [1, 2], (3,)]), "flat": rng.random() < 0.3, "include_lead": rng.choice([None, True, False]), "include_headings": rng.random() < 0.8}

        def sections():
            found = start.get_sections(**options)
            held.extend(found[:3])
            del held[8:]
            return found

        return name, sections
    if name == "template":
        templates = [node for node in everything(code)[0] if isinstance(node, nodes.Template)]
        if not templates:
            return "nothing", lambda: None
        arguments = rng.choice(templates), rng.choice(["add", "get", "update", "remove", "remove, keep field"]), rng.choice(["1", "2", "d", "k"]), rng.choice(["v", "a|b", "a=b", "", "{{n}}"])
        return f"{name}: {arguments[1]}", lambda: change_template(*arguments)
    how = rng.choice(["strip_code", "get_tree", "upper"])
    return how, lambda: getattr(start, how)()


def shown(result):
    return "[" + ", ".join(map(shown, result)) + "]" if isinstance(result, (list, tuple)) else f"{type(result).__name__}:{result}"


def attempt(function):
    try:
        return function()
    except Exception as error:
        try:
            return f"{type(error).__name__}({error})"
        except Exception as second:  # The text of the error is a tree that cannot be turned into text.
            return f"{type(error).__name__}, {type(second).__name__}"


def one_page(seed):
    """The fingerprint of what happens to one page, and the number of steps."""
    rng = random.Random(seed)
    code = mwparserfromhell.parse("".join(rng.choices(FEW if seed % 4 else MANY, k=rng.randint(1, 9))), skip_style_tags=rng.random() < 0.2)
    held = [code, *(code.get_sections()[:4] if rng.random() < 0.7 else [])]
    log, steps = [str(code)], rng.randint(1, 5)
    for _ in range(steps):
        name, step = one_step(rng, code, held)
        log.append(f"{name}: {attempt(lambda step=step: shown(step()))!r} {attempt(lambda: [str(part) for part in held])!r}")
    return hashlib.sha256("\n".join(log).encode("utf-8", "surrogatepass")).hexdigest()[:24], steps


def some_pages(job):
    first, last, fix = job
    if fix:
        fix_main()
    return [one_page(seed) for seed in range(first, last)]


def main():
    arguments = argparse.ArgumentParser(usage=__doc__)
    arguments.add_argument("output", type=Path)
    arguments.add_argument("--label", required=True)
    arguments.add_argument("--commit", required=True)
    arguments.add_argument("--pages", type=int, default=300_000)
    arguments.add_argument("--jobs", type=int, default=4)
    arguments.add_argument("--rows", type=Path)
    arguments.add_argument("--fix-main", action="store_true")
    options = arguments.parse_args()
    size = options.pages // (options.jobs * 4) + 1
    jobs = [(first, min(first + size, options.pages), options.fix_main) for first in range(0, options.pages, size)]
    with ProcessPoolExecutor(options.jobs, max_tasks_per_child=1) as pool:
        rows = [row for part in pool.map(some_pages, jobs) for row in part]
    if options.rows:
        options.rows.write_text("\n".join(row[0] for row in rows) + "\n")
    row = {"label": options.label + (" with the two fixes" if options.fix_main else ""), "commit": options.commit, "python": sys.version, "pages": len(rows), "steps": sum(row[1] for row in rows),
           "sha256_of_all": hashlib.sha256("".join(row[0] for row in rows).encode()).hexdigest()}
    with options.output.open("a", encoding="utf-8") as output:
        output.write(json.dumps(row) + "\n")
    print(row["label"], row["pages"], "pages,", row["steps"], "steps:", row["sha256_of_all"][:16])


if __name__ == "__main__":
    main()
