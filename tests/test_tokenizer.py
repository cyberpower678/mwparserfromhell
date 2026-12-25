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
from collections.abc import Generator
from dataclasses import dataclass

import pytest

from mwparserfromhell.definitions import (
    INVISIBLE_TAGS,
    PARSER_BLACKLIST,
    SINGLE,
    URI_SCHEMES,
)
from mwparserfromhell.parser import contexts, tokens
from mwparserfromhell.parser.builder import Builder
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


@pytest.mark.parametrize("test_case", _ALL_TESTS, ids=lambda test_case: test_case.name)
def test_roundtrip(test_case: _TestCase):
    actual = str(Builder().build(test_case.output[:]))
    assert test_case.input == actual


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_c_tokenizer_uses_c():
    """make sure the C tokenizer identifies as using a C extension"""
    assert CTokenizer is not None
    assert CTokenizer.USES_C is True
    assert CTokenizer().USES_C is True


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_same_definitions():
    """both tokenizers know the same tags and URI schemes"""
    assert CTokenizer is not None
    texts = []
    for tag in (*PARSER_BLACKLIST, *INVISIBLE_TAGS, *SINGLE, "b", "unknown"):
        texts.append(f"<{tag}>''a''<{tag}>{{{{b}}}}</{tag}> </{tag}>")
    for scheme in (*URI_SCHEMES, "unknown"):
        texts.append(f"{scheme}:a {scheme}://b [{scheme}:c d] [{scheme}://e f]")
    for text in texts:
        assert PyTokenizer().tokenize(text) == CTokenizer().tokenize(text)


def test_describe_context():
    assert "" == contexts.describe(0)
    ctx = contexts.describe(contexts.TEMPLATE_PARAM_KEY | contexts.HAS_TEXT)
    assert "TEMPLATE_PARAM_KEY|HAS_TEXT" == ctx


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
        # Gives up at once instead of trying the same routes again and again
        check("{|\\n" * 32)
        check("[[a|" * 95 + "]]" * 95 + "<b " * 40)
        # Names that are not ASCII need memory to be compared
        check("<\\u00e4>b</\\u00c4></\\u00e4><li\\u00e4>c")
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
                tokenizer.tokenize("<ref>a " * 4000)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, handler)
    assert tokenizer.tokenize("a") == [tokens.Text(text="a")]


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
def test_nested_memory():
    """Regression test: a page with many tokens in a deep nest must not need memory
    for all of them at each level.
    """
    assert CTokenizer is not None
    tracemalloc = pytest.importorskip("tracemalloc")
    text = "<b>" * 90 + "{{a}}" * 50000 + "</b>" * 90
    tracemalloc.start()
    try:
        CTokenizer().tokenize(text)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 100e6


@pytest.mark.skipif(CTokenizer is None, reason="CTokenizer not available")
@pytest.mark.parametrize(
    "text",
    [
        "{{a|b}}" * 10000,
        "<ref>a " * 1000,
        "<b " * 1000,
        "<!-- a" * 1000,
        "http://a" + "<!--" * 1000,
        "<nowiki>a&lt; " * 200,
        "<nowiki>" + "&lt;" * 20000 + "</nowiki>",
        "<nowiki>" + "</" * 5000,
    ],
    ids=[
        "templates",
        "open tags",
        "unfinished tags",
        "open comments",
        "open comments in a link",
        "open nowiki",
        "long nowiki",
        "unfinished ends of nowiki",
    ],
)
def test_gives_way(text):
    """Regression test: signals and other threads must get their turn while a long or a
    slow page is tokenized.

    They do whenever the C tokenizer calls a Python function, which a profiler can see.
    Nothing else in here calls one.
    """
    assert CTokenizer is not None
    events = []
    sys.setprofile(lambda frame, event, arg: events.append(event))
    try:
        CTokenizer().tokenize(text)
    finally:
        sys.setprofile(None)
    assert events.count("call") >= 10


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
