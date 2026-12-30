# Copyright (C) 2026 Ben Kurtovic <ben.kurtovic@gmail.com>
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
Tests of where HTML tags end.

There are more in the tokenizer directory, which check all tokens.
"""

from __future__ import annotations

import random
import re

import pytest

from mwparserfromhell.definitions import (
    HTML_BLOCKS,
    HTML_FORMATTING,
    HTML_INLINE,
    HTML_OPTIONAL,
)
from mwparserfromhell.nodes import ExternalLink, Heading, Tag, Template, Wikilink
from mwparserfromhell.parser import tokens
from mwparserfromhell.parser.builder import Builder
from mwparserfromhell.parser.tokenizer import Tokenizer as PyTokenizer

from .conftest import get_tags_around, to_html

try:
    from mwparserfromhell.parser._tokenizer import CTokenizer
except ImportError:
    CTokenizer = None

_both_tokenizers = pytest.mark.parametrize(
    "tokenizer",
    [tok for tok in [CTokenizer, PyTokenizer] if tok is not None],
    ids=lambda t: "CTokenizer" if t.USES_C else "PyTokenizer",
)


def _parse(tokenizer, text):
    """Return the tree of a text, which must not change it."""
    code = Builder().build(tokenizer().tokenize(text))
    assert text == code
    return code


def _get_tags_around(html):
    """Return the same as the other function, but only for visible tags and letters."""
    html = re.sub(r"</?(?:p|[ou]l|li|d[lt]|dd|table|t[rdh]|caption|h[2-3])>", "", html)
    return [item for item in get_tags_around(html) if item[0].isalpha()]


@_both_tokenizers
@pytest.mark.parametrize(
    "text, html",
    [
        # The HTML is what the English Wikipedia made of these in December 2026
        ("a <small>b c", "a <small>b c</small>"),
        ("a <span>b c", "a <span>b c</span>"),
        ("<small>a\nb\n\nc", "<small>a\nb\n</small><small>c</small>"),
        ("<div>a\nb\n\nc", "<div>a\nb\nc</div>"),
        # Tags like <span> end with their paragraph or list item
        ("<span>a\nb\n\nc", "<span>a\nb\n</span>c"),
        ("<span>a\n \t\nb", "<span>a\n</span>b"),
        ("<span>a\n* b", "<span>a\n</span>b"),
        ("* <span>a\n* b\nc", "<span>a</span>\nb\nc"),
        ("* a\nb <span>c\nd", "a\nb <span>c\nd</span>"),
        ("* <small>a\n* b\nc", "<small>a</small><small>\nb</small><small>\nc</small>"),
        ("<span>a\n== h ==\nb", "<span>a\n</span>h\nb"),
        # A cell of a table ends all that is in it
        ("{|\n| <small>a || b\n| c\n|}\nd", "<small>a</small>\nb\nc\nd"),
        ("{|\n| <div>a\nb\n\nc\n| d\n|}\ne", "<div>a\nb\nc\n</div>d\ne"),
        ("{|\n| <small>a || b</small> || c\n|}", "<small>a</small>\nb\nc"),
        ("<small>\n{|\n| a</small>\n| b\n|}\nc", "<small>a\nb\nc</small>"),
        ("<div>\n{|\n| a</div>\n| b\n|}\nc", "<div>a\nb\nc</div>"),
        ("{|\n| <b>a|b</b> || c\n|}", "b\nc"),
        # What starts between the cells is not around them
        ("{|\n<center>\n| a\n| b\n|}\nc", "a\nb\nc"),
        ("{|\n|-\n<small>\n| a\n| b\n|}", "a\nb"),
        ("{|\n|-\n<span>a\n| b\n|}", "<span>a\n</span>b"),
        ("<table><center><tr><td>a</td></tr></table>b", "ab"),
        ("<table><tr><b><td>a</td><td>b</td></tr></table>", "ab"),
        ("<table><tr><td>a</td><div>b<td>c</td></tr></table>d", "a<div>b</div>cd"),
        # The same with a table of HTML
        ("<table><tr><td>a</td></tr></tr></td></table>b", "ab"),
        ("<table><tr><td><small>a<td>b<tr><td>c</table>d", "<small>a</small>bcd"),
        (
            "<small><table><tr><td>a</small></td></tr></table>b",
            "<small>a</small><small>b</small>",
        ),
        ("<div><table><tr><td>a</div></td></tr></table>b", "<div>ab</div>"),
        ("<table><tr><td><div>a</td><td>b</div></td></tr></table>c", "<div>a</div>bc"),
        # Lists and paragraphs
        ("* <div>a\n* b", "<div>a</div>\nb"),
        (": <center>a<b>b\n: c</b>d", "<center>a<b>b</b></center>\n<b>c</b>d"),
        ("<div>\n* <div>a\n* b\n\nc", "<div>\n<div>a</div>\nb\nc</div>"),
        ("<ul><li><span>a<li>b</ul>c", "<span>a</span>bc"),
        ("<ul><li>a</ul></li>b", "ab"),
        ("<ul><li><span>a<ul><li>b</li></ul>c</li></ul>d", "<span>abc</span>d"),
        (
            "<ul><li><b>a<li>b<li><span>c</b>d</span></ul>e",
            "<b>a</b><b>b</b><b><span>c</span></b>de",
        ),
        ("<p>a<div>b</div>c", "a<div>b</div>c"),
        # Tags that cross each other. Formatting goes on, and others do not
        ("<small><b>a</small>b</b>c", "<small><b>a</b></small><b>b</b>c"),
        ("<b><small>a</b>b</small>c", "<b><small>a</small></b><small>b</small>c"),
        ("<small><span>a</small>b</span>c", "<small><span>a</span></small>bc"),
        (
            "<span><small>a</span>b</small>c",
            "<span><small>a</small></span><small>b</small>c",
        ),
        ("<b><div>a</b>b</div>c", "<div><b>a</b>b</div>c"),
        ("<div><b>a</div>b</b>c", "<div><b>a</b></div><b>b</b>c"),
        ("<span><div>a</span>b</div>c", "<span><div>ab</div>c</span>"),
        ("<div><span>a</div>b</span>c", "<div><span>a</span></div>bc"),
        ("<center><div>a</center>b</div>c", "<center><div>a</div></center>bc"),
        (
            "<b><div><small>a</b>b</small>c</div>d",
            "<div><b><small>a</small></b><small>b</small>c</div>d",
        ),
        ("<b>a<b>b</b>c</b>d", "<b>a<b>b</b>c</b>d"),
        (
            "<b>a<i>b<u>c</b>d</i>e</u>f",
            "<b>a<i>b<u>c</u></i></b><i><u>d</u></i><u>e</u>f",
        ),
        ("<b>a\n\nb</b>c", "<b>a\n</b><b>b</b>c"),
        ("<span><b>a</b>b</span>c", "<span><b>a</b>b</span>c"),
        (
            "<b>a<span>b<div>c</div>d</b>e</span>f",
            "<b>a<span>b<div>c</div>d</span></b>ef",
        ),
        ("<div>a<b>b</div><i>c</i>d</b>e", "<div>a<b>b</b></div><b><i>c</i>d</b>e"),
        ("<span>a<b>b\n\nc</b>d", "<span>a<b>b\n</b></span><b>c</b>d"),
        (
            "<div>a<center>b\n== h ==\nc</center>d",
            "<div>a<center>b\nh\nc</center>d</div>",
        ),
        (
            "<div>a<small>b</div>c</small>d",
            "<div>a<small>b</small></div><small>c</small>d",
        ),
        ("<b><i>a</b></i>b", "<b><i>a</i></b>b"),
        # It is the same if formatting has no end tag. Only a cell ends it
        ("<div><small>a</div>b", "<div><small>a</small></div><small>b</small>"),
        ("<span><b>a</span>b", "<span><b>a</b></span><b>b</b>"),
        ("<ul><li><small>a<li>b</ul>c", "<small>abc</small>"),
        (
            "<div><b>a<i>b</div>c</b>d",
            "<div><b>a<i>b</i></b></div><b><i>c</i></b><i>d</i>",
        ),
        ("<table><tr><td><b>a</td><td>b</td></tr></table>c", "<b>a</b>bc"),
        # An end tag without a start tag
        ("a</small>b</div>c</p>d</li>e</td>f</table>g", "abcdefg"),
        # Names in capitals, spaces, and comments
        ("<SMALL>a</small >b", "<small>a</small>b"),
        ("<small <!-- > --> class='a'<!-- b -->>c</small>d", "<small>c</small>d"),
        # It is text if there is a "<" in it that does not start a comment
        ("<b a=<i>c</i>d</b>e", "<b a=<i>c</i>de"),
        ("<b a=<!b>c</b>d", "<b a=<!b>cd"),
        ("<b a='<!-b'>c</b>d", "<b a='<!-b'>cd"),
        ("<b <!a->c</b>d", "<b <!a->cd"),
        # An open tag goes on after a heading, and in its title
        ("<small>a\n== b ==\nc", "<small>a\nb\nc</small>"),
        ("<div>a\n== b ==\nc", "<div>a\nb\nc</div>"),
        ("<ul><li>a\n== b ==\nc", "a\nb\nc"),
        ("<div>a<b>b\n== c ==\nd</b>e", "<div>a<b>b\nc\nd</b>e</div>"),
        (
            "<b>a <small>b\n== c ==\nd</b>e",
            "<b>a <small>b\nc\nd</small></b><small>e</small>",
        ),
        ("<small>a<div>b\n== c ==\nd</div>e", "<small>a<div>b\nc\nd</div>e</small>"),
        ("<small>a\n== b ==\n<i>c\n== d ==\ne", "<small>a\nb\n<i>c\nd\ne</i></small>"),
        ("<small>a\n* b\n== c ==\n* d\n* e", "<small>a\nb\nc\nd\ne</small>"),
        ("<u>a\n== b ==\n{|\n| c\n|}\nd", "<u>a\nb\nc\nd</u>"),
        ("* <small>a\n== b ==\nc", "<small>a\nb\nc</small>"),
        # but not if its item, cell, or paragraph ends before
        ("* <div>a\n== b ==\nc", "<div>a</div>\nb\nc"),
        ("{|\n| <small>a\n== b ==\nc\n| d\n|}\ne", "<small>a\nb\nc</small>\nd\ne"),
        # A tag can start or end in the title
        ("== <small>a ==\nb</small>c", "<small>a\nb</small>c"),
        ("== <span>a ==\nb</span>c", "<span>a</span>\nbc"),
        ("== <div>a ==\nb</div>c", "<div>a</div>\nbc"),
        ("== a</b> ==\nb", "a\nb"),
        ("<b>\n== a ==\n</b>b", "<b>a</b>b"),
        ("<b>a\n== b</b> ==\nc", "<b>a\nb</b>\nc"),
        ("<div>a\n== b</div> ==\nc", "<div>a\nb</div>\nc"),
        ("<b>a\n== <span>b</b>c</span> ==\nd", "<b>a\n<span>b</span></b>c\nd"),
        ("<b>\n== a ==\n<span>b</b>c</span>d", "<b>a\n<span>b</span></b>cd"),
        # The same with a link, but only formatting goes on after it
        ("[[a|<small>b]] c</small> d", "<small>b c</small> d"),
        ("[[a|<span>b]] c</span> d", "<span>b</span> c d"),
        ("[http://a.example <b>a] b", "<b>a b</b>"),
        ("<small>a [[a|b</small> c]] d", "<small>a b</small> c d"),
        ("<span>a [[a|b</span> c]] d", "<span>a b</span> c d"),
        ("<div>[http://a.example b</div> c] d", "<div>b</div> c d"),
        ("<b>a [[a|<span>b</b>c</span>d]] e", "<b>a <span>b</span></b>cd e"),
        ("<b><span>a [[a|b</b>c]] d</span> e", "<b><span>a b</span></b>c d e"),
        # Nothing but italics and bold depends on lines
        (
            "''a <small>b\n\nc</small> d'' e",
            "<i>a <small>b</small></i><small>c</small> d<i> e</i>",
        ),
        # A cell ends them too, and so do </i> and </b>
        ("<table><tr><td>''a</td><td>b</td></tr></table>c", "<i>a</i>bc"),
        ("<table><tr><td>''a</td><td>b''c</td></tr></table>d", "<i>a</i>bcd"),
        (
            "<table><caption>'''a</caption><tr><td>b</td></tr></table>c",
            "<b>a</b>bc",
        ),
        ("''a</i> (b)", "<i>a</i> (b)"),
        ("'''a</b>b'''c", "<b>a</b>bc"),
        ("''a'''b</i>c'''d''e", "<i>a<b>b</b></i><b>c</b>de"),
        ("<b>''a</b></i>b''c", "<b><i>a</i></b>bc"),
    ],
)
def test_same_as_mediawiki(tokenizer, text, html):
    """tags are around the same letters as in MediaWiki"""
    code = _parse(tokenizer, text)
    assert _get_tags_around(html) == _get_tags_around(to_html(code))


@_both_tokenizers
@pytest.mark.parametrize(
    "names, in_div, in_span, in_paragraph",
    [
        # Formatting goes on after what it starts in
        (
            "b big code em font i s small strike strong tt u",
            "<div><x>a</x></div><x>b</x>c",
            "<span><x>a</x></span><x>b</x>c",
            "<x>a\n\nb</x>",
        ),
        # Tags like <span> do not
        (
            (
                "abbr bdi bdo cite data del dfn ins kbd mark q rb rp rt rtc ruby samp "
                "sub sup time var"
            ),
            "<div><x>a</x></div>bc",
            "<span><x>a</x></span>bc",
            "<x>a</x>\n\nb",
        ),
        # </span> does not end a block, and </div> does not end a table
        (
            "blockquote center dl h1 h2 h3 h4 h5 h6 ol ul",
            "<div><x>a</x></div>bc",
            "<span><x>ab</x>c</span>",
            "<x>a\n\nb</x>",
        ),
        ("p", "<div><x>a</x></div>bc", "<span><x>ab</x>c</span>", "<x>a</x>\n\nb"),
        (
            "caption table",
            "<div><x>ab</x>c</div>",
            "<span><x>ab</x>c</span>",
            "<x>a\n\nb</x>",
        ),
        # These have no contents without an end tag
        ("dd dt li tr", "<div>a</div>bc", "<span><x>ab</x>c</span>", "a\n\nb"),
        ("td th", "<div><x>ab</x>c</div>", "<span><x>ab</x>c</span>", "a\n\nb"),
    ],
)
def test_kinds(tokenizer, names, in_div, in_span, in_paragraph):
    """each tag ends by the rules for its kind"""
    for text, html in (
        ("<div><x>a</div>b</x>c", in_div),
        ("<span><x>a</span>b</x>c", in_span),
        ("<x>a\n\nb", in_paragraph),
    ):
        for name in names.split():
            code = _parse(tokenizer, text.replace("x>", f"{name}>"))
            assert html.replace("x>", f"{name}>") == to_html(code)


@_both_tokenizers
@pytest.mark.parametrize(
    "text, html",
    [
        # MediaWiki gives the same, but for tags like <li> without an end tag, and for
        # paragraphs around text
        ("<p>a<ul>b</ul>c", "<p>a</p><ul>b</ul>c"),
        ("<p>a<li>b</li>c", "<p>a</p><li>b</li>c"),
        ("<p>a<dd>b</dd>c", "<p>a</p><dd>b</dd>c"),
        ("<p>a<table>b</table>c", "<p>a</p><table>b</table>c"),
        ("<p>a<p>b</p>c", "<p>a</p><p>b</p>c"),
        ("<p>a<span>b<div>c</div>d", "<p>a<span>b</span></p><div>c</div>d"),
        ("<ul><li>a<div>b<li>c</li></ul>d", "<ul>a<div>b</div><li>c</li></ul>d"),
        ("<ul><li>a<p>b<li>c</li></ul>d", "<ul>a<p>b</p><li>c</li></ul>d"),
        (
            "<ul><li>a<ul><li>b</li></ul>c</li></ul>d",
            "<ul><li>a<ul><li>b</li></ul>c</li></ul>d",
        ),
        (
            "<li>a<blockquote>b<li>c</li></blockquote>d</li>e",
            "<li>a<blockquote>b<li>c</li></blockquote>d</li>e",
        ),
        ("<dl><dt>a<div>b<dd>c</dd></dl>d", "<dl>a<div>b</div><dd>c</dd></dl>d"),
        ("<dl><dd>a<p>b<dt>c</dt></dl>d", "<dl>a<p>b</p><dt>c</dt></dl>d"),
        ("<dl><dd>a<div>b<dt>c</dt></dl>d", "<dl>a<div>b</div><dt>c</dt></dl>d"),
        (
            "<dl><dd>a<dl><dd>b</dd></dl>c</dd></dl>d",
            "<dl><dd>a<dl><dd>b</dd></dl>c</dd></dl>d",
        ),
        ("<ul><li>a<ol>b</li>c</ol></ul>d", "<ul>a<ol>bc</ol></ul>d"),
        ("<ul><li>a<ul>b</li>c</ul></ul>d", "<ul>a<ul>bc</ul></ul>d"),
        ("<ul><li>a<div>b</li>c</div></ul>d", "<ul><li>a<div>b</div></li>c</ul>d"),
        ("<dl><dd>a<ul>b</dd>c</ul></dl>d", "<dl><dd>a<ul>b</ul></dd>c</dl>d"),
        (
            "<table><tr><td>a<div>b<td>c</td></tr></table>d",
            "<table><tr>a<div>b</div><td>c</td></tr></table>d",
        ),
        (
            "<table><tr><td>a<h2>b<tr><td>c</td></tr></table>d",
            "<table>a<h2>b</h2><tr><td>c</td></tr></table>d",
        ),
        (
            "<table><caption>a<div>b<tr><td>c</td></tr></table>d",
            "<table><caption>a<div>b</div></caption><tr><td>c</td></tr></table>d",
        ),
        (
            "<table><caption>a<th>b</th></table>c",
            "<table><caption>a</caption><th>b</th></table>c",
        ),
        (
            "<table><tr><td>a<table><tr><td>b</td></tr></table>c</td></tr></table>d",
            "<table><tr><td>a<table><tr><td>b</td></tr></table>c</td></tr></table>d",
        ),
        (
            "<table><tr><td>a<table><td>b</td></table>c</td></tr></table>d",
            "<table><tr><td>a<table><td>b</td></table>c</td></tr></table>d",
        ),
        (
            "<table><caption>a<table>b</table>c</caption><th>d<table>e</table>f</th>",
            (
                "<table><caption>a<table>b</table>c</caption>"
                "<th>d<table>e</table>f</th></table>"
            ),
        ),
        (
            "<table><caption>a<caption>b</caption></table>c",
            "<table><caption>a</caption><caption>b</caption></table>c",
        ),
        ("<tr><td>a<table>b</tr>c</table>d", "a<table>bc</table>d"),
        (
            "<table><div>a<caption>b</caption><div>c<th>d</th></table>e",
            "<table><div>a</div><caption>b</caption><div>c</div><th>d</th></table>e",
        ),
        ("<table>a<table>b</table>c", "<table>a</table><table>b</table>c"),
        ("<table><tr><td>a</td></tr>", "<table><tr><td>a</td></tr></table>"),
        (
            "<table><caption>a</table>b</caption>c",
            "<table><caption>a</caption></table>bc",
        ),
        ("<center>a<ul><li>b</center>c</li></ul>d", "<center>a<ul>b</ul></center>cd"),
        ("<ul><li>a</ul>b</li>c", "<ul>a</ul>bc"),
        # MediaWiki ignores these without a table, but templates can have a part of one
        ("<tr><td>a</tr></td><td>b</td>c", "<tr>a</tr><td>b</td>c"),
        ("<tr><td>a<div>b</tr>c</div>d", "<tr>a<div>b</div></tr>cd"),
        ("<td>a<div>b<th>c</th>d", "a<div>b</div><th>c</th>d"),
        ("<th>a<div>b<td>c</td>d", "a<div>b</div><td>c</td>d"),
        ("<td>a<div>b<tr>c</tr>d", "a<div>b</div><tr>c</tr>d"),
        ("<th>a<div>b<tr>c</tr>d", "a<div>b</div><tr>c</tr>d"),
        ("<tr>a<div>b<tr>c</tr>d", "a<div>b</div><tr>c</tr>d"),
        ("<caption>a<td>b</td>c", "<caption>a</caption><td>b</td>c"),
        ("<caption>a<tr>b</tr>c", "<caption>a</caption><tr>b</tr>c"),
    ],
)
def test_which_ends_which(tokenizer, text, html):
    """some start tags end others, and end tags do not reach out of everything"""
    assert html == to_html(_parse(tokenizer, text))


@_both_tokenizers
@pytest.mark.parametrize(
    "text, html",
    [
        # In MediaWiki, the end tag has no effect in another paragraph, item, or section
        ("<span>a\n\nb</span>c", "<span>a\n\nb</span>c"),
        ("* <div>a\nb</div>c", "<div>a\nb</div>c"),
        ("<span>a\n== b ==\nc</span>d", "<span>a\nb\nc</span>d"),
        # <span> goes on after the paragraph if there is a <div> in the same line
        ("<div><span>a\n\nb", "<div><span>a</span>\n\nb</div>"),
        ("<div><span>a\n== b ==\nc", "<div><span>a</span>\nb\nc</div>"),
        # <div> goes on after a link that it starts in
        ("[[a|<div>b]] c", "<div>b</div> c"),
        # and after an item of a list in the one it starts in
        ("* <div>a\n** b\n* c", "<div>a\n</div>b\nc"),
        # What is in the table or tag that it started in is in it
        ("''a<small>b</i>c</small>d''e", "<i>a<small>bc</small>d</i>e"),
        # and a slash is ignored
        ("<small/>a", "a"),
    ],
)
def test_not_like_mediawiki(tokenizer, text, html):
    """tags end in another place than in MediaWiki if that is simpler or better"""
    code = _parse(tokenizer, text)
    assert _get_tags_around(html) == _get_tags_around(to_html(code))


@_both_tokenizers
@pytest.mark.parametrize(
    "text, expected",
    [
        ("<b>a\n== b ==\nc", "<b>a</b>\n==<b> b </b>==\n<b>c</b>"),
        ("<b>a\n\n\n== b ==", "<b>a</b>\n\n\n==<b> b </b>=="),
        ("<b>\n== a ==", "<b></b>\n==<b> a </b>=="),
        ("<span>a\n* b", "<span>a</span>\n* b"),
        ("* <span>a\nb", "* <span>a</span>\nb"),
        ("{|\n| <b>a\n| b\n|}", "{|\n| <b>a</b>\n| b\n|}"),
        ("{{a|<b>b\n|c}}", "{{a|<b>b</b>\n|c}}"),
        ("{{a|<b>b\n<!-- c -->d|e}}", "{{a|<b>b\n<!-- c -->d</b>|e}}"),
        ("<b>a\n", "<b>a</b>\n"),
        # There can be spaces and comments on the next line
        ("{|\n| <b>a \n | b\n|}", "{|\n| <b>a </b>\n | b\n|}"),
        ("<b>a\n<!-- b -->== c ==", "<b>a</b>\n<!-- b -->==<b> c </b>=="),
        ("{|\n|<b>a\n<!----> <!---->|b\n|}", "{|\n|<b>a</b>\n<!----> <!---->|b\n|}"),
        ("<b>a\n<!-- b -->\n== c ==", "<b>a\n<!-- b --></b>\n==<b> c </b>=="),
        ("== <b>a == <!-- b\n --> \n\nc", "== <b>a </b>== <!-- b\n --> \n<b>\nc</b>"),
        ("== <b>a ==<ref>b</ref>\nc", "== <b>a </b>==<b><ref>b</ref>\nc</b>"),
        # What has to be at the start of a line gets its own one
        ("== <b>a ==\n* b\n* c", "== <b>a </b>==\n<b>\n* b\n* c</b>"),
        ("== <b>a ==\n<!-- b -->{|\n|}", "== <b>a </b>==\n<b>\n<!-- b -->{|\n|}</b>"),
        # Two ends in the same text
        ("<b><span>a\n\nb\n\n", "<b><span>a</span>\n\nb</b>\n\n"),
        ("<b><span>\n\n\n== a ==", "<b><span></span></b>\n\n\n==<b> a </b>=="),
        (
            "<b><span>a\n\r\n\n== b ==",
            "<b><span>a\n\r</span></b>\n\n==<b> b </b>==",
        ),
    ],
)
def test_written_ends(tokenizer, text, expected):
    """the hidden ends and starts of tags can be written without breaking other nodes"""
    code = _parse(tokenizer, text)
    for node in code.ifilter_tags():
        if not node.self_closing:
            node.implicit = node.continued = False
    assert expected == code
    again = _parse(tokenizer, expected).filter()
    assert [str(node) for node in code.filter()] == [str(node) for node in again]


@_both_tokenizers
def test_unknown_tags(tokenizer):
    """a tag like <foo> that starts in an HTML tag has to end there too"""
    parts = ["<foo></b></foo>", "<b><foo></b>", "</foo>", "<foo>a</foo >"]
    code = _parse(tokenizer, "".join(parts))
    assert parts == [str(node) for node in code.nodes]
    assert ["foo", "b", "b", "foo"] == [tag.tag for tag in code.filter_tags()]
    # An HTML tag in the parameter, argument, or attribute before does not matter
    for text, count in (
        ("{{t|a=<b>c|d=<foo></b></foo>}}", 3),
        ("{{{a<b>|<foo></b></foo>}}}", 3),
        ("<x a<b>=<foo></b></foo>>y</x>", 4),
    ):
        tags = _parse(tokenizer, text).filter_tags()
        assert count == len(tags)
        assert "<foo></b></foo>" in tags


@_both_tokenizers
def test_ends_of_unknown_tags(tokenizer):
    """a tag like <foo> is text if no end tag with the same name follows"""
    for name, end in (
        ("foo", "FOO"),
        ("foo", "foo\n "),
        ("ok", "O\u212a"),
        ("\u00e9", "\u00c9 "),
        ("\u0130", "i\u0307"),
        ("a.b", "A.B"),
    ):
        code = _parse(tokenizer, f"<{name}>c</{end}>")
        assert [name] == [tag.tag for tag in code.filter_tags()]
    for end in ("<foo>", "</foo", "</fo>", "</fooo>", "</foo bar>", "</ foo>", ""):
        assert [] == _parse(tokenizer, "</foo><foo>c" + end).filter_tags()
    # The one that is found does not have to be the right one
    code = _parse(tokenizer, "<bar>a<foo>b</bar>c</foo>d<foo>e</foo><foo>f")
    assert ["bar", "foo"] == [tag.tag for tag in code.filter_tags()]


@_both_tokenizers
def test_quotes_in_broken_tag(tokenizer):
    """a quoted value cannot have a "<" in it in <b>, but in the tag around it"""
    tag = _parse(tokenizer, "<foo <b a='c < d'>e</foo>").filter_tags()[0]
    assert ["<b", "a"] == [attribute.name for attribute in tag.attributes]
    assert "c < d" == tag.attributes[1].value


@_both_tokenizers
def test_sections(tokenizer):
    """an open tag does not hide the sections after it"""
    text = "<center>a\n== b ==\n<div>c\n<b>d\n== e ==\n<ul><li>f\n=== g ===\n{{h}}"
    code = _parse(tokenizer, text)
    assert ["b", "e", "g"] == [h.title.strip() for h in code.filter_headings()]
    assert 4 == len(code.get_sections())
    assert ["== e ==\n<ul><li>f\n=== g ===\n{{h}}"] == code.get_sections(matches="e")
    # Each section can be changed on its own
    lead, *sections = code.get_sections(flat=True)
    lead.append("i")
    sections[0].append("j")
    sections[1].remove("f\n")
    sections[2].replace("{{h}}", "k")
    expected = "<center>a\ni== b ==\n<div>c\n<b>d\nj== e ==\n<ul><li>=== g ===\nk"
    assert expected == code


@_both_tokenizers
def test_headings_in_tags(tokenizer):
    """a heading is not in a tag that has no end tag after it"""

    def check(code, around):
        for node in code.nodes:
            if isinstance(node, Heading):
                after = text.partition(str(node))[2].lower()
                for tag in reversed(around):
                    name = tag.tag.strip().lower()
                    # If it is implicit, the end tag is in the next part of it
                    assert not tag.implicit or f"</{name}" in after, text
                    if name not in HTML_FORMATTING:
                        break  # This one can be in others
            elif isinstance(node, Tag) and not node.wiki_markup:
                if not node.self_closing:
                    check(node.contents, [*around, node])
            else:
                for child in node.__children__():
                    check(child, [])

    for text in _get_random_texts(43, 3000):
        check(_parse(tokenizer, text), [])


_PIECES = (
    *(f"<{name}>" for name in ("b", "i", "small", "span", "sup", "div", "p", "h2")),
    *(f"</{name}>" for name in ("b", "i", "small", "span", "sup", "div", "p", "h2")),
    *("<ul>", "</ul>", "<li>", "</li>", "<dt>", "<dd>", "</dl>", "<table>", "</table>"),
    *("<tr>", "</tr>", "<td>", "</td>", "<th>", "<caption>", "<b c='d'>", "<SMALL >"),
    *("</b\n>", "</ i>", "</br>", "<br>", "<div/>", "<foo>", "</foo>"),
    *("<ref>", "</ref>", "<b <!-- > -->"),
    *("a", "b", " ", "\n", "\n", "\n\n", "\n* ", "\n;", ":", "''", "'''", "'''''", "|"),
    *("{{a|", "}}", "[[a|", "]]", "[http://a ", "]", "\n==", "==\n", "\n{|\n|", "\n|}"),
    *("\n|-\n|", "||", "=", "{{{", "}}}", "<!--\n\n-->", "&lt;", "http://a.example"),
)


def _get_random_texts(seed, count):
    """Yield random texts, always the same ones."""
    rng = random.Random(seed)
    for _ in range(count):
        yield "".join(rng.choices(_PIECES, k=rng.randint(2, 30)))


@_both_tokenizers
def test_nothing_else_changes(tokenizer):
    """tags do not change how anything else is read, and no text gets lost"""
    names = "|".join(HTML_FORMATTING + HTML_INLINE + HTML_BLOCKS + HTML_OPTIONAL)
    tag = re.compile(rf"</?(?:{names})(?: c='d'|\s)*/?>", re.IGNORECASE)

    def get_others(text):
        kinds = (ExternalLink, Heading, Template, Wikilink)
        nodes = _parse(tokenizer, text).filter()
        return [str(node) for node in nodes if isinstance(node, kinds)]

    for text in _get_random_texts(40, 3000):
        # These can hide something, or have a name that is only valid without a tag
        text = re.sub(r"</?foo>|<b <!-- > -->|http://a.example|\{{3}|\}{3}", "", text)
        if re.search(r"=\s*<", text):
            continue  # Unlike text, a tag can follow a heading
        found = [tag.sub("\u00e9", other) for other in get_others(text)]
        assert found == get_others(tag.sub("\u00e9", text)), text


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_same_in_c():
    """both tokenizers read random tags and other markup in the same way"""
    assert CTokenizer is not None
    for text in _get_random_texts(41, 3000):
        assert PyTokenizer().tokenize(text) == CTokenizer().tokenize(text), text


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
@pytest.mark.parametrize(
    "before, start, contents, end",
    [
        # How much formatting starts again
        ("<ul><li>", "<b>", "a<li>b", "</b>"),
        ("<div><b>a</div>", "<i>", "b<span>c</b>d", "</i>"),
        # How many tags are looked at for the start of another one
        ("<div>", "<span>", "a</div>b", ""),
        ("<b>", "<i>", "a</b>b", ""),
        ("<p>", "<span>", "a<div>b", ""),
        ("<small>", "<span>", "a</small>b", ""),
        # How deep they are nested
        ("{{a|<b>", "<div>", "<i>b}}", "</b>"),
        # The same if some of them end before the last one does
        ("<small>", "<b>", "<blockquote></small>", ""),
        ("<i>", "<q>", "<ul></i>", ""),
        # The same with headings and links
        ("<div>", "<b>", "a\n== <i>b", "</b> ==\nc"),
        ("<small>", "<div>", "a\n== b</small> ==\n[[c|", "</div>]]d"),
        ("{{a|", "<u>", "\n=b=\n[[c|<s>d]]", "[http://a.example </u>e]"),
    ],
)
def test_same_limits_in_c(before, start, contents, end):
    """both tokenizers stop at the same number of tags"""
    assert CTokenizer is not None
    for count in (0, 1, 4, 5, 6, 7, 95, 96, 97, 98, 99, 100, 101, 102):
        text = before + start * count + contents + end * count
        assert PyTokenizer().tokenize(text) == CTokenizer().tokenize(text), count


@_both_tokenizers
def test_continued_tags(tokenizer):
    """a tag that was split starts again only if something follows"""
    for text in _get_random_texts(42, 3000):
        for node in _parse(tokenizer, text).ifilter_tags():
            markup = node.wiki_markup
            if node.continued and (
                node.closing_wiki_markup is None if markup else node.implicit
            ):
                assert node.contents, text


def _get_depth(source):
    """Return how deep tags are nested, and other nodes with them."""
    depth = deepest = 0
    for token in source:
        name = type(token).__name__
        if name in ("TagOpenOpen", "TemplateOpen", "WikilinkOpen", "ArgumentOpen"):
            depth += 1
            deepest = max(depth, deepest)
        elif name in (
            *("TagCloseClose", "TagCloseSelfclose"),
            *("TemplateClose", "WikilinkClose", "ArgumentClose"),
        ):
            depth -= 1
    assert depth == 0
    return deepest


@_both_tokenizers
@pytest.mark.parametrize(
    "start, end",
    [
        ("<b>", "</b>"),
        ("<div>", "</div>"),
        ("<b><div>", "</b></div>"),
        ("<table><tr><td>", "</td></tr></table>"),
        ("<ul><li>", "</li></ul>"),
        ("<span>[[a|", "]]</span>"),
        ("<ref><small>", "</small></ref>"),
        ("<div a='<i>", "</i>'>"),
        ("<b>", ""),
        ("<div>", ""),
        ("", "</b>"),
    ],
)
def test_depth(tokenizer, start, end):
    """tags are not nested too deeply, and text after them is not in them"""
    for count in (30, 45, 49, 50, 97, 98, 99, 100, 200):
        text = start * count + "a" + end * count + "\n== b ==\n''c''"
        result = tokenizer().tokenize(text)
        assert _get_depth(result) <= 99
        assert text == Builder().build(result[:])
        after = result.index(tokens.HeadingEnd()) + 1
        assert tokens.Text(text="\n") == result[after]
        # Only so many of those without an end tag go on
        assert _get_depth(result[after:]) == (1 if end else 1 + 5)


@_both_tokenizers
def test_deepest_tags(tokenizer):
    """tags at the maximum depth have no contents, and their end tags are not lost"""
    for count, alone in (97, 0), (98, 0), (99, 1), (150, 52):
        text = "<b>" * count + "a" + "</b>" * count
        code = _parse(tokenizer, text + "<div>c</div>")
        assert "c" == code.filter_tags(recursive=False)[-1].contents
        result = tokenizer().tokenize(text)
        assert count - alone == result.count(tokens.TagCloseClose())
        # Those that start and those that end
        single = tokens.TagCloseSelfclose(padding="", implicit=True)
        assert 2 * alone == result.count(single)
    # There are templates in it, which count too
    text = "<div>" * 90 + "{{a|" * 20 + "b" + "}}" * 20 + "</div>" * 90 + "c"
    result = tokenizer().tokenize(text)
    assert 95 <= _get_depth(result) <= 99
    assert tokens.Text(text="c") == result[-1]
    assert 20 == result.count(tokens.TemplateOpen())


@_both_tokenizers
def test_many_open_tags(tokenizer):
    """many tags without an end tag do not change how later ones are read"""
    text = "<div><span>a</span> <b>c</b></div>"
    expected = tokenizer().tokenize(text)
    for before, count in (
        ("<span>b\n\n", 0),
        ("<p>b", 0),
        ("<small>b\n== c ==\n", 5),
        ("<div>b\n== c ==\n", 5),
    ):
        result = tokenizer().tokenize(before * 300 + "\n== d ==\n" + text)
        size = len(result) - 3 * count
        assert expected == result[size - len(expected) : size]
        ends = [type(token) for token in result[size:]]
        assert [tokens.TagOpenClose, tokens.Text, tokens.TagCloseClose] * count == ends


@_both_tokenizers
def test_many_split_tags(tokenizer):
    """formatting that is split at many places does not make a page very long"""
    # All <b> are in all <u>, so each </u> splits them
    text = "<u>" * 45 + "<b>" * 45 + "a</u>" * 45 + "a</b>" * 45
    result = tokenizer().tokenize(text)
    assert 5 * 45 == result.count(tokens.TagOpenOpen(continued=True))
    assert 40 == result.count(tokens.TagOpenOpen(invalid=True))
    code = Builder().build(result)
    assert text == code
    letters = _get_tags_around(to_html(code))
    assert [("a", ["b"] * count) for count in (5, 4, 3, 2, 1, 0)] == letters[45:51]
    # That is no problem with a few of them
    text = "<u>" * 45 + "<b><i><s>" + "a</u>" * 45 + "</b></i></s>"
    code = _parse(tokenizer, text)
    letters = _get_tags_around(to_html(code))
    expected = [("a", ["b", "i", "s", *["u"] * count]) for count in range(45, 0, -1)]
    assert expected == letters
    # If it goes on over whole blocks, it is around them
    text = "<ul><li><b>a</li>" + "<li>a</li>" * 200 + "</b></ul>"
    result = tokenizer().tokenize(text)
    assert 1 == result.count(tokens.TagOpenOpen(continued=True))


@_both_tokenizers
def test_many_headings(tokenizer):
    """open tags do not make a page with a lot of headings very long"""
    start = tokens.TagOpenOpen(continued=True)
    for tags, count in ("<b>", 1), ("<b><div><i>", 3), ("<b><i><s><u><tt><em>", 5):
        for headings in (1, 100, 5000):
            result = tokenizer().tokenize(tags + "\n=a=\nb" * headings)
            limit = 10_000 + count - 1 - (10_000 - 1) % count
            assert min(2 * count * headings, limit) == result.count(start)
