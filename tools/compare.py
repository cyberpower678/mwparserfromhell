"""Do two versions return the same? Fingerprints of the tokens, the tree and the text for real pages and for made-up and damaged ones.

Usage: python compare.py OUTPUT.jsonl PAGES.jsonl [PAGES.jsonl ...] --label NAME --commit HASH [--jobs N] [--rows FILE]

PYTHONPATH says which version is used. The output gets one line with a SHA-256 of all fingerprints, which has to be the same for every version. --rows writes every single
fingerprint, to find an input that differs.
"""

import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from mwparserfromhell import parser
from mwparserfromhell.nodes import Node, extras
from mwparserfromhell.smart_list import SmartList
from mwparserfromhell.wikicode import Wikicode

MARKUP = """{{ }} {{{ }}} [[ ]] [ ] | = '' ''' ''''' * # : ; ---- {| |} || !! ! <ref> </ref> </ref␣> <ref␣name=a/> <ref␣name="a␣b"> <ref␣name="a<b"␣/> <REF␣group='n'> <references>
</references> <references/> <br> <br/> </br> <li> <td> <div␣class='x'␣id␣=␣y␣> </div> <!-- --> <nowiki> </nowiki> <nowiki/> <pre> </pre> <math> </math> &nbsp; &#107; &#x6b; &#X6B; & ;
http://a.example/x [http://a.example␣b] [http://a.example] {{cite␣web|url=https://a.test|title=A}} {{x| {{sfn|a|2= //b mailto:a a b=c é 漢 😀 İ ==␣h␣== == < > " ' / <b style="a:b"␣ text␣
<onlyinclude> </onlyinclude> <includeonly> </includeonly> <noinclude> </noinclude> <page-collection> </page-collection> <syntaxhighlight␣lang="x"> </syntaxhighlight>""".replace("\n", " ").split(" ")
MARKUP = [piece.replace("␣", " ") for piece in MARKUP] + [
    "\n", " ", "\t", "\x00", "\ue000", "\n|-", "\n|", "\n!", "\n{|\n", "\n|}", "\n== h ==\n", "<gallery>\n", "\n</gallery>", "File:A.png|cap", "[https://d.test\u3000D]",
]
NESTED = {"template": ("{{a|", "}}"), "link": ("[[a|", "]]"), "tag": ("<b>", "</b>"), "ref": ("<ref>", "</ref>"), "argument": ("{{{a|", "}}}"), "table": ("\n{|\n|-\n| a\n", "\n|}\n"),
          "italics": ("''a", "''"), "address": ("[http://a.b ", "]")}
CONTEXTS = (0, 0, 0, 0x80, 0x01, 0x20, 0x4000000)  # The library itself starts with 0 or EXT_LINK_URI, 0x80. The others are unusual.


def made_up(count):
    rng = random.Random(1)
    return ["".join(rng.choices(MARKUP, k=rng.randint(1, 30))) for _ in range(count)]


def damaged(count, pages):
    """Pieces of real pages with some markup removed, added or repeated, so that the tokenizer has to go back."""
    rng = random.Random(2)
    result = []
    for _ in range(count):
        text = rng.choice(pages)
        start = rng.randrange(max(1, len(text)))
        text = text[start : start + rng.randint(20, 2500)]
        for _ in range(rng.randint(1, 6)):
            where, kind = rng.randrange(len(text) + 1), rng.random()
            if kind < 0.4:
                text = text[:where] + text[where + rng.randint(1, 12) :]
            elif kind < 0.8:
                text = text[:where] + rng.choice(MARKUP) + text[where:]
            else:
                text = text[:where] + text[max(0, where - rng.randint(1, 40)) : where] + text[where:]
        result.append(text)
    return result


def nested():
    """Nesting up to and beyond the depth limit, closed and not, and long runs of one character."""
    result = []
    for opening, closing in NESTED.values():
        for depth in (1, 2, 5, 38, 39, 40, 41, 99, 100, 101, 102, 130):
            result += ["x " + opening * depth + "y" + closing * depth + " z", "x " + opening * depth + "y"]
    for character in "a漢😀={}['-\n *<&|\x00":
        for count in (31, 32, 33, 64, 300):
            run = character * count
            result += [run, "{{a" + run + "}} [[" + run + "]] <b>" + run + "</b>"]
    return result


def tree(value):
    """Everything in a tree as plain lists: classes, attributes and their order, and whether both tags of a pair are the same object."""
    if isinstance(value, (Wikicode, Node, extras.Parameter, extras.Attribute)):
        same = "_tag" in value.__dict__ and value._tag is value._closing_tag
        return [type(value).__name__, [(name, tree(item)) for name, item in value.__dict__.items()], same]
    if isinstance(value, (SmartList, list)):
        return [type(value).__name__, [tree(item) for item in value]]
    return [type(value).__name__, value]


def attempt(function, *arguments):
    try:
        return function(*arguments)
    except Exception as error:
        return f"{type(error).__name__}: {error}"


def fingerprint(job):
    text, context, skip_style_tags = job
    tokens = attempt(lambda: [(type(token).__name__, sorted(token.items()), list(token)) for token in parser.CTokenizer().tokenize(text, context, skip_style_tags)])
    code = attempt(lambda: parser.Parser().parse(text, context, skip_style_tags))
    result = (tokens, code) if isinstance(code, str) else (tokens, attempt(tree, code), attempt(str, code))
    return hashlib.sha256(repr(result).encode("utf-8", "surrogatepass")).hexdigest()[:24]


def fingerprints(jobs):
    sys.setrecursionlimit(20000)
    return [fingerprint(job) for job in jobs]


def main():
    arguments = argparse.ArgumentParser(usage=__doc__)
    arguments.add_argument("output", type=Path)
    arguments.add_argument("pages", type=Path, nargs="+")
    arguments.add_argument("--label", required=True)
    arguments.add_argument("--commit", required=True)
    arguments.add_argument("--jobs", type=int, default=4)
    arguments.add_argument("--rows", type=Path)
    options = arguments.parse_args()
    pages = [json.loads(line)["text"] for file in options.pages for line in file.read_text(encoding="utf-8").split("\n") if line]
    jobs = [(text, 0, False) for text in pages + nested()]
    jobs += [(text, CONTEXTS[number % len(CONTEXTS)], number % 5 == 4) for number, text in enumerate(made_up(180_000) + damaged(60_000, pages))]
    parts = [jobs[start :: options.jobs * 8] for start in range(options.jobs * 8)]
    rows = [""] * len(jobs)
    with ProcessPoolExecutor(options.jobs) as pool:
        for start, part in enumerate(pool.map(fingerprints, parts)):
            rows[start :: options.jobs * 8] = part
    if options.rows:
        options.rows.write_text("\n".join(rows) + "\n")
    row = {"label": options.label, "commit": options.commit, "python": sys.version, "real_pages": len(pages), "made_up_or_damaged": len(jobs) - len(pages),
           "different_fingerprints": len(Counter(rows)), "sha256_of_all": hashlib.sha256("".join(rows).encode()).hexdigest()}
    with options.output.open("a", encoding="utf-8") as output:
        output.write(json.dumps(row) + "\n")
    print(row["label"], row["real_pages"], "real pages,", row["made_up_or_damaged"], "others:", row["sha256_of_all"][:16])


if __name__ == "__main__":
    main()
