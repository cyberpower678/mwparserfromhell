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
Contains data about certain markup, like HTML tags and external links.

When updating this file, please also update the the C tokenizer version:
- mwparserfromhell/parser/ctokenizer/definitions.c
- mwparserfromhell/parser/ctokenizer/definitions.h

To see what is new in MediaWiki, run scripts/compare_definitions.py.
"""

from __future__ import annotations

import re
import string

__all__ = [
    "get_end_tag_name",
    "get_html_tag",
    "is_inclusion",
    "is_paired_html",
    "is_parsable",
    "is_parser_function",
    "is_scheme",
    "is_separate",
    "is_single",
    "is_single_only",
    "is_space",
    "is_visible",
]

URI_SCHEMES = {
    # [wikimedia/mediawiki.git]/includes/MainConfigSchema.php @ a7916a7b1f
    "bitcoin": False,
    "ftp": True,
    "ftps": True,
    "geo": False,
    "git": True,
    "gopher": True,
    "http": True,
    "https": True,
    "irc": True,
    "ircs": True,
    "magnet": False,
    "mailto": False,
    "matrix": False,
    "mms": True,
    "news": False,
    "nntp": True,
    "redis": True,
    "sftp": True,
    "sip": False,
    "sips": False,
    "sms": False,
    "ssh": True,
    "svn": True,
    "tel": False,
    "telnet": True,
    "urn": False,
    "wikipedia": True,
    "worldwind": True,
    "xmpp": False,
}

PARSER_BLACKLIST = [
    # https://www.mediawiki.org/wiki/Parser_extension_tags @ 2020-12-21
    "categorytree",
    "ce",
    "chem",
    "gallery",
    "graph",
    "hiero",
    "imagemap",
    "inputbox",
    "math",
    "nowiki",
    "pre",
    "score",
    "section",
    "source",
    "syntaxhighlight",
    "templatedata",
    "timeline",
]

INVISIBLE_TAGS = [
    # https://www.mediawiki.org/wiki/Parser_extension_tags @ 2020-12-21
    "categorytree",
    "gallery",
    "graph",
    "imagemap",
    "inputbox",
    "math",
    "score",
    "section",
    "templatedata",
    "timeline",
]

# Extension tags whose contents are wikicode. MediaWiki parses it as a text of its own.
SEPARATE_TAGS = ["indicator", "poem", "ref", "references"]

# [wikimedia/mediawiki.git]/includes/parser/Sanitizer.php @ 95e17ee645
SINGLE_ONLY = ["br", "wbr", "hr", "meta", "link", "img"]
SINGLE = SINGLE_ONLY + ["li", "dt", "dd", "th", "td", "tr"]

# These say what is transcluded. MediaWiki cuts them out before it looks at HTML tags
INCLUSION_TAGS = ["includeonly", "noinclude", "onlyinclude"]

# All other HTML tags in wikicode, sorted by the rules for where they end. Formatting
# goes on after the end of what it starts in, and inline tags do not. Neither can end a
# block. The last ones are blocks that have no contents here without an end tag.
HTML_FORMATTING = [
    "b",
    "big",
    "code",
    "em",
    "font",
    "i",
    "s",
    "small",
    "strike",
    "strong",
    "tt",
    "u",
]
HTML_INLINE = [
    "abbr",
    "bdi",
    "bdo",
    "cite",
    "data",
    "del",
    "dfn",
    "ins",
    "kbd",
    "mark",
    "q",
    "rb",
    "rp",
    "rt",
    "rtc",
    "ruby",
    "samp",
    "span",
    "sub",
    "sup",
    "time",
    "var",
]
HTML_BLOCKS = [
    "blockquote",
    "caption",
    "center",
    "div",
    "dl",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ol",
    "p",
    "table",
    "ul",
]
HTML_OPTIONAL = ["dd", "dt", "li", "td", "th", "tr"]

_HTML = frozenset(HTML_FORMATTING + HTML_INLINE + HTML_BLOCKS + HTML_OPTIONAL)

MARKUP_TO_HTML = {
    "#": "li",
    "*": "li",
    ";": "dt",
    ":": "dd",
}

PARSER_FUNCTIONS = [
    # [wikimedia/mediawiki.git]/includes/parser/CoreParserFunctions.php
    # The first argument of these can be any text. All others have a "#" in front, or
    # their first argument is something like the name of a page.
    "anchorencode",
    "bidi",
    "formatnum",
    "gender",
    "grammar",
    "int",
    "lc",
    "lcfirst",
    "padleft",
    "padright",
    "plural",
    "uc",
    "ucfirst",
    "urlencode",
    # Those below have to be in capitals:
    "DEFAULTCATEGORYSORT",
    "DEFAULTSORT",
    "DEFAULTSORTKEY",
    "DISPLAYTITLE",
]


def get_html_tag(markup: str) -> str:
    """Return the HTML tag associated with the given wiki-markup."""
    return MARKUP_TO_HTML[markup]


def is_parsable(tag: str) -> bool:
    """Return if the given *tag*'s contents should be passed to the parser."""
    return tag.lower() not in PARSER_BLACKLIST


def is_separate(tag: str) -> bool:
    """Return if the given *tag*'s contents are a text of their own.

    They always end at the first end tag, and nothing in them can go on after that.
    """
    return tag.lower() in SEPARATE_TAGS


def is_visible(tag: str) -> bool:
    """Return whether or not the given *tag* contains visible text."""
    return tag.lower() not in INVISIBLE_TAGS


def is_single(tag: str) -> bool:
    """Return whether or not the given *tag* can exist without a close tag."""
    return tag.lower() in SINGLE


def is_single_only(tag: str) -> bool:
    """Return whether or not the given *tag* must exist without a close tag."""
    return tag.lower() in SINGLE_ONLY


def is_paired_html(tag: str) -> bool:
    """Return whether the given *tag* is an HTML tag that can have a close tag.

    Where it ends is only known after everything else, such as templates and links.
    """
    return tag.lower() in _HTML


def is_inclusion(tag: str) -> bool:
    """Return whether the given *tag* is one like ``<includeonly>``."""
    return tag.lower() in INCLUSION_TAGS


def is_space(text: str) -> bool:
    """Return whether *text* is whitespace around markup.

    Outside of URLs and page names, MediaWiki only knows the whitespace of ASCII. The
    wide space (U+3000), for example, is text there.
    """
    return not text.strip(string.whitespace)


def get_end_tag_name(text: str) -> str:
    """Return the name of a tag from the *text* of its end tag, like ``</b >``.

    It ends at the first whitespace of ASCII, and any other can follow after that. If
    something else follows, this is the whole text, which is not the name of any tag.
    """
    name = re.split(r"\s", text, maxsplit=1, flags=re.ASCII)[0]
    return text if text[len(name) :].strip() else name


def is_scheme(scheme: str, slashes: bool = True) -> bool:
    """Return whether *scheme* is valid for external links."""
    scheme = scheme.lower()
    if slashes:
        return scheme in URI_SCHEMES
    return scheme in URI_SCHEMES and not URI_SCHEMES[scheme]


def is_parser_function(name: str) -> bool:
    """Return if *name* is a parser function whose first argument can be any text."""
    return name in PARSER_FUNCTIONS or name.lower() in PARSER_FUNCTIONS
