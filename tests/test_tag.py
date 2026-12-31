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
Test cases for the Tag node.
"""

from __future__ import annotations

import pytest

from mwparserfromhell import parse
from mwparserfromhell.nodes import Tag, Template, Text
from mwparserfromhell.nodes.extras import Attribute

from .conftest import assert_wikicode_equal, wrap, wraptext


def agen(name, value):
    return Attribute(wraptext(name), wraptext(value))


def agennv(name):
    return Attribute(wraptext(name))


def agennq(name, value):
    return Attribute(wraptext(name), wraptext(value), None)


def agenp(name, v, a, b, c):
    return Attribute(wraptext(name), v, '"', a, b, c)


def agenpnv(name, a, b, c):
    return Attribute(wraptext(name), None, '"', a, b, c)


def test_str():
    """test Tag.__str__()"""
    node1 = Tag(wraptext("ref"))
    node2 = Tag(wraptext("span"), wraptext("foo"), [agen("style", "color: red;")])
    node3 = Tag(
        wraptext("ref"),
        attrs=[agennq("name", "foo"), agenpnv("some_attr", "   ", "", "")],
        self_closing=True,
    )
    node4 = Tag(wraptext("br"), self_closing=True, padding=" ")
    node5 = Tag(wraptext("br"), self_closing=True, implicit=True)
    node6 = Tag(wraptext("br"), self_closing=True, invalid=True, implicit=True)
    node7 = Tag(wraptext("br"), self_closing=True, invalid=True, padding=" ")
    node8 = Tag(wraptext("hr"), wiki_markup="----", self_closing=True)
    node9 = Tag(wraptext("i"), wraptext("italics!"), wiki_markup="''")
    node10 = Tag(wraptext("b"), wraptext("foo"), implicit=True)
    node11 = Tag(wraptext("b"), wraptext("foo"), continued=True)
    node12 = Tag(wraptext("b"), wraptext("foo"), implicit=True, continued=True)
    node13 = Tag(wraptext("i"), wraptext("foo"), wiki_markup="''", continued=True)

    assert "<ref></ref>" == str(node1)
    assert '<span style="color: red;">foo</span>' == str(node2)
    assert "<ref name=foo   some_attr/>" == str(node3)
    assert "<br />" == str(node4)
    assert "<br>" == str(node5)
    assert "</br>" == str(node6)
    assert "</br />" == str(node7)
    assert "----" == str(node8)
    assert "''italics!''" == str(node9)
    assert "<b>foo" == str(node10)
    assert "foo</b>" == str(node11)
    assert "foo" == str(node12)
    assert "foo''" == str(node13)


def test_children():
    """test Tag.__children__()"""
    # <ref>foobar</ref>
    node1 = Tag(wraptext("ref"), wraptext("foobar"))
    # '''bold text'''
    node2 = Tag(wraptext("b"), wraptext("bold text"), wiki_markup="'''")
    # <img id="foo" class="bar" selected />
    node3 = Tag(
        wraptext("img"),
        attrs=[agen("id", "foo"), agen("class", "bar"), agennv("selected")],
        self_closing=True,
        padding=" ",
    )

    gen1 = node1.__children__()
    gen2 = node2.__children__()
    gen3 = node3.__children__()
    assert node1.tag == next(gen1)
    assert node3.tag == next(gen3)
    assert node3.attributes[0].name == next(gen3)
    assert node3.attributes[0].value == next(gen3)
    assert node3.attributes[1].name == next(gen3)
    assert node3.attributes[1].value == next(gen3)
    assert node3.attributes[2].name == next(gen3)
    assert node1.contents == next(gen1)
    assert node2.contents == next(gen2)
    assert node1.closing_tag == next(gen1)
    with pytest.raises(StopIteration):
        next(gen1)
    with pytest.raises(StopIteration):
        next(gen2)
    with pytest.raises(StopIteration):
        next(gen3)


def test_children_of_halves():
    """a name that is not in the text is no child, so nothing can be replaced in it"""
    code = parse("<b>c<div>d</b></div>")
    start, end = code.filter_tags(matches=lambda node: node.tag == "b")
    assert ["b", "c"] == list(start.__children__())
    assert ["d", "b"] == list(end.__children__())
    code = parse("<small>small")
    code.replace("small", "big")
    assert "<big>big" == code
    # It is the same with attributes
    code = parse("<b c=d>e<div>f</b></div>")
    end = code.filter_tags(matches=lambda node: node.continued)[0]
    assert [] == end.attributes
    end.add("g", "{{h}}")
    assert "<b c=d>e<div>f</b></div>" == code
    assert [] == code.filter_templates()


@pytest.mark.parametrize(
    "text, expected",
    [
        ("<b>a", ["<", "b", ">", "a"]),
        ("''a", ["<", "i", ">", "a"]),
        ("a</b>", ["a", "</", "b", ">"]),
        ("<b>a<i>b</b>c</i>", ["<", "b", ">", "a", "<", "i", ">", "b", "</", "b", ">"]),
        # A cell has no end either, but it is always there
        ("{|\n|a\n|}", ["<", "table", ">", "<", "td", ">", "a\\n", "</", "td", ">"]),
    ],
)
def test_tree_of_parts(text, expected):
    """a part of a tag is shown without the start or end that it does not have"""
    assert expected == parse(text).get_tree().split()[: len(expected)]


def test_strip():
    """test Tag.__strip__()"""
    node1 = Tag(wraptext("i"), wraptext("foobar"))
    node2 = Tag(wraptext("math"), wraptext("foobar"))
    node3 = Tag(wraptext("br"), self_closing=True)

    assert "foobar" == node1.__strip__()
    assert node2.__strip__() is None
    assert node3.__strip__() is None


def test_showtree():
    """test Tag.__showtree__()"""
    output = []
    getter, marker = object(), object()

    def get(code):
        return output.append((getter, code))

    def mark():
        return output.append(marker)

    node1 = Tag(
        wraptext("ref"), wraptext("text"), [agen("name", "foo"), agennv("selected")]
    )
    node2 = Tag(wraptext("br"), self_closing=True, padding=" ")
    node3 = Tag(
        wraptext("br"), self_closing=True, invalid=True, implicit=True, padding=" "
    )
    node1.__showtree__(output.append, get, mark)
    node2.__showtree__(output.append, get, mark)
    node3.__showtree__(output.append, get, mark)
    valid = [
        "<",
        (getter, node1.tag),
        (getter, node1.attributes[0].name),
        "    = ",
        marker,
        (getter, node1.attributes[0].value),
        (getter, node1.attributes[1].name),
        ">",
        (getter, node1.contents),
        "</",
        (getter, node1.closing_tag),
        ">",
        "<",
        (getter, node2.tag),
        "/>",
        "</",
        (getter, node3.tag),
        ">",
    ]
    assert valid == output


def test_tag():
    """test getter/setter for the tag attribute"""
    tag = wraptext("ref")
    node = Tag(tag, wraptext("text"))
    assert tag is node.tag
    assert tag is node.closing_tag
    node.tag = "span"
    assert_wikicode_equal(wraptext("span"), node.tag)
    assert_wikicode_equal(wraptext("span"), node.closing_tag)
    assert "<span>text</span>" == node


def test_contents():
    """test getter/setter for the contents attribute"""
    contents = wraptext("text")
    node = Tag(wraptext("ref"), contents)
    assert contents is node.contents
    node.contents = "text and a {{template}}"
    parsed = wrap([Text("text and a "), Template(wraptext("template"))])
    assert_wikicode_equal(parsed, node.contents)
    assert "<ref>text and a {{template}}</ref>" == node


def test_attributes():
    """test getter for the attributes attribute"""
    attrs = [agen("name", "bar")]
    node1 = Tag(wraptext("ref"), wraptext("foo"))
    node2 = Tag(wraptext("ref"), wraptext("foo"), attrs)
    assert [] == node1.attributes
    assert attrs is node2.attributes


def test_wiki_markup():
    """test getter/setter for the wiki_markup attribute"""
    node = Tag(wraptext("i"), wraptext("italic text"))
    assert None is node.wiki_markup
    node.wiki_markup = "''"
    assert "''" == node.wiki_markup
    assert "''italic text''" == node
    node.wiki_markup = None
    assert node.wiki_markup is None
    assert "<i>italic text</i>" == node


@pytest.mark.parametrize(
    "text, markup, expected",
    [
        # All parts of a tag get a start and an end
        ("''a'''b''c''' d", None, "''a<b>b</b>''<b>c</b> d"),
        ("<b>a<div>b</b>c</div> d", "'''", "'''a'''<div>'''b'''c</div> d"),
        ("'''a", None, "<b>a</b>"),
        ("<b>a", "'''", "'''a'''"),
        # Other ticks are at the same places
        ("''a'''b''c''' d", "''", "''a''b''c'' d"),
    ],
)
def test_wiki_markup_of_split_tag(text, markup, expected):
    """test that all parts of bold can be written in another way"""
    code = parse(text)
    for node in code.filter_tags(matches=lambda node: node.tag == "b"):
        node.wiki_markup = markup
    assert expected == code


@pytest.mark.parametrize(
    "text, tag, markup, expected",
    [
        # Both halves are the same
        ("''a''", "i", "'''", "'''a'''"),
        ("'''a'''", "b", "''", "''a''"),
        ("<i>a</i>", "i", "''", "''a''"),
        ("''a''", "i", None, "<i>a</i>"),
        # The closing half is different, or there is none
        ("{|\n|a\n|b\n|}", "td", "!", "{|\n!a\n|b\n|}"),
        ("{|\n|a||b\n|}", "td", "|", "{|\n|a||b\n|}"),
        ("{|\n!a!!b\n|}", "th", "|", "{|\n|a!!b\n|}"),
        ("{|\n|-\n|a\n|}", "tr", "|----", "{|\n|----\n|a\n|}"),
        ("{|\n|a\n|}", "table", "{|", "{|\n|a\n|}"),
        ("{|\n|a\n|}", "td", None, "{|\n<td>a\n</td>|}"),
        ("* a", "li", "#", "# a"),
        ("----", "hr", "-----", "-----"),
        ("''a", "i", "'''", "'''a"),
        ("''a", "i", None, "<i>a</i>"),
        ("a''", "i", None, "a<i></i>"),
    ],
)
def test_set_wiki_markup(text, tag, markup, expected):
    """test that the closing markup only follows the opening one if both were equal"""
    code = parse(text)
    code.filter_tags(matches=lambda node: node.tag == tag)[0].wiki_markup = markup
    assert expected == code


def test_self_closing():
    """test getter/setter for the self_closing attribute"""
    node = Tag(wraptext("ref"), wraptext("foobar"))
    assert node.self_closing is False
    node.self_closing = True
    assert node.self_closing is True
    assert "<ref/>" == node
    node.self_closing = False
    assert node.self_closing is False
    assert "<ref>foobar</ref>" == node
    # It gets an end tag together with its contents
    code = parse("<ul><li>a</ul>")
    node = code.filter_tags()[1]
    node.self_closing, node.contents = False, "b"
    assert node.implicit is False
    assert "<ul><li>b</li>a</ul>" == code
    # Nothing changes if it had some already
    node = parse("<b>a").filter_tags()[0]
    node.self_closing = False
    assert "<b>a" == node


def test_invalid():
    """test getter/setter for the invalid attribute"""
    node = Tag(wraptext("br"), self_closing=True, implicit=True)
    assert node.invalid is False
    node.invalid = True
    assert node.invalid is True
    assert "</br>" == node
    node.invalid = False
    assert node.invalid is False
    assert "<br>" == node


def test_implicit():
    """test getter/setter for the implicit attribute"""
    node = Tag(wraptext("br"), self_closing=True)
    assert node.implicit is False
    node.implicit = True
    assert node.implicit is True
    assert "<br>" == node
    node.implicit = False
    assert node.implicit is False
    assert "<br/>" == node


def test_implicit_end():
    """a tag without an end tag should get one if it is no longer implicit"""
    code = parse("<small>a\n==b==\nc")
    node = code.filter_tags()[0]
    assert node.implicit is True
    assert node.self_closing is False
    assert "a" == node.contents
    assert "small" == node.closing_tag
    node.implicit = False
    assert "<small>a</small>\n==b==\nc" == code


def test_continued():
    """test getter/setter for the continued attribute"""
    code = parse("''a'''b''c''' <b>d<div>e</b></div>")
    nodes = code.filter_tags(matches=lambda node: node.tag == "b")
    assert [False, True, False, True] == [node.continued for node in nodes]
    assert ["b", "c", "d", "e"] == [node.contents for node in nodes]
    assert ["'''", "'''", None, None] == [node.wiki_markup for node in nodes]
    ends = [node.closing_wiki_markup for node in nodes]
    assert [None, "'''", None, None] == ends
    assert [False, False, True, False] == [node.implicit for node in nodes]
    nodes[1].continued = nodes[3].continued = False
    assert "''a'''b'''''c''' <b>d<div><b>e</b></div>" == code
    nodes[1].continued = nodes[3].continued = True
    assert "''a'''b''c''' <b>d<div>e</b></div>" == code


@pytest.mark.parametrize(
    "contents, is_line",
    [
        ("* b", True),
        (": b", True),
        (";b", True),
        ("----", True),
        ("{|\n| b\n|}", True),
        ("<!-- b --><!-- c --># d", True),
        ("b\n* c", False),
        ("''b''", False),
        ("<br>\n* b", False),
        ("<!-- b -->c", False),
        ("{{b}}", False),
    ],
)
def test_start_before_line(contents, is_line):
    """a tag that is no longer continued should not break a list or table in it"""
    code = parse(f"== <small>a ==\n{contents}")
    node = code.nodes[-1]
    assert isinstance(node, Tag)
    assert node.continued is True
    assert contents == node.contents
    node.continued = False
    line = "\n" if is_line else ""
    assert f"== <small>a ==\n<small>{line}{contents}" == code
    node.continued = False
    assert f"== <small>a ==\n<small>{line}{contents}" == code


def test_padding():
    """test getter/setter for the padding attribute"""
    node = Tag(wraptext("ref"), wraptext("foobar"))
    assert "" == node.padding
    node.padding = "  "
    assert "  " == node.padding
    assert "<ref  >foobar</ref>" == node
    node.padding = None
    assert "" == node.padding
    assert "<ref>foobar</ref>" == node
    end = parse("a</b \u3000>").filter_tags()[0]
    assert " \u3000" == end.padding
    end.padding = "\n\xa0"
    assert "</b\n\xa0>" == end
    for value in (True, "\u3000", "\u3000 ", " a"):
        for tag in (node, end):
            with pytest.raises(ValueError):
                tag.__setattr__("padding", value)
    with pytest.raises(ValueError):
        node.padding = " \u3000"  # In a start tag, this would be an attribute


def test_closing_tag():
    """test getter/setter for the closing_tag attribute"""
    tag = wraptext("ref")
    node = Tag(tag, wraptext("foobar"))
    assert tag is node.closing_tag
    node.closing_tag = "ref {{ignore me}}"
    parsed = wrap([Text("ref "), Template(wraptext("ignore me"))])
    assert_wikicode_equal(parsed, node.closing_tag)
    assert "<ref>foobar</ref {{ignore me}}>" == node


def test_wiki_style_separator():
    """test getter/setter for wiki_style_separator attribute"""
    node = Tag(wraptext("table"), wraptext("\n"))
    assert None is node.wiki_style_separator
    node.wiki_style_separator = "|"
    assert "|" == node.wiki_style_separator
    node.wiki_markup = "{"
    assert "{|\n{" == node
    node2 = Tag(wraptext("table"), wraptext("\n"), wiki_style_separator="|")
    assert "|" == node2.wiki_style_separator


@pytest.mark.parametrize(
    "text, expected",
    [
        ("{|\n|a\n|}", '{|\n| class="b"|a\n|}'),
        ("{|\n| a\n|}", '{|\n| class="b"| a\n|}'),
        ("{|\n|\n|}", '{|\n| class="b"|\n|}'),
        ("{|\n|c||a\n|}", '{|\n|c|| class="b"|a\n|}'),
        ("{|\n!a\n|}", '{|\n! class="b"|a\n|}'),
        ("{|\n!c!!a\n|}", '{|\n!c!! class="b"|a\n|}'),
        ("{|\n!c||a\n|}", '{|\n!c|| class="b"|a\n|}'),
        ("{|\n|c\n{|\n|a\n|}\n|}", '{|\n|c\n{|\n| class="b"|a\n|}\n|}'),
        # There is a pipe already
        ("{|\n|id=c|a\n|}", '{|\n|id=c class="b"|a\n|}'),
        ("{|\n||a\n|}", '{|\n| class="b"|a\n|}'),
        # Captions, and cells that only look like one
        ("{|\n|+a\n|}", '{|\n|+ class="b"|a\n|}'),
        ("{|\n|+ a\n|}", '{|\n|+ class="b"| a\n|}'),
        ("{|\n|+ id=c | a\n|}", '{|\n|+ id=c class="b" | a\n|}'),
        ("{|\n!+a\n|}", '{|\n! class="b"|+a\n|}'),
        ("{|\n|c||+a\n|}", '{|\n|c|| class="b"|+a\n|}'),
        # Tables and rows need no pipe
        ("{|\n|}", '{| class="b"\n|}'),
        ("{|\n|-\n|}", '{|\n|- class="b"\n|}'),
    ],
)
def test_add_to_table(text, expected):
    """test that the first attribute of a cell gets a pipe after it"""
    code = parse(text)
    tag = code.filter_tags()[-1]
    tag.add("class", "b")
    assert expected == code
    assert str(tag) in expected
    again = parse(expected).filter_tags()[-1]
    assert "b" == again.get("class").value
    assert tag.tag == again.tag
    tag.remove("class")
    assert text == code


def test_add_to_cell_with_escaped_pipe():
    """test that a cell gets no second pipe if it has an escaped one"""
    code = parse("""{|
!id=c{{!}}a
| {{!}} b
|{{c}}{{!}}
|e<ref name="f{{!}}g" />
|}""")
    for cell in code.filter_tags(matches=lambda node: node.tag in ("td", "th")):
        cell.add("id", "d")
    expected = """{|
! id="d" id=c{{!}}a
| id="d" {{!}} b
| id="d"|{{c}}{{!}}
| id="d"|e<ref name="f{{!}}g" />
|}"""
    assert expected == code


def test_add_to_empty_cell():
    """test that the pipe in an empty cell does not touch the markup of the next one"""
    code = parse("{|\n|||b||||d\n|}")
    for cell in code.filter_tags(matches=lambda node: node.tag == "td"):
        cell.add("id", "x")
    assert '{|\n| id="x"| || id="x"|b|| id="x"| || id="x"|d\n|}' == code
    cells = parse(str(code)).filter_tags(matches=lambda node: node.tag == "td")
    assert ["", "b", "", "d"] == [cell.contents.strip() for cell in cells]
    assert all(cell.get("id").value == "x" for cell in cells)


def test_add_pipe_only_once():
    """test that a cell gets no second pipe after its attributes"""
    code = parse("{|\n|a\n|b\n|c\n|d\n|}")
    cells = code.filter_tags(matches=lambda node: node.tag == "td")
    cells[0].add("id", "x")
    cells[0].wiki_style_separator = "|"
    cells[1].attributes.append(Attribute(parse("id=y | "), pad_first=""))
    cells[2].add("id", "z")
    cells[2].contents = "|c\n"
    cells[3].add("id", "0")
    cells[3].contents = " | d\n"
    assert '{|\n| id="x"|a\n|id=y | b\n| id="z"|c\n| id="0" | d\n|}' == code


def test_closing_wiki_markup():
    """test getter/setter for closing_wiki_markup attribute"""
    node = Tag(wraptext("table"), wraptext("\n"))
    assert None is node.closing_wiki_markup
    node.wiki_markup = "{|"
    assert "{|" == node.closing_wiki_markup
    node.closing_wiki_markup = "|}"
    assert "|}" == node.closing_wiki_markup
    assert "{|\n|}" == node
    node.wiki_markup = "!!"
    assert "|}" == node.closing_wiki_markup
    assert "!!\n|}" == node
    node.wiki_markup = None
    assert node.closing_wiki_markup is None
    assert "<table>\n</table>" == node
    node2 = Tag(
        wraptext("table"),
        wraptext("\n"),
        attrs=[agen("id", "foo")],
        wiki_markup="{|",
        closing_wiki_markup="|}",
    )
    assert "|}" == node2.closing_wiki_markup
    assert '{| id="foo"\n|}' == node2


def test_closing_wiki_markup_without_end():
    """italics without an end should get one if their closing markup is set"""
    code = parse("''a\nb")
    node = code.filter_tags()[0]
    assert node.closing_wiki_markup is None
    node.closing_wiki_markup = node.wiki_markup
    assert "''a''\nb" == code


def test_has():
    """test Tag.has()"""
    node = Tag(wraptext("ref"), wraptext("cite"), [agen("name", "foo")])
    assert node.has("name") is True
    assert node.has("  name  ") is True
    assert node.has(wraptext("name")) is True
    assert node.has("Name") is False
    assert node.has("foo") is False

    attrs = [
        agen("id", "foo"),
        agenp("class", "bar", "  ", "\n", "\n"),
        agen("foo", "bar"),
        agenpnv("foo", " ", "  \n ", " \t"),
    ]
    node2 = Tag(wraptext("div"), attrs=attrs, self_closing=True)
    assert node2.has("id") is True
    assert node2.has("class") is True
    assert (
        node2.has(attrs[1].pad_first + str(attrs[1].name) + attrs[1].pad_before_eq)
        is True
    )
    assert node2.has(attrs[3]) is True
    assert node2.has(str(attrs[3])) is True
    assert node2.has("idclass") is False
    assert node2.has("id class") is False
    assert node2.has("id=foo") is False


def test_get():
    """test Tag.get()"""
    attrs = [agen("name", "foo")]
    node = Tag(wraptext("ref"), wraptext("cite"), attrs)
    assert attrs[0] is node.get("name")
    assert attrs[0] is node.get("  name  ")
    assert attrs[0] is node.get(wraptext("name"))
    with pytest.raises(ValueError):
        node.get("Name")
    with pytest.raises(ValueError):
        node.get("foo")

    attrs = [
        agen("id", "foo"),
        agenp("class", "bar", "  ", "\n", "\n"),
        agen("foo", "bar"),
        agenpnv("foo", " ", "  \n ", " \t"),
    ]
    node2 = Tag(wraptext("div"), attrs=attrs, self_closing=True)
    assert attrs[0] is node2.get("id")
    assert attrs[1] is node2.get("class")
    assert attrs[1] is node2.get(
        attrs[1].pad_first + str(attrs[1].name) + attrs[1].pad_before_eq
    )
    assert attrs[3] is node2.get(attrs[3])
    assert attrs[3] is node2.get(str(attrs[3]))
    assert attrs[3] is node2.get(" foo")
    with pytest.raises(ValueError):
        node2.get("idclass")
    with pytest.raises(ValueError):
        node2.get("id class")
    with pytest.raises(ValueError):
        node2.get("id=foo")


def test_wide_space():
    """test that another space than a normal one is a part of an attribute's name"""
    node = parse('<ref name="a"\u3000group="b">c</ref>').filter_tags()[0]
    assert "a" == node.get("name").value
    assert node.has("group") is False
    assert node.has(" \u3000group\n") is True
    assert "b" == node.get("\u3000group").value
    node.remove(" \u3000group\n")
    assert '<ref name="a">c</ref>' == node


def test_add():
    """test Tag.add()"""
    node = Tag(wraptext("ref"), wraptext("cite"))
    node.add("name", "value")
    node.add("name", "value", quotes=None)
    node.add("name", "value", quotes="'")
    node.add("name")
    node.add(1, False)
    node.add("style", "{{foobar}}")
    node.add("name", "value", '"', "\n", " ", "   ")
    attr1 = ' name="value"'
    attr2 = " name=value"
    attr3 = " name='value'"
    attr4 = " name"
    attr5 = ' 1="False"'
    attr6 = ' style="{{foobar}}"'
    attr7 = '\nname =   "value"'
    assert attr1 == node.attributes[0]
    assert attr2 == node.attributes[1]
    assert attr3 == node.attributes[2]
    assert attr4 == node.attributes[3]
    assert attr5 == node.attributes[4]
    assert attr6 == node.attributes[5]
    assert attr7 == node.attributes[6]
    assert attr7 == node.get("name")
    assert_wikicode_equal(
        wrap([Template(wraptext("foobar"))]), node.attributes[5].value
    )
    assert f"<ref{attr1}{attr2}{attr3}{attr4}{attr5}{attr6}{attr7}>cite</ref>" == node
    with pytest.raises(ValueError):
        node.add("name", "foo", quotes="bar")
    with pytest.raises(ValueError):
        node.add("name", "a bc d", quotes=None)


@pytest.mark.parametrize("value", ["O''Neil b", "''a b", "''a b''"])
def test_add_with_ticks_in_value(value):
    """ticks in the value of an attribute should be text, as in a page"""
    node = Tag("ref")
    with pytest.raises(ValueError):
        node.add("name", value, quotes=None)
    node.add("name", value)
    assert f'<ref name="{value}"></ref>' == node
    assert_wikicode_equal(wraptext(value), node.get("name").value)


@pytest.mark.parametrize(
    "value, quotes, expected",
    [
        ('say "a"', '"', """<b title='say "a"'>c</b>"""),
        ('"a"', '"', """<b title='"a"'>c</b>"""),
        ("it's", "'", """<b title="it's">c</b>"""),
        ("it's", '"', """<b title="it's">c</b>"""),
        ('{{d|"a"}}', '"', """<b title="{{d|"a"}}">c</b>"""),
        ("http://d.e/it's", "'", """<b title="http://d.e/it's">c</b>"""),
        ('[http://d.e "f"]', '"', """<b title='[http://d.e "f"]'>c</b>"""),
    ],
)
def test_add_with_quotes_in_value(value, quotes, expected):
    """test that a new attribute does not end at the first quote in its value"""
    node = parse("<b>c</b>").filter_tags()[0]
    node.add("title", value, quotes)
    assert expected == node
    assert value == parse(str(node)).filter_tags()[0].get("title").value


def test_remove():
    """test Tag.remove()"""
    attrs = [
        agen("id", "foo"),
        agenp("class", "bar", "  ", "\n", "\n"),
        agen("foo", "bar"),
        agenpnv("foo", " ", "  \n ", " \t"),
    ]
    node = Tag(wraptext("div"), attrs=attrs, self_closing=True)
    node.remove("class")
    assert '<div id="foo" foo="bar" foo  \n />' == node
    node.remove("foo")
    assert '<div id="foo"/>' == node
    with pytest.raises(ValueError):
        node.remove("foo")
    node.remove("id")
    assert "<div/>" == node
