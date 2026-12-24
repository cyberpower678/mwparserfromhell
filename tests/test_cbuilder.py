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
Tests that the C builder does exactly what the Python code does, down to the private
attributes of each node, and that it handles errors, memory, and threads properly.
"""

from __future__ import annotations

import gc
import importlib.util
import random
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

import mwparserfromhell
from mwparserfromhell import wikicode
from mwparserfromhell.nodes import Node, Template, Text
from mwparserfromhell.nodes.extras import Attribute, Parameter
from mwparserfromhell.parser import Parser, ParserError, contexts
from mwparserfromhell.parser.builder import Builder
from mwparserfromhell.parser.tokenizer import Tokenizer
from mwparserfromhell.smart_list import SmartList
from mwparserfromhell.wikicode import Wikicode

from .test_tokenizer import _ALL_TESTS

ctokenizer = pytest.importorskip("mwparserfromhell.parser._tokenizer")

PIECES = [
    "{{", "}}", "{{{", "}}}", "[[", "]]", "[", "]", "|", "=", "''", "'''", "\n", "*",
    "#", ":", ";", "----", "{|", "|}", "|-", "||", "!!", "!", "<ref>", "</ref>",
    "<ref name=a/>", '<ref name="a b">', "<br>", "<br/>", "</br>", "<li>", "</div>",
    "<div class='x' id = y >", "<!--", "-->", "<nowiki>", "</nowiki>", "&nbsp;",
    "&#107;", "&#x6b;", "&#X6B;", "&", "http://a.com/x", "[http://a.com b]", "//b",
    " ", "a", "\xe9", "\u6f22", "\U0001f600", "== h ==", "<", ">", '"', "/", "<b",
    'style="a:b" ', "\t",
]  # fmt: skip

EVERYTHING = (
    "{{a|b=c|d}}{{{e|f}}}{{{g}}}[[h|i]][[j]][http://a.com k]http://b.com&nbsp;&#x6b;"
    "&#107;<!-- l -->\n== m ==\n<b class=n id='o p' disabled>q</b><br><hr/>''r''\n"
    '* s\n----\n{| class="t"\n|-\n! u || v\n| w\n|}'
)


def build_in_python(*args):
    return Builder().build(ctokenizer.CTokenizer().tokenize(*args))


def build_in_c(*args):
    return ctokenizer.CTokenizer().parse(*args)


def render(obj):
    """Return the text of a tree using only the Python methods."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(wikicode, "_render", wikicode._render_in_python)
        return str(obj)


def difference(expected, actual, path="code"):
    """Return where two trees differ, or None if they are the same."""
    if type(expected) is not type(actual):
        return f"{path}: {type(expected)} != {type(actual)}"
    pairs: list[tuple[Any, Any, Any]]
    if isinstance(expected, (Attribute, Node, Parameter, Wikicode)):
        if list(vars(expected)) != list(vars(actual)):
            return f"{path}: {list(vars(expected))} != {list(vars(actual))}"
        pairs = [(key, vars(expected)[key], vars(actual)[key]) for key in vars(actual)]
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            return f"{path}: {len(expected)} != {len(actual)}"
        pairs = [(i, *pair) for i, pair in enumerate(zip(expected, actual))]
        if isinstance(expected, SmartList):
            pairs.append(("_children", expected._children, actual._children))
    else:
        return None if expected == actual else f"{path}: {expected!r} != {actual!r}"
    for key, left, right in pairs:
        found = difference(left, right, f"{path}.{key}")
        if found:
            return found
    return None


def random_texts(count, seed=0):
    rng = random.Random(seed)
    for _ in range(count):
        yield "".join(rng.choice(PIECES) for _ in range(rng.randint(1, 30)))


def test_same_tree():
    """the C and Python builders should make identical trees"""
    texts = [test_case.input for test_case in _ALL_TESTS]
    for text in [EVERYTHING, *texts, *random_texts(3000)]:
        actual = build_in_c(text)
        assert difference(build_in_python(text), actual) is None, text
        assert str(actual) == ctokenizer.render(actual) == render(actual) == text


def test_parser_takes_python_tokenizer():
    """a parser should still work when it is given the Python tokenizer"""
    parser = Parser()
    parser._tokenizer = Tokenizer()
    assert str(parser.parse("{{a}}")) == "{{a}}"


def test_second_import():
    """nodes should be of the classes that a second import of the library made

    This runs in a subprocess because the other tests need the first ones.
    """
    program = textwrap.dedent(
        """
        import sys
        import mwparserfromhell

        first = mwparserfromhell.nodes.Template
        assert isinstance(mwparserfromhell.parse("{{a}}").nodes[0], first)
        for name in list(sys.modules):
            if name.startswith("mwparserfromhell"):
                del sys.modules[name]
        import mwparserfromhell

        second = mwparserfromhell.nodes.Template
        assert second is not first
        assert isinstance(mwparserfromhell.parse("{{a}}").nodes[0], second)
        """
    )
    subprocess.run([sys.executable, "-c", program], check=True)


def test_same_memory():
    """nodes should keep their attributes the way Python does, not in a dict each"""
    for actual, expected in zip(
        build_in_c(EVERYTHING).nodes, build_in_python(EVERYTHING).nodes
    ):
        referents = [type(value) for value in gc.get_referents(actual)]
        assert referents == [type(value) for value in gc.get_referents(expected)]


def test_closing_tag_is_shared():
    """a tag with no closing tag of its own should share its opening tag"""
    tag = build_in_c("<br/>").nodes[0]
    assert tag.closing_tag is tag.tag
    tag = build_in_c("<b></b>").nodes[0]
    assert tag.closing_tag is not tag.tag


def test_arguments():
    """parsing should take the same arguments as tokenizing"""
    assert str(build_in_c(b"{{a}}")) == "{{a}}"
    assert len(build_in_c("''a''").nodes[0].contents.nodes) == 1
    assert build_in_c("''a''", 0, True).nodes[0].value == "''a''"
    with pytest.raises(TypeError):
        build_in_c(None)
    with pytest.raises(AttributeError):
        ctokenizer.render(Text("a"))


@pytest.mark.parametrize(
    "error, args",
    [
        (ParserError, ("|", contexts.TEMPLATE_PARAM_VALUE)),
        (ParserError, ("[[a", contexts.WIKILINK_TITLE)),
        (ValueError, ("<b a=<li>c d\0>e</b>",)),
    ],
)
def test_same_error(error, args):
    """tokens that make no tree should raise the same error as in Python"""
    with pytest.raises(error) as expected:
        build_in_python(*args)
    with pytest.raises(error) as actual:
        build_in_c(*args)
    assert str(expected.value) == str(actual.value)


def test_render_after_changes():
    """text should follow every kind of change to a tree"""
    code = mwparserfromhell.parse(EVERYTHING)
    template = code.filter_templates()[0]
    template.add("x", "[[y]]")
    template.name = "z"
    link = code.filter_external_links()[0]
    link.title = None
    tag = code.filter_tags(matches=lambda node: node.tag == "b")[0]
    tag.add("new", "one two")
    tag.wiki_markup = "'''"
    code.filter_headings()[0].level = 6
    code.filter_wikilinks(matches=lambda node: node.title == "h")[0].text = None
    code.nodes = [*code.nodes, Text("end")]
    assert str(code) == render(code)
    for part in ("{{z|b=c|d|x=[[y]]}}", "[http://a.com]", "======", "[[h]]"):
        assert part in str(code)
    code.nodes = code.nodes[1:3]
    code.nodes = SmartList(range(3))[1:]
    assert str(code) == "12"


def test_render_subclasses():
    """a subclass should decide its own text, wherever it is in the tree"""

    class Loud(Template):
        def __str__(self):
            return super().__str__().upper()

    class Backwards(Wikicode):
        @property
        def nodes(self):
            return list(reversed(self._nodes))

        @nodes.setter
        def nodes(self, value):
            self._nodes = value

    class Quoted(str):
        def __str__(self):
            return Quoted(f"<{super().__str__()}>")

    code = mwparserfromhell.parse("{{a|b}}")
    parameter = code.filter_templates()[0].params[0]
    parameter.value.nodes = [Loud(mwparserfromhell.parse("c"))]
    assert str(code) == "{{a|{{C}}}}"
    assert str(Backwards(SmartList([Text("a"), Text("b")]))) == "ba"
    assert str(Wikicode(SmartList([Text(Quoted("a"))]))) == "<a>"


def test_render_reloaded_class():
    """a Wikicode class from loading the module again should work too"""
    spec = importlib.util.find_spec("mwparserfromhell.wikicode")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.Wikicode is not Wikicode
    code = module.Wikicode(SmartList([Text("a"), Template("b")]))
    assert str(code) == "a{{b}}"
    assert str(Wikicode(SmartList([code]))) == "a{{b}}"


def test_deep_nesting():
    """a tree too deep to walk should raise an error, not crash"""
    code = Wikicode(SmartList([Text("x")]))
    for _ in range(200000):
        code = Wikicode(SmartList([code]))
    with pytest.raises(RecursionError):
        str(code)
    while isinstance(code, Wikicode):  # Take it apart, since freeing it recurses too.
        code = code.nodes.pop()


def test_tree_that_contains_itself():
    """an endless tree should raise an error before it fills the memory"""
    code = mwparserfromhell.parse("a{{b}}" * 1000)
    code.filter_templates()[-1].add("c", code)
    calls = []

    class Counted(Text):
        def __str__(self):
            calls.append(None)
            return ""

    code.insert(0, Counted("d"))
    with pytest.raises(RecursionError):
        str(code)
    assert len(calls) <= sys.getrecursionlimit()
    code.nodes = []


def test_threads():
    """threads should be able to build and render at the same time"""
    shared = mwparserfromhell.parse(EVERYTHING)

    def work(seed):
        for text in random_texts(200, seed):
            assert str(mwparserfromhell.parse(text)) == text
            assert str(shared) == EVERYTHING
        return True

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(work, range(16)))


def test_render_while_changing():
    """a tree that another thread changes should still give some text"""
    code = mwparserfromhell.parse("a{{b|c}}" * 50)
    done = False

    def change():
        while not done:
            node = code.nodes.pop()
            code.nodes.insert(0, node)
            code.nodes.append(Text("x"))
            code.nodes.pop()

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(change)
        try:
            for _ in range(2000):
                str(code)
        finally:
            done = True
        future.result()


@pytest.mark.skipif(
    not hasattr(sys, "getallocatedblocks"), reason="needs CPython's allocator"
)
def test_no_leaks():
    """parsing, rendering, and failing should not lose memory"""

    def work():
        for _ in range(20):
            for end in range(len(EVERYTHING) + 1):
                str(build_in_c(EVERYTHING[:end]))
            with pytest.raises(ParserError):
                build_in_c("|", contexts.TEMPLATE_PARAM_VALUE)
        gc.collect()
        return sys.getallocatedblocks()

    work()
    before = work()
    assert work() - before < 20


def test_out_of_memory():
    """without memory, parsing and rendering should raise a MemoryError and nothing else

    This runs in a subprocess because a crash would end the test run.
    """
    pytest.importorskip("_testcapi")
    program = textwrap.dedent(
        """
        import gc
        import pickle
        import sys

        import _testcapi
        from mwparserfromhell.parser._tokenizer import CTokenizer, render

        def check(function, argument, describe):
            expected = describe(function(argument))
            number, result = 0, None
            while result is None:  # Until all allocations have failed once
                for stop in (number + 1, 0):  # Only this one fails, or all after it
                    gc.collect()  # Leaves no old objects that can be used again
                    _testcapi.set_nomemory(number, stop)
                    try:
                        result = function(argument)
                    except MemoryError:
                        result = None
                    finally:
                        _testcapi.remove_mem_hooks()
                    assert result is None or describe(result) == expected, number
                    assert describe(function(argument)) == expected, number
                number += 1

        check(CTokenizer().parse, sys.argv[1], pickle.dumps)
        check(render, CTokenizer().parse(sys.argv[1]), str)
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", program, EVERYTHING],
        check=False,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, (
        f"exit code: {result.returncode}\nstderr:\n{result.stderr}"
    )
