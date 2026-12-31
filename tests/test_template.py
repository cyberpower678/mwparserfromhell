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
Test cases for the Template node.
"""

from __future__ import annotations

import time
from difflib import unified_diff
from types import MappingProxyType

import pytest

from mwparserfromhell import parse
from mwparserfromhell.nodes import ExternalLink, HTMLEntity, Template, Text
from mwparserfromhell.nodes.extras import Parameter

from .conftest import assert_wikicode_equal, wrap, wraptext


def pgens(k, v):
    return Parameter(wraptext(k), wraptext(v), showkey=True)


def pgenh(k, v):
    return Parameter(wraptext(k), wraptext(v), showkey=False)


def test_str():
    """test Template.__str__()"""
    node = Template(wraptext("foobar"))
    assert "{{foobar}}" == str(node)
    node2 = Template(wraptext("foo"), [pgenh("1", "bar"), pgens("abc", "def")])
    assert "{{foo|bar|abc=def}}" == str(node2)


def test_children():
    """test Template.__children__()"""
    node2p1 = Parameter(wraptext("1"), wraptext("bar"), showkey=False)
    node2p2 = Parameter(wraptext("abc"), wrap([Text("def"), Text("ghi")]), showkey=True)
    node1 = Template(wraptext("foobar"))
    node2 = Template(wraptext("foo"), [node2p1, node2p2])

    gen1 = node1.__children__()
    gen2 = node2.__children__()
    assert node1.name == next(gen1)
    assert node2.name == next(gen2)
    assert node2.params[0].value == next(gen2)
    assert node2.params[1].name == next(gen2)
    assert node2.params[1].value == next(gen2)
    with pytest.raises(StopIteration):
        next(gen1)
    with pytest.raises(StopIteration):
        next(gen2)


def test_strip():
    """test Template.__strip__()"""
    node1 = Template(wraptext("foobar"))
    node2 = Template(
        wraptext("foo"), [pgenh("1", "bar"), pgens("foo", ""), pgens("abc", "def")]
    )
    node3 = Template(
        wraptext("foo"),
        [
            pgenh("1", "foo"),
            Parameter(
                wraptext("2"), wrap([Template(wraptext("hello"))]), showkey=False
            ),
            pgenh("3", "bar"),
        ],
    )

    assert node1.__strip__(keep_template_params=False) is None
    assert node2.__strip__(keep_template_params=False) is None
    assert "" == node1.__strip__(keep_template_params=True)
    assert "bar def" == node2.__strip__(keep_template_params=True)
    assert "foo bar" == node3.__strip__(keep_template_params=True)


def test_showtree():
    """test Template.__showtree__()"""
    output = []
    getter, marker = object(), object()

    def get(code):
        return output.append((getter, code))

    def mark():
        return output.append(marker)

    node1 = Template(wraptext("foobar"))
    node2 = Template(wraptext("foo"), [pgenh("1", "bar"), pgens("abc", "def")])
    node1.__showtree__(output.append, get, mark)
    node2.__showtree__(output.append, get, mark)
    valid = [
        "{{",
        (getter, node1.name),
        "}}",
        "{{",
        (getter, node2.name),
        "    | ",
        marker,
        (getter, node2.params[0].name),
        "    = ",
        marker,
        (getter, node2.params[0].value),
        "    | ",
        marker,
        (getter, node2.params[1].name),
        "    = ",
        marker,
        (getter, node2.params[1].value),
        "}}",
    ]
    assert valid == output


def test_name():
    """test getter/setter for the name attribute"""
    name = wraptext("foobar")
    node1 = Template(name)
    node2 = Template(name, [pgenh("1", "bar")])
    assert name is node1.name
    assert name is node2.name
    node1.name = "asdf"
    node2.name = "téstïng"
    assert_wikicode_equal(wraptext("asdf"), node1.name)
    assert_wikicode_equal(wraptext("téstïng"), node2.name)


def test_params():
    """test getter for the params attribute"""
    node1 = Template(wraptext("foobar"))
    plist = [pgenh("1", "bar"), pgens("abc", "def")]
    node2 = Template(wraptext("foo"), plist)
    assert [] == node1.params
    assert plist is node2.params


def test_params_from_mapping():
    """test that a mapping of names to values can be used to create a Template"""
    node1 = Template("foo", {"bar": "baz", "eggs": wrap([Template("spam")])})
    assert "{{foo|bar=baz|eggs={{spam}}}}" == node1
    assert "baz" == node1.get("bar").value
    assert "{{spam}}" == node1.get("eggs").value.filter_templates()[0]
    node2 = Template("foo ", params=MappingProxyType({1: "a=b", "c": "d|e", 2: None}))
    assert "{{foo |a&#61;b|c=d&#124;e|}}" == node2
    params = {}
    node3 = Template("foo", params)
    node3.add("bar", "baz")
    assert "{{foo|bar=baz}}" == node3
    assert {} == params


def test_has():
    """test Template.has()"""
    node1 = Template(wraptext("foobar"))
    node2 = Template(wraptext("foo"), [pgenh("1", "bar"), pgens("\nabc ", "def")])
    node3 = Template(
        wraptext("foo"), [pgenh("1", "a"), pgens("b", "c"), pgens("1", "d")]
    )
    node4 = Template(wraptext("foo"), [pgenh("1", "a"), pgens("b", " ")])
    assert node1.has("foobar", False) is False
    assert node2.has(1, False) is True
    assert node2.has("abc", False) is True
    assert node2.has("def", False) is False
    assert node3.has("1", False) is True
    assert node3.has(" b ", False) is True
    assert node4.has("b", False) is True
    assert node3.has("b", True) is True
    assert node4.has("b", True) is False
    assert node1.has_param("foobar", False) is False
    assert node2.has_param(1, False) is True


def test_name_with_comment():
    """test that a comment in the name of a parameter is ignored, as by MediaWiki"""
    text = "{{a|b<!-- c -->=d|<!--e\n=--> f = g|b=h}}"
    node = parse(text).filter_templates()[0]
    assert node.has("b") and node.has("f")
    assert "h" == node.get("b").value
    assert node.params[1] is node.get("f") is node.get(node.params[1].name)
    assert node.params[2] is node.get(node.params[0].name)
    node.add("f", "i")
    node.add("j", "k", after="f")
    assert "{{a|b<!-- c -->=d|<!--e\n=--> f = i|j=k|b=h}}" == node
    node.add("b", "l")
    assert "{{a|b<!-- c -->=l|<!--e\n=--> f = i|j=k}}" == node
    node.remove("b")
    node.remove("f", keep_field=True)
    assert "{{a|<!--e\n=--> f = |j=k}}" == node
    with pytest.raises(ValueError):
        node.get("b")


def test_name_with_many_comment_starts():
    """test that a name takes no time if there are many comments in it without an end"""
    name = "b<nowiki>" + "<!--" * 50000 + "</nowiki>"  # Half a minute with a regex
    node = Template(wraptext("a"), [Parameter("<!-- c -->" + name, "d")])
    assert "d" == node.get(name).value


def test_get():
    """test Template.get()"""
    node1 = Template(wraptext("foobar"))
    node2p1 = pgenh("1", "bar")
    node2p2 = pgens("abc", "def")
    node2 = Template(wraptext("foo"), [node2p1, node2p2])
    node3p1 = pgens("b", "c")
    node3p2 = pgens("1", "d")
    node3 = Template(wraptext("foo"), [pgenh("1", "a"), node3p1, node3p2])
    node4p1 = pgens(" b", " ")
    node4 = Template(wraptext("foo"), [pgenh("1", "a"), node4p1])
    with pytest.raises(ValueError):
        node1.get("foobar")
    assert node2p1 is node2.get(1)
    assert node2p2 is node2.get("abc")
    with pytest.raises(ValueError):
        node2.get("def")
    assert node3p1 is node3.get("b")
    assert node3p2 is node3.get("1")
    assert node4p1 is node4.get("b ")


@pytest.mark.parametrize(
    "name, value, expected",
    [
        ("1", "http://b.c/?d=e", "{{a|http://b.c/?d&#61;e}}"),
        ("1", "[http://b?c=d {{e|f=g}}|]", "{{a|[http://b?c&#61;d {{e|f=g}}&#124;]}}"),
        ("x", "http://b.c/?d=e|f", "{{a|x=http://b.c/?d=e&#124;f}}"),
        ("x", "|[[b|c]]|=", "{{a|x=&#124;[[b|c]]&#124;=}}"),
        ("1", "[http://b.c]=", "{{a|[http://b.c]&#61;}}"),
        ("x", "'''b|c ''d|e''", "{{a|x='''b&#124;c ''d&#124;e''}}"),
        ("x", "<b>|<i>|</i></b>", "{{a|x=<b>&#124;<i>&#124;</i></b>}}"),
        ("x", "<small>b|c", "{{a|x=<small>b&#124;c}}"),
        # Here, a pipe does not end the parameter, or it cannot be escaped
        ("x", "<ref>|</ref>", "{{a|x=<ref>|</ref>}}"),
        ("x", "<b c='|'>d</b>", "{{a|x=<b c='|'>d</b>}}"),
    ],
)
def test_add_escapes(name, value, expected):
    """test that a value cannot end its parameter or give it another name"""
    node = parse("{{a}}").filter_templates()[0]
    node.add(name, value)
    assert expected == node
    reparsed = parse(str(node)).filter_templates()[0]
    assert [name] == [param.name for param in reparsed.params]


@pytest.mark.parametrize("value", ["<b>c|d</b>", "<b>c|d", "''c|d''"])
def test_add_keeps_given_tag(value):
    """test that a tag stays as it is if a pipe in it is escaped"""
    node = parse("{{a}}").filter_templates()[0]
    given = parse(value)
    node.add("x", given)
    assert value == given
    assert "{{a|x=" + value.replace("|", "&#124;") + "}}" == node


def test_add_keeps_given_link():
    """test that a link that is elsewhere on the page too does not get the escapes"""
    code = parse("http://a.b/?c=d|e {{f}}")
    link, node = code.filter_external_links()[0], code.filter_templates()[0]
    node.add("1", link)
    assert "http://a.b/?c=d|e {{f|http://a.b/?c&#61;d&#124;e}}" == code


@pytest.mark.parametrize(
    "text",
    [
        "{{a\n| b = '''c\n| d = e\n| f = '''g\n| h = i\n}}",
        "{{a\n| b = c\n<noinclude>\n| d = e\n</noinclude>\n}}",
        "{{a| b = <small>c|</small> }}",
    ],
)
def test_add_own_value_with_pipes(text):
    """test that a value keeps pipes in tags, as they belong to other parameters"""
    node = parse(text).filter_templates()[0]
    node.add("b", str(node.get("b").value))
    assert text == node


def test_add_keeps_class_of_link():
    """test that a link of an own class still writes its own text after the escapes"""

    class ArchivedLink(ExternalLink):
        def __str__(self):
            return super().__str__() + " (archived)"

    node = Template("a")
    node.add("1", ArchivedLink("http://b.c/?d=e", "f"))
    node.add("x", ArchivedLink("http://b.c/", "f|g"))
    link1, link2 = "[http://b.c/?d&#61;e f]", "[http://b.c/ f&#124;g]"
    assert f"{{{{a|{link1} (archived)|x={link2} (archived)}}}}" == node


def test_add_showkey_before_hidden():
    """test that the numbers after a parameter stay the same if its key is shown"""
    node1 = parse("{{a|b|c|d=e|f}}").filter_templates()[0]
    node1.add("2", "g", showkey=True)
    assert "{{a|b|2=g|d=e|3=f}}" == node1
    node2 = parse("{{a||b|c|d}}").filter_templates()[0]
    node2.add("3", "e", showkey=True)
    assert "{{a||b|3=e|4=d}}" == node2


@pytest.mark.parametrize(
    "text, value, expected",
    [
        ("{{a|b|c}}", '<i class="d">e</i>', '{{a|1=<i class="d">e</i>|2=c}}'),
        ("{{a|b|c}}", "<b>d=e</b>", "{{a|<b>d&#61;e</b>|c}}"),
        ("{{a|b|c}}", "<d>e=f</d>", "{{a|1=<d>e=f</d>|2=c}}"),
        ("{{a|b|c}}", '<ref name="d">e</ref>', '{{a|<ref name="d">e</ref>|c}}'),
        ("{{a|b|c}}", "<nowiki>=</nowiki>", "{{a|<nowiki>=</nowiki>|c}}"),
        ("{{a|b|c}}", "[http://d <i e=f>g</i>]", "{{a|1=[http://d <i e=f>g</i>]|2=c}}"),
        ("{{a|b|c}}", "=d", "{{a|&#61;d|c}}"),
        (
            "{{a|b|c}}",
            "''d=e [http://f?g=h]''",
            "{{a|''d&#61;e [http://f?g&#61;h]''|c}}",
        ),
        # These equal signs do not count, so all keys stay hidden
        ("{{a|b| c }}", "''{{d|e=f}}''", "{{a|''{{d|e=f}}''| c }}"),
        ("{{a|b| c }}", "<b>[[d|e=f]]</b>", "{{a|<b>[[d|e=f]]</b>| c }}"),
        ("{{a|b| c }}", "''d<!--=-->''", "{{a|''d<!--=-->''| c }}"),
        ("{{a|b| c }}", "<b><ref name=d /></b>", "{{a|<b><ref name=d /></b>| c }}"),
        ("{{a|b|c}}", "<d>[http://e?f=g]</d>", "{{a|1=<d>[http://e?f=g]</d>|2=c}}"),
        ("{{a|b|c}}", "<d>''e=f''</d>", "{{a|1=<d>''e=f''</d>|2=c}}"),
        ("{{a|b|c}}", "<b>''d=e''", "{{a|<b>''d&#61;e''|c}}"),
        ("{{a|b|c}}", "<b><i d=e>f</i></b>", "{{a|1=<b><i d=e>f</i></b>|2=c}}"),
        ("{{a#d|b|c}}", "<b d=e>f</b>", "{{a#d|1=<b d=e>f</b>|2=c}}"),
        # A parser function would print the key
        ("{{#if:a|b|c}}", "<i d=e>f</i>", "{{#if:a|<i d=e>f</i>|c}}"),
        ("{{safesubst:#if:a|b|c}}", "''d=e''", "{{safesubst:#if:a|''d&#61;e''|c}}"),
        ("{{<!--b-->#if:a|b|c}}", "''d=e''", "{{<!--b-->#if:a|''d&#61;e''|c}}"),
        ("{{gender:a|b|c}}", "<i d=e>f</i>", "{{gender:a|<i d=e>f</i>|c}}"),
        ("{{PLURAL:2|b|c}}", "''d=e''", "{{PLURAL:2|''d&#61;e''|c}}"),
    ],
)
def test_add_markup_with_equals(text, value, expected):
    """test that the key is shown if there is an equal sign that cannot be escaped"""
    node = parse(text).filter_templates()[0]
    node.add("1", value)
    assert expected == node


def test_add():
    """test Template.add()"""
    node1 = Template(wraptext("a"), [pgens("b", "c"), pgenh("1", "d")])
    node2 = Template(wraptext("a"), [pgens("b", "c"), pgenh("1", "d")])
    node3 = Template(wraptext("a"), [pgens("b", "c"), pgenh("1", "d")])
    node4 = Template(wraptext("a"), [pgens("b", "c"), pgenh("1", "d")])
    node5 = Template(wraptext("a"), [pgens("b", "c"), pgens("    d ", "e")])
    node6 = Template(wraptext("a"), [pgens("b", "c"), pgens("b", "d"), pgens("b", "e")])
    node7 = Template(wraptext("a"), [pgens("b", "c"), pgenh("1", "d")])
    node8p = pgenh("1", "d")
    node8 = Template(wraptext("a"), [pgens("b", "c"), node8p])
    node9 = Template(wraptext("a"), [pgens("b", "c"), pgenh("1", "d")])
    node10 = Template(wraptext("a"), [pgens("b", "c"), pgenh("1", "e")])
    node11 = Template(wraptext("a"), [pgens("b", "c")])
    node12 = Template(wraptext("a"), [pgens("b", "c")])
    node13 = Template(
        wraptext("a"), [pgens("\nb ", " c"), pgens("\nd ", " e"), pgens("\nf ", " g")]
    )
    node14 = Template(
        wraptext("a\n"),
        [
            pgens("b ", "c\n"),
            pgens("d ", " e"),
            pgens("f ", "g\n"),
            pgens("h ", " i\n"),
        ],
    )
    node15 = Template(
        wraptext("a"),
        [pgens("b  ", " c\n"), pgens("\nd  ", " e"), pgens("\nf  ", "g ")],
    )
    node16 = Template(
        wraptext("a"), [pgens("\nb ", " c"), pgens("\nd ", " e"), pgens("\nf ", " g")]
    )
    node17 = Template(wraptext("a"), [pgenh("1", "b")])
    node18 = Template(wraptext("a"), [pgenh("1", "b")])
    node19 = Template(wraptext("a"), [pgenh("1", "b")])
    node20 = Template(
        wraptext("a"),
        [pgenh("1", "b"), pgenh("2", "c"), pgenh("3", "d"), pgenh("4", "e")],
    )
    node21 = Template(
        wraptext("a"),
        [pgenh("1", "b"), pgenh("2", "c"), pgens("4", "d"), pgens("5", "e")],
    )
    node22 = Template(
        wraptext("a"),
        [pgenh("1", "b"), pgenh("2", "c"), pgens("4", "d"), pgens("5", "e")],
    )
    node23 = Template(wraptext("a"), [pgenh("1", "b")])
    node24 = Template(wraptext("a"), [pgenh("1", "b")])
    node25 = Template(wraptext("a"), [pgens("b", "c")])
    node26 = Template(wraptext("a"), [pgenh("1", "b")])
    node27 = Template(wraptext("a"), [pgenh("1", "b")])
    node28 = Template(wraptext("a"), [pgens("1", "b")])
    node29 = Template(
        wraptext("a"), [pgens("\nb ", " c"), pgens("\nd ", " e"), pgens("\nf ", " g")]
    )
    node30 = Template(
        wraptext("a\n"),
        [
            pgens("b ", "c\n"),
            pgens("d ", " e"),
            pgens("f ", "g\n"),
            pgens("h ", " i\n"),
        ],
    )
    node31 = Template(
        wraptext("a"),
        [pgens("b  ", " c\n"), pgens("\nd  ", " e"), pgens("\nf  ", "g ")],
    )
    node32 = Template(
        wraptext("a"),
        [pgens("\nb ", " c "), pgens("\nd ", " e "), pgens("\nf ", " g ")],
    )
    node33 = Template(
        wraptext("a"),
        [
            pgens("b", "c"),
            pgens("d", "e"),
            pgens("b", "f"),
            pgens("b", "h"),
            pgens("i", "j"),
        ],
    )
    node34 = Template(
        wraptext("a"),
        [pgens("1", "b"), pgens("x", "y"), pgens("1", "c"), pgens("2", "d")],
    )
    node35 = Template(
        wraptext("a"),
        [pgens("1", "b"), pgens("x", "y"), pgenh("1", "c"), pgenh("2", "d")],
    )
    node36 = Template(
        wraptext("a"), [pgens("b", "c"), pgens("d", "e"), pgens("f", "g")]
    )
    node37 = Template(wraptext("a"), [pgenh("1", "")])
    node38 = Template(wraptext("abc"))
    node39 = Template(wraptext("a"), [pgenh("1", " b ")])
    node40 = Template(wraptext("a"), [pgenh("1", " b"), pgenh("2", " c")])
    node41 = Template(wraptext("a"), [pgens("1", " b"), pgens("2", " c")])
    node42 = Template(wraptext("a"), [pgens("b", "  \n")])

    node1.add("e", "f", showkey=True)
    node2.add(2, "g", showkey=False)
    node3.add("e", "foo|bar", showkey=True)
    node4.add("e", "f", showkey=True, before="b")
    node5.add("f", "g", showkey=True, before=" d     ")
    node6.add("f", "g", showkey=True, before="b")
    with pytest.raises(ValueError):
        node7.add("e", "f", showkey=True, before="q")
    node8.add("e", "f", showkey=True, before=node8p)
    node9.add("e", "f", showkey=True, before=pgenh("1", "d"))
    with pytest.raises(ValueError):
        node10.add("e", "f", showkey=True, before=pgenh("1", "d"))
    node11.add("d", "foo=bar", showkey=True)
    node12.add("1", "foo=bar", showkey=False)
    node13.add("h", "i", showkey=True)
    node14.add("j", "k", showkey=True)
    node15.add("h", "i", showkey=True)
    node16.add("h", "i", showkey=True, preserve_spacing=False)
    node17.add("2", "c")
    node18.add("3", "c")
    node19.add("c", "d")
    node20.add("5", "f")
    node21.add("3", "f")
    node22.add("6", "f")
    node23.add("c", "foo=bar")
    node24.add("2", "foo=bar")
    node25.add("b", "d")
    node26.add("1", "foo=bar")
    node27.add("1", "foo=bar", showkey=True)
    node28.add("1", "foo=bar", showkey=False)
    node29.add("d", "foo")
    node30.add("f", "foo")
    node31.add("f", "foo")
    node32.add("d", "foo", preserve_spacing=False)
    node33.add("b", "k")
    node34.add("1", "e")
    node35.add("1", "e")
    node36.add("d", "h", before="b")
    node37.add(1, "b")
    node38.add("1", "foo")
    with pytest.raises(ValueError):
        node38.add("z", "bar", showkey=False)
    node39.add("1", "c")
    node40.add("3", "d")
    node41.add("3", "d")
    node42.add("b", "hello")
    node43 = Template(
        wraptext("a"), [pgens("b", "c"), pgens("d", "e"), pgens("f", "g")]
    )
    node44 = Template(
        wraptext("a"), [pgens("b", "c"), pgens("d", "e"), pgens("f", "g")]
    )
    node43.add("new_param", "value", after="d")
    node44.add("new_param", "value", after="f")
    node45p = pgenh("1", "")
    node45 = Template(wraptext("a"), [node45p, pgenh("2", "b")])
    node46p = pgenh("1", "")
    node46 = Template(wraptext("a"), [node46p, pgenh("2", "b")])
    node45.add("c", "d", before=node45p)
    node46.add("c", "d", after=node46p)

    assert "{{a|b=c|d|e=f}}" == node1
    assert "{{a|b=c|d|g}}" == node2
    assert "{{a|b=c|d|e=foo&#124;bar}}" == node3
    assert isinstance(node3.params[2].value.get(1), HTMLEntity)
    assert "{{a|e=f|b=c|d}}" == node4
    assert "{{a|b=c|f=g|    d =e}}" == node5
    assert "{{a|b=c|b=d|f=g|b=e}}" == node6
    assert "{{a|b=c|d}}" == node7
    assert "{{a|b=c|e=f|d}}" == node8
    assert "{{a|b=c|e=f|d}}" == node9
    assert "{{a|b=c|e}}" == node10
    assert "{{a|b=c|d=foo=bar}}" == node11
    assert "{{a|b=c|foo&#61;bar}}" == node12
    assert isinstance(node12.params[1].value.get(1), HTMLEntity)
    assert "{{a|\nb = c|\nd = e|\nf = g|\nh = i}}" == node13
    assert "{{a\n|b =c\n|d = e|f =g\n|h = i\n|j =k\n}}" == node14
    assert "{{a|b  = c\n|\nd  = e|\nf  =g |\nh  = i}}" == node15
    assert "{{a|\nb = c|\nd = e|\nf = g|h=i}}" == node16
    assert "{{a|b|c}}" == node17
    assert "{{a|b|3=c}}" == node18
    assert "{{a|b|c=d}}" == node19
    assert "{{a|b|c|d|e|f}}" == node20
    assert "{{a|b|c|4=d|5=e|f}}" == node21
    assert "{{a|b|c|4=d|5=e|6=f}}" == node22
    assert "{{a|b|c=foo=bar}}" == node23
    assert "{{a|b|foo&#61;bar}}" == node24
    assert isinstance(node24.params[1].value.get(1), HTMLEntity)
    assert "{{a|b=d}}" == node25
    assert "{{a|foo&#61;bar}}" == node26
    assert isinstance(node26.params[0].value.get(1), HTMLEntity)
    assert "{{a|1=foo=bar}}" == node27
    assert "{{a|foo&#61;bar}}" == node28
    assert isinstance(node28.params[0].value.get(1), HTMLEntity)
    assert "{{a|\nb = c|\nd = foo|\nf = g}}" == node29
    assert "{{a\n|b =c\n|d = e|f =foo\n|h = i\n}}" == node30
    assert "{{a|b  = c\n|\nd  = e|\nf  =foo }}" == node31
    assert "{{a|\nb = c |\nd =foo|\nf = g }}" == node32
    assert "{{a|b=k|d=e|i=j}}" == node33
    assert "{{a|1=e|x=y|2=d}}" == node34
    assert "{{a|x=y|e|d}}" == node35
    assert "{{a|b=c|d=h|f=g}}" == node36
    assert "{{a|b}}" == node37
    assert "{{abc|foo}}" == node38
    assert "{{a|c}}" == node39
    assert "{{a| b| c|d}}" == node40
    assert "{{a|1= b|2= c|3= d}}" == node41
    assert "{{a|b=hello  \n}}" == node42
    assert "{{a|b=c|d=e|new_param=value|f=g}}" == node43
    assert "{{a|b=c|d=e|f=g|new_param=value}}" == node44
    assert "{{a|c=d||b}}" == node45
    assert "{{a||c=d|b}}" == node46


def test_value_with_many_spaces():
    """test that the end of many spaces is not looked for from each of them"""
    node = parse("{{a|b=c" + " " * 50000 + "d}}").filter_templates()[0]
    begin = time.process_time()
    node.add("e", "f")
    node.add("b", "x")
    assert "{{a|b=x|e=f}}" == node
    assert time.process_time() - begin < 5  # Less than 0.001 without the regex


def test_add_own_value():
    """test that a value is not lost if it is given to its own parameter again"""
    node = parse("{{a|date=2 May 2012|b= c |d}}").filter_templates()[0]
    value = node.get("date").value
    value.replace("2012", "2013")
    node.add("date", value)
    node.add("b", node.get("b").value, preserve_spacing=False)
    node.add("1", node.get("1").value)
    assert "{{a|date=2 May 2013|b= c |d}}" == node


def test_add_value_of_other_param():
    """test that two parameters with the same value can be changed one by one"""
    node = parse("{{a|b|c}}").filter_templates()[0]
    node.add("2", node.get("1").value)
    assert "{{a|b|b}}" == node
    node.add("1", "d")
    assert "{{a|d|b}}" == node


def test_add_moved_value():
    """test that a value can be given to another parameter and removed from its own"""
    node = parse("{{a|b|c}}").filter_templates()[0]
    node.add("3", node.get("1").value)
    node.remove("1", keep_field=True)
    assert "{{a||c|b}}" == node


def test_add_swapped_values():
    """test that two parameters can get the value of each other"""
    node = parse("{{a|b=c|d=e}}").filter_templates()[0]
    value1, value2 = node.get("b").value, node.get("d").value
    node.add("b", value2)
    node.add("d", value1)
    assert "{{a|b=e|d=c}}" == node


def test_remove_keeps_value_object():
    """test that an emptied value is still the one in the template"""
    node = parse("{{a|b|c=d}}").filter_templates()[0]
    for name in ("1", "c"):
        value = node.get(name).value
        node.remove(name, keep_field=True)
        value.append("e")
    assert "{{a|e|c=e}}" == node


def test_update():
    """test template.update()"""
    node1 = Template(wraptext("a"))
    node1.update({"b": "c", "d": "e"})
    assert "{{a|b=c|d=e}}" == node1

    node2 = Template(wraptext("a"))
    node2.update({"1": "b"}, showkey=False)
    assert "{{a|b}}" == node2

    node3 = Template(wraptext("a\n"), [pgens("b ", "c\n"), pgens("d ", " e")])
    node3.update({"b ": "f"}, preserve_spacing=False)
    assert "{{a\n|b =f|d = e}}" == node3


@pytest.mark.parametrize(
    "position, expected",
    [
        ({"before": "1"}, "{{a|3=new|b|x=y|c}}"),
        ({"before": "x"}, "{{a|b|3=new|x=y|c}}"),
        ({"after": "1"}, "{{a|b|3=new|x=y|c}}"),
        ({"after": "x"}, "{{a|b|x=y|3=new|c}}"),
        ({"before": "2"}, "{{a|b|x=y|3=new|c}}"),
        ({"after": "2"}, "{{a|b|x=y|c|new}}"),
        ({}, "{{a|b|x=y|c|new}}"),
    ],
)
def test_add_hidden_key_position(position, expected):
    """test that Template.add() keeps the numbers of parameters with hidden keys"""
    node = Template(wraptext("a"), [pgenh("1", "b"), pgens("x", "y"), pgenh("2", "c")])
    node.add("3", "new", **position)
    assert expected == node
    reparsed = parse(str(node)).filter_templates()[0]
    assert "b" == reparsed.get("1").value
    assert "c" == reparsed.get("2").value
    assert "new" == reparsed.get("3").value


@pytest.mark.parametrize(
    "text, index, before, after",
    [
        ("{{a|b|c|b}}", 0, "{{a|x=y|b|c|b}}", "{{a|b|x=y|c|b}}"),
        ("{{a|b|c|b}}", 2, "{{a|b|c|x=y|b}}", "{{a|b|c|b|x=y}}"),
        ("{{a|b=c|b=c|b=c}}", 1, "{{a|b=c|x=y|b=c|b=c}}", "{{a|b=c|b=c|x=y|b=c}}"),
        ("{{a||b||}}", 0, "{{a|x=y||b||}}", "{{a||x=y|b||}}"),
        ("{{a||b||}}", 2, "{{a||b|x=y||}}", "{{a||b||x=y|}}"),
        ("{{a||b||}}", 3, "{{a||b||x=y|}}", "{{a||b|||x=y}}"),
    ],
)
def test_add_next_to_one_of_equal_params(text, index, before, after):
    """test that Template.add() finds a parameter among others with the same text"""
    node1, node2 = (parse(text).filter_templates()[0] for _ in range(2))
    node1.add("x", "y", before=node1.params[index])
    node2.add("x", "y", after=node2.params[index])
    assert before == node1
    assert after == node2


def test_add_next_to_one_of_equal_params_by_name():
    """test that Template.add() finds a name if the value is there more than once"""
    node1, node2 = (parse("{{a||b||}}").filter_templates()[0] for _ in range(2))
    node1.add("x", "y", before="3")
    node2.add("x", "y", after="3")
    assert "{{a||b|x=y||}}" == node1
    assert "{{a||b||x=y|}}" == node2


@pytest.mark.parametrize(
    "index, before, after",
    [
        (0, "{{a|4=new||b|}}", "{{a||4=new|b|}}"),
        (2, "{{a||b|4=new|}}", "{{a||b||new}}"),
    ],
)
def test_add_hidden_key_next_to_one_of_equal_params(index, before, after):
    """test that Template.add() shows a key only if it is needed at that place"""
    node1, node2 = (parse("{{a||b|}}").filter_templates()[0] for _ in range(2))
    node1.add("4", "new", before=node1.params[index])
    node2.add("4", "new", after=node2.params[index])
    assert before == node1
    assert after == node2


@pytest.mark.parametrize(
    "text, params, position, expected",
    [
        ("{{a|b=c|d=e}}", {"x": 1, "y": 2, "z": 3}, "b", "{{a|b=c|x=1|y=2|z=3|d=e}}"),
        ("{{a|b=c|d=e}}", {"x": 1, "y": 2, "z": 3}, "d", "{{a|b=c|d=e|x=1|y=2|z=3}}"),
        # A parameter that exists stays where it is
        ("{{a|b=c|d=e}}", {"x": 1, "d": 2, "z": 3}, "b", "{{a|b=c|x=1|z=3|d=2}}"),
        ("{{a|b=c|d=e}}", {"b": 1, "y": 2, "z": 3}, "b", "{{a|b=1|y=2|z=3|d=e}}"),
        # In another order, they would have other numbers
        ("{{a|b|c=d}}", {"2": "e", "3": "f"}, "1", "{{a|b|e|f|c=d}}"),
        ("{{a|b|c=d}}", {"2": "", "3": "", "4": "e"}, "1", "{{a|b|||e|c=d}}"),
        ("{{a|b|c}}", {"3": "b", "4": "d"}, "2", "{{a|b|c|b|d}}"),
    ],
)
def test_update_order(text, params, position, expected):
    """test that Template.update() adds parameters in the given order"""
    node1, node2 = (parse(text).filter_templates()[0] for _ in range(2))
    node1.update(params, after=position)
    node2.update(params, after=node2.get(position))
    assert expected == node1
    assert expected == node2


def test_add_long_number():
    """test that a name can have more digits than int() accepts"""
    node = parse("{{a|b}}").filter_templates()[0]
    node.add("9" * 5000, "c")
    assert "{{a|b|" + "9" * 5000 + "=c}}" == node


def test_remove():
    """test Template.remove()"""
    node1 = Template(wraptext("foobar"))
    node2 = Template(wraptext("foo"), [pgenh("1", "bar"), pgens("abc", "def")])
    node3 = Template(wraptext("foo"), [pgenh("1", "bar"), pgens("abc", "def")])
    node4 = Template(wraptext("foo"), [pgenh("1", "bar"), pgenh("2", "baz")])
    node5 = Template(
        wraptext("foo"), [pgens(" a", "b"), pgens("b", "c"), pgens("a ", "d")]
    )
    node6 = Template(
        wraptext("foo"), [pgens(" a", "b"), pgens("b", "c"), pgens("a ", "d")]
    )
    node7 = Template(
        wraptext("foo"), [pgens("1  ", "a"), pgens("  1", "b"), pgens("2", "c")]
    )
    node8 = Template(
        wraptext("foo"), [pgens("1  ", "a"), pgens("  1", "b"), pgens("2", "c")]
    )
    node9 = Template(
        wraptext("foo"), [pgens("1  ", "a"), pgenh("1", "b"), pgenh("2", "c")]
    )
    node10 = Template(
        wraptext("foo"), [pgens("1  ", "a"), pgenh("1", "b"), pgenh("2", "c")]
    )
    node11 = Template(
        wraptext("foo"), [pgens(" a", "b"), pgens("b", "c"), pgens("a ", "d")]
    )
    node12 = Template(
        wraptext("foo"), [pgens(" a", "b"), pgens("b", "c"), pgens("a ", "d")]
    )
    node13 = Template(
        wraptext("foo"), [pgens(" a", "b"), pgens("b", "c"), pgens("a ", "d")]
    )
    node14 = Template(
        wraptext("foo"), [pgens(" a", "b"), pgens("b", "c"), pgens("a ", "d")]
    )
    node15 = Template(
        wraptext("foo"), [pgens(" a", "b"), pgens("b", "c"), pgens("a ", "d")]
    )
    node16 = Template(
        wraptext("foo"), [pgens(" a", "b"), pgens("b", "c"), pgens("a ", "d")]
    )
    node17 = Template(
        wraptext("foo"), [pgens("1  ", "a"), pgenh("1", "b"), pgenh("2", "c")]
    )
    node18 = Template(
        wraptext("foo"), [pgens("1  ", "a"), pgenh("1", "b"), pgenh("2", "c")]
    )
    node19 = Template(
        wraptext("foo"), [pgens("1  ", "a"), pgenh("1", "b"), pgenh("2", "c")]
    )
    node20 = Template(
        wraptext("foo"), [pgens("1  ", "a"), pgenh("1", "b"), pgenh("2", "c")]
    )
    node21 = Template(
        wraptext("foo"),
        [
            pgens("a", "b"),
            pgens("c", "d"),
            pgens("e", "f"),
            pgens("a", "b"),
            pgens("a", "b"),
        ],
    )
    node22 = Template(
        wraptext("foo"),
        [
            pgens("a", "b"),
            pgens("c", "d"),
            pgens("e", "f"),
            pgens("a", "b"),
            pgens("a", "b"),
        ],
    )
    node23 = Template(
        wraptext("foo"),
        [
            pgens("a", "b"),
            pgens("c", "d"),
            pgens("e", "f"),
            pgens("a", "b"),
            pgens("a", "b"),
        ],
    )
    node24 = Template(
        wraptext("foo"),
        [
            pgens("a", "b"),
            pgens("c", "d"),
            pgens("e", "f"),
            pgens("a", "b"),
            pgens("a", "b"),
        ],
    )
    node25 = Template(
        wraptext("foo"),
        [
            pgens("a", "b"),
            pgens("c", "d"),
            pgens("e", "f"),
            pgens("a", "b"),
            pgens("a", "b"),
        ],
    )
    node26 = Template(
        wraptext("foo"),
        [
            pgens("a", "b"),
            pgens("c", "d"),
            pgens("e", "f"),
            pgens("a", "b"),
            pgens("a", "b"),
        ],
    )
    node27 = Template(wraptext("foo"), [pgenh("1", "bar")])
    node28 = Template(wraptext("foo"), [pgenh("1", "bar")])

    node2.remove("1")
    node2.remove("abc")
    node3.remove(1, keep_field=True)
    node3.remove("abc", keep_field=True)
    node4.remove("1", keep_field=False)
    node5.remove("a", keep_field=False)
    node6.remove("a", keep_field=True)
    node7.remove(1, keep_field=True)
    node8.remove(1, keep_field=False)
    node9.remove(1, keep_field=True)
    node10.remove(1, keep_field=False)
    node11.remove(node11.params[0], keep_field=False)
    node12.remove(node12.params[0], keep_field=True)
    node13.remove(node13.params[1], keep_field=False)
    node14.remove(node14.params[1], keep_field=True)
    node15.remove(node15.params[2], keep_field=False)
    node16.remove(node16.params[2], keep_field=True)
    node17.remove(node17.params[0], keep_field=False)
    node18.remove(node18.params[0], keep_field=True)
    node19.remove(node19.params[1], keep_field=False)
    node20.remove(node20.params[1], keep_field=True)
    node21.remove("a", keep_field=False)
    node22.remove("a", keep_field=True)
    node23.remove(node23.params[0], keep_field=False)
    node24.remove(node24.params[0], keep_field=True)
    node25.remove(node25.params[3], keep_field=False)
    node26.remove(node26.params[3], keep_field=True)

    with pytest.raises(ValueError):
        node1.remove(1)
    with pytest.raises(ValueError):
        node1.remove("a")
    with pytest.raises(ValueError):
        node2.remove("1")
    assert "{{foo}}" == node2
    assert "{{foo||abc=}}" == node3
    assert "{{foo|2=baz}}" == node4
    assert "{{foo|b=c}}" == node5
    assert "{{foo| a=|b=c}}" == node6
    assert "{{foo|1  =|2=c}}" == node7
    assert "{{foo|2=c}}" == node8
    assert "{{foo||c}}" == node9
    assert "{{foo|2=c}}" == node10
    assert "{{foo|b=c|a =d}}" == node11
    assert "{{foo| a=|b=c|a =d}}" == node12
    assert "{{foo| a=b|a =d}}" == node13
    assert "{{foo| a=b|b=|a =d}}" == node14
    assert "{{foo| a=b|b=c}}" == node15
    assert "{{foo| a=b|b=c|a =}}" == node16
    assert "{{foo|b|c}}" == node17
    assert "{{foo|1  =|b|c}}" == node18
    assert "{{foo|1  =a|2=c}}" == node19
    assert "{{foo|1  =a||c}}" == node20
    assert "{{foo|c=d|e=f}}" == node21
    assert "{{foo|a=|c=d|e=f}}" == node22
    assert "{{foo|c=d|e=f|a=b|a=b}}" == node23
    assert "{{foo|a=|c=d|e=f|a=b|a=b}}" == node24
    assert "{{foo|a=b|c=d|e=f|a=b}}" == node25
    assert "{{foo|a=b|c=d|e=f|a=|a=b}}" == node26
    with pytest.raises(ValueError):
        node27.remove(node28.get(1))


@pytest.mark.parametrize(
    "text, end, before_last",
    [
        # The equal signs are in one column
        (
            "{{a\n| b    = c\n| long = d\n| e    = f\n}}",
            "{{a\n| b    = c\n| long = d\n| e    = f\n| new  = x\n}}",
            "{{a\n| b    = c\n| long = d\n| new  = x\n| e    = f\n}}",
        ),
        (
            "{{a\n |b =c\n |de=f\n}}",
            "{{a\n |b =c\n |de=f\n |new =x\n}}",
            "{{a\n |b =c\n |new =x\n |de=f\n}}",
        ),
        # Most, but not all of them are
        (
            "{{a\n|b   = c\n|bcd = d\n|bcdef = e\n|bc  = f\n}}",
            "{{a\n|b   = c\n|bcd = d\n|bcdef = e\n|bc  = f\n|new = x\n}}",
            "{{a\n|b   = c\n|bcd = d\n|bcdef = e\n|new = x\n|bc  = f\n}}",
        ),
        # The closing braces are indented less than the pipes
        (
            "{{a\n | b = c\n | de = f\n}}",
            "{{a\n | b = c\n | de = f\n | new = x\n}}",
            "{{a\n | b = c\n | new = x\n | de = f\n}}",
        ),
        # The closing braces have no space or line of their own, or only they do
        (
            "{{a |b=c |d=e}}",
            "{{a |b=c |d=e |new=x}}",
            "{{a |b=c |new=x |d=e}}",
        ),
        (
            "{{a|b=c|d=e }}",
            "{{a|b=c|d=e|new=x }}",
            "{{a|b=c|new=x|d=e }}",
        ),
        (
            "{{a\n| b = c\n| d = e}}",
            "{{a\n| b = c\n| d = e\n| new = x}}",
            "{{a\n| b = c\n| new = x\n| d = e}}",
        ),
        (
            "{{a|\n b = c |\n d = e\n}}",
            "{{a|\n b = c |\n d = e |\n new = x\n}}",
            "{{a|\n b = c |\n new = x |\n d = e\n}}",
        ),
        # There is only one other parameter
        ("{{a |b=c}}", "{{a |b=c |new=x}}", "{{a |new=x |b=c}}"),
        ("{{a|b=c }}", "{{a|b=c |new=x }}", "{{a|new=x |b=c }}"),
        ("{{a\n|b=c}}", "{{a\n|b=c\n|new=x}}", "{{a\n|new=x\n|b=c}}"),
        # Nobody sees the spaces at the end of a line
        (
            "{{a\n| b = c \n| d = e\n| f = g }}",
            "{{a\n| b = c \n| d = e\n| f = g\n| new = x }}",
            "{{a\n| b = c \n| d = e\n| new = x\n| f = g }}",
        ),
        # Empty values
        (
            "{{a\n| b =\n| c =\n| d = e\n}}",
            "{{a\n| b =\n| c =\n| d = e\n| new = x\n}}",
            "{{a\n| b =\n| c =\n| new = x\n| d = e\n}}",
        ),
        ("{{a |b= |c=d}}", "{{a |b= |c=d |new=x}}", "{{a |b= |new=x |c=d}}"),
        ("{{a|b= c|d= }}", "{{a|b= c|d= |new= x}}", "{{a|b= c|new= x|d= }}"),
        # No clear convention
        (
            "{{a|b=c |d=e|f=g\n}}",
            "{{a|b=c |d=e|f=g\n|new=x\n}}",
            "{{a|b=c |d=e|new=x|f=g\n}}",
        ),
        # The whitespace is a part of the last value, or of its name
        ("{{a |b=c |d}}", "{{a |b=c |d|new=x}}", "{{a |b=c |new=x |d}}"),
        (
            "{{a\n |b=c\n |d\n}}",
            "{{a\n |b=c\n |d\n|new=x\n}}",
            "{{a\n |b=c\n |new=x\n |d\n}}",
        ),
        (
            "{{a |b=c |d=e\xa0}}",
            "{{a |b=c |d=e\xa0 |new=x}}",
            "{{a |b=c |new=x |d=e\xa0}}",
        ),
        # The last value ends in italics
        (
            "{{a |b= c |d= ''e  }}",
            "{{a |b= c |d= ''e |new= x  }}",
            "{{a |b= c |new= x |d= ''e  }}",
        ),
    ],
)
def test_add_spacing(text, end, before_last):
    """test that Template.add() spaces and lines up a new parameter like the others"""
    node1, node2, node3 = (parse(text).filter_templates()[0] for _ in range(3))
    node1.add("new", "x")
    node2.add("new", "x", after=node2.params[-1])
    node3.add("new", "x", before=node3.params[-1])
    assert end == node1
    assert end == node2
    assert before_last == node3


@pytest.mark.parametrize(
    "text, name, value, expected",
    [
        ("{{a\n| b = c\n}}", "x", "y\n", "{{a\n| b = c\n| x = y\n| x2 = y\n}}"),
        ("{{a\n| b = c\n}}", " x", " y ", "{{a\n| b = c\n| x = y \n| x2 = y \n}}"),
        ("{{a | b = c }}", " x", " y ", "{{a | b = c | x = y | x2 = y }}"),
        ("{{a|b=c}}", " x", " y", "{{a|b=c| x= y| x2= y}}"),
        ("{{a\n| b = c\n}}", "x", "\n*y", "{{a\n| b = c\n| x =\n*y\n| x2 =\n*y\n}}"),
        # An empty value has whitespace only once
        ("{{a | b = c }}", "x", "", "{{a | b = c | x = | x2 = }}"),
        ("{{a|b= c}}", "x", "", "{{a|b= c|x= |x2= }}"),
        ("{{a |b=c}}", "x", " ", "{{a |b=c |x= |x2= }}"),
        ("{{a\n| b = c\n}}", "x", "", "{{a\n| b = c\n| x = \n| x2 = \n}}"),
        (
            "{{a|\n b = c |\n d = e\n}}",
            "x",
            "",
            "{{a|\n b = c |\n d = e |\n x = |\n x2 = \n}}",
        ),
    ],
)
def test_add_with_whitespace(text, name, value, expected):
    """test that whitespace does not pile up if names and values bring their own"""
    node = parse(text).filter_templates()[0]
    node.add(name, value)
    node.add(name + "2", value)
    assert expected == node


def test_add_copies():
    """test that a template can be copied by adding its parameters one by one"""
    text = "{{a\n| b = 1\n| c =\n| d = \n\n|  e  =  2  \n| f =\n* 3\n}}"
    copied = Template("a\n")
    for param in parse(text).filter_templates()[0].params:
        copied.add(param.name, param.value)
    assert text == copied


@pytest.mark.parametrize(
    "name, value, expected",
    [
        ("b", "x\n", "{{a\n  | b = x\n  | d = e\n}}"),
        ("d", "x\n", "{{a\n  | b = c\n  | d = x\n}}"),
        ("d", "x ", "{{a\n  | b = c\n  | d = x \n}}"),
        ("new", "x\n", "{{a\n  | b = c\n  | d = e\n  | new = x\n}}"),
    ],
)
def test_add_keeps_indentation(name, value, expected):
    """test that a line end in a value does not take the indentation from the pipe"""
    node = parse("{{a\n  | b = c\n  | d = e\n}}").filter_templates()[0]
    node.add(name, value)
    assert expected == node


def test_add_keeps_given_italics():
    """test that italics that are elsewhere too do not lose the space at their end"""
    node = parse("{{a |b=''c }}").filter_templates()[0]
    italics = node.get("b").value.filter_tags()[0]
    node.add("d", "e")
    assert "{{a |b=''c |d=e }}" == node
    assert "''c " == italics


def test_heading_at_end_of_value():
    """test that a heading at the end of a value keeps its line end

    MediaWiki does not see a pipe or closing braces in the line of a heading.
    """
    node = parse("{{a |b=c |d=e |f=\n== g ==\n}}").filter_templates()[0]
    node.add("h", "\n== i ==")
    assert "{{a |b=c |d=e |f=\n== g ==\n|h=\n== i ==\n}}" == node
    node.add("d", "\n== j ==")
    assert "{{a |b=c |d=\n== j ==\n|f=\n== g ==\n|h=\n== i ==\n}}" == node
    node = parse("{{a |b=\nc |d=e}}").filter_templates()[0]
    node.add("b", "== f ==")
    assert "{{a |b=\n== f ==\n|d=e}}" == node


def test_add_at_end_keeps_nodes():
    """test that Template.add() does not change a node that others can use too"""
    node = parse("{{a|b=c|d=e }}").filter_templates()[0]
    value = node.get("d").value
    text = value.get(0)
    node.add("f", "g")
    assert "{{a|b=c|d=e|f=g }}" == node
    assert value is node.get("d").value
    assert "e " == text


@pytest.mark.parametrize("text", ["{{a|b|c=d |e=f}}", "{{a|c=d |e=f}}"])
def test_add_at_end_keeps_other_values(text):
    """test that only the last value changes, even if another one was made of it"""
    node = parse(text).filter_templates()[0]
    node.add("1", node.get("e").value, before="c")
    node.add("g", "h")
    assert "{{a|f|c=d |e=f |g=h}}" == node


@pytest.mark.parametrize(
    "text, expected",
    [
        ("{{a |b=c |d=e}}", "{{a |b=c |d=e |x=e}}"),
        ("{{a\n| b = c\n| d = e}}", "{{a\n| b = c\n| d = e\n| x = e}}"),
    ],
)
def test_add_last_value_again(text, expected):
    """test that a new parameter at the end can have the value of the last one"""
    node = parse(text).filter_templates()[0]
    node.add("x", node.get("d").value)
    assert expected == node


@pytest.mark.parametrize(
    "text, value, expected",
    [
        ("{{a}}", "{x}", "{{a|new={x} }}"),
        ("{{a |b=c |d=e}}", "{x}", "{{a |b=c |d=e |new={x} }}"),
        ("{{a |b=c |d=e}}", "{{x}}", "{{a |b=c |d=e |new={{x}}}}"),
        ("{{a|b=c\n}}", "{x}", "{{a|b=c\n|new={x}\n}}"),
        ("{{a |b=c |d=e}}", "http://f/{x}", "{{a |b=c |d=e |new=http://f/{x} }}"),
        ("{{a|b=c}}", "http://f/{{x}}", "{{a|b=c|new=http://f/{{x}}}}"),
        ("{{a|b=c}}", "{{{x}}}", "{{a|b=c|new={{{x}}}}}"),
        ("{{a|b=c}}", "''{x}", "{{a|b=c|new=''{x} }}"),
        ("{{a|b=c}}", "''{{x}}", "{{a|b=c|new=''{{x}}}}"),
    ],
)
def test_add_value_with_brace_at_end(text, value, expected):
    """test that a brace at the end of a new value does not close the template"""
    node = parse(text).filter_templates()[0]
    node.add("new", value)
    assert expected == node
    assert value == parse(str(node)).filter_templates()[0].get("new").value.strip()


def test_change_value_to_one_with_brace_at_end():
    """test that a brace at the end of a changed value does not close the template"""
    node = parse("{{a|b=c|d=e}}").filter_templates()[0]
    node.add("b", "{x}")
    node.add("d", "{y}")
    assert "{{a|b={x}|d={y} }}" == node


@pytest.mark.parametrize(
    "text, expected",
    [
        ("{{a |b=c |d=e}}", "{{a |b=c}}"),
        ("{{a|b=c|d=e }}", "{{a|b=c }}"),
        ("{{a\n| b = c\n| d = e}}", "{{a\n| b = c}}"),
        ("{{a|\n b = c |\n d = e\n}}", "{{a|\n b = c\n}}"),
        ("{{a |b= |d=e}}", "{{a |b=}}"),
        # A brace would close the template, and the line of a heading would hide its end
        ("{{a|b={c}|d=e}}", "{{a|b={c} }}"),
        ("{{a |b={c} |d=e}}", "{{a |b={c} }}"),
        ("{{a |b='''''{c} |d=e}}", "{{a |b='''''{c} }}"),
        ("{{a |b='''''c |d=e}}", "{{a |b='''''c}}"),
        ("{{a |b=\n== c ==\n|d=e}}", "{{a |b=\n== c ==\n}}"),
        # The whitespace is a part of the value
        ("{{a|b |d=e}}", "{{a|b }}"),
        ("{{a|b\n|d=e}}", "{{a|b\n}}"),
        ("{{a|d=e }}", "{{a}}"),
    ],
)
def test_remove_last(text, expected):
    """test that the closing braces keep the whitespace in front of them"""
    node1, node2 = (parse(text).filter_templates()[0] for _ in range(2))
    node1.remove("d")
    node2.remove(node2.params[-1])
    assert expected == node1
    assert expected == node2


@pytest.mark.parametrize(
    "text, expected",
    [
        ("{{a\n| b = c\n|}}", "{{a\n| b = c\n}}"),
        ("{{a\n| b = c\n| }}", "{{a\n| b = c\n}}"),
        ("{{a\n| b = c |\n}}", "{{a\n| b = c\n}}"),
        ("{{a |b=c |}}", "{{a |b=c}}"),
    ],
)
def test_remove_empty_last(text, expected):
    """test that the braces keep their line if there is only a pipe in front of them"""
    node = parse(text).filter_templates()[0]
    node.remove("1")
    assert expected == node


@pytest.mark.parametrize(
    "text", ["{{a |b=c |d=e}}", "{{a|b=c|d=e }}", "{{a\n| b  = c\n| de = f\n}}"]
)
def test_remove_after_add(text):
    """test that nothing is left of a parameter that is added and removed again"""
    node = parse(text).filter_templates()[0]
    node.add("new", "x")
    node.remove("new")
    assert text == node


@pytest.mark.parametrize(
    "text, changed, blanked",
    [
        ("{{a|b=1|b=2 }}", "{{a|b=x }}", "{{a|b= }}"),
        ("{{a |b=1 |b=2}}", "{{a |b=x}}", "{{a |b=}}"),
        ("{{a\n| b = 1\n| b = 2}}", "{{a\n| b = x}}", "{{a\n| b = }}"),
        ("{{a|b=1|c=d|b= 2\n}}", "{{a|b=x|c=d\n}}", "{{a|b=|c=d\n}}"),
    ],
)
def test_param_twice(text, changed, blanked):
    """test that only one is left if the last parameter is there for the second time"""
    node1, node2 = (parse(text).filter_templates()[0] for _ in range(2))
    node1.add("b", "x")
    assert changed == node1
    node2.remove("b", keep_field=True)
    assert blanked == node2


def test_param_many_times():
    """test that thousands of parameters with the same name are looked for only once"""
    node = parse("{{a" + "|1=b" * 20000 + "|c}}").filter_templates()[0]
    begin = time.process_time()
    node.add("1", "d")
    assert "{{a|d}}" == node
    assert time.process_time() - begin < 5  # Less than 0.1 if each is looked at once


def test_wide_space():
    """test that another space than a normal one is a part of a parameter's name"""
    node = parse("{{a|\u3000b=1|\u3000c=2|\n d\t=3}}").filter_templates()[0]
    assert node.has("b") is False
    assert node.has("\u3000b") is True
    assert node.has("d") is True
    assert "1" == node.get("\u3000b").value
    node.add("b", "4")
    assert "4" == node.get("b").value
    node.remove("\u3000b")
    with pytest.raises(ValueError):
        node.remove("c")
    assert "{{a|\u3000c=2|\n d\t=3|b=4}}" == node
    # It is a part of a value too, so a new one does not take it over from others
    node = parse("{{a|b=\u30001|c=\u30002}}").filter_templates()[0]
    node.add("b", "3")
    node.add("d", "4")
    assert "{{a|b=\u30003|c=\u30002|d=4}}" == node
    node = parse("{{a|b=\u3000|c=\u3000|d= 1}}").filter_templates()[0]
    node.add("e", "2")
    assert "{{a|b=\u3000|c=\u3000|d= 1|e=2}}" == node
    node = parse("{{a|<!--b-->\u3000c=1}}").filter_templates()[0]
    assert node.has("\u3000c") is True
    assert node.has("c") is False


def test_formatting():
    """test realistic param manipulation with complex whitespace formatting
    (assumes that parsing works correctly)"""
    tests = [
        # https://en.wikipedia.org/w/index.php?title=Lamar_County,_Georgia&oldid=792356004
        (
            """{{Infobox U.S. county
| county = Lamar County
| state = Georgia
| seal =
| founded = 1920
| seat wl = Barnesville
| largest city wl = Barnesville
| area_total_sq_mi = 186
| area_land_sq_mi = 184
| area_water_sq_mi = 2.3
| area percentage = 1.3%
| census yr = 2010
| pop = 18317
| density_sq_mi = 100
| time zone = Eastern
| footnotes =
| web = www.lamarcountyga.com
| ex image = Lamar County Georgia Courthouse.jpg
| ex image cap = Lamar County courthouse in Barnesville
| district = 3rd
| named for = [[Lucius Quintus Cincinnatus Lamar II]]
}}""",
            """@@ -11,4 +11,4 @@
 | area percentage = 1.3%
-| census yr = 2010
-| pop = 18317
+| census estimate yr = 2016
+| pop = 12345<ref>example ref</ref>
 | density_sq_mi = 100""",
        ),
        # https://en.wikipedia.org/w/index.php?title=Rockdale_County,_Georgia&oldid=792359760
        (
            """{{Infobox U.S. County|
 county = Rockdale County |
 state = Georgia |
 seal =  |
 founded = October 18, 1870 |
 seat wl = Conyers |
 largest city wl = Conyers |
 area_total_sq_mi = 132 |
 area_land_sq_mi = 130 |
 area_water_sq_mi = 2.3 |
 area percentage = 1.7% |
 census yr = 2010|
 pop = 85215 |
 density_sq_mi = 657 |
 web = www.rockdalecounty.org
| ex image = Rockdale-county-courthouse.jpg
| ex image cap = Rockdale County Courthouse in Conyers
| district = 4th
| time zone= Eastern
}}""",
            """@@ -11,4 +11,4 @@
  area percentage = 1.7% |
- census yr = 2010|
- pop = 85215 |
+ census estimate yr = 2016 |
+ pop = 12345<ref>example ref</ref> |
  density_sq_mi = 657 |""",
        ),
        # https://en.wikipedia.org/w/index.php?title=Spalding_County,_Georgia&oldid=792360413
        (
            """{{Infobox U.S. County|
| county = Spalding County |
| state = Georgia |
| seal =  |
| founded = 1851 |
| seat wl = Griffin |
| largest city wl = Griffin |
| area_total_sq_mi = 200 |
| area_land_sq_mi = 196 |
| area_water_sq_mi = 3.1 |
| area percentage = 1.6% |
| census yr = 2010|
| pop = 64073 |
| density_sq_mi = 326 |
| web = www.spaldingcounty.com |
| named for = [[Thomas Spalding]]
| ex image = Spalding County Courthouse (NE corner).JPG
| ex image cap = Spalding County Courthouse in Griffin
| district = 3rd
| time zone = Eastern
}}""",
            """@@ -11,4 +11,4 @@
 | area percentage = 1.6% |
-| census yr = 2010|
-| pop = 64073 |
+|
+| census estimate yr = 2016 | pop = 12345<ref>example ref</ref> |
 | density_sq_mi = 326 |""",
        ),
        # https://en.wikipedia.org/w/index.php?title=Clinton_County,_Illinois&oldid=794694648
        (
            """{{Infobox U.S. county
 |county  = Clinton County
 |state = Illinois
| ex image           = File:Clinton County Courthouse, Carlyle.jpg
| ex image cap       = [[Clinton County Courthouse (Illinois)|Clinton County Courthouse]]
 |seal =
 |founded = 1824
 |named for = [[DeWitt Clinton]]
 |seat wl= Carlyle
| largest city wl = Breese
 |time zone=Central
 |area_total_sq_mi = 503
 |area_land_sq_mi = 474
 |area_water_sq_mi = 29
 |area percentage = 5.8%
 |census yr = 2010
 |pop = 37762
 |density_sq_mi = 80
 |web = www.clintonco.illinois.gov
| district = 15th
}}""",
            """@@ -15,4 +15,4 @@
  |area percentage = 5.8%
- |census yr = 2010
- |pop = 37762
+ |census estimate yr = 2016
+ |pop = 12345<ref>example ref</ref>
  |density_sq_mi = 80""",
        ),
        # https://en.wikipedia.org/w/index.php?title=Winnebago_County,_Illinois&oldid=789193800
        (
            """{{Infobox U.S. county |
 county  = Winnebago County |
 state = Illinois |
 seal = Winnebago County il seal.png |
 named for = [[Winnebago (tribe)|Winnebago Tribe]] |
 seat wl= Rockford |
 largest city wl = Rockford|
 area_total_sq_mi = 519 |
 area_land_sq_mi = 513|
 area_water_sq_mi = 5.9 |
 area percentage = 1.1% |
 census yr = 2010|
 pop = 295266 |
 density_sq_mi = 575
| web = www.wincoil.us
| founded year = 1836
| founded date = January 16
| time zone = Central
| district = 16th
| district2 = 17th
}}""",
            """@@ -11,4 +11,4 @@
  area percentage = 1.1% |
- census yr = 2010|
- pop = 295266 |
+ census estimate yr = 2016|
+ pop = 12345<ref>example ref</ref> |
  density_sq_mi = 575""",
        ),
    ]

    for original, expected in tests:
        code = parse(original)
        template = code.filter_templates()[0]
        template.add("pop", "12345<ref>example ref</ref>")
        template.add("census estimate yr", "2016", before="pop")
        template.remove("census yr")

        oldlines = original.splitlines(True)
        newlines = str(code).splitlines(True)
        difflines = unified_diff(oldlines, newlines, n=1)
        diff = "".join(list(difflines)[2:]).strip()
        assert expected == diff
