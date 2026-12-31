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
Tests for the Wikicode class, which manages a list of nodes.
"""

from __future__ import annotations

import pickle
import re
from copy import deepcopy
from functools import partial
from types import GeneratorType
from typing import cast

import pytest

from mwparserfromhell import parse
from mwparserfromhell.nodes import Argument, Heading, Node, Tag, Template, Text
from mwparserfromhell.smart_list import SmartList
from mwparserfromhell.wikicode import Wikicode

from .conftest import wrap, wraptext


def test_str():
    """test Wikicode.__str__()"""
    code1 = parse("foobar")
    code2 = parse("Have a {{template}} and a [[page|link]]")
    assert "foobar" == str(code1)
    assert "Have a {{template}} and a [[page|link]]" == str(code2)


def test_nodes():
    """test getter/setter for the nodes attribute"""
    code = parse("Have a {{template}}")
    assert ["Have a ", "{{template}}"] == code.nodes
    L1 = SmartList([Text("foobar"), Template(wraptext("abc"))])
    L2 = [Text("barfoo"), Template(wraptext("cba"))]
    L3 = "abc{{def}}"
    code.nodes = L1
    assert L1 is code.nodes
    code.nodes = L2
    assert L2 is code.nodes
    code.nodes = L3
    assert ["abc", "{{def}}"] == code.nodes
    with pytest.raises(ValueError):
        code.__setattr__("nodes", object)


@pytest.mark.parametrize("protocol", list(range(pickle.HIGHEST_PROTOCOL + 1)))
def test_pickling(protocol: int):
    """test Wikicode objects can be pickled"""
    code = parse("Have a {{template}} and a [[page|link]]")
    enc = pickle.dumps(code, protocol=protocol)
    assert pickle.loads(enc) == code


def test_deepcopy():
    """test that a deep copy is the same tree, but has its own nodes"""
    text = "{{a|b=c}} [[d|''e'']] <ref name=f>g</ref><br/>\n== h ==\n{{{i|j}}}"
    code = parse(text)
    template = code.filter_templates()[0]
    template.note = [template]  # type: ignore
    copied = deepcopy(code)
    assert code.get_tree() == copied.get_tree()
    template = copied.filter_templates()[0]
    assert template.note[0] is template  # type: ignore
    template.add("k", "l")
    copied.filter_tags()[0].contents = "m"
    assert text == code
    tag = copied.filter_tags(matches="<br/>")[0]
    assert tag.closing_tag is tag.tag
    section = code.get_sections()[1]
    deepcopy(section).append("n")
    assert "== h ==\n{{{i|j}}}" == section


@pytest.mark.parametrize(
    "start, end", [("<b>", "</b>"), ("[[a|", "]]"), ("{{", "|a}}"), ("{{{", "}}}")]
)
def test_deepcopy_deep_tree(start, end):
    """test that a tree can be copied even if it is nested very deeply"""
    text = start * 100 + "b" + end * 100
    code = parse(text)
    copied = deepcopy(code)
    assert text == copied
    assert code.get_tree() == copied.get_tree()


def test_deepcopy_subclasses():
    """test that a copy of a tree has what subclasses add to its nodes"""

    class Marked(Text):
        __slots__ = ("mark",)
        mark: list[str]

    class Cached(Text):
        cache: str | None

        def __getstate__(self):
            return {**vars(self), "cache": None}

    marked, cached = Marked("a"), Cached("b")
    marked.mark = ["c"]
    cached.cache = "d"
    copied = deepcopy(wrap([marked, Template(wrap([cached]))]))
    assert "a{{b}}" == copied
    assert ["c"] == copied.nodes[0].mark  # type: ignore
    assert copied.nodes[0].mark is not marked.mark  # type: ignore
    assert copied.nodes[1].name.nodes[0].cache is None  # type: ignore


def test_get():
    """test Wikicode.get()"""
    code = parse("Have a {{template}} and a [[page|link]]")
    assert code.nodes[0] is code.get(0)
    assert code.nodes[2] is code.get(2)
    with pytest.raises(IndexError):
        code.get(4)


def test_set():
    """test Wikicode.set()"""
    code = parse("Have a {{template}} and a [[page|link]]")
    code.set(1, "{{{argument}}}")
    assert "Have a {{{argument}}} and a [[page|link]]" == code
    assert isinstance(code.get(1), Argument)
    code.set(2, None)
    assert "Have a {{{argument}}}[[page|link]]" == code
    code.set(-3, "This is an ")
    assert "This is an {{{argument}}}[[page|link]]" == code
    with pytest.raises(ValueError):
        code.set(1, "foo {{bar}}")
    with pytest.raises(IndexError):
        code.set(3, "{{baz}}")
    with pytest.raises(IndexError):
        code.set(-4, "{{baz}}")


def test_contains():
    """test Wikicode.contains()"""
    code = parse("Here is {{aaa|{{bbb|xyz{{ccc}}}}}} and a [[page|link]]")
    tmpl1, tmpl2, tmpl3 = code.filter_templates()
    tmpl4 = parse("{{ccc}}").filter_templates()[0]
    assert code.contains(tmpl1) is True
    assert code.contains(tmpl3) is True
    assert code.contains(tmpl4) is False
    assert code.contains(str(tmpl4)) is True
    assert code.contains(tmpl2.params[0].value) is True


@pytest.mark.parametrize("name", ["insert_before", "insert_after", "replace"])
def test_find_emptied_node(name: str):
    """a node without text inside of a value without text can be found"""
    code = parse("<b>a</b>")
    node = code.filter_text(matches="a")[0]
    node.value = ""
    assert code.contains(node)
    getattr(code, name)(node, "x")
    assert "<b>x</b>" == str(code)


def test_replace_in_section_that_lost_nodes():
    """a section should still know its nodes after the page lost some"""
    code = parse("a{{b}}c[[d]]")
    section = code.get_sections()[0]
    code.nodes.pop(-1)
    section.replace("c", "x")
    assert "a{{b}}x" == str(section) == str(code)


def test_index():
    """test Wikicode.index()"""
    code = parse("Have a {{template}} and a [[page|link]]")
    assert 0 == code.index("Have a ")
    assert 3 == code.index("[[page|link]]")
    assert 1 == code.index(code.get(1))
    with pytest.raises(ValueError):
        code.index("foo")

    code = parse("{{foo}}{{bar|{{baz}}}}")
    assert 1 == code.index("{{bar|{{baz}}}}")
    assert 1 == code.index("{{baz}}", recursive=True)
    assert 1 == code.index(cast(Template, code.get(1)).get(1).value, recursive=True)
    with pytest.raises(ValueError):
        code.index("{{baz}}", recursive=False)
    with pytest.raises(ValueError):
        code.index(cast(Template, code.get(1)).get(1).value, recursive=False)


def test_get_ancestors_parent():
    """test Wikicode.get_ancestors() and Wikicode.get_parent()"""
    code = parse("{{a|{{b|{{d|{{e}}{{f}}}}{{g}}}}}}{{c}}")
    tmpl = code.filter_templates(matches=lambda n: n.name == "f")[0]
    parent1 = code.filter_templates(matches=lambda n: n.name == "d")[0]
    parent2 = code.filter_templates(matches=lambda n: n.name == "b")[0]
    parent3 = code.filter_templates(matches=lambda n: n.name == "a")[0]
    fake = parse("{{f}}").get(0)

    assert [parent3, parent2, parent1] == code.get_ancestors(tmpl)
    assert parent1 is code.get_parent(tmpl)
    assert [] == code.get_ancestors(parent3)
    assert None is code.get_parent(parent3)
    with pytest.raises(ValueError):
        code.get_ancestors(fake)
    with pytest.raises(ValueError):
        code.get_parent(fake)


def test_get_children_with_contexts():
    """other programs use this internal method to find the parent of each node"""
    code = parse("{{a|b[[c]]}}")
    found = Wikicode._get_children(code.get(0), contexts=True, parent=code)
    assert [
        (code, code.get(0)),
        ("a", "a"),
        ("b[[c]]", "b"),
        ("b[[c]]", "[[c]]"),
        ("c", "c"),
    ] == list(found)
    found = Wikicode._get_children(code.get(0), True, Template, code)
    assert [(code, code.get(0))] == list(found)


def test_insert():
    """test Wikicode.insert()"""
    code = parse("Have a {{template}} and a [[page|link]]")
    code.insert(1, "{{{argument}}}")
    assert "Have a {{{argument}}}{{template}} and a [[page|link]]" == code
    assert isinstance(code.get(1), Argument)
    code.insert(2, None)
    assert "Have a {{{argument}}}{{template}} and a [[page|link]]" == code
    code.insert(-3, Text("foo"))
    assert "Have a {{{argument}}}foo{{template}} and a [[page|link]]" == code

    code2 = parse("{{foo}}{{bar}}{{baz}}")
    code2.insert(1, "abc{{def}}ghi[[jk]]")
    assert "{{foo}}abc{{def}}ghi[[jk]]{{bar}}{{baz}}" == code2
    assert [
        "{{foo}}",
        "abc",
        "{{def}}",
        "ghi",
        "[[jk]]",
        "{{bar}}",
        "{{baz}}",
    ] == code2.nodes

    code3 = parse("{{foo}}bar")
    code3.insert(1000, "[[baz]]")
    code3.insert(-1000, "derp")
    assert "derp{{foo}}bar[[baz]]" == code3

    # Several nodes keep their order wherever they are inserted
    code4 = parse("{{foo}}{{bar}}")
    code4.insert(-1, "a{{b}}")
    assert "{{foo}}a{{b}}{{bar}}" == code4
    code4.insert(1000, "[[c]]d")
    code4.insert(-1000, "{{{e}}}f")
    assert "{{{e}}}f{{foo}}a{{b}}{{bar}}[[c]]d" == code4
    with pytest.raises(TypeError):
        code4.insert(None, "g")  # type: ignore
    assert "{{{e}}}f{{foo}}a{{b}}{{bar}}[[c]]d" == code4

    # The same in a section, which has other nodes before and after it
    code5 = parse("{{foo}}\n== bar ==\n[[baz]]\n== spam ==\n")
    section = code5.get_sections()[1]
    section.insert(-1, "a{{b}}")
    section.insert(1000, "[[c]]d")
    section.insert(-1000, "{{{e}}}f")
    assert "{{{e}}}f== bar ==\n[[baz]]a{{b}}\n[[c]]d" == section
    assert "{{foo}}\n" + str(section) + "== spam ==\n" == code5


def _test_search(meth, expected):
    """Base test for insert_before(), insert_after(), and replace()."""
    code = parse("{{a}}{{b}}{{c}}{{d}}{{e}}")
    func = partial(meth, code)
    func("{{b}}", "x", recursive=True)
    func("{{d}}", "[[y]]", recursive=False)
    func(code.get(2), "z")
    assert expected[0] == code
    with pytest.raises(ValueError):
        func("{{r}}", "n", recursive=True)
    with pytest.raises(ValueError):
        func("{{r}}", "n", recursive=False)
    fake = parse("{{a}}").get(0)
    with pytest.raises(ValueError):
        func(fake, "n", recursive=True)
    with pytest.raises(ValueError):
        func(fake, "n", recursive=False)

    code2 = parse("{{a}}{{a}}{{a}}{{b}}{{b}}{{b}}")
    func = partial(meth, code2)
    func(code2.get(1), "c", recursive=False)
    func("{{a}}", "d", recursive=False)
    func(code2.get(-1), "e", recursive=True)
    func("{{b}}", "f", recursive=True)
    assert expected[1] == code2

    code3 = parse("{{a|{{b}}|{{c|d={{f}}}}}}")
    func = partial(meth, code3)
    obj = cast(Template, code3.get(0)).params[0].value.get(0)
    with pytest.raises(ValueError):
        func(obj, "x", recursive=False)
    func(obj, "x", recursive=True)
    with pytest.raises(ValueError):
        func("{{f}}", "y", recursive=False)
    func("{{f}}", "y", recursive=True)
    assert expected[2] == code3

    code4 = parse("{{a}}{{b}}{{c}}{{d}}{{e}}{{f}}{{g}}{{h}}{{i}}{{j}}")
    func = partial(meth, code4)
    fake = parse("{{b}}{{c}}")
    with pytest.raises(ValueError):
        func(fake, "q", recursive=False)
    with pytest.raises(ValueError):
        func(fake, "q", recursive=True)
    func("{{b}}{{c}}", "w", recursive=False)
    func("{{d}}{{e}}", "x", recursive=True)
    func(Wikicode(code4.nodes[-2:]), "y", recursive=False)
    func(Wikicode(code4.nodes[-2:]), "z", recursive=True)
    assert expected[3] == code4
    with pytest.raises(ValueError):
        func("{{c}}{{d}}", "q", recursive=False)
    with pytest.raises(ValueError):
        func("{{c}}{{d}}", "q", recursive=True)

    code5 = parse("{{a|{{b}}{{c}}|{{f|{{g}}={{h}}{{i}}}}}}")
    func = partial(meth, code5)
    with pytest.raises(ValueError):
        func("{{b}}{{c}}", "x", recursive=False)
    func("{{b}}{{c}}", "x", recursive=True)
    obj = (
        cast(Template, cast(Template, code5.get(0)).params[1].value.get(0))
        .params[0]
        .value
    )
    with pytest.raises(ValueError):
        func(obj, "y", recursive=False)
    func(obj, "y", recursive=True)
    assert expected[4] == code5

    code6 = parse("here is {{some text and a {{template}}}}")
    func = partial(meth, code6)
    with pytest.raises(ValueError):
        func("text and", "ab", recursive=False)
    func("text and", "ab", recursive=True)
    with pytest.raises(ValueError):
        func("is {{some", "cd", recursive=False)
    func("is {{some", "cd", recursive=True)
    assert expected[5] == code6

    code7 = parse("{{foo}}{{bar}}{{baz}}{{foo}}{{baz}}")
    func = partial(meth, code7)
    obj = wrap([code7.get(0), code7.get(2)])
    with pytest.raises(ValueError):
        func(obj, "{{lol}}")
    func("{{foo}}{{baz}}", "{{lol}}")
    assert expected[6] == code7

    code8 = parse("== header ==")
    func = partial(meth, code8)
    sec1, sec2 = code8.get_sections(include_headings=False)
    func(sec1, "lead\n")
    func(sec2, "\nbody")
    assert expected[7] == code8

    code9 = parse("{{foo}}")
    meth(code9.get_sections()[0], code9.get_sections()[0], "{{bar}}")
    meth(code9.get_sections()[0], code9, "{{baz}}")
    meth(code9, code9, "{{qux}}")
    meth(code9, code9.get_sections()[0], "{{quz}}")
    assert expected[8] == code9


def test_insert_before():
    """test Wikicode.insert_before()"""

    def meth(code, *args, **kw):
        return code.insert_before(*args, **kw)

    expected = [
        "{{a}}xz{{b}}{{c}}[[y]]{{d}}{{e}}",
        "d{{a}}cd{{a}}d{{a}}f{{b}}f{{b}}ef{{b}}",
        "{{a|x{{b}}|{{c|d=y{{f}}}}}}",
        "{{a}}w{{b}}{{c}}x{{d}}{{e}}{{f}}{{g}}{{h}}yz{{i}}{{j}}",
        "{{a|x{{b}}{{c}}|{{f|{{g}}=y{{h}}{{i}}}}}}",
        "here cdis {{some abtext and a {{template}}}}",
        "{{foo}}{{bar}}{{baz}}{{lol}}{{foo}}{{baz}}",
        "lead\n== header ==\nbody",
        "{{quz}}{{qux}}{{baz}}{{bar}}{{foo}}",
    ]
    _test_search(meth, expected)


def test_insert_after():
    """test Wikicode.insert_after()"""

    def meth(code, *args, **kw):
        return code.insert_after(*args, **kw)

    expected = [
        "{{a}}{{b}}xz{{c}}{{d}}[[y]]{{e}}",
        "{{a}}d{{a}}dc{{a}}d{{b}}f{{b}}f{{b}}fe",
        "{{a|{{b}}x|{{c|d={{f}}y}}}}",
        "{{a}}{{b}}{{c}}w{{d}}{{e}}x{{f}}{{g}}{{h}}{{i}}{{j}}yz",
        "{{a|{{b}}{{c}}x|{{f|{{g}}={{h}}{{i}}y}}}}",
        "here is {{somecd text andab a {{template}}}}",
        "{{foo}}{{bar}}{{baz}}{{foo}}{{baz}}{{lol}}",
        "lead\n== header ==\nbody",
        "{{foo}}{{bar}}{{baz}}{{qux}}{{quz}}",
    ]
    _test_search(meth, expected)


def test_replace():
    """test Wikicode.replace()"""

    def meth(code, *args, **kw):
        return code.replace(*args, **kw)

    expected = [
        "{{a}}xz[[y]]{{e}}",
        "dcdffe",
        "{{a|x|{{c|d=y}}}}",
        "{{a}}wx{{f}}{{g}}z",
        "{{a|x|{{f|{{g}}=y}}}}",
        "here cd ab a {{template}}}}",
        "{{foo}}{{bar}}{{baz}}{{lol}}",
        "lead\n== header ==\nbody",
        "{{quz}}",
    ]
    _test_search(meth, expected)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (None, ""),
        ("x{{y}}", "x{{y}}"),
        (b"x", "x"),
        (1, "1"),
        (Text("x"), "x"),
        (parse("x{{y}}"), "x{{y}}"),
        (["x", Text("y"), None, "{{z}}"], "xy{{z}}"),
    ],
)
def test_value_types(value, text):
    """a value should give the same text in place of a node and of a part of one"""
    for obj in ("{{foo}}", "{{foo"):
        for name, expected in (
            ("insert_before", text + obj),
            ("insert_after", obj + text),
            ("replace", text),
        ):
            code = parse("a {{foo}} b")
            getattr(code, name)(obj, value)
            assert "a {{foo}} b".replace(obj, expected) == code


@pytest.mark.parametrize("name", ["insert_before", "insert_after", "replace"])
def test_refused_value(name):
    """a value that can't be parsed should not get into a part of a node"""
    code = parse("a {{foo}} b")
    with pytest.raises(ValueError):
        getattr(code, name)("{{foo", object())
    assert "a {{foo}} b" == code


def test_append():
    """test Wikicode.append()"""
    code = parse("Have a {{template}}")
    code.append("{{{argument}}}")
    assert "Have a {{template}}{{{argument}}}" == code
    assert isinstance(code.get(2), Argument)
    code.append(None)
    assert "Have a {{template}}{{{argument}}}" == code
    code.append(Text(" foo"))
    assert "Have a {{template}}{{{argument}}} foo" == code
    with pytest.raises(ValueError):
        code.append(slice(0, 1))


def test_add_to_itself():
    """a page can get another copy of itself or of one of its sections"""
    text = "a\n== h ==\nb\n== i ==\nc"
    for i, expected in enumerate([text, "a\n", "== h ==\nb\n", "== i ==\nc"]):
        page = parse(text)
        page.insert(0, [page, *page.get_sections()][i])
        assert expected + text == page
        page = parse(text)
        page.append([page, *page.get_sections()][i])
        assert text + expected == page


def test_remove():
    """test Wikicode.remove()"""

    def meth(code, obj, value, **kw):
        return code.remove(obj, **kw)

    expected = [
        "{{a}}{{c}}",
        "",
        "{{a||{{c|d=}}}}",
        "{{a}}{{f}}",
        "{{a||{{f|{{g}}=}}}}",
        "here   a {{template}}}}",
        "{{foo}}{{bar}}{{baz}}",
        "== header ==",
        "",
    ]
    _test_search(meth, expected)


def test_replace_several_nodes():
    """a string that goes over several nodes should only be found where they are"""
    # The end of a list followed by its start is not a match
    code = parse("[[z]] [[b]][[z]] [[b]]")
    code.replace("[[b]][[z]]", "x")
    assert "[[z]] x [[b]]" == str(code)
    # The first value is like the last node, but has no others before it
    code = parse("{{t|[[b]]|see [[a]] and [[b]]}}")
    code.replace("see [[a]] and [[b]]", "x")
    assert "{{t|[[b]]|x}}" == str(code)


@pytest.mark.parametrize(
    "text, ticks, expected",
    [
        ("a''\n''b'' {{c|''d''}}", "''", "ax\nxbx {{c|xdx}}"),
        ("a'''\n'''b''' ''c''", "'''", "ax\nxbx ''c''"),
        ("''a\n''a'' b", "''a", "x\nx'' b"),
        ("''\n''b''\n", "''\n", "x''bx"),
    ],
)
def test_replace_ticks(text, ticks, expected):
    """ticks should be found everywhere, also if they are a tag of their own once"""
    code = parse(text)
    code.replace(ticks, "x")
    assert expected == code
    code = parse(text)
    code.remove(ticks)
    assert expected.replace("x", "") == code
    code = parse(text)
    with pytest.raises(ValueError):
        code.replace("''e", "x")


@pytest.mark.parametrize(
    "text, tag, expected",
    [
        ("<b>a</b> <b>c", "<b>", "xa</b> xc"),
        ("a</b> <b>c</b>", "</b>", "ax <b>cx"),
        ("{{a|<b>c}} <b>d</b>", "<b>", "{{a|xc}} xd</b>"),
        ("<li>a<li>c</li>", "<li>", "xaxc</li>"),
        ("<b>a</b>c</b> <b>a</b>", "<b>a</b>", "xc</b> x"),
        ("<b>a <b>a</b>", "<b>a", "x x</b>"),
    ],
)
def test_replace_half_tags(text, tag, expected):
    """a start tag or end tag should be found everywhere, whatever belongs to it"""
    code = parse(text)
    code.replace(tag, "x")
    assert expected == code
    code = parse(text)
    code.remove(tag)
    assert expected.replace("x", "") == code


def test_matches():
    """test Wikicode.matches()"""
    code1 = parse("Cleanup")
    code2 = parse("\nstub<!-- TODO: make more specific -->")
    code3 = parse("Hello world!")
    code4 = parse("World,_hello?")
    code5 = parse("")
    assert code1.matches("Cleanup") is True
    assert code1.matches("cleanup") is True
    assert code1.matches("  cleanup\n") is True
    assert code1.matches("CLEANup") is False
    assert code1.matches("Blah") is False
    assert code2.matches("stub") is True
    assert code2.matches("Stub<!-- no, it's fine! -->") is True
    assert code2.matches("StuB") is False
    assert code1.matches(("cleanup", "stub")) is True
    assert code2.matches(("cleanup", "stub")) is True
    assert code2.matches(("StuB", "sTUb", "foobar")) is False
    assert code2.matches(["StuB", "sTUb", "foobar"]) is False
    assert code2.matches(("StuB", "sTUb", "foo", "bar", "Stub")) is True
    assert code2.matches(["StuB", "sTUb", "foo", "bar", "Stub"]) is True
    assert code3.matches("hello world!") is True
    assert code3.matches("hello_world!") is True
    assert code3.matches("hello__world!") is True
    assert code4.matches("World,_hello?") is True
    assert code4.matches("World, hello?") is True
    assert code4.matches("World,  hello?") is True
    assert code5.matches("") is True
    assert code5.matches("<!-- nothing -->") is True
    assert code5.matches(("a", "b", "")) is True
    for space in ("\n ", "\t"):
        code6 = parse(f"{{{{foo bar{space}|baz}}}}")
        assert code6.filter_templates()[0].name.matches("Foo bar") is True


@pytest.mark.parametrize("name", ["#invoke:Foo", "#if:", ":Foo", "*foo", ";foo", "foo"])
def test_matches_itself(name):
    """a name or title should match its text, even if this alone would be a list"""
    code = parse("{{" + name + "|bar}}[[" + name + "]]")
    for this in (code.filter_templates()[0].name, code.filter_wikilinks()[0].title):
        assert this.matches(name) is True
        assert this.matches(f" {name}\n") is True
        assert this.matches(["bar", name]) is True
        assert this.matches(name + "bar") is False


@pytest.mark.parametrize(
    "space",
    [
        " ",
        "_",
        *"\xa0\u1680\u180e\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008",
        *"\u2009\u200a\u2028\u2029\u202f\u205f\u3000",
        "&nbsp;",
        " _\u3000",
    ],
)
def test_matches_spaces(space):
    """test that Wikicode.matches() knows the spaces that MediaWiki does"""
    for text in (f"foo{space}bar", f"{space}foo{space}{space}bar{space}\n"):
        assert parse(text).matches("Foo bar") is True
        assert parse("Foo bar").matches(text) is True
    assert parse(f"foo{space}bar").matches("foobar") is False


@pytest.mark.parametrize("mark", "\u200e\u200f\u202a\u202b\u202c\u202d\u202e")
def test_matches_direction_marks(mark):
    """test that Wikicode.matches() ignores the same marks as MediaWiki"""
    assert parse(f"{mark}foo {mark} bar{mark}").matches("Foo bar") is True
    assert parse(mark).matches("") is True


@pytest.mark.parametrize("char", "\t\x85\xad\u200b\u200d\u2060\ufeff")
def test_matches_no_space(char):
    """test characters that MediaWiki does not take for a space in a page name"""
    assert parse(f"foo{char}bar").matches("foo bar") is False
    assert parse(f"foo{char}bar").matches("foobar") is False


def test_filter_family():
    """test the Wikicode.i?filter() family of functions"""

    def genlist(gen):
        assert isinstance(gen, GeneratorType)
        return list(gen)

    def ifilter(code):
        return lambda *a, **k: genlist(code.ifilter(*a, **k))

    code = parse("a{{b}}c[[d]]{{{e}}}{{f}}[[g]]")
    for func in (code.filter, ifilter(code)):
        assert [
            "a",
            "{{b}}",
            "b",
            "c",
            "[[d]]",
            "d",
            "{{{e}}}",
            "e",
            "{{f}}",
            "f",
            "[[g]]",
            "g",
        ] == func()
        assert ["{{{e}}}"] == func(forcetype=Argument)
        assert code.get(4) is func(forcetype=Argument)[0]
        assert list("abcdefg") == func(forcetype=Text)
        assert [] == func(forcetype=Heading)
        with pytest.raises(TypeError):
            func(forcetype=True)  # type: ignore

    funcs = [
        lambda name, **kw: getattr(code, "filter_" + name)(**kw),
        lambda name, **kw: genlist(getattr(code, "ifilter_" + name)(**kw)),
    ]
    for get_filter in funcs:
        assert ["{{{e}}}"] == get_filter("arguments")
        assert code.get(4) is get_filter("arguments")[0]
        assert [] == get_filter("comments")
        assert [] == get_filter("external_links")
        assert [] == get_filter("headings")
        assert [] == get_filter("html_entities")
        assert [] == get_filter("tags")
        assert ["{{b}}", "{{f}}"] == get_filter("templates")
        assert list("abcdefg") == get_filter("text")
        assert ["[[d]]", "[[g]]"] == get_filter("wikilinks")

    code2 = parse("{{a|{{b}}|{{c|d={{f}}{{h}}}}}}")
    for func in (code2.filter, ifilter(code2)):
        assert ["{{a|{{b}}|{{c|d={{f}}{{h}}}}}}"] == func(
            recursive=False, forcetype=Template
        )
        assert [
            "{{a|{{b}}|{{c|d={{f}}{{h}}}}}}",
            "{{b}}",
            "{{c|d={{f}}{{h}}}}",
            "{{f}}",
            "{{h}}",
        ] == func(recursive=True, forcetype=Template)

    code3 = parse("{{foobar}}{{FOO}}{{baz}}{{bz}}{{barfoo}}")
    for func in (code3.filter, ifilter(code3)):
        assert ["{{foobar}}", "{{barfoo}}"] == func(
            False, matches=lambda node: "foo" in node
        )
        assert ["{{foobar}}", "{{FOO}}", "{{barfoo}}"] == func(False, matches=r"foo")
        assert ["{{foobar}}", "{{FOO}}"] == func(matches=r"^{{foo.*?}}")
        assert ["{{foobar}}"] == func(matches=r"^{{foo.*?}}", flags=re.UNICODE)
        assert ["{{baz}}", "{{bz}}"] == func(matches=r"^{{b.*?z")
        assert ["{{baz}}"] == func(matches=r"^{{b.+?z}}")
        # A compiled regex keeps its own flags
        assert ["{{foobar}}"] == func(matches=re.compile("^{{foo"))
        assert ["{{foobar}}", "{{FOO}}"] == func(
            matches=re.compile("^{{foo", re.IGNORECASE)
        )

    exp_rec = [
        "{{a|{{b}}|{{c|d={{f}}{{h}}}}}}",
        "{{b}}",
        "{{c|d={{f}}{{h}}}}",
        "{{f}}",
        "{{h}}",
    ]
    exp_unrec = ["{{a|{{b}}|{{c|d={{f}}{{h}}}}}}"]
    assert exp_rec == code2.filter_templates()
    assert exp_unrec == code2.filter_templates(recursive=False)
    assert exp_rec == code2.filter_templates(recursive=True)
    assert exp_rec == code2.filter_templates(True)
    assert exp_unrec == code2.filter_templates(False)

    assert ["{{foobar}}"] == code3.filter_templates(
        matches=lambda node: node.name.matches("Foobar")
    )
    assert ["{{baz}}", "{{bz}}"] == code3.filter_templates(matches=r"^{{b.*?z")
    assert [] == code3.filter_tags(matches=r"^{{b.*?z")
    assert [] == code3.filter_tags(matches=r"^{{b.*?z", flags=0)
    with pytest.raises(TypeError):
        code.filter_templates(a=42)  # type: ignore
    with pytest.raises(TypeError):
        code.filter_templates(forcetype=Template)  # type: ignore
    with pytest.raises(TypeError):
        code.filter_templates(1, 0, 0, Template)  # type: ignore

    code4 = parse("{{foo}}<b>{{foo|{{bar}}}}</b>")
    actual1 = code4.filter_templates(recursive=code4.RECURSE_OTHERS)
    actual2 = code4.filter_templates(code4.RECURSE_OTHERS)
    assert ["{{foo}}", "{{foo|{{bar}}}}"] == actual1
    assert ["{{foo}}", "{{foo|{{bar}}}}"] == actual2


@pytest.mark.parametrize(
    ("wikitext", "expected"),
    [
        ("{{foo}}{{bar}}{{baz}}{{boo}}", ""),
        ("[[{{foo}}{{bar}}{{baz}}{{boo}}]]", "[[]]"),
        ("<b>{{foo}}{{bar}}</b>", "<b></b>"),
    ],
)
def test_ifilter_remove_nested_siblings(wikitext, expected):
    """Removing nodes during ifilter must not skip nested siblings (#241)."""
    code = parse(wikitext)
    for node in code.ifilter_templates():
        code.remove(node)
    assert expected == str(code)


def test_ifilter_remove_non_recursive():
    """Removing nodes during a non-recursive ifilter must not skip siblings."""
    code = parse("{{foo}}{{bar}}{{baz}}")
    for node in code.ifilter_templates(recursive=False):
        code.remove(node)
    assert "" == str(code)


def test_ifilter_remove_siblings_inside_template_param():
    """Sibling templates inside a parameter are all removed (#241)."""
    code = parse("{{a|x={{b}}{{c}}}}")
    for node in code.ifilter_templates():
        if str(node.name).strip() == "a":
            continue
        code.remove(node)
    assert "{{a|x=}}" == str(code)


def test_filter_deep_tree():
    """filter() should not need a call for each level of a tree"""
    code = parse("a")
    for _ in range(3000):
        code = parse([Tag("b", code)])
    assert 3000 == len(code.filter_tags())
    assert 1 == len(code.filter_tags(recursive=code.RECURSE_OTHERS))
    assert 1 == len(code.filter_text(matches="a"))


def test_filter_endless_loop():
    """a loop that adds to each node that it gets should end with an error"""
    with pytest.raises(RecursionError):
        for node in parse("{{a}}").ifilter_templates():
            node.add("b", "{{c}}")


def test_filter_follows_changes():
    """ifilter() should get to what a loop adds inside of a node, not next to it"""
    code = parse("a{{b|c[[d]]}}")
    found = []
    for node in code.ifilter():
        found.append(str(node))
        if node == "{{b|c[[d]]}}":
            cast(Template, node).add("e", "{{f}}")
            code.append("{{g}}")
        elif node == "c":
            code.replace("[[d]]", "{{g}}")
    assert ["a", "{{b|c[[d]]}}", "b", "c", "[[d]]", "d", "e", "{{f}}", "f"] == found


def test_filter_metaclass():
    """a type may decide itself which nodes belong to it"""

    class Short(type):
        def __instancecheck__(cls, instance):
            return len(str(instance)) == 1

    class ShortNode(Node, metaclass=Short):
        def __str__(self):
            return ""

    code = parse("a{{b|cc}}")
    assert ["a", "b"] == code.filter(forcetype=ShortNode)


def test_filter_text_subclass():
    """a subclass of Text may have children, unlike Text itself"""

    class Annotated(Text):
        def __children__(self):
            yield parse("{{note}}")

    code = wrap([Text("a"), Annotated("b")])
    assert ["{{note}}"] == code.filter_templates()
    assert ["a", "b", "{{note}}", "note"] == code.filter()
    assert code.contains(code.filter()[1])


def test_get_sections():
    """test Wikicode.get_sections()"""
    page1 = parse("")
    page2 = parse("==Heading==")
    page3 = parse("===Heading===\nFoo bar baz\n====Gnidaeh====\n")

    p4_lead = "This is a lead.\n"
    p4_IA = "=== Section I.A ===\nSection I.A [[body]].\n"
    p4_IB1 = "==== Section I.B.1 ====\nSection I.B.1 body.\n\n&bull;Some content.\n\n"
    p4_IB = "=== Section I.B ===\n" + p4_IB1
    p4_I = "== Section I ==\nSection I body. {{and a|template}}\n" + p4_IA + p4_IB
    p4_II = "== Section II ==\nSection II body.\n\n"
    p4_IIIA1a = "===== Section III.A.1.a =====\nMore text.\n"
    p4_IIIA2ai1 = "======= Section III.A.2.a.i.1 =======\nAn invalid section!"
    p4_IIIA2 = "==== Section III.A.2 ====\nEven more text.\n" + p4_IIIA2ai1
    p4_IIIA = "=== Section III.A ===\nText.\n" + p4_IIIA1a + p4_IIIA2
    p4_III = "== Section III ==\n" + p4_IIIA
    page4 = parse(p4_lead + p4_I + p4_II + p4_III)

    assert [""] == page1.get_sections()
    assert ["", "==Heading=="] == page2.get_sections()
    assert [
        "",
        "===Heading===\nFoo bar baz\n====Gnidaeh====\n",
        "====Gnidaeh====\n",
    ] == page3.get_sections()
    assert [
        p4_lead,
        p4_I,
        p4_IA,
        p4_IB,
        p4_IB1,
        p4_II,
        p4_III,
        p4_IIIA,
        p4_IIIA1a,
        p4_IIIA2,
        p4_IIIA2ai1,
    ] == page4.get_sections()

    assert ["====Gnidaeh====\n"] == page3.get_sections(levels=[4])
    assert ["===Heading===\nFoo bar baz\n====Gnidaeh====\n"] == page3.get_sections(
        levels=(2, 3)
    )
    assert ["===Heading===\nFoo bar baz\n"] == page3.get_sections(
        levels=(2, 3), flat=True
    )
    assert [] == page3.get_sections(levels=[0])
    assert [p4_IA, p4_IB, p4_IIIA] == page4.get_sections(levels=(n for n in [3]))
    assert ["", "====Gnidaeh====\n"] == page3.get_sections(
        levels=[4], include_lead=True
    )
    assert [
        "===Heading===\nFoo bar baz\n====Gnidaeh====\n",
        "====Gnidaeh====\n",
    ] == page3.get_sections(include_lead=False)
    assert ["===Heading===\nFoo bar baz\n", "====Gnidaeh====\n"] == page3.get_sections(
        flat=True, include_lead=False
    )

    assert [p4_IB1, p4_IIIA2] == page4.get_sections(levels=[4])
    assert [p4_IA, p4_IB, p4_IIIA] == page4.get_sections(levels=[3])
    assert [
        p4_IA,
        "=== Section I.B ===\n",
        "=== Section III.A ===\nText.\n",
    ] == page4.get_sections(levels=[3], flat=True)
    assert ["", ""] == page2.get_sections(include_headings=False)
    assert [
        "\nSection I.B.1 body.\n\n&bull;Some content.\n\n",
        "\nEven more text.\n" + p4_IIIA2ai1,
    ] == page4.get_sections(levels=[4], include_headings=False)

    assert [] == page4.get_sections(matches=r"body")
    assert [p4_I, p4_IA, p4_IB, p4_IB1] == page4.get_sections(
        matches=r"Section\sI[.\s].*?"
    )
    assert [p4_IA, p4_IIIA, p4_IIIA1a, p4_IIIA2, p4_IIIA2ai1] == page4.get_sections(
        matches=r".*?a.*?"
    )
    assert [p4_IIIA1a, p4_IIIA2ai1] == page4.get_sections(
        matches=r".*?a.*?", flags=re.UNICODE
    )
    assert [p4_IIIA1a, p4_IIIA2ai1] == page4.get_sections(
        matches=re.compile(r".*?a.*?")
    )
    assert ["\nMore text.\n", "\nAn invalid section!"] == page4.get_sections(
        matches=r".*?a.*?", flags=re.UNICODE, include_headings=False
    )

    sections = page2.get_sections(include_headings=False)
    sections[0].append("Lead!\n")
    sections[1].append("\nFirst section!")
    assert "Lead!\n==Heading==\nFirst section!" == page2

    page5 = parse("X\n== Foo ==\nBar\n== Baz ==\nBuzz")
    section = page5.get_sections(matches="Foo")[0]
    section.replace("\nBar\n", "\nBarf ")
    section.append("{{Haha}}\n")
    assert "== Foo ==\nBarf {{Haha}}\n" == section
    assert "X\n== Foo ==\nBarf {{Haha}}\n== Baz ==\nBuzz" == page5


def test_edit_sections():
    """make sure editing one section doesn't affect the sections next to it"""
    text = "Foo\n== A ==\nFoo a\n== B ==\nFoo b\n"

    page = parse(text)
    for section in page.get_sections():
        section.replace("Foo", "[[Foo]]")
    assert "[[Foo]]\n== A ==\n[[Foo]] a\n== B ==\n[[Foo]] b\n" == page

    page = parse(text)
    lead, sec_a, sec_b = page.get_sections()
    lead.append("{{x}}\n")
    sec_a.append("{{y}}\n")
    assert "Foo\n{{x}}\n" == lead
    assert "== A ==\nFoo a\n{{y}}\n" == sec_a
    assert "== B ==\nFoo b\n" == sec_b
    page.replace(sec_a, "== C ==\n{{z}}\n")
    assert "== C ==\n{{z}}\n" == sec_a
    page.remove(sec_b)
    assert "Foo\n{{x}}\n== C ==\n{{z}}\n" == page

    page = parse(text)
    lead, sec_a, sec_b = page.get_sections()
    page.insert_before(sec_b, "{{x}}\n")
    page.insert_after(sec_a, "{{y}}\n")
    page.remove(sec_a)
    assert "Foo\n{{x}}\n== B ==\nFoo b\n" == page

    # Replace the last (or only) node of a section
    page = parse(text)
    lead, sec_a, sec_b = page.get_sections()
    page.replace(lead.get(0), "{{x}}\n")
    page.replace("\nFoo a\n", "{{y}}{{z}}\n")
    assert "{{x}}\n" == lead
    assert "== A =={{y}}{{z}}\n" == sec_a
    assert "== B ==\nFoo b\n" == sec_b

    # Add a lead to a page without one
    page = parse("== A ==\na\n")
    lead, sec_a = page.get_sections()
    lead.append("Lead\n")
    page.replace(sec_a, "== B ==\nb\n")
    assert "Lead\n== B ==\nb\n" == page


def test_strip_code():
    """test Wikicode.strip_code()"""
    # Since individual nodes have test cases for their __strip__ methods,
    # we're only going to do an integration test:
    code = parse("Foo [[bar]]\n\n{{baz|hello}}\n\n[[a|b]] &Sigma;")
    assert "Foo bar\n\nb Σ" == code.strip_code(normalize=True, collapse=True)
    assert "Foo bar\n\n\n\nb Σ" == code.strip_code(normalize=True, collapse=False)
    assert "Foo bar\n\nb &Sigma;" == code.strip_code(normalize=False, collapse=True)
    assert "Foo bar\n\n\n\nb &Sigma;" == code.strip_code(
        normalize=False, collapse=False
    )
    assert "Foo bar\n\nhello\n\nb Σ" == code.strip_code(
        normalize=True, collapse=True, keep_template_params=True
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{|\n!Foo\n!Bar\n|-\n|1\n|2\n|}\n", "Foo\nBar\n1\n2"),
        ("<div>foo\n</div><div>bar\n</div>", "foo\nbar"),
        ("foo\n<poem>\nbar\n</poem>\nbaz", "foo\n\nbar\n\nbaz"),
        ("foo\n\n<div>\n\n\nbar</div>", "foo\n\nbar"),
        ("[[foo|bar\n]]baz", "bar\nbaz"),
        ("{{{1|foo\n}}}bar", "foo\nbar"),
        ("<div>\nfoo\n</div>", "foo"),
        ("{{foo\n|a=1\n|b=\n|c=<p>2\n</p>3\n}}", "1 2\n3"),
        # A reference is not a part of the line that it is in
        ("foo<ref>\n{{bar}}\n</ref> baz<REF name=a>\n\n</REF>.", "foo baz."),
    ],
)
def test_strip_code_line_ends(text, expected):
    """line ends inside of a node should still separate its text from the rest"""
    assert expected == parse(text).strip_code(keep_template_params=True)


def test_get_tree():
    """test Wikicode.get_tree()"""
    # Since individual nodes have test cases for their __showtree___
    # methods, and the docstring covers all possibilities for the output of
    # __showtree__, we'll test it only:
    code = parse("Lorem ipsum {{foo|bar|{{baz}}|spam=eggs}}")
    expected = (
        "Lorem ipsum \n{{\n\t  foo\n\t| 1\n\t= bar\n\t| 2\n\t= "
        + "{{\n\t\t\tbaz\n\t  }}\n\t| spam\n\t= eggs\n}}"
    )
    assert expected.expandtabs(4) == code.get_tree()
