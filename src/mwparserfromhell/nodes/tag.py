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

import re
import string
from collections.abc import Callable, Generator
from typing import TYPE_CHECKING, Any, TypeGuard

from ..definitions import is_paired_html, is_space, is_visible
from ..utils import parse_anything
from ._base import Node
from .comment import Comment
from .extras import Attribute

if TYPE_CHECKING:
    from ..wikicode import Wikicode

__all__ = ["Tag"]

# How italics and bold start
_STYLE_MARKUP = ("''", "'''")

# What starts like one of these is a list item, a horizontal rule, or a table, which has
# to be at the start of a line
_LINE_MARKUP = ("*", "#", ":", ";", "-", "{")

# How cells and captions of tables start. A pipe follows after their attributes
_CELL_MARKUP = ("|", "||", "!", "!!", "|+")

# The start of a cell whose pipe is escaped, like "width=5{{!}}". This is read as text.
# In a tag like <ref>, it is no pipe of the cell
_ESCAPED_PIPE = re.compile(r"[^\n|{}\[\]<]*\{\{!\}\}")


class Tag(Node):
    """Represents an HTML-style tag in wikicode, like ``<ref>``.

    HTML tags, italics, and bold can overlap, or have no end, and go on after a heading.
    So a node can stand for a part of a tag:

    ================  ==============================================================
    ``<b>foo</b>``    a whole tag
    ``<b>foo``        :attr:`implicit` is ``True``
    ``foo</b>``       :attr:`continued` is ``True``
    ``foo``           both are ``True``
    ``</b>``          :attr:`invalid`, :attr:`implicit`, and :attr:`self_closing` are
    ================  ==============================================================

    To make all tags whole, set :attr:`implicit` and :attr:`continued` to ``False`` for
    all of them that are not :attr:`self_closing`.
    """

    def __init__(
        self,
        tag: Any,
        contents: Any = None,
        attrs: list[Attribute] | None = None,
        wiki_markup: str | None = None,
        self_closing: bool = False,
        invalid: bool = False,
        implicit: bool = False,
        padding: str = "",
        closing_tag: Wikicode | None = None,
        wiki_style_separator: str | None = None,
        closing_wiki_markup: str | None = None,
        continued: bool = False,
    ):
        super().__init__()
        self._attrs: list[Attribute]
        self._closing_wiki_markup: str | None
        self._wiki_markup: str | None

        self.tag = tag
        self.contents = contents
        self._attrs = attrs if attrs else []
        self._closing_wiki_markup = self._wiki_markup = None
        self._self_closing = self._continued = False
        self.wiki_markup = wiki_markup
        self.self_closing = self_closing
        self.invalid = invalid
        self.implicit = implicit
        self.padding = padding
        if closing_tag is not None:
            self.closing_tag = closing_tag
        self.wiki_style_separator = wiki_style_separator
        if closing_wiki_markup is not None:
            self.closing_wiki_markup = closing_wiki_markup
        self.continued = continued

    def __str__(self) -> str:
        if self.continued:
            return self._get_rest()
        markup = self.wiki_markup
        if markup:
            if self.attributes:
                attrs = "".join([str(attr) for attr in self.attributes])
            else:
                attrs = ""
            padding = self.padding or ""
            separator = self.wiki_style_separator or ""
            if self.self_closing:
                return markup + attrs + padding + separator
            contents = str(self.contents)
            if attrs and not separator and markup in _CELL_MARKUP:
                if markup == "|" and contents.startswith("+"):
                    # This is a caption, and the plus sign belongs to its markup
                    attrs, contents = "+" + attrs, contents[1:]
                has_pipe = attrs.rstrip().endswith("|")
                if _ESCAPED_PIPE.match(contents):
                    separator = "" if contents.startswith(" ") else " "
                elif not has_pipe and not contents.lstrip(" ").startswith("|"):
                    # The markup of the next cell must not touch the pipe
                    separator = "|" if contents else "| "
            close = self.closing_wiki_markup or ""
            return markup + attrs + padding + separator + contents + close

        result = ("</" if self.invalid else "<") + str(self.tag)
        if self.attributes:
            result += "".join([str(attr) for attr in self.attributes])
        if self.self_closing:
            result += self.padding + (">" if self.implicit else "/>")
        else:
            result += self.padding + ">" + self._get_rest()
        return result

    def _get_rest(self) -> str:
        """Return the contents and the end of the tag."""
        if self.wiki_markup:
            return str(self.contents) + (self.closing_wiki_markup or "")
        if self.implicit:
            return str(self.contents)
        return f"{self.contents}</{self.closing_tag}>"

    def __children__(self) -> Generator[Wikicode, None, None]:
        if not self.continued:
            if not self.wiki_markup:
                yield self.tag
            for attr in self.attributes:
                yield attr.name
                if attr.value is not None:
                    yield attr.value
        if not self.self_closing:
            yield self.contents
            if not self.wiki_markup and not self.implicit and self.closing_tag:
                yield self.closing_tag

    def __strip__(self, **kwargs: Any) -> str | None:
        tag = str(self.tag)
        if self.contents and is_visible(tag):
            if tag.lower() == "ref":
                # This is not a part of the line it is in, so its line ends do not count
                return self.contents.strip_code(**kwargs)
            return self.contents._strip_nodes(**kwargs)
        return None

    def __showtree__(
        self,
        write: Callable[[str], None],
        get: Callable[[Wikicode], None],
        mark: Callable[[], None],
    ) -> None:
        if not self.continued:
            write("</" if self.invalid else "<")
            get(self.tag)
            for attr in self.attributes:
                get(attr.name)
                if not attr.value:
                    continue
                write("    = ")
                mark()
                get(attr.value)
            write("/>" if self.self_closing and not self.implicit else ">")
        if not self.self_closing:
            get(self.contents)
            if not is_open(self):
                write("</")
                get(self.closing_tag)
                write(">")

    @property
    def tag(self) -> Wikicode:
        """The tag itself, as a :class:`.Wikicode` object.

        Setting this also sets :attr:`closing_tag`.
        """
        return self._tag

    @tag.setter
    def tag(self, value: Any) -> None:
        self._tag = self._closing_tag = parse_anything(value)

    @property
    def contents(self) -> Wikicode:
        """The contents of the tag, as a :class:`.Wikicode` object."""
        return self._contents

    @contents.setter
    def contents(self, value: Any) -> None:
        self._contents = parse_anything(value)

    @property
    def attributes(self) -> list[Attribute]:
        """The list of attributes affecting the tag.

        Each attribute is an instance of :class:`.Attribute`.
        """
        return self._attrs

    @property
    def wiki_markup(self) -> str | None:
        """The wikified version of a tag to show instead of HTML.

        If set to a value, this will be displayed instead of the brackets.
        For example, set to ``''`` to replace ``<i>`` or ``----`` to replace
        ``<hr>``. This also sets :attr:`closing_wiki_markup` if that was the same. Do
        not do this with an end tag that is :attr:`invalid`, or it starts italics or
        bold.
        """
        return self._wiki_markup

    @wiki_markup.setter
    def wiki_markup(self, value: str | None) -> None:
        was_same = self._closing_wiki_markup == self._wiki_markup
        if bool(value) != bool(self._wiki_markup):
            # All parts of a tag that was split get a start and an end
            self._continued = False
        self._wiki_markup = str(value) if value else None
        if not value or was_same:
            self._closing_wiki_markup = self._wiki_markup

    @property
    def self_closing(self) -> bool:
        """Whether the tag is self-closing with no content (like ``<br/>``).

        If this is set to ``False``, so is :attr:`implicit`.
        """
        return self._self_closing

    @self_closing.setter
    def self_closing(self, value: bool) -> None:
        if self._self_closing and not value:
            self._implicit = False
        self._self_closing = bool(value)

    @property
    def invalid(self) -> bool:
        """Whether the tag starts with a slash after the opening bracket.

        This makes the tag look like a lone close tag. It is technically
        invalid. MediaWiki reads ``</br>`` as ``<br>``. It ignores the end tag of
        another HTML tag that has no start tag, like ``</b>``, unless this ends bold
        from ``'''``.
        """
        return self._invalid

    @invalid.setter
    def invalid(self, value: bool) -> None:
        self._invalid = bool(value)

    @property
    def implicit(self) -> bool:
        """Whether the tag ends without a sign of it in the text.

        If it is :attr:`self_closing`, it has no slash at the end then, which is only
        possible for tags like ``<br>`` and ``<li>``, and for an end tag without a start
        tag. See :func:`.definitions.is_single`.

        Otherwise, it has no end tag, as in ``<b>foo``. It ends with what it is in, but
        not after a line end there. It can hold a large part of the page, which is lost
        if the tag is removed. What is put after it is in the tag too. To change that,
        set this to ``False``, which writes an end tag.

        If the tag goes on after that, or after a heading, there is another node for the
        next part of it. See :attr:`continued`.

        It does not matter for tags with :attr:`wiki_markup`, for which
        :attr:`closing_wiki_markup` says the same.
        """
        return self._implicit

    @implicit.setter
    def implicit(self, value: bool) -> None:
        self._implicit = bool(value)

    @property
    def padding(self) -> str:
        """Spacing to insert before the first closing ``>``."""
        return self._padding

    @padding.setter
    def padding(self, value: str | None) -> None:
        if not value:
            self._padding = ""
        else:
            value = str(value)
            # In an end tag without a start tag, any space can follow a normal one. In
            # other tags, it would be an attribute
            checked = value[0] if self.invalid and value.isspace() else value
            if not is_space(checked):
                raise ValueError("padding must be entirely whitespace")
            self._padding = value

    @property
    def closing_tag(self) -> Wikicode:
        """The closing tag, as a :class:`.Wikicode` object.

        This will usually equal :attr:`tag`, unless there is additional
        spacing, comments, or the like.
        """
        return self._closing_tag

    @closing_tag.setter
    def closing_tag(self, value: Any) -> None:
        self._closing_tag = parse_anything(value)

    @property
    def wiki_style_separator(self) -> str | None:
        """The separator between the padding and content in a wiki markup tag.

        Essentially the wiki equivalent of the TagCloseOpen. If this is not set,
        cells of tables still get a ``|`` there when they have attributes.
        """
        return self._wiki_style_separator

    @wiki_style_separator.setter
    def wiki_style_separator(self, value: str | None) -> None:
        self._wiki_style_separator = str(value) if value else None

    @property
    def closing_wiki_markup(self) -> str | None:
        """The wikified version of the closing tag to show instead of HTML.

        If set to a value, this will be displayed instead of the close tag
        brackets. If the tag is :attr:`self_closing`, this is not displayed.
        If :attr:`wiki_markup` is set and both were the same, as in ``''foo''``,
        this is set to the same value. If they were different, as in a table or a
        cell of it, this stays as it is. If :attr:`wiki_markup` is set to a
        ``False`` value, this is set to ``None``.

        For italics and bold that have no end, as in ``''foo``, this is ``None``. They
        go on to the end of the line, so what is put after them there is in italics or
        bold too. To change that, set this to their :attr:`wiki_markup`. It can also be
        that they end inside of another tag or link after them. See :attr:`continued`.
        """
        return self._closing_wiki_markup

    @closing_wiki_markup.setter
    def closing_wiki_markup(self, value: str | None) -> None:
        self._closing_wiki_markup = str(value) if value else None

    @property
    def continued(self) -> bool:
        """Whether the tag goes on from one before it, and has no start in the text.

        Tags can overlap in wikicode, but not in a tree. So ``''foo'''bar''baz'''`` has
        two tags for bold: One with ``bar`` in the italics, and another one with ``baz``
        after them. The first one has no end in the text, and the second one no start.
        Only the first one has the :attr:`attributes`.

        An open tag is split by a heading too, so that :meth:`.get_sections` finds all
        sections. ``<b>foo\\n== bar ==\\nbaz`` has a tag for bold in front of the
        heading, one in its title, and one after it.

        Setting this to ``False`` writes a start tag. A line end follows if there is a
        list or a table next, which has to be at the start of a line.
        """
        return self._continued

    @continued.setter
    def continued(self, value: bool) -> None:
        if self._continued and not value and _starts_line(self.contents):
            self.contents.insert(0, "\n")
        self._continued = bool(value)

    def has(self, name: str | Attribute | Wikicode) -> bool:
        """Return whether any attribute in the tag has the given *name*.

        Plain whitespace around the name is ignored. As in MediaWiki, a no-break
        space or a wide one is a part of the name.

        Note that a tag may have multiple attributes with the same name, but
        only the last one is read by the MediaWiki parser.
        """
        for attr in self.attributes:
            if attr.name == name.strip(string.whitespace):
                return True
        return False

    def get(self, name: str | Attribute | Wikicode) -> Attribute:
        """Get the attribute with the given *name*.

        The returned object is a :class:`.Attribute` instance. Raises
        :exc:`ValueError` if no attribute has this name. Since multiple
        attributes can have the same name, we'll return the last match, since
        all but the last are ignored by the MediaWiki parser. Spaces around the
        name are treated as in :meth:`has`.
        """
        for attr in reversed(self.attributes):
            if attr.name == name.strip(string.whitespace):
                return attr
        raise ValueError(name)

    def add(
        self,
        name: Any,
        value: Any = None,
        quotes: str | None = '"',
        pad_first: str = " ",
        pad_before_eq: str = "",
        pad_after_eq: str = "",
    ) -> Attribute:
        """Add an attribute with the given *name* and *value*.

        *name* and *value* can be anything parsable by
        :func:`.utils.parse_anything`; *value* can be omitted if the attribute
        is valueless. If *quotes* is not ``None``, it should be a string
        (either ``"`` or ``'``) that *value* will be wrapped in (this is
        recommended). If the same quotes are in *value*, the other ones are used. If it
        has both, it would end at one of them, so write that as ``&quot;`` or ``&#39;``.
        ``None`` is only legal if *value* contains no spacing.

        *pad_first*, *pad_before_eq*, and *pad_after_eq* are whitespace used as
        padding before the name, before the equal sign (or after the name if no
        value), and after the equal sign (ignored if no value), respectively.
        """
        if value is not None:
            value = parse_anything(value, skip_style_tags=True)
        quotes = Attribute._fit_quotes(Attribute.coerce_quotes(quotes), value)
        attr = Attribute(parse_anything(name), value, quotes)
        attr.pad_first = pad_first
        attr.pad_before_eq = pad_before_eq
        attr.pad_after_eq = pad_after_eq
        self.attributes.append(attr)
        return attr

    def remove(self, name: str) -> None:
        """Remove all attributes with the given *name*.

        Raises :exc:`ValueError` if none were found.
        """
        attrs = [
            attr
            for attr in self.attributes
            if attr.name == name.strip(string.whitespace)
        ]
        if not attrs:
            raise ValueError(name)
        for attr in attrs:
            self.attributes.remove(attr)


def _starts_line(code: Wikicode) -> bool:
    """Return whether *code* starts with a list or anything else that starts a line."""
    for node in code.nodes:
        if not isinstance(node, Comment):
            markup = node.wiki_markup if isinstance(node, Tag) else None
            return markup is not None and markup.startswith(_LINE_MARKUP)
    return False


def is_transparent(node: Node) -> TypeGuard[Tag]:
    """Return whether *node* is italics, bold, or an HTML tag like ``<b>``.

    MediaWiki reads these after everything else. So a pipe in one of them ends the
    parameter of a template, for example.
    """
    if not isinstance(node, Tag):
        return False
    if node.wiki_markup:
        return node.wiki_markup in _STYLE_MARKUP
    return is_paired_html(str(node.tag))


def is_open(node: Node) -> TypeGuard[Tag]:
    """Return whether *node* is one of these without an end, as in ``<b>foo``."""
    if not is_transparent(node) or node.self_closing:
        return False
    return not node.closing_wiki_markup if node.wiki_markup else node.implicit


def is_incomplete(node: Node) -> bool:
    """Return whether *node* is one of these with only a start or an end in the text.

    The same text can be a part of a whole tag in another place.
    """
    if not is_transparent(node):
        return False
    return node.continued or (node.self_closing and node.implicit) or is_open(node)
