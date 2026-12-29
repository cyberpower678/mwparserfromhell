# Copyright (C) 2012-2026 Ben Kurtovic <ben.kurtovic@gmail.com>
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
Tests of how italics and bold are read.

There are more in the tokenizer directory, which check all tokens.
"""

from __future__ import annotations

import random

import pytest

from mwparserfromhell.nodes import (
    Comment,
    ExternalLink,
    Tag,
    Text,
    Wikilink,
)
from mwparserfromhell.parser import tokens
from mwparserfromhell.parser.builder import Builder
from mwparserfromhell.parser.tokenizer import Tokenizer as PyTokenizer

try:
    from mwparserfromhell.parser._tokenizer import CTokenizer
except ImportError:
    CTokenizer = None

TOKENIZERS = [tok for tok in [CTokenizer, PyTokenizer] if tok is not None]

_both_tokenizers = pytest.mark.parametrize(
    "tokenizer",
    TOKENIZERS,
    ids=lambda t: "CTokenizer" if t.USES_C else "PyTokenizer",
)


def _to_html(code):
    """Return wikicode as MediaWiki shows it, with tags for italics and bold.

    This leaves out links. Like in MediaWiki, tags with nothing in them are not there.
    """
    result = []
    for node in code.nodes:
        if isinstance(node, Tag):
            contents = _to_html(node.contents)
            if contents:
                result.append(f"<{node.tag}>{contents}</{node.tag}>")
        elif isinstance(node, Wikilink):
            result.append(_to_html(node.title if node.text is None else node.text))
        elif isinstance(node, ExternalLink):
            result.append(_to_html(node.title))
        else:
            assert isinstance(node, (Comment, Text))
            result.append(str(node) if isinstance(node, Text) else "")
    return "".join(result)


def _parse(tokenizer, text):
    """Return the tree of a text, which must not change it."""
    code = Builder().build(tokenizer().tokenize(text))
    assert text == code
    return code


@_both_tokenizers
@pytest.mark.parametrize(
    "text, html",
    [
        # The HTML is what the English Wikipedia made of these in December 2026
        ("''a", "<i>a</i>"),
        ("'''a", "<b>a</b>"),
        ("'''''a", "<b><i>a</i></b>"),
        ("a''", "a"),
        ("''a'''b", "<i>a'</i>b"),
        ("'''a''b", "'<i>a</i>b"),
        ("''a''' b''", "<i>a<b> b</b></i>"),
        ("''a''''b", "<i>a''</i>b"),
        ("''a'''' b''''", "<i>a'<b> b'</b></i>"),
        ("''''a''b", "''<i>a</i>b"),
        ("''''a''''b", "'<b>a'</b>b"),
        ("''''''a''''''b", "'<i><b>a'</b></i>b"),
        ("'''''''a'''''''b", "''<i><b>a''</b></i>b"),
        ("'''''a''b", "<b><i>a</i>b</b>"),
        ("'''''a'''b", "<i><b>a</b>b</i>"),
        ("'''''a''b'''c", "<b><i>a</i>b</b>c"),
        ("'''''a'''b''c", "<i><b>a</b>b</i>c"),
        ("'''''a'''''b", "<i><b>a</b></i>b"),
        ("''a'''b'''''c", "<i>a<b>b</b></i>c"),
        ("'''a''b'''''c", "<b>a<i>b</i></b>c"),
        ("''a'''''b'''c", "<i>a</i><b>b</b>c"),
        ("'''a'''''b''c", "<b>a</b><i>b</i>c"),
        # Which one is meant to be an apostrophe
        ("ab'''c''d'''e'''f", "ab'<i>c</i>d<b>e</b>f"),
        ("a b'''c d'''e'''f''g", "a b'<i>c d<b>e</b>f</i>g"),
        ("a b '''c d '''e '''f''g", "a b '<i>c d <b>e </b>f</i>g"),
        ("a '''b '''c l'''d''e", "a <b>b </b>c l'<i>d</i>e"),
        (
            "x'''b '''c d'''e''f'''''g'''h''i",
            "x<b>b </b>c d'<i>e</i>f<i><b>g</b>h</i>i",
        ),
        (
            "''Britannica'''s article. '''Oppose''' this.",
            "<i>Britannica'</i>s article. <b>Oppose</b> this.",
        ),
        (
            "The end. \n'''Bold''' and l'''amour''.",
            "The end. \n<b>Bold</b> and l'<i>amour</i>.",
        ),
        ("a'''b''' <!---->l'''c''", "a<b>b</b> l'<i>c</i>"),
        # Other markup
        ("''a <small>b</small> c'' d", "<i>a <small>b</small> c</i> d"),
        ("''T<sub>c''</sub> d", "<i>T<sub>c</sub></i> d"),
        ("''a [[b|c]] d'' e", "<i>a c d</i> e"),
        ("[[a|''b]] c'' d", "<i>b</i> c<i> d</i>"),
        ("''a [[b|c'' d]] e", "<i>a c<i> d</i> e</i>"),
        ("[[a|''b\nc'' d]] e", "<i>b\nc</i> d e"),
        ("''a [[b|c\nd]] e'' f", "<i>a c\nd e</i> f"),
        ("[[a''b''c]] d", "a''b''c d"),
        ("[[a''b]] c'' d", "a''b c<i> d</i>"),
        ("''a [http://b.example c] d'' e", "<i>a c d</i> e"),
        ("x[http://b.example c]'''d''e", "xc'<i>d</i>e"),
        ("''a <!-- b\nc --> d'' e", "<i>a  d</i> e"),
        ("''a\n''b''\n''c'' d", "<i>a</i>\n<i>b</i>\n<i>c</i> d"),
    ],
)
def test_same_as_mediawiki(tokenizer, text, html):
    """italics and bold are where MediaWiki has them"""
    assert html == _to_html(_parse(tokenizer, text))


@_both_tokenizers
@pytest.mark.parametrize(
    "text, html",
    [
        # MediaWiki also has: c in bold
        ("''a'''b''c'''d", "<i>a<b>b</b></i>cd"),
        # c in italics
        ("'''a''b'''c''d", "<b>a<i>b</i></b>cd"),
        # b in italics
        ("<small>''a</small> b'' c", "<small><i>a</i></small> b c"),
        # but not c
        ("''a <small>b'' c</small> d", "<i>a <small>b c</small></i> d"),
        # b in italics
        (
            "''a <small>b\nc</small> d'' e",
            "<i>a </i><small>b\nc</small> d<i> e</i>",
        ),
        # c in italics
        ("[http://a.example ''b] c'' d", "<i>b</i> c d"),
        # but not d
        ("''a [http://b.example c'' d] e", "<i>a c d</i> e"),
        # d in italics, and c not in bold
        (
            "'''a <small>''b''' c</small> d'' e",
            "<b>a <small><i>b c</i></small></b> d e",
        ),
    ],
)
def test_not_in_a_tree(tokenizer, text, html):
    """italics and bold that overlap each other or other markup end earlier or later"""
    assert html == _to_html(_parse(tokenizer, text))


@_both_tokenizers
@pytest.mark.parametrize(
    "text, expected",
    [
        # What is nested in a line with ticks can have lines of its own
        ("''a {{b|''c\nd''}} e''", "<i>a {{b|<i>c</i>\nd<i></i>}} e</i>"),
        ("''a [[b|''c\nd'']] e''", "<i>a [[b|<i>c\nd</i>]] e</i>"),
        (
            "[[a|''b {{c|''d\ne''}} f'']]",
            "[[a|<i>b {{c|<i>d</i>\ne<i></i>}} f</i>]]",
        ),
        (
            "''a {{b|\n{|\n|''c||d''e''\n|}\n}} f''",
            "<i>a {{b|\n{|\n|<i>c</i>||d<i>e</i>\n|}\n}} f</i>",
        ),
        ("''a <ref>b\n''c</ref\n> d''", "<i>a <ref>b\n<i>c</i></ref\n> d</i>"),
        ("<ref>''a</ref > b''c''", "<ref><i>a</i></ref > b<i>c</i>"),
        ("''a <nowiki>b\nc</nowiki> d''", "<i>a <nowiki>b\nc</nowiki> d</i>"),
        # The line ends in a tag that is in an external link
        (
            "''a [http://b <small>c\nd</small>] e''",
            "<i>a </i>[http://b <small>c\nd</small>] e<i></i>",
        ),
        # A tag in an attribute of another one
        (
            "''a <ref b=\"<br/>\">''c</ref> d''",
            '<i>a <ref b="<br/>"><i>c</i></ref> d</i>',
        ),
        # The first ticks are after a space, so the apostrophe is not in front of them
        ("[http://a '''b] '''c'''d''", "[http://a <b>b</b>] <b></b>c'<i>d</i>"),
        # In a parameter, brackets that are no link do not make it one line
        ("{{a|[[<|''b\nc'']]}}", "{{a|[[<|<i>b</i>\nc<i>]]</i>}}"),
        # A term ends with its line, and the text of a link can have several
        (";a\nb:c", "<dt/>a\nb:c"),
        ("[[a|b\n;c:d\n;e:f]]", "[[a|b\n<dt/>c<dd/>d\n<dt/>e<dd/>f]]"),
    ],
)
def test_lines(tokenizer, text, expected):
    """each line has its own italics, bold, and terms"""
    code = _parse(tokenizer, text)
    for tag in code.filter_tags():
        if tag.wiki_markup in ("''", "'''", ";", ":"):
            tag.wiki_markup = None  # It is shown as HTML then
    assert expected == code


def _without_styles(source):
    """Return tokens with ticks as text instead of tags for italics and bold."""
    result = []

    def add(token):
        if (
            isinstance(token, tokens.Text)
            and result
            and isinstance(result[-1], tokens.Text)
        ):
            token = tokens.Text(text=result.pop().text + token.text)
        if token.text != "":
            result.append(token)

    names = {"''": "i", "'''": "b"}
    source, open_tags = iter(source), []
    for token in source:
        if isinstance(token, tokens.TagOpenOpen):
            open_tags.append(token.wiki_markup)
            if token.wiki_markup in names:
                assert names[token.wiki_markup] == next(source).text
                assert tokens.TagCloseOpen() == next(source)
                token = tokens.Text(text=token.wiki_markup)
        elif isinstance(token, tokens.TagOpenClose) and open_tags[-1] in names:
            markup = open_tags.pop()
            assert names[markup] == next(source).text
            assert tokens.TagCloseClose() == next(source)
            # It is hidden if there are no ticks for it
            assert token.wiki_markup in (None, "")
            token = tokens.Text(text=markup if token.wiki_markup is None else "")
        elif isinstance(token, (tokens.TagCloseClose, tokens.TagCloseSelfclose)):
            open_tags.pop()
        add(token)
    assert not open_tags
    return result


_PIECES = (
    *("''", "'''", "'''''", "''''", "'", "''", "'''", "a", "b ", " c", " l", "\u00e9"),
    *("\n", "\n", "\n* ", "\n;", ":", "{{", "}}", "|", "=", "[[", "]]", "{{{", "}}}"),
    *("[http://d ", "]", "http://e", "<b>", "</b>", "<ref>", "</ref>", "<li>", "</li>"),
    *("<br>", "<!--", "-->", "\n==", "==", "\n{|\n", "\n|}", "\n|-\n", "\n|", "||"),
    *("!!", "{|", "</b\n>", "</ref >", " \n", "[[a|", "{{a|"),
    *("<nowiki>", "</nowiki>", "&amp;", "{{#if:", "''f''", "'''g'''"),
)


@_both_tokenizers
def test_nothing_else_changes(tokenizer):
    """ticks do not change how anything else is read, and no text gets lost"""
    rng = random.Random(40)
    for _ in range(3000):
        text = "".join(rng.choices(_PIECES, k=rng.randint(2, 25)))
        if ";" in text and ":" in text:
            continue  # A colon in italics does not end a term
        result = tokenizer().tokenize(text)
        assert _without_styles(result) == tokenizer().tokenize(text, 0, True), text
        assert text == Builder().build(result)


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_same_in_c():
    """both tokenizers read random ticks and other markup in the same way"""
    assert CTokenizer is not None
    rng = random.Random(41)
    for _ in range(3000):
        text = "".join(rng.choices(_PIECES, k=rng.randint(2, 25)))
        assert PyTokenizer().tokenize(text) == CTokenizer().tokenize(text), text


_INSIDE_TAG = ("TagAttrStart", "TagCloseOpen", "TagOpenClose")


def _get_depth(source):
    """Return how deep the nodes are nested that a list of tokens is about."""
    depth = deepest = 0
    for token in source:
        name = type(token).__name__
        if name.endswith(("Open", "Start")) and name not in _INSIDE_TAG:
            depth += 1
            deepest = max(depth, deepest)
        elif name.endswith(("Close", "End", "Selfclose")) and name not in _INSIDE_TAG:
            depth -= 1
    assert depth == 0
    return deepest


@_both_tokenizers
@pytest.mark.parametrize(
    "start, end",
    [
        ("<b>", "</b>"),
        ("''<b>", "</b>''"),
        ("'''''<b>", "</b>"),
        ("''<b>'' ''", "</b>"),
        ("{{a|'''b ''", "}}''"),
        ("''[[a|", "]]"),
        ("<ref>'''<b>''", "</b></ref>"),
    ],
)
def test_depth(tokenizer, start, end):
    """italics and bold count for the maximum depth"""
    for count in (10, 30, 45, 49, 97, 98, 99, 100, 200):
        text = start * count + "''a'''''b'''" + end * count
        result = tokenizer().tokenize(text)
        assert _get_depth(result) <= 99
        assert text == Builder().build(result)
        if count <= 30:
            assert not any("''" in token.get("text", "") for token in result)


@_both_tokenizers
@pytest.mark.parametrize(
    "text, count",
    [
        ("<b>" * 97 + "''a''" + "</b>" * 97, 1),
        ("<b>" * 97 + "'''''a'''''" + "</b>" * 97, 2),
        ("<b>" * 98 + "''a''" + "</b>" * 98, 0),
        ("<b>''" + "<b>" * 96 + "</b>" * 97, 1),
        ("<b>''" + "<b>" * 97 + "</b>" * 98, 0),
        ("<b>" * 96 + "''[http://a b]" + "</b>" * 96, 1),
        ("<b>" * 97 + "''[http://a b]" + "</b>" * 97, 0),
        # Only b is on another line than all these tags
        ("''a <ref>" + "<b>" * 97 + "</b>" * 97 + "\n''b''</ref>", 1),
    ],
)
def test_deepest_ticks(tokenizer, text, count):
    """ticks are text only if there would be more than 99 levels"""
    result = tokenizer().tokenize(text)
    assert count == sum(token.get("wiki_markup") in ("''", "'''") for token in result)
    assert text == Builder().build(result)


@_both_tokenizers
@pytest.mark.parametrize(
    "before",
    [
        "''a'' ",
        "<li>" * 98 + "''a" + "</li>" * 98,
        "<b c=\"<i>''d</i>\"></b>" * 98,
        "{{a}}{{{b}}}[[c]][//d e]<!--f--><b>g</b><br>\n=h=\n" * 98,
    ],
    ids=["ticks", "ticks in tags like li", "ticks in attributes", "no ticks"],
)
@pytest.mark.parametrize(
    "text",
    [
        "{{e|'''''" * 45 + "}}" * 45,
        "{{e|'''''" + "<b>'''''f'''''" * 60 + "</b>" * 60 + "}}",
    ],
    ids=["templates", "tags"],
)
def test_depth_after_other_markup(tokenizer, before, text):
    """how deep ticks are nested does not depend on what is in front of them"""
    expected = tokenizer().tokenize(text)
    assert _get_depth(expected) <= 99
    assert expected == tokenizer().tokenize(before + text)[-len(expected) :]


@_both_tokenizers
@pytest.mark.parametrize("before", ["", "''c'' "], ids=["first", "after others"])
def test_ticks_at_maximum_depth(tokenizer, before):
    """ticks are text where nothing else can start, whatever is in front of them"""
    for count, is_text in (32, False), (33, True):
        # This many templates in each other are nearly 100 levels for the tokenizer
        text = before + "{{a|" * count + "''b''" + "}}" * count
        result = tokenizer().tokenize(text)
        assert is_text == (tokens.Text(text="''b''") in result)
        assert text == Builder().build(result)
