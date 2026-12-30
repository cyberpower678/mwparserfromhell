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

from __future__ import annotations

import os
import signal
import subprocess
import sys
import sysconfig
import textwrap
import threading
import timeit
from collections.abc import Generator
from dataclasses import dataclass

import pytest

from mwparserfromhell.definitions import (
    HTML_BLOCKS,
    HTML_FORMATTING,
    HTML_INLINE,
    HTML_OPTIONAL,
    INVISIBLE_TAGS,
    PARSER_BLACKLIST,
    PARSER_FUNCTIONS,
    SEPARATE_TAGS,
    SINGLE,
    URI_SCHEMES,
)
from mwparserfromhell.parser import contexts, tokens
from mwparserfromhell.parser.builder import Builder
from mwparserfromhell.parser.errors import ParserError
from mwparserfromhell.parser.tokenizer import Tokenizer as PyTokenizer

try:
    from mwparserfromhell.parser._tokenizer import CTokenizer
except ImportError:
    CTokenizer = None


class _TestParseError(Exception):
    """Raised internally when a test could not be parsed."""


@dataclass
class _TestCase:
    name: str
    label: str | None
    input: str
    output: list[tokens.Token]


def _load_tests(file_path, filename, text) -> Generator[_TestCase]:
    tests = text.split("\n---\n")
    for test in tests:
        name = None
        label = None
        input = None
        output = None

        for line in test.strip().splitlines():
            if line.startswith("name:"):
                name = line[len("name:") :].strip()
            elif line.startswith("label:"):
                label = line[len("label:") :].strip()
            elif line.startswith("input:"):
                raw = line[len("input:") :].strip()
                if raw[0] == '"' and raw[-1] == '"':
                    raw = raw[1:-1]
                raw = raw.encode("raw_unicode_escape")
                input = raw.decode("unicode_escape")
            elif line.startswith("output:"):
                raw = line[len("output:") :].strip()
                try:
                    output = eval(raw, dict(vars(tokens)))
                except Exception as err:  # noqa
                    raise _TestParseError(
                        f"Could not parse a test in {file_path!r}:\n\t{err}\n\n"
                        f"Raw test:\n{test}"
                    )

        if not name:
            raise _TestParseError(
                f"Test in {filename!r} lacks a name\nRaw test:\n{test}"
            )
            continue
        if input is None or output is None:
            raise _TestParseError(
                f"Test {name!r} in {file_path!r} lacks an input or an output"
            )
            continue
        if not isinstance(output, list) or not all(
            isinstance(tok, tokens.Token) for tok in output
        ):
            raise _TestParseError(
                f"Test {name!r} in {file_path!r} should have a list of tokens as its output"
            )

        yield _TestCase(
            name=f"{filename}:{name}",
            label=label,
            input=input,
            output=output,
        )


def build():
    """Load and install all tests from the 'tokenizer' directory."""
    directory = os.path.join(os.path.dirname(__file__), "tokenizer")
    extension = ".mwtest"
    for filename in os.listdir(directory):
        if not filename.endswith(extension):
            continue
        fullname = os.path.join(directory, filename)
        with open(fullname, encoding="utf8") as fp:
            text = fp.read()
            name = os.path.split(fullname)[1][: -len(extension)]
            yield from _load_tests(fullname, name, text)


_ALL_TESTS = list(build())


@pytest.mark.parametrize(
    "tokenizer",
    [tok for tok in [CTokenizer, PyTokenizer] if tok is not None],
    ids=lambda t: "CTokenizer" if t.USES_C else "PyTokenizer",
)
@pytest.mark.parametrize("test_case", _ALL_TESTS, ids=lambda test_case: test_case.name)
def test_tokenizer(tokenizer, test_case: _TestCase):
    actual = tokenizer().tokenize(test_case.input)
    assert test_case.output == actual


def test_many_heading_ends():
    """a heading has a limit on how often it looks for a later end"""
    text = "=" + " a =" * 1000 + "\nb"
    result = PyTokenizer().tokenize(text)
    assert result[0] == tokens.HeadingStart(level=1)
    assert result[2] == tokens.HeadingEnd()
    if CTokenizer is not None:
        assert CTokenizer().tokenize(text) == result


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_many_heading_ends_do_not_crash():
    """Regression test: a line with very many equals signs must not overflow the C
    stack.

    Run in a subprocess because a crash would end the test run.
    """
    program = textwrap.dedent(
        """
        from mwparserfromhell.parser._tokenizer import CTokenizer
        CTokenizer().tokenize("=" + " a =" * 1000000)
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", program],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"exit code: {result.returncode}\nstderr:\n{result.stderr}"
    )


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_failed_table_cell():
    """a table cell that failed at one depth should not be tried again at another one"""
    assert CTokenizer is not None
    for depth in range(50):
        text = "{{a|" * depth + "\n{|\n{|\n|{{a|{{a|b='''}}'''}}}}|\n|}'''}}"
        assert PyTokenizer().tokenize(text) == CTokenizer().tokenize(text)


@pytest.mark.parametrize("test_case", _ALL_TESTS, ids=lambda test_case: test_case.name)
def test_roundtrip(test_case: _TestCase):
    actual = str(Builder().build(test_case.output[:]))
    assert test_case.input == actual


_both_tokenizers = pytest.mark.parametrize(
    "tokenizer",
    [tok for tok in [CTokenizer, PyTokenizer] if tok is not None],
    ids=lambda t: "CTokenizer" if t.USES_C else "PyTokenizer",
)


def _get_depth(tokenizer, text):
    """Return how deep templates, arguments, and tags are nested in a text."""
    starts = (tokens.TemplateOpen, tokens.ArgumentOpen, tokens.TagOpenOpen)
    ends = (
        tokens.TemplateClose,
        tokens.ArgumentClose,
        tokens.TagCloseClose,
        tokens.TagCloseSelfclose,
    )
    depth = deepest = 0
    for token in tokenizer().tokenize(text):
        if isinstance(token, starts):
            depth += 1
            deepest = max(depth, deepest)
        elif isinstance(token, ends):
            depth -= 1
    return deepest


@_both_tokenizers
@pytest.mark.parametrize("braces", [2, 3])
@pytest.mark.parametrize("count", [10, 33, 66, 100, 128, 256, 1000, 5000])
def test_many_nested_braces(tokenizer, braces, count):
    """braces in a row count for the maximum depth too"""
    text = "{" * braces * count + "a" + "}" * braces * count
    assert min(braces * count // 3, 95) <= _get_depth(tokenizer, text) <= 100
    assert text == str(Builder().build(tokenizer().tokenize(text)))


@_both_tokenizers
@pytest.mark.parametrize(
    "start, end",
    [
        ("{{{" * 90 + "<b>" * 80, "</b>" * 80 + "}}}" * 90),
        ("<b>" * 80 + "{{" * 90, "}}b" * 90 + "</b>" * 80),
        ("<c>" * 80 + "{{" * 90, "}}b" * 90 + "</c>" * 80),
    ],
    ids=["tags inside of braces", "braces inside of tags", "braces in unknown tags"],
)
def test_many_nested_braces_and_tags(tokenizer, start, end):
    """tags and braces together are not nested any deeper either"""
    assert 95 <= _get_depth(tokenizer, start + "a" + end) <= 100


@_both_tokenizers
@pytest.mark.parametrize(
    "start, repeated",
    [
        ("<nowiki>", "</a"),
        ("", "<!--a"),
        ("{{a|", "[[<]]"),
        ("", "'''a"),
        (";", ":a"),
        ("a", "<!--b-->'''"),
        ("", "<foo>"),
        ("", "<foo></b>"),
        ("", "{{a|<foo>b}}"),
    ],
    ids=[
        "ends without a right angle in a raw tag",
        "comments without an end",
        "links with an invalid title in a parameter",
        "ticks on one line",
        "colons after a term",
        "ticks after comments",
        "tags without an end tag",
        "tags without an end tag before other end tags",
        "tags without an end tag in templates",
    ],
)
def test_time_is_proportional(tokenizer, start, repeated):
    """Regression test: a text that is 16 times as long must take about 16 times as
    long, and not 256 times.
    """
    short, long = (start + repeated * count for count in (50, 800))
    assert _shortest_time(tokenizer, long) < 64 * _shortest_time(tokenizer, short)


@_both_tokenizers
def test_long_tag_name(tokenizer):
    """the name of a tag is not read in full again at each ``<`` that is in the tag"""
    names = HTML_FORMATTING + HTML_INLINE + HTML_BLOCKS + HTML_OPTIONAL + SINGLE
    assert 10 == max(map(len, names))  # Longer ones would not be recognized there
    short, long = (f"<{'x' * count} {'<' * count}>" for count in (1000, 16000))
    assert _shortest_time(tokenizer, long) < 64 * _shortest_time(tokenizer, short)


@_both_tokenizers
def test_start_in_tag(tokenizer):
    """an end tag is an error if parsing starts in a tag that is not in the text"""
    for text in ("a</b>", "a</b>c", "<b>a</b>", "</b>"):
        with pytest.raises(ParserError):
            tokenizer().tokenize(text, contexts.TAG_BODY)


@_both_tokenizers
def test_start_in_link(tokenizer):
    """the result is the same if parsing starts in the title of a link"""
    for text in ("a|b", "a|<b>b</b> c", "a|<b>b", "a|b</b>", "a|<div><b>b"):
        result = tokenizer().tokenize(text + "]]", contexts.WIKILINK_TITLE)
        assert tokenizer().tokenize(f"[[{text}]]")[1:-1] == result


@_both_tokenizers
def test_many_open_braces(monkeypatch, tokenizer):
    """braces that would be nested too deeply are not tried again and again"""
    count = 0

    def init(self, **kwargs):
        nonlocal count
        count += 1
        self.update(kwargs)

    # Whatever is read again makes the same tokens again
    monkeypatch.setattr(tokens.Token, "__init__", init)
    tokenizer().tokenize(("}}" * 20 + "{{" * 30) * 150)
    assert count < 1400 * 150


def test_open_templates(monkeypatch):
    """text is not read again for each template that has one without an end in it"""
    count = 0

    def init(self, **kwargs):
        nonlocal count
        count += 1
        self.update(kwargs)

    # Whatever is read again makes the same tokens again
    monkeypatch.setattr(tokens.Token, "__init__", init)
    text = "{{a|b=" * 100
    for tokenizer in [tok for tok in [CTokenizer, PyTokenizer] if tok is not None]:
        count = 0
        assert tokenizer().tokenize(text) == [tokens.Text(text=text)]
        assert count < 20 * 100


class CountingTokenizer(PyTokenizer):
    """Counts how often it reads something, which shows how long it takes."""

    reads = 0

    def _read(self, *args, **kwargs):
        self.reads += 1
        return super()._read(*args, **kwargs)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("{{<|", "}}"),
        ("{{ {{b|", "}} <}}"),
        ("[[<|", "]]"),
        ("[[{{b|", "}}<|c]]"),
        ("{{<|[[<|", "]]}}"),
        ("{{b|{{<|[[c|[[<|", "]]]]}}}}"),
    ],
)
def test_nested_invalid_markup(start, end):
    """invalid templates and links stay text, also inside of each other"""
    text = "{{a|" + start * 15 + "d" + end * 15 + "}}"
    tokenizer = CountingTokenizer()
    result = tokenizer.tokenize(text)
    assert tokenizer.reads < 100 * len(text)
    if CTokenizer is not None:
        assert CTokenizer().tokenize(text) == result
    (template,) = Builder().build(result).filter_templates(recursive=False)
    assert len(template.params) == 1


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_c_tokenizer_uses_c():
    """make sure the C tokenizer identifies as using a C extension"""
    assert CTokenizer is not None
    assert CTokenizer.USES_C is True
    assert CTokenizer().USES_C is True


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_same_depth_with_invalid_link():
    """a link that is text does not count for how deep something is nested"""
    assert CTokenizer is not None
    text = "<c>" * 95 + "{{a|<d>[[<]]</d>}}" + "</c>" * 95
    assert CTokenizer().tokenize(text) == PyTokenizer().tokenize(text)


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
@pytest.mark.parametrize(
    "start, end",
    [
        ("", ""),
        ("<ref>", "</ref>"),
        ("b=\n== {{b}} == ", " ==\n"),
        ("\n{| a=", "\n|b\n|}"),
        ("\n{|\n|- a=", "\n|b\n|}"),
        ("\n{|\n| a=", " |b\n|}"),
    ],
    ids=["a parameter", "a tag", "a heading", "a table", "a row", "a cell"],
)
def test_same_depth_in_c(start, end):
    """both tokenizers know how deep something in other braces is nested"""
    assert CTokenizer is not None
    for around in range(3):
        for count in range(30, 34):
            text = start + "{{a|" * count + "b" + "}}" * count + end
            text = "[[a|" * around + "{{{{a|" + text + "}}c}}" + "]]" * around
            assert CTokenizer().tokenize(text) == PyTokenizer().tokenize(text)


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_same_definitions():
    """both tokenizers know the same tags and URI schemes"""
    assert CTokenizer is not None
    texts = []
    # A name with a NUL is another one, even if one of its letters is not ASCII. Only
    # the Kelvin sign can be one. Its small letter is a "k", as in MediaWiki
    others = ("unknown", "br\0", "math\0", "ref\0", "lin\u212a\0", "mar\u212a")
    html = (*HTML_FORMATTING, *HTML_INLINE, *HTML_BLOCKS, *HTML_OPTIONAL)
    others = (*PARSER_BLACKLIST, *INVISIBLE_TAGS, *SEPARATE_TAGS, *SINGLE, *others)
    for tag in (*html, *others):
        texts.append(f"<{tag}>''a''<{tag}>{{{{b}}}}</{tag}> </{tag}>")
        texts.append(f"<b>a<{tag}>b</b>c</{tag}> <p><{tag}>a\n\n<{tag}>b</p>c")
        texts += [f"<{tag}>a<{other}>b</{tag}>c</{other}>" for other in html]
    for scheme in (*URI_SCHEMES, "unknown"):
        texts.append(f"{scheme}:a {scheme}://b [{scheme}:c d] [{scheme}://e f]")
    for text in texts:
        assert PyTokenizer().tokenize(text) == CTokenizer().tokenize(text)


@_both_tokenizers
def test_url_ends_at_entity(tokenizer):
    """a URL without brackets ends at an escaped angle bracket or space in any form"""
    url = tokens.Text(text="http://example.com/")
    names = "lt gt nbsp #60 #62 #160 #060 #x3c #x3C #x3e #x3E #xa0 #xA0 #x0a0"
    for name in names.split():
        result = tokenizer().tokenize(f"http://example.com/&{name};a")
        assert [url, tokens.ExternalLinkClose()] == result[1:3], name
    for name in ("amp", "quot", "#6", "#61", "#600", "#x3", "#x3d", "#xa", "#xa00"):
        result = tokenizer().tokenize(f"http://example.com/&{name};a")
        assert tokens.ExternalLinkClose() == result[-1], name


@_both_tokenizers
def test_many_equals_signs_in_tag(tokenizer):
    """the equals signs of one heading are not nested in each other"""
    text = "{{a|b=<li><td>\n" + "= " * 200 + "\n</td>}}"
    result = tokenizer().tokenize(text)
    assert result[-2:] == [tokens.TagCloseClose(), tokens.TemplateClose()]
    assert result.count(tokens.HeadingEnd()) == 1


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_same_parser_functions():
    """both tokenizers know the same parser functions"""
    assert CTokenizer is not None
    for name in (*PARSER_FUNCTIONS, "unknown"):
        for function in (name, name.lower(), name.upper(), name + "x"):
            text = f"{{{{{function}:[a]}}}}"
            assert PyTokenizer().tokenize(text) == CTokenizer().tokenize(text)


def test_describe_context():
    assert "" == contexts.describe(0)
    ctx = contexts.describe(contexts.TEMPLATE_PARAM_KEY | contexts.HAS_TEXT)
    assert "TEMPLATE_PARAM_KEY|HAS_TEXT" == ctx


def _shortest_time(tokenizer, text):
    """Return how long it takes to tokenize a text, the shortest of a few times."""
    return min(timeit.repeat(lambda: tokenizer().tokenize(text), number=1))


def test_list_item_in_reference():
    """a tag that needs no end tag does not hide the end of a template in a reference"""
    text = "<ref>''{{a|<li>b}}</ref>''"
    for tokenizer in [tok for tok in [CTokenizer, PyTokenizer] if tok is not None]:
        result = tokenizer().tokenize(text)
        assert result[0] == tokens.TagOpenOpen()
        assert tokens.TemplateOpen() in result


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_entity_does_not_corrupt_heap():
    """Regression test: the C tokenizer must not mix raw libc calloc with
    PyObject_Free when handling an ampersand that is not a valid entity.

    Run in a subprocess with PYTHONMALLOC=debug so any allocator mismatch on
    the entity-parsing path is reported as a fatal error rather than silent
    heap corruption.
    """
    program = textwrap.dedent(
        """
        import mwparserfromhell
        from mwparserfromhell.parser._tokenizer import CTokenizer
        assert isinstance(mwparserfromhell.parser.Parser()._tokenizer, CTokenizer)
        for text in ("a & b", "{{T|p=a & b}}", "&amp;", "&#42;", "&#x2A;"):
            assert str(mwparserfromhell.parse(text)) == text
        """
    )
    env = {**os.environ, "PYTHONMALLOC": "debug"}
    result = subprocess.run(
        [sys.executable, "-c", program],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "C tokenizer triggered allocator mismatch under PYTHONMALLOC=debug:\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def test_many_digits_in_entity():
    """a number of any length in an HTML entity should be read without an error"""
    entity = [tokens.HTMLEntityStart(), tokens.HTMLEntityNumeric()]
    zeros = "0" * 5000 + "65"
    for tokenizer in [tok for tok in [CTokenizer, PyTokenizer] if tok is not None]:
        for text in ("&#" + "1" * 5000 + ";", "&#x" + "f" * 5000 + ";"):
            assert tokenizer().tokenize(text) == [tokens.Text(text=text)]
        assert tokenizer().tokenize(f"&#{zeros};") == [
            *entity,
            tokens.Text(text=zeros),
            tokens.HTMLEntityEnd(),
        ]


@_both_tokenizers
def test_many_zeros_in_entity(tokenizer):
    """an entity with ten times as many zeros must take about ten times as long, and
    not a hundred times"""
    short, long = ("&#" + "0" * count + "65;" for count in (100_000, 1_000_000))
    assert _shortest_time(tokenizer, long) < 40 * _shortest_time(tokenizer, short)


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
@pytest.mark.skipif(
    not sysconfig.get_config_var("Py_GIL_DISABLED"),
    reason="requires a free-threaded build",
)
def test_import_keeps_gil_disabled():
    """On free-threaded builds, importing the C tokenizer must not turn the
    GIL back on for the whole process.

    Run in a subprocess because the GIL state is process-wide and another
    extension imported by the test run could already have enabled it.
    """
    program = textwrap.dedent(
        """
        import sys
        import mwparserfromhell
        from mwparserfromhell.parser._tokenizer import CTokenizer
        assert isinstance(mwparserfromhell.parser.Parser()._tokenizer, CTokenizer)
        assert not sys._is_gil_enabled(), "importing the C tokenizer enabled the GIL"
        """
    )
    env = {key: value for key, value in os.environ.items() if key != "PYTHON_GIL"}
    result = subprocess.run(
        [sys.executable, "-c", program],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "C tokenizer re-enabled the GIL on a free-threaded build:\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_out_of_memory():
    """Regression test: when the C tokenizer runs out of memory, it must raise a
    MemoryError instead of crashing or returning wrong tokens, and work again after
    that.

    Run in a subprocess because a crash would end the test run.
    """
    pytest.importorskip("_testcapi")
    program = textwrap.dedent(
        """
        import gc

        import _testcapi
        from mwparserfromhell.parser._tokenizer import CTokenizer

        def check(text):
            expected = CTokenizer().tokenize(text)
            number, tokens = 0, None
            while tokens is None:  # Until all allocations have failed once
                for stop in (number + 1, 0):  # Only this one fails, or all after it
                    tokenizer = CTokenizer()
                    gc.collect()  # Leaves no old objects that can be used again
                    _testcapi.set_nomemory(number, stop)
                    try:
                        tokens = tokenizer.tokenize(text)
                    except MemoryError:
                        tokens = None
                    finally:
                        _testcapi.remove_mem_hooks()
                    assert tokens in (None, expected), (text, number, stop)
                    assert tokenizer.tokenize(text) == expected
                number += 1

        check(
            "{{a|b=c}}{{{d|e}}}[[f|g]][http://h i]http://j. k<l m='n' o=p >q</l>"
            "<br/>''r''\\n== s = ==\\n* &nbsp;&#x26;<!-- t -->\\n{|\\n| u || v\\n|}"
        )
        check("<br></br><li>a<nowiki>b</nowiki>\\n{|\\n! c=d | e\\n|}")
        # This used str.split(), which can crash free-threaded Python without memory
        check("http://a b")
        # Unclosed, so what was read is thrown away
        check("{|\\nabc")
        check("{{" + "a" * 31)
        check("<a b='c")
        # Failed routes are remembered, without which this has other tokens
        check("=''a'''")
        # Ticks and colons can be tags or a part of the text next to them
        check(";a:''b:'''c''''''d\\n''''<b>'''''e</b>:")
        # Tags, italics, and bold that are split or have no end
        check("<b>a<i>b</b>c</i></s >''d'''e''f'''[[g|</b>]]<span>h\\n\\n;;i:j")
        # Names that are not ASCII need memory to be compared
        check("''<\\u00e4>b</\\u00c4>")
        # Too long for a new buffer, so it has to grow
        for text in "[{}:b c]", "{}:b", "</{}>", "<pre>a</{}></pre>":
            check(text.format("a" * 33))
        check("{|" + " " * 32 + "\\n|}")
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", program],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, (
        f"exit code: {result.returncode}\nstderr:\n{result.stderr}"
    )


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_no_leak_out_of_memory():
    """Regression test: when the C tokenizer runs out of memory, it must free what it
    has read until then.

    Run in a subprocess because a crash would end the test run.
    """
    pytest.importorskip("_testcapi")
    program = textwrap.dedent(
        """
        import sys

        import _testcapi
        from mwparserfromhell.parser._tokenizer import CTokenizer

        def check(text):
            tokenizer = CTokenizer()
            number, tokens = 0, None

            def get_growth():
                nonlocal tokens
                blocks = sys.getallocatedblocks()
                for _ in range(50):
                    _testcapi.set_nomemory(number, number + 1)
                    try:
                        tokens = tokenizer.tokenize(text)
                    except MemoryError:
                        pass
                    finally:
                        _testcapi.remove_mem_hooks()
                return sys.getallocatedblocks() - blocks

            while tokens is None:  # Until all allocations have failed
                # Python keeps some memory to use it again, but not every time
                assert any(get_growth() < 25 for _ in range(20)), (text, number)
                number += 1

        check("=a=b=")
        check("<!--a-->")
        check("</br>")
        check("<pre>a</b></pre>")
        check(";a:''b'''c\\n''<ref>''d</ref >e:")
        check("<b>a<i></b ></u >''[[b|</i>]]")
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", program],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, (
        f"exit code: {result.returncode}\nstderr:\n{result.stderr}"
    )


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
@pytest.mark.skipif(
    not hasattr(signal, "setitimer"), reason="requires a timer that sends a signal"
)
def test_usable_after_interrupt():
    """Regression test: a tokenizer that was interrupted must work again."""
    assert CTokenizer is not None

    class Interrupt(Exception):
        pass

    def interrupt(*_):
        raise Interrupt

    tokenizer = CTokenizer()
    handler = signal.signal(signal.SIGALRM, interrupt)
    try:
        with pytest.raises(Interrupt):
            signal.setitimer(signal.ITIMER_REAL, 0.02)
            while True:
                tokenizer.tokenize("<foo>a " * 4000 + "</foo>")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, handler)
    assert tokenizer.tokenize("a") == [tokens.Text(text="a")]


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_ctokenizer_can_be_handed_to_another_thread():
    """Using one CTokenizer from different threads, one after another, is fine."""
    assert CTokenizer is not None
    tokenizer = CTokenizer()
    text = "[[a|b]] {{c|d=e}}"
    expected = tokenizer.tokenize(text)
    results = []
    worker = threading.Thread(target=lambda: results.append(tokenizer.tokenize(text)))
    worker.start()
    worker.join()
    assert results == [expected]
    assert tokenizer.tokenize(text) == expected


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
@pytest.mark.skipif(
    not hasattr(signal, "setitimer"), reason="requires a timer that sends a signal"
)
def test_interrupt_in_long_tag():
    """a signal must stop the tokenizer inside of a tag, and not only after it"""
    assert CTokenizer is not None
    signals = []

    def interrupt(*_):
        signals.append(True)
        # The first ones could also come right before or after the call
        if len(signals) == 5:
            raise TimeoutError

    text = '<b a="' + ";" * 10_000_000 + '"/>'
    handler = signal.signal(signal.SIGALRM, interrupt)
    try:
        signal.setitimer(signal.ITIMER_REAL, 0.002, 0.002)
        with pytest.raises(TimeoutError):
            CTokenizer().tokenize(text)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, handler)


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
@pytest.mark.skipif(
    sys.platform == "emscripten", reason="requires threads and subprocesses"
)
def test_ctokenizer_init_while_busy():
    """calling __init__() again must not disturb a call that is in progress

    Run in a subprocess because it crashed the interpreter.
    """
    program = textwrap.dedent(
        """
        import sys
        import threading
        from mwparserfromhell.parser._tokenizer import CTokenizer

        sys.setswitchinterval(1e-6)
        text = "[[a|b]] {{c|d=e}} ''f'' <ref>g</ref> " * 1000
        expected = CTokenizer().tokenize(text)
        tokenizer = CTokenizer()
        results = []

        def run():
            for _ in range(3):
                results.append(tokenizer.tokenize(text) == expected)

        thread = threading.Thread(target=run)
        thread.start()
        while thread.is_alive():
            tokenizer.__init__()
        thread.join()
        assert results == [True] * 3, results
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", program], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
@pytest.mark.skipif(
    not sysconfig.get_config_var("Py_GIL_DISABLED"),
    reason="requires a free-threaded build",
)
def test_ctokenizer_refuses_concurrent_use():
    """A CTokenizer used by two threads at once must raise rather than corrupt
    its parse state.

    Run in a subprocess because unguarded concurrent use can crash the
    interpreter.
    """
    program = textwrap.dedent(
        """
        import threading
        from mwparserfromhell.parser._tokenizer import CTokenizer

        text = "[[a|b]] {{c|d=e}} ''f'' <ref>g</ref> " * 4000
        expected = CTokenizer().tokenize(text)
        shared = CTokenizer()
        barrier = threading.Barrier(4)
        lock = threading.Lock()
        outcomes = []

        def run():
            barrier.wait()
            for _ in range(5):
                try:
                    outcome = shared.tokenize(text) == expected
                except RuntimeError as exc:
                    outcome = str(exc)
                with lock:
                    outcomes.append(outcome)

        threads = [threading.Thread(target=run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        refused = [item for item in outcomes if isinstance(item, str)]
        assert refused, "no concurrent call was refused"
        assert all("already in use" in item for item in refused), refused
        assert all(item is True for item in outcomes if not isinstance(item, str)), (
            "a shared tokenizer returned wrong tokens"
        )
        assert shared.tokenize(text) == expected
        """
    )
    env = {key: value for key, value in os.environ.items() if key != "PYTHON_GIL"}
    result = subprocess.run(
        [sys.executable, "-c", program],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "concurrent use of one CTokenizer was not refused:\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
