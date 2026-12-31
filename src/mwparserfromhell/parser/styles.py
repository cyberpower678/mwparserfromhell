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
This module finds out which ticks are italics and bold, like ``''foo''``.

As in MediaWiki, this happens after everything else is known. Templates, links, tags,
and tables end where they end, whatever ticks are in them. The :class:`.Tokenizer` only
notes where the ticks are. Then each line is read by itself, and what is still open at
its end ends there.

Italics and bold can overlap, and start or end inside of a tag or link that goes on.
Then they are split, like in the HTML of MediaWiki. In ``''foo'''bar''baz'''``, bold
ends with the italics and starts again after them. The first half of it has no end in
the text then, and the second half no start.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import groupby
from math import inf
from typing import ClassVar

from ..definitions import get_end_tag_name, is_paired_html, is_parsable, is_separate
from . import tokens

__all__ = ["Mark", "read_styles"]


class Mark(tokens.Token):
    """Something whose meaning depends on the rest of its line.

    *text* is two or more ticks in a row, or a colon or semicolon in a list like
    ``;foo:bar``. A ``;`` stands after all markers of its line, and has the number of
    *terms* that can end at a colon there. One in italics, bold, or a tag ends none.

    *is_whole* is true in the text of a wikilink, which is read as one line even if
    there are line ends in it.
    """


# What can happen on a line:
_TICKS = 0
_COLON = 1  # One that is a mark
_TERM = 2  # The ``;`` before it
_OPEN = 3  # The start of a tag or link that is a part of the line
_CLOSE = 4  # Its end
_CLOSE_CELL = 5  # The same if it is a cell or caption, like ``<td>``
_END_TAG = 6  # One like ``</b>`` without a start tag


class _Place:
    """Where tokens can be added: before the one at an index.

    If the offset is not zero, they are added after so many characters of its text.
    """

    __slots__ = ("index", "offset", "tokens")

    def __init__(self, index, offset=0):
        self.index = index
        self.offset = offset
        self.tokens = []


class _Event:
    """Something that happens on a line."""

    __slots__ = (
        "after",
        "before",
        "depth",
        "end",
        "kind",
        "mark",
        "number",
        "styles",
        "text",
    )

    def __init__(self, kind, number, depth, before, after, mark=None):
        self.kind = kind
        self.number = number
        self.depth = depth
        self.before = before  # The place before it
        self.after = after  # The place after it
        self.mark = mark  # For an end tag, this is the token with its name
        self.text = 0  # How many ticks are text
        self.styles = ()  # What the others start or end
        self.end = inf  # For the start of a tag, the number of its end on this line


class _Style:
    """Italics or bold, from the ticks that start it to those that end it."""

    __slots__ = ("end", "is_split", "name", "start")

    def __init__(self, name, start):
        self.name = name
        self.start = start  # The number of the event that starts it
        self.end = inf  # The number of its end, if that is not the end of the line
        self.is_split = False  # Whether the current part has no start in the text


class _Line:
    """A line, starting with the first mark on it.

    A template parameter, a table cell, the text of a wikilink, or the contents of a
    ``<ref>`` have lines of their own. The contents of other tags and the title of an
    external link do not: they are a part of the line that the tag or link is on.
    """

    __slots__ = ("deepest", "deepest_before", "events", "is_whole", "opened")

    def __init__(self, depth, is_whole=False):
        self.is_whole = is_whole
        self.events = []
        self.opened = []  # Those that start a tag or link whose end is not read yet
        self.deepest = depth  # How deep anything on this line is nested
        self.deepest_before = depth  # The same for the lines before it


class _StyleReader:
    """Replaces the marks in a list of tokens."""

    # How the depth changes at these tokens. The Tokenizer cannot tell how deep a mark
    # is nested, because it does not know yet where HTML tags end
    _DEPTH_CHANGES: ClassVar[dict[type, int]] = {
        tokens.TemplateOpen: 1,
        tokens.TemplateClose: -1,
        tokens.ArgumentOpen: 1,
        tokens.ArgumentClose: -1,
        tokens.WikilinkOpen: 1,
        tokens.WikilinkClose: -1,
        tokens.ExternalLinkOpen: 1,
        tokens.ExternalLinkClose: -1,
        tokens.HeadingStart: 1,
        tokens.HeadingEnd: -1,
        tokens.CommentStart: 1,
        tokens.CommentEnd: -1,
        tokens.TagOpenOpen: 1,
        tokens.TagCloseSelfclose: -1,
        tokens.TagOpenClose: -1,
    }

    def __init__(self, source, max_depth):
        self._source = source
        self._max_depth = max_depth
        self._places = []  # Where tokens can be added, in the order of the source
        self._depth = 0
        self._lines = []  # The current line, after those that it is nested in
        self._starts = []  # An index and a place for each start tag that is read

    def read(self):
        """Return the list of tokens with tags instead of ticks."""
        end = 0
        for index, token in enumerate(self._source):
            if index < end:
                continue
            if type(token) is Mark:
                end = self._read_from(index, token)
            else:
                self._depth += self._DEPTH_CHANGES.get(type(token), 0)
        return self._write()

    def _read_from(self, index, mark):
        """Read a line from the first mark on it, and return the index after its end."""
        self._lines.append(_Line(self._depth, mark.is_whole))
        source, handlers = self._source, self._HANDLERS
        while index < len(source):
            token = source[index]
            handler = handlers.get(type(token))
            # This is where to go on, if that is not the next token
            following = handler and handler(self, token, index)
            index = following or index + 1
            if not self._lines:
                return index
        self._leave_lines(index)
        return index

    def _add_place(self, index, offset=0):
        """Return a new place for tokens."""
        place = _Place(index, offset)
        self._places.append(place)
        return place

    def _note(self, kind, before, after, mark=None):
        """Note that something happens on the current line between two places."""
        events = self._lines[-1].events
        event = _Event(kind, len(events), self._depth, before, after, mark)
        events.append(event)
        return event

    def _note_open(self, before, after):
        """Note that a tag or link starts on the current line."""
        line = self._lines[-1]
        line.opened.append(self._note(_OPEN, before, after))
        self._go_deeper()

    def _note_close(self, index, following, kind=_CLOSE):
        """Note that a tag or link ends, and return the index of what follows it."""
        line = self._lines[-1]
        close = self._note(kind, self._add_place(index), self._add_place(following))
        if line.opened:  # Otherwise, it started on another line
            line.opened.pop().end = close.number
        self._depth -= 1
        return following

    def _go_deeper(self):
        """Go on with something that is nested in the current line."""
        self._depth += 1
        line = self._lines[-1]
        line.deepest = max(line.deepest, self._depth)

    def _leave_lines(self, index, offset=0):
        """End the current line, and go back to the one it is nested in.

        If there is none, reading ends here, and goes on at the next mark.
        """
        self._end_line(index, offset)
        inner = self._lines.pop()
        if self._lines:
            line = self._lines[-1]
            line.deepest = max(line.deepest, inner.deepest_before)

    def _handle_text(self, token, index):
        """Handle text, which can have the end of the line in it."""
        line = self._lines[-1]
        if line.is_whole:
            return
        offset = token.text.find("\n")
        if offset < 0:
            return
        if len(self._lines) == 1:
            self._leave_lines(index, offset)
        else:
            self._end_line(index, offset)

    def _handle_mark(self, token, index):
        """Handle a mark."""
        kind = {":": _COLON, ";": _TERM}.get(token.text, _TICKS)
        self._note(kind, self._add_place(index), self._add_place(index + 1), token)

    def _handle_open(self, token, index):
        """Handle the start of something that has lines of its own."""
        self._go_deeper()
        self._lines.append(_Line(self._depth))

    def _handle_separator(self, token, index):
        """Handle what separates two parts of a template, argument, wikilink, or tag."""
        if len(self._lines) == 1:
            self._leave_lines(index)
        else:
            self._end_line(index)
            self._lines[-1].is_whole = type(token) is tokens.WikilinkSeparator

    def _handle_close(self, token, index):
        """Handle the end of something that has lines of its own."""
        self._leave_lines(index)
        self._depth -= 1

    def _handle_link_open(self, token, index):
        """Handle the start of an external link. Nothing can be added to its URL."""
        self._note_open(self._add_place(index), None)

    def _handle_link_separator(self, token, index):
        """Handle the start of the title of an external link."""
        self._lines[-1].opened[-1].after = self._add_place(index + 1)

    def _handle_link_close(self, token, index):
        """Handle the end of an external link."""
        self._note_close(index, index + 1)

    def _has_lines(self, index):
        """Return whether a tag has lines of its own. It starts or ends at *index*."""
        if self._source[index].wiki_markup is not None:
            return True  # Only tables, rows, and cells have contents and wiki markup
        # An end tag can have spaces here
        name = get_end_tag_name(self._source[index + 1].text)
        return is_separate(name) or not is_parsable(name)

    def _handle_tag_open_open(self, token, index):
        """Handle the start of a tag. Its name and attributes are not on the line."""
        self._starts.append((index, self._add_place(index)))
        self._handle_open(token, index)

    def _handle_tag_close_open(self, token, index):
        """Handle the end of a start tag."""
        self._handle_close(token, index)
        if not self._lines:
            # The first mark was in a tag in one of its attributes
            self._depth += 1
            return
        start, place = self._starts.pop()
        if self._has_lines(start):
            self._handle_open(token, index)
        else:
            self._note_open(place, self._add_place(index + 1))

    def _handle_tag_close_selfclose(self, token, index):
        """Handle the end of a tag without contents."""
        self._handle_close(token, index)
        if not self._lines:
            return
        start, place = self._starts.pop()
        tag, name = self._source[start], self._source[start + 1]
        if not token.implicit or tag.wiki_markup or not is_paired_html(name.text):
            return
        if not tag.invalid:
            # MediaWiki thinks that this one goes on, so no term ends after it
            self._note(_TERM, place, self._add_place(index + 1))
        elif name.text.lower() in ("b", "i"):
            self._note(_END_TAG, place, self._add_place(index + 1), name)

    def _handle_tag_open_close(self, token, index):
        """Handle an end tag. Its name and one more token follow."""
        if self._has_lines(index):
            self._handle_close(token, index)
            return index + 3
        name = get_end_tag_name(self._source[index + 1].text).lower()
        is_cell = name in ("caption", "td", "th")
        return self._note_close(index, index + 3, _CLOSE_CELL if is_cell else _CLOSE)

    _HANDLERS: ClassVar[dict[type, Callable]] = {
        tokens.Text: _handle_text,
        Mark: _handle_mark,
        tokens.TemplateOpen: _handle_open,
        tokens.TemplateParamSeparator: _handle_separator,
        tokens.TemplateParamEquals: _handle_separator,
        tokens.TemplateClose: _handle_close,
        tokens.ArgumentOpen: _handle_open,
        tokens.ArgumentSeparator: _handle_separator,
        tokens.ArgumentClose: _handle_close,
        tokens.WikilinkOpen: _handle_open,
        tokens.WikilinkSeparator: _handle_separator,
        tokens.WikilinkClose: _handle_close,
        tokens.ExternalLinkOpen: _handle_link_open,
        tokens.ExternalLinkSeparator: _handle_link_separator,
        tokens.ExternalLinkClose: _handle_link_close,
        tokens.HeadingStart: _handle_open,
        tokens.HeadingEnd: _handle_close,
        tokens.CommentStart: _handle_open,
        tokens.CommentEnd: _handle_close,
        tokens.TagOpenOpen: _handle_tag_open_open,
        tokens.TagAttrStart: _handle_separator,
        tokens.TagAttrEquals: _handle_separator,
        tokens.TagCloseOpen: _handle_tag_close_open,
        tokens.TagCloseSelfclose: _handle_tag_close_selfclose,
        tokens.TagOpenClose: _handle_tag_open_close,
    }

    def _end_line(self, index, offset=0):
        """Decide what the marks on the current line are, and start the next line."""
        line = self._lines[-1]
        if line.events:
            line.deepest += self._find_styles(line)
            _LineWriter(line.events).write(self._add_place(index, offset))
            line.events, line.opened = [], []
        line.deepest_before = max(line.deepest_before, line.deepest)
        line.deepest = self._depth

    def _find_styles(self, line):
        """Find out what the ticks on a line start and end.

        Return how much of this is open at the same time.
        """
        events = [event for event in line.events if event.kind == _TICKS]
        if line.deepest + 2 >= self._max_depth:
            for event in events:
                event.text = len(event.mark.text)  # Anything else would be too deep
            return 0
        most, opened = 0, {}
        sizes = self._get_sizes(events)
        for event, size, next_size in zip(events, sizes, [*sizes[1:], 0]):
            event.text = len(event.mark.text) - size
            event.styles = []
            for name in self._get_names(size, list(opened), next_size):
                if style := opened.pop(name, None):
                    style.end = event.number
                else:
                    style = opened[name] = _Style(name, event.number)
                    most = max(most, len(opened))
                event.styles.append(style)
        return most

    def _get_sizes(self, events):
        """Return how many of the ticks at each of these events are markup.

        This is two for italics, three for bold, or five for both. Others are text.
        """
        counts = [len(event.mark.text) for event in events]
        sizes = [3 if count == 4 else min(count, 5) for count in counts]
        bold = sum(size in (3, 5) for size in sizes)
        italics = sum(size in (2, 5) for size in sizes)
        if bold % 2 and italics % 2:
            # One of those for bold is meant to be an apostrophe and italics
            ranks = [
                self._rank_apostrophe(event.before.index, count - 3) if size == 3 else 0
                for event, count, size in zip(events, counts, sizes)
            ]
            best = max(ranks)
            if best:
                sizes[ranks.index(best)] = 2
        return sizes

    def _rank_apostrophe(self, index, count):
        """Return how likely it is that the first of three ticks is an apostrophe.

        It is most likely after a word with a single letter, like ``l'''amour''``, and
        least likely after a space. There are *count* other ticks in front of it.
        """
        before = "'" * count
        while len(before) < 2 and index > 0:
            index -= 1
            token = self._source[index]
            if type(token) is tokens.Text:
                before = token.text[-2:] + before
            elif type(token) is tokens.CommentEnd:
                while type(self._source[index]) is not tokens.CommentStart:
                    index -= 1
            else:
                if type(token) is tokens.ExternalLinkSeparator:
                    before = ("" if token.suppress_space else " ") + before
                break
        if before[-1:] == " ":
            return 1
        if before[-1:] == "\n" and not self._lines[-1].is_whole:
            return 2  # The ticks are at the start of the line
        # MediaWiki looks at bytes, so a letter that is not ASCII is no single one
        return 3 if before[-2:-1] == " " and before[-1] < "\x80" else 2

    @staticmethod
    def _get_names(size, names, next_size):
        """Return what so many ticks start or end, in this order.

        *names* are those that are open, and *next_size* is that of the next ticks.
        """
        if size == 5:
            if not names:
                # What ends first is inside of the other one
                return ["i", "b"] if next_size in (3, 5) else ["b", "i"]
            if len(names) == 2:
                return names[::-1]
            return ["i", "b"] if names == ["i"] else ["b", "i"]
        return {2: ["i"], 3: ["b"]}.get(size, [])

    def _write(self):
        """Return the source with everything that was added, and without the marks."""
        source, result = self._source, []
        start = 0  # Where the source goes on
        new = []  # The end of the result, whose text can still get longer

        def copy_until(end):
            """Go on with the tokens of the source before *end*."""
            if end - start < 2:
                new.extend(source[start:end])
                return
            # Only the first and the last one can have other text next to them
            result.extend(_join_text([*new, source[start]]))
            result.extend(source[start + 1 : end - 1])
            new[:] = [source[end - 1]]

        for place in self._places:
            index, offset = place.index, place.offset
            is_mark = index < len(source) and type(source[index]) is Mark
            if not place.tokens and not is_mark:
                continue
            copy_until(index)
            start = index
            if offset:
                text = source[index].text
                new += [tokens.Text(text=text[:offset]), *place.tokens]
                new.append(tokens.Text(text=text[offset:]))
                start += 1
            else:
                new += place.tokens
                start += is_mark
        copy_until(len(source))
        return result + _join_text(new)


class _LineWriter:
    """Writes the tags on a line at the places of its events.

    The tags and links that are there already stay whole. If italics or bold end in one
    of them, or in each other, they are split.
    """

    _MARKUP: ClassVar[dict[str, str]] = {"i": "''", "b": "'''"}

    def __init__(self, events):
        self._events = events
        self._nodes = []  # What is open: styles, and events that start tags or links
        self._styles = []  # The styles that have not reached their end
        self._terms = 0  # How many terms can still end at a colon
        self._term_depth = 0
        self._place = None  # Where to go on after the last event

    def write(self, end):
        """Write all of them. The line ends at the place *end*."""
        for event in self._events:
            self._go_on(event.before)
            self._place = event.after
            self._HANDLERS[event.kind](self, event)
        self._go_on(end)
        self._split(end, self._get_level())

    def _go_on(self, place):
        """Go on with what is between the last event and a place, if anything."""
        last = self._place
        if last and (last.index < place.index or place.offset):
            self._start_again(last)

    def _start_again(self, place, end=0):
        """Start what was split again, if it ends after the event with this number."""
        for style in self._styles:
            if style.end > end and style not in self._nodes:
                style.is_split = True
                self._write_start(place, style)

    def _split(self, place, level):
        """End all styles from this level on. They go on later, or end with the line."""
        while len(self._nodes) > level:
            self._write_end(place, tokens.TagOpenClose(wiki_markup=""))

    def _get_level(self):
        """Return how much is open up to the last tag or link."""
        level = len(self._nodes)
        while level and isinstance(self._nodes[level - 1], _Style):
            level -= 1
        return level

    def _write_start(self, place, style):
        """Write the start of italics or bold. It has ticks only the first time."""
        start = tokens.TagOpenOpen(wiki_markup=self._MARKUP[style.name])
        if style.is_split:
            start.continued = True
        place.tokens += [start, tokens.Text(text=style.name), tokens.TagCloseOpen()]
        self._nodes.append(style)

    def _write_end(self, place, token):
        """Write the end of the last style that is open, starting with a token."""
        style = self._nodes.pop()
        place.tokens += [token, tokens.Text(text=style.name), tokens.TagCloseClose()]

    def _write_text(self, place, text):
        """Write text, which is in italics or bold if they are open."""
        self._start_again(place)
        place.tokens.append(tokens.Text(text=text))

    def _handle_ticks(self, event):
        """Handle ticks. The first ones can be text."""
        place = event.before
        if event.text:
            self._write_text(place, "'" * event.text)
        for style in event.styles:
            if style.end != event.number:
                self._start_again(place)
                self._write_start(place, style)
                self._styles.append(style)
                continue
            if style not in self._nodes:
                # Nothing is left of it, but the ticks have to be in an empty tag
                style.is_split = True
                self._write_start(place, style)
            self._split(place, self._nodes.index(style) + 1)
            self._write_end(place, tokens.TagOpenClose())
            if style in self._styles:
                self._styles.remove(style)

    def _handle_colon(self, event):
        """Handle a colon, which can end a term."""
        place = event.before
        if self._styles or not self._terms or event.depth != self._term_depth:
            self._write_text(place, ":")
            return
        self._terms -= 1
        place.tokens += [
            tokens.TagOpenOpen(wiki_markup=":"),
            tokens.Text(text="dd"),
            tokens.TagCloseSelfclose(),
        ]

    def _handle_term(self, event):
        """Handle the start of terms, or something that no term can end after."""
        self._terms = event.mark.terms if event.mark else 0
        self._term_depth = event.depth

    def _handle_open(self, event):
        """Handle the start of a tag or link. What ends in it cannot be around it."""
        for level, node in enumerate(self._nodes):
            if isinstance(node, _Style) and node.end <= event.end:
                self._split(event.before, level)
                break
        self._start_again(event.before, event.end)
        self._nodes.append(event)

    def _handle_close(self, event):
        """Handle the end of a tag or link, which can be one from another line."""
        self._split(event.before, self._get_level())
        if self._nodes:
            return self._nodes.pop()
        return None

    def _handle_close_cell(self, event):
        """Handle the end of a cell. What started in it does not go on after that."""
        cell = self._handle_close(event)
        start = cell.number if cell else -1
        self._styles = [style for style in self._styles if style.start < start]

    def _handle_end_tag(self, event):
        """Handle an end tag without a start tag. It can end what ticks started."""
        around = self._nodes[: self._get_level()]
        for style in self._styles:
            if style.name == event.mark.text.lower() and style not in around:
                if style in self._nodes:
                    self._split(event.before, self._nodes.index(style))
                self._styles.remove(style)
                break

    _HANDLERS: ClassVar[dict[int, Callable]] = {
        _TICKS: _handle_ticks,
        _COLON: _handle_colon,
        _TERM: _handle_term,
        _OPEN: _handle_open,
        _CLOSE: _handle_close,
        _CLOSE_CELL: _handle_close_cell,
        _END_TAG: _handle_end_tag,
    }


def _join_text(source):
    """Return a list of tokens, with one token for all text next to each other."""
    result = []
    for kind, group in groupby(source, type):
        if kind is tokens.Text:
            text = "".join([token.text for token in group])
            result.append(tokens.Text(text=text))
        else:
            result += group
    return result


def read_styles(source, max_depth):
    """Return a list of tokens with tags for italics and bold instead of the marks.

    Nothing gets nested more than *max_depth* deep by this. Rather, the ticks are text.
    """
    return _StyleReader(source, max_depth).read()
