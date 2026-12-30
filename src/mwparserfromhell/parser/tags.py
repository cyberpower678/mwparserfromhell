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
This module finds out where HTML tags end, like ``<b>foo</b>``.

As in MediaWiki, this happens after everything else is known. Templates, links,
headings, and cells end where they end, whatever tags are in them, and a tag in one of
them has no partner outside. The :class:`.Tokenizer` only writes start tags and end tags
one after the other.

The rules for this are those of HTML, which MediaWiki follows too:

* Some start tags end others. ``<li>`` ends the ``<li>`` before it, for example.
* An end tag also ends what is still open inside. Formatting like ``<b>`` starts again
  after that, if it has an end tag further on. It is the same if it ends in another tag
  that started later. So it gets split in two: The first part has no end tag in the
  text, and the second no start tag.
* An end tag without a start tag has no effect. The same is true for ``</b>`` in a cell
  if ``<b>`` is outside, for example.

A tag without an end tag ends with what it is in. This can also be a list item, or a
paragraph for ``<p>`` and tags like ``<span>``. In MediaWiki, formatting goes on after
all of that, and ``<p>`` after an empty line. Here, all of them end in front of the next
heading, so that no section of a page is lost.

If the end tag is in a link that starts later, both end together.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import ClassVar

from ..definitions import (
    HTML_BLOCKS,
    HTML_FORMATTING,
    HTML_INLINE,
    HTML_OPTIONAL,
    is_paired_html,
)
from . import tokens

__all__ = ["pair_tags"]

_FORMATTING = frozenset(HTML_FORMATTING)
_INLINE = frozenset(HTML_INLINE)
_OPTIONAL = frozenset(HTML_OPTIONAL)
_ALL_BLOCKS = frozenset(HTML_BLOCKS) | _OPTIONAL
_NOT_FORMATTING = _INLINE | _ALL_BLOCKS
_ALL = _FORMATTING | _NOT_FORMATTING

# What ends in one of these ends with it, and an end tag has no effect outside of it
_BORDERS = frozenset(("caption", "table", "td", "th"))

# Nothing in a table can be around these
_TABLE_PARTS = frozenset(("caption", "td", "th", "tr"))

# For the start tags that end others, these are the ones that they end, and those that
# protect what they are in
_ENDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    **dict.fromkeys(HTML_BLOCKS, (frozenset(("p",)), _BORDERS)),
    "table": (frozenset(("p", "table")), frozenset(("caption", "td", "th"))),
    "li": (frozenset(("li", "p")), _ALL_BLOCKS - {"div"}),
    **dict.fromkeys(
        ("dd", "dt"), (frozenset(("dd", "dt", "p")), _ALL_BLOCKS - {"div"})
    ),
    **dict.fromkeys(
        ("td", "th"), (frozenset(("caption", "td", "th")), frozenset(("table", "tr")))
    ),
    **dict.fromkeys(
        ("caption", "tr"),
        (frozenset(("caption", "td", "th", "tr")), frozenset(("table",))),
    ),
}

# For end tags, these are the ones that protect a start tag outside
_PROTECTS: dict[str, frozenset[str]] = {
    **dict.fromkeys(HTML_INLINE, _ALL_BLOCKS),
    "li": _BORDERS | {"ol", "ul"},
    "tr": frozenset(("table",)),
    "table": frozenset(),
}

# So much formatting can start again at one place. A page could get very long otherwise
_MAX_SPLIT = 5

# So many open tags are looked at to find the start of another one. A page with a lot of
# tags without an end tag could take very long otherwise
_MAX_LOOKUPS = 100

# These end with their paragraph
_IN_PARAGRAPH = _INLINE | {"p"}

# Where a paragraph and a list item like ``* foo`` end
_PARAGRAPH_END = re.compile(r"\n[ \t]*\n")
_ITEM_END = re.compile(r"\n")


class _StartTag:
    """A start tag, and where what it starts ends."""

    __slots__ = (
        "after",
        "before",
        "end",
        "is_open",
        "name",
        "number",
        "since",
        "until",
    )

    def __init__(self, name, number, before, after):
        self.name = name
        self.number = number
        self.before = before, 0  # The place before it
        self.after = after, 0  # The place after it
        self.since = number  # If it is formatting, the number of its last start
        self.end = None  # The number of its end tag, if there is one
        self.until = None  # The number of the tag that ends it if there is none
        self.is_open = False  # Whether the current token is in it


class _EndTag:
    """An end tag."""

    __slots__ = ("before", "is_in_link", "name", "start")

    def __init__(self, name, before, is_in_link=False):
        self.name = name
        self.before = before, 0  # The place before it. It has three tokens
        self.is_in_link = is_in_link  # Then this is the place after the link
        self.start = None  # The start tag that it belongs to


class _Stop:
    """Where tags end that have no end tag, like the end of a paragraph."""

    __slots__ = ("before", "ended", "first_tag")

    def __init__(self, place, ended, first_tag=0):
        self.before = place  # The place before it
        self.ended = ended  # The names of the tags that end there
        self.first_tag = first_tag  # The number of the first one that can


class _Scope:
    """The tags in a parameter, a link, a cell, or whatever else ends where it ends.

    The number of a tag is its index in this list. There are also stops in it, if they
    are after a tag that could end there.
    """

    __slots__ = ("deepest", "item", "paragraph_end", "tags")

    def __init__(self):
        self.tags = []
        self.deepest = 0  # How deep other things are nested in here
        # In a list item, the number of the first tag that is in it
        self.item: int | None = None
        # That of the paragraph or list item, if a tag ends there
        self.paragraph_end: re.Pattern[str] | None = None


class _TagReader:
    """Finds the tags in a list of tokens."""

    def __init__(self, source, max_depth):
        self._source = source
        self._max_depth = max_depth
        self._added = {}  # New tokens, by the place where they are
        self._scopes = [_Scope()]  # What the current token is in
        self._starts = []  # The index and name of each start tag that is being read

    def read(self):
        """Return the list of tokens, in which each HTML tag has an end now."""
        source, handlers = self._source, self._HANDLERS
        index = 0
        while index < len(source):
            token = source[index]
            handler = handlers.get(type(token))
            # This is where to go on, if that is not the next token
            index = (handler and handler(self, token, index)) or index + 1
        self._leave(index)
        return self._write()

    def _enter(self, token, index):
        """Go on with what is nested in the current scope."""
        self._scopes.append(_Scope())

    def _leave(self, index):
        """Go back to what the current scope is nested in. It ends at an index."""
        room = self._max_depth - len(self._scopes)
        scope = self._scopes.pop()
        if scope.tags:
            room -= scope.deepest
            end = self._get_line_end(index)
            pairs = _TagWriter(self._source, self._added, scope.tags, end, room)
            scope.deepest += pairs.write()
        if self._scopes:
            around = self._scopes[-1]
            around.deepest = max(around.deepest, scope.deepest + 1)

    def _get_line_end(self, index):
        """Return the place before the line ends in front of an index, if there are any.

        An end tag there does not get in the way of a cell or heading that follows,
        which can have spaces and comments before it on its line.
        """
        last = index - 1
        while last >= 0:
            token = self._source[last]
            if type(token) is tokens.Text:
                offset = token.text.find("\n", len(token.text.rstrip(" \t\n")))
                if offset >= 0:
                    return last, offset
                if token.text.strip(" \t"):
                    break
            elif type(token) is tokens.CommentEnd:
                while type(self._source[last]) is not tokens.CommentStart:
                    last -= 1
            else:
                break
            last -= 1
        return index, 0

    def _handle_separator(self, token, index):
        """Handle what separates two scopes, like the parameters of a template."""
        self._leave(index)
        self._scopes.append(_Scope())

    def _handle_close(self, token, index):
        """Handle the end of anything but a tag."""
        self._leave(index)

    def _handle_link_close(self, token, index):
        """Handle the end of a link. A tag around it can have its end tag in there."""
        tags = self._scopes[-1].tags
        self._leave(index)
        self._scopes[-1].tags += [
            _EndTag(tag.name, index + 1, is_in_link=True)
            for tag in tags
            if type(tag) is _EndTag and tag.start is None
        ]

    def _end_all(self, index):
        """Note that all tags end in front of an index, if they have no end tag."""
        scope = self._scopes[-1]
        if scope.tags:
            scope.tags.append(_Stop(self._get_line_end(index), _ALL))

    def _handle_heading_start(self, token, index):
        """Handle the start of a heading."""
        self._end_all(index)
        self._scopes.append(_Scope())

    def _handle_text(self, token, index):
        """Handle text, which can have the end of a paragraph or list item in it."""
        scope = self._scopes[-1]
        if scope.paragraph_end:
            match = scope.paragraph_end.search(token.text)
            if match:
                self._end_paragraph((index, match.start()))
        if scope.item is not None and "\n" in token.text:
            scope.item = None

    def _end_paragraph(self, place):
        """Note that a paragraph or list item ends, if a tag could end there too."""
        scope = self._scopes[-1]
        if scope.paragraph_end:
            if scope.item is None:
                scope.tags.append(_Stop(place, _IN_PARAGRAPH))
            else:
                scope.tags.append(_Stop(place, _NOT_FORMATTING, scope.item))
        scope.paragraph_end = None

    def _get_name(self, token, index):
        """Return the name of the HTML tag at *index*, or None if it is another one."""
        if token.wiki_markup is not None:
            return None
        # An end tag can have spaces after its name
        name = self._source[index + 1].text.rstrip().lower()
        return name if is_paired_html(name) else None

    def _handle_tag_open_open(self, token, index):
        """Handle the start of a tag. It can be a list marker or a part of a table."""
        markup = token.wiki_markup
        if markup and markup[0] in "|!":
            self._end_all(index)
        elif markup:
            self._end_paragraph(self._get_line_end(index))
            if markup in ("*", "#", ";", ":"):
                self._scopes[-1].item = len(self._scopes[-1].tags)
        self._starts.append((index, self._get_name(token, index)))
        self._scopes.append(_Scope())

    def _handle_tag_close_open(self, token, index):
        """Handle the end of a start tag."""
        self._leave(index)
        start, name = self._starts.pop()
        if name is None:
            self._scopes.append(_Scope())
        else:
            scope = self._scopes[-1]
            scope.tags.append(_StartTag(name, len(scope.tags), start, index + 1))
            if scope.item is not None:
                scope.paragraph_end = _ITEM_END
            elif name in _IN_PARAGRAPH:
                scope.paragraph_end = _PARAGRAPH_END

    def _handle_tag_close_selfclose(self, token, index):
        """Handle the end of a tag without contents."""
        self._leave(index)
        self._starts.pop()

    def _handle_tag_open_close(self, token, index):
        """Handle an end tag. Its name and one more token follow."""
        name = self._get_name(token, index)
        if name is None:
            self._leave(index)
        else:
            self._scopes[-1].tags.append(_EndTag(name, index))
        return index + 3

    _HANDLERS: ClassVar[dict[type, Callable]] = {
        tokens.Text: _handle_text,
        tokens.TemplateOpen: _enter,
        tokens.TemplateParamSeparator: _handle_separator,
        tokens.TemplateParamEquals: _handle_separator,
        tokens.TemplateClose: _handle_close,
        tokens.ArgumentOpen: _enter,
        tokens.ArgumentSeparator: _handle_separator,
        tokens.ArgumentClose: _handle_close,
        tokens.WikilinkOpen: _enter,
        tokens.WikilinkSeparator: _handle_separator,
        tokens.WikilinkClose: _handle_link_close,
        tokens.ExternalLinkOpen: _enter,
        tokens.ExternalLinkSeparator: _handle_separator,
        tokens.ExternalLinkClose: _handle_link_close,
        tokens.HeadingStart: _handle_heading_start,
        tokens.HeadingEnd: _handle_close,
        tokens.CommentStart: _enter,
        tokens.CommentEnd: _handle_close,
        tokens.TagOpenOpen: _handle_tag_open_open,
        tokens.TagAttrStart: _handle_separator,
        tokens.TagAttrEquals: _handle_separator,
        tokens.TagCloseOpen: _handle_tag_close_open,
        tokens.TagCloseSelfclose: _handle_tag_close_selfclose,
        tokens.TagOpenClose: _handle_tag_open_close,
    }

    def _write(self):
        """Return the source with everything that was added."""
        if not self._added:
            return self._source
        source, result = self._source, []
        start, start_offset = 0, 0  # Where the source goes on
        for index, offset in sorted(self._added):
            if index > start:
                result += source[start:index]
                start, start_offset = index, 0
            if offset > start_offset:
                text, length = source[index].text, offset - start_offset
                result.append(tokens.Text(text=text[:length]))
                source[index] = tokens.Text(text=text[length:])
                start_offset = offset
            result += self._added[index, offset]
        return result + source[start:]


class _TagWriter:
    """Pairs the tags in a scope, and writes the ends and starts that are missing.

    No more than *room* tags get nested in each other by this. Others have no contents.
    """

    def __init__(self, source, added, tags, end, room):
        self._source = source
        self._added = added
        self._tags = tags
        self._end = end  # The place at the end of the scope
        self._room = room

        # What an end tag can belong to
        self._opened = []  # All that is open, but no formatting
        self._formatting = []  # Formatting, and the borders that it is in

        self._nodes = []  # What the current token is in
        self._deepest = 0
        self._going_on = []  # Formatting that has not reached its end
        self._head = tags[0].before  # The place after the last tag

    def write(self):
        """Do all this, and return how deep the tags are nested in each other."""
        for number, tag in enumerate(self._tags):
            if type(tag) is _StartTag:
                self._match_start(tag)
            elif type(tag) is _EndTag:
                self._match_end(tag, number)

        for number, tag in enumerate(self._tags):
            self._go_on(tag.before)
            self._end_others(number, tag)
            if type(tag) is _StartTag:
                self._write_start(tag)
            elif type(tag) is _EndTag:
                self._write_end(tag)
        self._split(0, self._end)
        return self._deepest

    def _match_start(self, tag):
        """Read a start tag. What ends there without an end tag gets its number."""
        if tag.name in _FORMATTING:
            self._formatting.append(tag)
            return
        if tag.name in _ENDS:
            ended, protected = _ENDS[tag.name]
            first = None
            for level, other in self._look_back(self._opened):
                if other.name in ended:
                    first = level
                elif other.name in protected:
                    if tag.name in _TABLE_PARTS:
                        first = level + 1
                        self._end_formatting(other.number, tag.number)
                    break
            if first is not None:
                self._close(first, tag.number)
        self._opened.append(tag)
        if tag.name in _BORDERS:
            self._formatting.append(tag)

    def _end_formatting(self, since, number):
        """End formatting that started after a tag, if it has no end tag."""
        for _, tag in self._look_back(self._formatting):
            if tag.number <= since:
                break
            tag.until = tag.until or number

    def _match_end(self, tag, number):
        """Read an end tag, and find the start tag that it belongs to."""
        if tag.name in _FORMATTING:
            for level, other in self._look_back(self._formatting):
                if other.name == tag.name:
                    tag.start, other.end = other, number
                    del self._formatting[level]
                    self._close_inline(other, number)
                    break
                if other.name in _BORDERS:
                    break
            return
        protected = _PROTECTS.get(tag.name, _BORDERS)
        for level, other in self._look_back(self._opened):
            if other.name == tag.name:
                tag.start, other.end = other, number
                self._close(level, number)
                break
            if other.name in protected:
                break

    @staticmethod
    def _look_back(opened):
        """Yield the index of each open tag in a list and the tag, last one first."""
        last = max(len(opened) - _MAX_LOOKUPS, 0)
        for level in range(len(opened) - 1, last - 1, -1):
            yield level, opened[level]

    def _close_inline(self, start, number):
        """End inline tags like ``<span>`` in formatting that ends.

        If there is a block among them, they go on, and the formatting gets split.
        """
        first = len(self._opened)
        for level, other in self._look_back(self._opened):
            if other.number <= start.since:
                break
            if other.name not in _INLINE:
                return
            first = level
        self._close(first, number)

    def _close(self, level, number):
        """End all from this level on at the tag with a number."""
        closed = self._opened[level:]
        if not closed:
            return
        del self._opened[level:]
        for tag in closed:
            tag.until = number
        border = next((tag for tag in closed if tag.name in _BORDERS), None)
        while border:
            tag = self._formatting.pop()
            tag.until = tag.until or number
            if tag is border:
                break
        for _, tag in self._look_back(self._formatting):
            if tag.since < closed[0].number:
                break
            tag.since = number  # It goes on after what it started in

    def _add(self, place, *added):
        """Add tokens at a place."""
        self._added.setdefault(place, []).extend(added)

    def _go_on(self, place):
        """Go on with what is before a place, if there is something."""
        if self._head < place:
            self._start_again(self._head)
            self._head = place

    def _start_again(self, place, until=0):
        """Start what was split again, unless it ends before the tag with a number."""
        waiting = [
            tag
            for tag in self._going_on
            if not tag.is_open and (tag.end is None or tag.end >= until)
        ]
        for tag in waiting[:-_MAX_SPLIT]:
            self._going_on.remove(tag)
        for tag in waiting[-_MAX_SPLIT:]:
            self._write_split(tag, place)

    def _write_split(self, tag, place):
        """Write the start of a tag that goes on after it was split."""
        self._add(
            place,
            tokens.TagOpenOpen(continued=True),
            tokens.Text(text=self._get_text(tag.before)),
            tokens.TagCloseOpen(),
        )
        self._open(tag)

    def _get_text(self, place):
        """Return the name of the tag at a place, as it is in the text."""
        return self._source[place[0] + 1].text

    def _open(self, tag):
        """Go on inside of a tag."""
        tag.is_open = True
        self._nodes.append(tag)
        self._deepest = max(self._deepest, len(self._nodes))

    def _split(self, level, place):
        """End all from this level on at a place, where they have no end tag."""
        while len(self._nodes) > level:
            tag = self._nodes.pop()
            tag.is_open = False
            self._add(
                place,
                tokens.TagOpenClose(implicit=True),
                tokens.Text(text=self._get_text(tag.before)),
                tokens.TagCloseClose(),
            )

    def _leave(self, level, place):
        """End all from this level on. Only formatting with an end tag goes on later."""
        self._split(level, place)
        self._going_on = [
            tag for tag in self._going_on if tag.is_open or tag.end is not None
        ]

    def _end_others(self, number, tag):
        """End what has no end tag, and ends at the tag or stop with a number."""
        is_stop, nodes, ended = type(tag) is _Stop, self._nodes, None
        for level in range(len(nodes) - 1, -1, -1):
            other = nodes[level]
            if is_stop:
                ends_here = other.name in tag.ended and other.number >= tag.first_tag
            else:
                ends_here = other.until == number
            if other.end is None and ends_here:
                ended = level
            elif is_stop and other.name not in _FORMATTING:
                break  # It is in this one
        if ended is not None:
            self._leave(ended, tag.before)

    def _write_start(self, tag):
        """Write a start tag."""
        nodes, self._head = self._nodes, tag.after
        is_waiting = sum(not other.is_open for other in self._going_on)
        if len(nodes) + is_waiting >= self._room or (
            tag.end is None and tag.name in _OPTIONAL
        ):
            index = tag.after[0] - 1
            self._source[index] = tokens.TagCloseSelfclose(
                padding=self._source[index].padding, implicit=True
            )
            return
        if tag.name in _FORMATTING:
            self._start_again(tag.before)
            self._going_on.append(tag)
        else:
            until = tag.until or len(self._tags)
            # Formatting that ends in this tag cannot be around it
            for level, other in enumerate(nodes):
                if other.end is not None and other.end < until:
                    self._split(level, tag.before)
                    break
            self._start_again(tag.before, until)
        self._open(tag)

    def _write_end(self, tag):
        """Write an end tag."""
        start = tag.start
        is_split = start in self._going_on and not start.is_open
        if start in self._going_on:
            self._going_on.remove(start)
        if tag.is_in_link:
            if start is not None and start.is_open:
                self._leave(self._nodes.index(start), tag.before)
            return
        source, index, text = self._source, tag.before[0], self._get_text(tag.before)
        self._head = index + 3, 0
        if is_split:
            # Nothing is left of it, but the end tag has to be in an empty tag
            self._write_split(start, tag.before)
        if start is None or not start.is_open:
            name = text.rstrip()
            source[index] = tokens.TagOpenOpen(invalid=True)
            source[index + 1] = tokens.Text(text=name)
            source[index + 2] = tokens.TagCloseSelfclose(
                padding=text[len(name) :], implicit=True
            )
            return
        self._leave(self._nodes.index(start) + 1, tag.before)
        self._nodes.pop()
        start.is_open = False


def pair_tags(source, max_depth):
    """Return a list of tokens in which each HTML tag has an end, or no contents.

    Nothing gets nested more than *max_depth* deep by this.
    """
    return _TagReader(source, max_depth).read()
