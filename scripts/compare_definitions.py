# Copyright (C) 2012-2025 Ben Kurtovic <ben.kurtovic@gmail.com>
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""
Compares the lists in definitions.py and definitions.c with those of MediaWiki.

Run this by hand now and then, for example before a release. It downloads two files
of MediaWiki's source code, or takes them from the folder of a copy:

    python scripts/compare_definitions.py [../mediawiki]

A name that is only here can be from an older MediaWiki, like "img". HTML_TAGS is all
lists of HTML tags together, because only a specification of HTML says how to sort them.
The lists of other tags are left out, because most of these come from extensions. So is
PARSER_FUNCTIONS, because MediaWiki does not say which functions take any text.
"""

from __future__ import annotations

import re
import runpy
import sys
from pathlib import Path
from urllib.request import urlopen

LIBRARY = Path(__file__).resolve().parent.parent / "src" / "mwparserfromhell"
MEDIAWIKI = "https://raw.githubusercontent.com/wikimedia/mediawiki/master"
HTML_LISTS = ("HTML_FORMATTING", "HTML_INLINE", "HTML_BLOCKS", "HTML_OPTIONAL")


def read_python() -> dict[str, set[str]]:
    """Return the lists in definitions.py, with URI schemes like "http://"."""
    lists = runpy.run_path(str(LIBRARY / "definitions.py"))
    return {
        "URI_SCHEMES": {
            name + ("://" if slashes else ":")
            for name, slashes in lists["URI_SCHEMES"].items()
        },
        "SINGLE": set(lists["SINGLE"]),
        "SINGLE_ONLY": set(lists["SINGLE_ONLY"]),
        "HTML_TAGS": {tag for name in HTML_LISTS for tag in lists[name]},
    }


def read_c() -> dict[str, set[str]]:
    """Return the same lists from definitions.c."""
    source = (LIBRARY / "parser" / "ctokenizer" / "definitions.c").read_text()
    lists = {}
    for name, body in re.findall(r"(\w+)\[\] = \{(.*?)\}", source, re.DOTALL):
        lists[name] = set(re.findall(r'"(\w+)"', body))
    optional = lists["URI_SCHEMES_AUTHORITY_OPTIONAL"]
    return {
        "URI_SCHEMES": {
            name + (":" if name in optional else "://") for name in lists["URI_SCHEMES"]
        },
        "SINGLE": lists["SINGLE"],
        "SINGLE_ONLY": lists["SINGLE_ONLY"],
        "HTML_TAGS": {tag for name in HTML_LISTS for tag in lists[name]},
    }


def read_mediawiki(address: str) -> dict[str, set[str]]:
    """Return the same lists from the source code of MediaWiki."""

    def read(path: str) -> str:
        with urlopen(f"{address}/{path}") as file:
            return file.read().decode("utf-8")

    def find(source: str, start: str) -> set[str]:
        match = re.search(start + r"\s*\[(.*?)\]", source, re.DOTALL)
        if not match:
            sys.exit(f"MediaWiki has changed, there is no {start!r} any more")
        return set(re.findall(r"'([^']+)'", match[1]))

    config = read("includes/MainConfigSchema.php")
    sanitizer = read("includes/Parser/Sanitizer.php")
    single = find(sanitizer, r"\$htmlsingle =")
    single_only = find(sanitizer, r"\$htmlsingleonly =")
    pairs = find(sanitizer, r"\$htmlpairsStatic =") | find(sanitizer, r"\$htmlnest =")
    return {
        # "//" alone is only valid in brackets, and both tokenizers know it
        "URI_SCHEMES": find(config, r"const UrlProtocols = \[\s*'default' =>") - {"//"},
        "SINGLE": single | find(sanitizer, r"\$tabletags ="),
        "SINGLE_ONLY": single_only,
        # The contents of <pre> are no wikicode, so it is in PARSER_BLACKLIST
        "HTML_TAGS": (single | pairs) - single_only - {"pre"},
    }


def main() -> None:
    address = Path(sys.argv[1]).resolve().as_uri() if sys.argv[1:] else MEDIAWIKI
    mediawiki = read_mediawiki(address)
    for file, lists in (("definitions.py", read_python()), ("definitions.c", read_c())):
        for name, ours in lists.items():
            theirs = mediawiki[name]
            print(f"{file}, {name}: {len(ours)} here, {len(theirs)} in MediaWiki")
            for item in sorted(theirs - ours):
                print(f"    only in MediaWiki: {item}")
            for item in sorted(ours - theirs):
                print(f"    only here: {item}")


if __name__ == "__main__":
    main()
