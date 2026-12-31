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
headings, and cells end where they end, whatever tags are in them. The
:class:`.Tokenizer` only writes start tags and end tags one after the other.

The rules for this are those of HTML, which MediaWiki follows too:

* Some start tags end others. ``<li>`` ends the ``<li>`` before it, for example.
* An end tag also ends what is still open inside.
* Formatting like ``<b>`` goes on after what it starts in, up to its end tag, or to the
  end of the cell, the parameter, or the page.
* Without an end tag, other tags end with what they are in. This can also be a list
  item, or a paragraph for ``<p>`` and tags like ``<span>``.
* An end tag without a start tag has no effect. The same is true for ``</b>`` in a cell
  if ``<b>`` is outside, for example.

A node cannot end in another one that starts later. So a tag that does this is split in
two: The first part has no end tag in the text, and the second no start tag.

A tag without an end tag is also split in front of a heading. In MediaWiki, the heading
is in the tag. Here, one part of the tag is in its title, and one starts after it. So
all sections of the page can still be found.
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
    get_end_tag_name,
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

# Tags in the text of a link or heading can belong to others outside of it. So these are
# handled like tags here, and have names like them
_LINK = "["
_HEADING = "="
_TEXTS = frozenset((_LINK, _HEADING))

# What ends in one of these ends with it, and an end tag has no effect outside of it
_BORDERS = frozenset(("caption", "table", "td", "th"))

# Nothing in a table can be around these
_TABLE_PARTS = frozenset(("caption", "td", "th", "tr"))

# If an item is in one of these, it does not end the item around that
_AROUND_ITEMS = (_ALL_BLOCKS | {_HEADING}) - {"div"}

# For the start tags that end others, these are the ones that they end, and those that
# protect what they are in
_ENDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    **dict.fromkeys(HTML_BLOCKS, (frozenset(("p",)), _BORDERS)),
    "table": (frozenset(("p", "table")), frozenset(("caption", "td", "th"))),
    "li": (frozenset(("li", "p")), _AROUND_ITEMS),
    **dict.fromkeys(("dd", "dt"), (frozenset(("dd", "dt", "p")), _AROUND_ITEMS)),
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
    **dict.fromkeys(HTML_INLINE, _ALL_BLOCKS | {_HEADING}),
    "li": _BORDERS | {"ol", "ul"},
    "tr": frozenset(("table",)),
    "table": frozenset(),
}

# So many tags can go on at one place, and at all places together. A page with a lot of
# headings could get very long otherwise
_MAX_SPLIT = 5
_MAX_PARTS = 10_000

# So many open tags are looked at to find the start of another one. A page with a lot of
# tags without an end tag could take very long otherwise
_MAX_LOOKUPS = 100

# These end with their paragraph
_IN_PARAGRAPH = _INLINE | {"p"}

# These end in front of a heading. Others go on after it
_BEFORE_HEADING = _IN_PARAGRAPH | {"h1", "h2", "h3", "h4", "h5", "h6"}

# Where a paragraph and a list item like ``* foo`` end
_PARAGRAPH_END = re.compile(r"\n[ \t]*\n")
_ITEM_END = re.compile(r"\n")


class _StartTag:
    """A start tag, or the start of a link or heading, and where this ends."""

    __slots__ = ("after", "before", "end", "name", "number", "since", "until")

    def __init__(self, name, before, after):
        self.name = name
        self.before = before  # The place before it
        self.after = after  # The place after it
        self.number = 0  # Its index in the list of tags
        self.since = 0  # If it is formatting, the number of its last start
        self.end = None  # The number of its end tag, if there is one
        self.until = None  # The number of the tag that ends it if there is none

    def ends_before(self, number):
        """Return whether it ends in front of the tag with a number."""
        end = self.until if self.end is None else self.end
        return end is not None and end < number

    def ends_at(self, tag, number):
        """Return whether it has no end tag and ends at a tag or stop with a number."""
        if self.end is not None:
            return False
        if type(tag) is _Stop:
            return self.name in tag.ended and self.before >= tag.first
        return self.until == number


class _EndTag:
    """An end tag, or the end of a link or heading."""

    __slots__ = ("after", "before", "name", "start")

    def __init__(self, name, before, after, start=None):
        self.name = name
        self.before = before  # The place before it
        self.after = after  # The place after it
        self.start = start  # The start tag that it belongs to


class _Stop:
    """Where tags end that have no end tag, like the end of a paragraph."""

    __slots__ = ("before", "ended", "first")

    def __init__(self, place, ended, first=(0, 0)):
        self.before = place  # The place before it
        self.ended = ended  # The names of the tags that end there
        self.first = first  # Tags in front of this place do not end there


class _Scope:
    """The tags in a parameter, a cell, or whatever else ends where it ends.

    There are also stops among them, if they are after a tag that could end there, and
    links and headings, if a tag could go on in them or after them.
    """

    __slots__ = ("deepest", "item", "paragraph_end", "tags")

    def __init__(self):
        self.tags = []
        self.deepest = 0  # How deep other things are nested in here
        self.item: int | None = None  # In a list item, the index of its marker
        # That of the paragraph or list item, if a tag ends there
        self.paragraph_end: re.Pattern[str] | None = None


class _TagReader:
    """Finds the tags in a list of tokens."""

    def __init__(self, source, max_depth):
        self.source = source
        self.added = {}  # New tokens, by the place where they are
        self.parts = 0  # How often a tag goes on after it was split
        self._max_depth = max_depth
        self._scopes = [_Scope()]  # What the current token is in
        self._starts = []  # The index and name of each start tag that is being read

    def read(self):
        """Return the list of tokens, in which each HTML tag has an end now."""
        source, handlers = self.source, self._HANDLERS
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
            scope.deepest += _TagWriter(self, scope.tags, end, room).write()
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
            token = self.source[last]
            if type(token) is tokens.Text:
                offset = token.text.find("\n", len(token.text.rstrip(" \t\n")))
                if offset >= 0:
                    return last, offset
                if token.text.strip(" \t"):
                    break
            elif type(token) is tokens.CommentEnd:
                while type(self.source[last]) is not tokens.CommentStart:
                    last -= 1
            else:
                break
            last -= 1
        return index, 0

    def _get_line_start(self, index):
        """Return the place after the line end that follows an index, if there is one.

        A start tag there does not get in the way of the heading before it, which can
        have spaces and comments after it on its line.
        """
        last = index
        while last < len(self.source):
            token = self.source[last]
            if type(token) is tokens.Text:
                rest = token.text.lstrip(" \t")
                if rest == "\n":
                    return last + 1, 0
                if rest.startswith("\n"):
                    return last, len(token.text) - len(rest) + 1
                if rest:
                    break
            elif type(token) is tokens.CommentStart:
                while type(self.source[last]) is not tokens.CommentEnd:
                    last += 1
            else:
                break
            last += 1
        return index, 0

    def _handle_separator(self, token, index):
        """Handle what separates two scopes, like the parameters of a template."""
        self._leave(index)
        self._scopes.append(_Scope())

    def _handle_close(self, token, index):
        """Handle the end of anything but a tag."""
        self._leave(index)

    def _enter_text(self, name, place, index):
        """Go on with a link or heading, whose text starts after an index."""
        self._scopes[-1].tags.append(_StartTag(name, place, (index + 1, 0)))
        self._scopes.append(_Scope())

    def _leave_text(self, index, place):
        """Go back to what a link or heading is in, where the tags in it belong too."""
        text = self._scopes.pop()
        scope = self._scopes[-1]
        scope.deepest = max(scope.deepest, text.deepest + 1)
        start = scope.tags[-1]
        if text.tags or (start.name == _HEADING and len(scope.tags) > 1):
            scope.tags += text.tags
            end = self._get_line_end(index)
            scope.tags.append(_EndTag(start.name, end, place, start))
        else:
            scope.tags.pop()

    def _handle_link_open(self, token, index):
        """Handle the start of a link."""
        self._enter_text(_LINK, (index, 0), index)

    def _handle_link_separator(self, token, index):
        """Handle the start of the text of a link."""
        self._leave(index)
        if self._scopes:  # Parsing can also start in the title of the link
            self._scopes[-1].tags[-1].after = index + 1, 0
        self._scopes.append(_Scope())

    def _handle_link_close(self, token, index):
        """Handle the end of a link."""
        self._leave_text(index, (index + 1, 0))

    def _end_all(self, index):
        """Note that all tags end in front of an index, if they have no end tag."""
        scope = self._scopes[-1]
        if scope.tags:
            scope.tags.append(_Stop(self._get_line_end(index), _ALL))

    def _handle_heading_start(self, token, index):
        """Handle the start of a heading."""
        scope, place = self._scopes[-1], self._get_line_end(index)
        if scope.tags:
            scope.tags.append(_Stop(place, _BEFORE_HEADING))
            scope.paragraph_end = None
        self._enter_text(_HEADING, place, index)

    def _handle_heading_end(self, token, index):
        """Handle the end of a heading."""
        self._leave_text(index, self._get_line_start(index + 1))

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
                scope.tags.append(_Stop(place, _NOT_FORMATTING, (scope.item, 0)))
        scope.paragraph_end = None

    def _get_name(self, token, index):
        """Return the name of the HTML tag at *index*, or None if it is another one."""
        if token.wiki_markup is not None:
            return None
        # An end tag can have spaces after its name
        name = get_end_tag_name(self.source[index + 1].text).lower()
        return name if is_paired_html(name) else None

    def _handle_tag_open_open(self, token, index):
        """Handle the start of a tag. It can be a list marker or a part of a table."""
        markup = token.wiki_markup
        if markup and markup[0] in "|!":
            self._end_all(index)
        elif markup:
            self._end_paragraph(self._get_line_end(index))
            if markup in ("*", "#", ";", ":"):
                self._scopes[-1].item = index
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
            scope.tags.append(_StartTag(name, (start, 0), (index + 1, 0)))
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
            self._scopes[-1].tags.append(_EndTag(name, (index, 0), (index + 3, 0)))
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
        tokens.WikilinkOpen: _handle_link_open,
        tokens.WikilinkSeparator: _handle_link_separator,
        tokens.WikilinkClose: _handle_link_close,
        tokens.ExternalLinkOpen: _handle_link_open,
        tokens.ExternalLinkSeparator: _handle_link_separator,
        tokens.ExternalLinkClose: _handle_link_close,
        tokens.HeadingStart: _handle_heading_start,
        tokens.HeadingEnd: _handle_heading_end,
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
        if not self.added:
            return self.source
        source, result = self.source, []
        start, start_offset = 0, 0  # Where the source goes on
        for index, offset in sorted(self.added):
            if index > start:
                result += source[start:index]
                start, start_offset = index, 0
            if offset > start_offset:
                text, length = source[index].text, offset - start_offset
                result.append(tokens.Text(text=text[:length]))
                source[index] = tokens.Text(text=text[length:])
                start_offset = offset
            result += self.added[index, offset]
        return result + source[start:]


class _TagWriter:
    """Pairs the tags in a scope, and writes the ends and starts that are missing.

    No more than *room* tags get nested in each other by this. Others have no contents.
    """

    def __init__(self, reader, tags, end, room):
        self._reader = reader
        self._tags = tags
        self._end = end  # The place at the end of the scope
        self._room = room

        # What an end tag can belong to
        self._opened = []  # All that is open, but no formatting
        self._formatting = []  # Formatting, and the borders that it is in

        self._nodes = []  # What the current token is in
        self._deepest = 0
        self._waiting = []  # What was split, and goes on where something follows
        self._head = tags[0].before  # The place after the last tag

    def write(self):
        """Do all this, and return how deep the tags are nested in each other."""
        for number, tag in enumerate(self._tags):
            if type(tag) is _StartTag:
                tag.number = tag.since = number
                self._match_start(tag)
            elif type(tag) is _EndTag:
                self._match_end(tag, number)

        for number, tag in enumerate(self._tags):
            # The line end after a heading can be the one before the next
            tag.before = max(tag.before, self._head)
            self._go_on(tag.before)
            self._end_others(number, tag)
            if type(tag) is _StartTag:
                self._write_start(tag)
            elif type(tag) is _EndTag:
                self._write_end(tag)
        end = max(self._end, self._head)
        self._go_on(end)
        self._split(0, end)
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
        elif tag.name == _HEADING:
            for _, other in self._look_back(self._formatting):
                other.since = tag.number  # It starts again in there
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
        if tag.name in _TEXTS:
            tag.start.end = number
            level = len(self._opened)
            while level > 0 and self._opened[level - 1].number >= tag.start.number:
                level -= 1
            self._close(level, number)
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
            if other.name not in _INLINE and other.name != _LINK:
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
        self._reader.added.setdefault(place, []).extend(added)

    def _go_on(self, place):
        """Go on with what is before a place, if there is something."""
        if self._head < place:
            self._start_again(self._head)
            self._head = place

    def _start_again(self, place, until=0):
        """Start what waits again, unless it ends before the tag with a number."""
        if self._reader.parts >= _MAX_PARTS:
            self._waiting = []
        if not self._waiting:
            return
        again, waiting = [], []
        for tag in self._waiting:
            (waiting if tag.ends_before(until) else again).append(tag)
        self._waiting = waiting
        for tag in again[-_MAX_SPLIT:]:
            self._write_split(tag, place)

    def _write_split(self, tag, place):
        """Write the start of a tag that goes on after it was split."""
        self._reader.parts += 1
        self._add(
            place,
            tokens.TagOpenOpen(continued=True),
            tokens.Text(text=self._get_text(tag.before)),
            tokens.TagCloseOpen(),
        )
        self._open(tag)

    def _get_text(self, place):
        """Return the name of the tag at a place, as it is in the text."""
        return self._reader.source[place[0] + 1].text

    def _open(self, tag):
        """Go on inside of a tag."""
        self._nodes.append(tag)
        self._deepest = max(self._deepest, len(self._nodes))

    def _split(self, level, place):
        """End all from this level on at a place where they have no end tag."""
        split = self._nodes[level:]
        del self._nodes[level:]
        for tag in reversed(split):
            self._add(
                place,
                tokens.TagOpenClose(implicit=True),
                tokens.Text(text=self._get_text(tag.before)),
                tokens.TagCloseClose(),
            )
        self._waiting[:0] = split

    def _end_others(self, number, tag):
        """End what has no end tag, and ends at the tag or stop with a number."""
        ended = None
        for level in range(len(self._nodes) - 1, -1, -1):
            other = self._nodes[level]
            if other.ends_at(tag, number):
                ended = level
            elif type(tag) is _Stop and other.name not in _FORMATTING:
                break  # It is in this one
        if ended is not None:
            self._split(ended, tag.before)
        if self._waiting:
            self._waiting = [
                other for other in self._waiting if not other.ends_at(tag, number)
            ]

    def _write_start(self, tag):
        """Write a start tag."""
        self._head = tag.after
        if tag.name not in _TEXTS and (
            len(self._nodes) + len(self._waiting) >= self._room
            or (tag.end is None and tag.name in _OPTIONAL)
        ):
            source, index = self._reader.source, tag.after[0] - 1
            source[index] = tokens.TagCloseSelfclose(
                padding=source[index].padding, implicit=True
            )
            return
        if tag.name in _FORMATTING:
            self._start_again(tag.before)
        elif tag.name == _HEADING:
            self._split(self._get_heading_level(tag), tag.before)
        else:
            until = tag.end or tag.until or len(self._tags)
            # What ends in this tag cannot be around it
            for level, other in enumerate(self._nodes):
                if other.ends_before(until):
                    self._split(level, tag.before)
                    break
            self._start_again(tag.before, until)
        self._open(tag)

    def _get_heading_level(self, heading):
        """Return how many tags have a heading in them. Others are split there.

        These have an end tag after it, or are around a block that has one.
        """
        level = len(self._nodes)
        for index in range(level - 1, -1, -1):
            tag = self._nodes[index]
            if tag.end is None or tag.end < heading.end:
                level = index
            elif tag.name not in _FORMATTING:
                break  # It is in this one
        return level

    def _write_end(self, tag):
        """Write an end tag."""
        start, self._head = tag.start, tag.after
        if start in self._waiting:
            # Nothing is left of it, but the end tag has to be in an empty tag
            self._waiting.remove(start)
            self._write_split(start, tag.before)
        if start in self._nodes:
            self._split(self._nodes.index(start) + 1, tag.before)
            self._nodes.pop()
            return
        source, index = self._reader.source, tag.before[0]
        text = source[index + 1].text
        name = get_end_tag_name(text)
        source[index] = tokens.TagOpenOpen(invalid=True)
        source[index + 1] = tokens.Text(text=name)
        source[index + 2] = tokens.TagCloseSelfclose(
            padding=text[len(name) :], implicit=True
        )


def pair_tags(source, max_depth):
    """Return a list of tokens in which each HTML tag has an end, or no contents.

    Nothing gets nested more than *max_depth* deep by this.
    """
    return _TagReader(source, max_depth).read()
