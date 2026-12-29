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

MediaWiki writes HTML, where italics and bold can overlap, and start or end inside of a
tag or link that goes on. They cannot do that in a tree, so they end earlier or later.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import groupby
from typing import ClassVar

from ..definitions import is_parsable, is_separate
from . import tokens

__all__ = ["Mark", "read_styles"]


class Mark(tokens.Token):
    """Something whose meaning depends on the rest of its line.

    *text* is two or more ticks in a row, or a colon after a ``;`` like in ``;foo:bar``.
    The first of these colons ends the term, but one in italics or bold is text.

    *is_whole* is true in the text of a wikilink, which is read as one line even if
    there are line ends in it.
    """


# What can happen on a line:
_TICKS = 0
_COLON = 1  # One that is a mark
_TERM = 2  # The ``;`` before it
_OPEN = 3  # The start of a tag or link that is a part of the line
_CLOSE = 4  # Its end, while the depth is still that of its contents
_CLOSED = 5  # What comes after it


class _Line:
    """A line, starting with the first mark on it.

    A template parameter, a table cell, the text of a wikilink, or the contents of a
    ``<ref>`` have lines of their own. The contents of other tags and the title of an
    external link do not: they are a part of the line that the tag or link is on.
    """

    __slots__ = ("deepest", "deepest_before", "events", "is_whole")

    def __init__(self, depth, is_whole=False):
        self.is_whole = is_whole
        self.events = []  # Each with its depth, a place for new tokens, and an index
        self.deepest = depth  # How deep anything on this line is nested
        self.deepest_before = depth  # The same for the lines before it


class _Style:
    """Italics or bold whose end is not known yet."""

    __slots__ = ("depth", "is_over", "name")

    def __init__(self, name, depth):
        self.name = name
        self.depth = depth
        self.is_over = False  # Whether the end was in a tag or link inside of it


class _StyleReader:
    """Replaces the marks in a list of tokens."""

    _MARKUP: ClassVar[dict[str, str]] = {"i": "''", "b": "'''"}

    # How the depth changes at these tokens. The Tokenizer cannot tell how deep a mark
    # is nested, because a tag like <li> has contents only if there is an end tag later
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
        """Return a list for tokens that are added before the one at *index*.

        If *offset* is not zero, they are added after so many characters of its text.
        """
        place = []
        self._places.append((index, offset, place))
        return place

    def _note(self, event, place=None, index=None):
        """Note that something happens on the current line."""
        self._lines[-1].events.append((event, self._depth, place, index))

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
        if not line.events or line.is_whole:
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
        event = _COLON if token.text == ":" else _TICKS
        self._note(event, self._add_place(index), index)

    def _handle_open(self, token, index):
        """Handle the start of something that has lines of its own."""
        self._go_deeper()
        self._lines.append(_Line(self._depth))

    def _handle_separator(self, token, index):
        """Handle what separates two parts of a template, argument, or wikilink."""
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
        """Handle the start of an external link."""
        self._note(_OPEN, self._add_place(index))
        self._go_deeper()

    def _handle_link_close(self, token, index):
        """Handle the end of an external link."""
        self._leave(index, index + 1)

    def _leave(self, index, following):
        """Go on after a tag or link on this line, whose end starts at *index*."""
        self._note(_CLOSE, self._add_place(index))
        self._depth -= 1
        self._note(_CLOSED, self._add_place(following))
        return following

    def _has_lines(self, index):
        """Return whether a tag has lines of its own. It starts or ends at *index*."""
        markup = self._source[index].wiki_markup
        if markup is not None:
            # Only tables, rows, and cells have. The last two have no markup at the end
            return markup == "" or markup[0] in "{|!"
        name = self._source[index + 1].text.rstrip()  # An end tag can have spaces here
        return is_separate(name) or not is_parsable(name)

    def _handle_tag_open_open(self, token, index):
        """Handle the start of a tag. Its name and attributes are not on the line."""
        if token.wiki_markup == ";":
            self._note(_TERM)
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
            self._note(_OPEN, place)
            self._go_deeper()

    def _handle_tag_close_selfclose(self, token, index):
        """Handle the end of a tag without contents."""
        self._handle_close(token, index)
        if self._lines:
            self._starts.pop()

    def _handle_tag_open_close(self, token, index):
        """Handle an end tag. Its name and one more token follow."""
        if self._has_lines(index):
            self._handle_close(token, index)
            return index + 3
        return self._leave(index, index + 3)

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
        tokens.ExternalLinkClose: _handle_link_close,
        tokens.HeadingStart: _handle_open,
        tokens.HeadingEnd: _handle_close,
        tokens.CommentStart: _handle_open,
        tokens.CommentEnd: _handle_close,
        tokens.TagOpenOpen: _handle_tag_open_open,
        tokens.TagCloseOpen: _handle_tag_close_open,
        tokens.TagCloseSelfclose: _handle_tag_close_selfclose,
        tokens.TagOpenClose: _handle_tag_open_close,
    }

    def _end_line(self, index, offset=0):
        """Decide what the marks on the current line are, and start the next line."""
        line = self._lines[-1]
        if line.events:
            place = self._add_place(index, offset)
            line.deepest += self._read_line(line, place)
            line.events = []
        line.deepest_before = max(line.deepest_before, line.deepest)
        line.deepest = self._depth

    def _get_ticks(self, line):
        """Return a pair of numbers for all ticks on a line.

        The first says how many of them are text, and the second how many are markup:
        two for italics, three for bold, five for both, or none.
        """
        events = [event for event in line.events if event[0] == _TICKS]
        if not events:
            return []
        depths = [depth for _, depth, _, _ in events]
        indexes = [index for _, _, _, index in events]
        counts = [len(self._source[index].text) for index in indexes]
        if line.deepest + 2 * (max(depths) - min(depths) + 1) >= self._max_depth:
            # There can be one of each at any of these depths, which would be too deep
            return [(count, 0) for count in counts]

        ticks = []
        for count in counts:
            size = 3 if count == 4 else min(count, 5)
            ticks.append((count - size, size))
        bold = sum(size in (3, 5) for _, size in ticks)
        italics = sum(size in (2, 5) for _, size in ticks)
        if bold % 2 and italics % 2:
            # One of those for bold is meant to be an apostrophe and italics
            ranks = [
                self._rank_apostrophe(index, text) if size == 3 else 0
                for index, (text, size) in zip(indexes, ticks)
            ]
            best = max(ranks)
            if best:
                chosen = ranks.index(best)
                ticks[chosen] = (ticks[chosen][0] + 1, 2)
        return ticks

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

    def _read_line(self, line, end):
        """Write the tags of a line, and return how deep they are nested in each other.

        *end* is the place at its end.
        """
        ticks = iter(self._get_ticks(line))
        text, size = next(ticks, (0, 0))
        styles = []  # The tags that are open here
        names = []  # What is open here in MediaWiki
        places = {}  # For each depth, the one before the last tag or link there
        is_term = True  # Whether a colon can end a term
        most = 0
        for event, depth, place, _ in line.events:
            if event == _TICKS:
                if text:
                    place.append(tokens.Text(text="'" * text))
                current, (text, size) = size, next(ticks, (0, 0))
                for name in self._get_names(current, names, size):
                    if name in names:
                        names.remove(name)
                        self._close_style(place, styles, name, depth)
                    else:
                        names.append(name)
                        styles.append(_Style(name, depth))
                        self._write_start(place, name)
                        most = max(most, len(styles))
            elif event == _COLON:
                if names or not is_term:
                    place.append(tokens.Text(text=":"))
                else:
                    is_term = False
                    place.append(tokens.TagOpenOpen(wiki_markup=":"))
                    place.append(tokens.Text(text="dd"))
                    place.append(tokens.TagCloseSelfclose())
            elif event == _TERM:
                is_term = True
            elif event == _OPEN:
                places[depth] = place
            elif event == _CLOSE:
                while styles and styles[-1].depth == depth:
                    self._write_end(place, styles.pop().name, is_hidden=True)
            elif event == _CLOSED:
                while any(style.is_over and style.depth == depth for style in styles):
                    self._write_end(place, styles.pop().name, is_hidden=True)
        while styles:
            style = styles.pop()
            # If the line ends in a tag, its next line must not be in the italics too
            place = end if style.depth == self._depth else places[style.depth]
            self._write_end(place, style.name, is_hidden=True)
        return most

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

    def _close_style(self, place, styles, name, depth):
        """Write the end of italics or bold at ticks."""
        if any(style.name == name and style.depth == depth for style in styles):
            while styles[-1].name != name:
                # This one goes on in HTML, but it cannot do that in a tree
                self._write_end(place, styles.pop().name, is_hidden=True)
            self._write_end(place, styles.pop().name)
            return
        # They started outside of the tag or link that the ticks are in, or in one that
        # is over. An empty tag has these ticks, because they are no text
        self._write_start(place, name)
        self._write_end(place, name, is_hidden=True)
        for style in reversed(styles):
            if style.name == name:
                style.is_over = True
                break

    def _write_start(self, place, name):
        """Write the start of italics or bold."""
        place.append(tokens.TagOpenOpen(wiki_markup=self._MARKUP[name]))
        place.append(tokens.Text(text=name))
        place.append(tokens.TagCloseOpen())

    @staticmethod
    def _write_end(place, name, is_hidden=False):
        """Write the end of italics or bold, which is hidden if it has no ticks."""
        place.append(
            tokens.TagOpenClose(wiki_markup="") if is_hidden else tokens.TagOpenClose()
        )
        place.append(tokens.Text(text=name))
        place.append(tokens.TagCloseClose())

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

        for index, offset, place in self._places:
            if not place:
                continue
            copy_until(index)
            start = index
            if offset:
                text = source[index].text
                new += [tokens.Text(text=text[:offset]), *place]
                new.append(tokens.Text(text=text[offset:]))
                start += 1
            else:
                new += place
                if index < len(source) and type(source[index]) is Mark:
                    start += 1
        copy_until(len(source))
        return result + _join_text(new)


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
