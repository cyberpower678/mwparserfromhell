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

import html.entities
import math
import re
import string
from enum import Enum, IntEnum
from typing import ClassVar, Literal, overload

from ..definitions import (
    get_end_tag_name,
    get_html_tag,
    is_inclusion,
    is_paired_html,
    is_parsable,
    is_parser_function,
    is_scheme,
    is_separate,
    is_single,
    is_single_only,
    is_space,
)
from . import contexts, styles, tags, tokens
from .errors import ParserError

__all__ = ["Tokenizer"]


class BadRoute(Exception):
    """Raised internally when the current tokenization route is invalid."""

    def __init__(self):
        super().__init__()
        self.at_end = False  # Whether the text ended before a template did


class _TagOpenData:
    """Stores data about an HTML open tag, like ``<ref name="foo">``."""

    CX_NAME = 1 << 0
    CX_ATTR_READY = 1 << 1
    CX_ATTR_NAME = 1 << 2
    CX_ATTR_VALUE = 1 << 3
    CX_QUOTED = 1 << 4
    CX_NOTE_SPACE = 1 << 5
    CX_NOTE_EQUALS = 1 << 6
    CX_NOTE_QUOTE = 1 << 7

    def __init__(self):
        self.context = self.CX_NAME
        self.padding_buffer = {"first": "", "before_eq": "", "after_eq": ""}
        self.quoter = None
        self.reset = 0


class _TokenList(list):
    """The tokens of a stack, and how deep others are nested in them."""

    __slots__ = ("deepest",)


class Sentinel(Enum):
    START = 0
    END = 1


START = Sentinel.START
END = Sentinel.END


class LinePosition(IntEnum):
    """What is before something on its line, except for comments.

    It decides what can start there: a table after colons, its rows and cells after
    spaces, and also a list, a heading, or a horizontal rule after nothing at all.
    """

    OTHER = 0
    COLONS = 1
    SPACES = 2
    NOTHING = 3


class Tokenizer:
    """Creates a list of tokens from a string of wikicode."""

    USES_C = False
    MARKERS: ClassVar[list[str | Sentinel]] = [
        "{",
        "}",
        "[",
        "]",
        "<",
        ">",
        "|",
        "=",
        "&",
        "'",
        '"',
        "#",
        "*",
        ";",
        ":",
        "/",
        "-",
        "!",
        "\n",
        START,
        END,
    ]
    URISCHEME = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+.-"
    MAX_DEPTH = 100
    regex = re.compile(r"([{}\[\]<>|=&'#*;:/\\\"\-!\n])", flags=re.IGNORECASE)
    # Spaces of any width end a URL (this leaves out "\n", which is always alone):
    uri_space = re.compile(r"[\t\v\f\r \xa0\u1680\u2000-\u200a\u202f\u205f\u3000]")
    # So do these entities, but in brackets only the first two of them:
    uri_entity = re.compile(
        r"&(?:([lg]t)|nbsp|#x0*(?:3[CEce]|[Aa]0)|#0*(?:6[02]|160));"
    )
    tag_splitter = re.compile(r"([\s\"\'\\]+)", flags=re.ASCII)
    spaces = re.compile(r"[ \t\r\f\v]+")

    def __init__(self):
        self._text: list[str] = []
        self._head: int = 0
        self._end: int = 0
        self._end_tags: dict[str, tuple[int, int]] = {}
        self._comment_end = -1
        self._comment_position = LinePosition.OTHER
        self._stacks = []
        self._global = 0
        self._depth = 0
        self._bad_routes = set()
        self._skip_style_tags = False
        self._has_html_tags = False

    @property
    def _stack(self):
        """The current token stack."""
        return self._stacks[-1][0]

    @property
    def _context(self):
        """The current token context."""
        return self._stacks[-1][1]

    @_context.setter
    def _context(self, value):
        self._stacks[-1][1] = value

    @property
    def _open_braces(self):
        """How many ``{{`` in the current parameter are text and not closed yet.

        They belong to the next ``}}``, and nothing before that can end the parameter.
        """
        return self._stacks[-1][4]

    @_open_braces.setter
    def _open_braces(self, value):
        self._stacks[-1][4] = value

    @property
    def _textbuffer(self):
        """The current textbuffer."""
        return self._stacks[-1][2]

    @_textbuffer.setter
    def _textbuffer(self, value):
        self._stacks[-1][2] = value

    @property
    def _last_html_tag(self):
        """The name of the last start tag of HTML in the current stack.

        It is empty if an end tag follows, and None if there are none of both.
        """
        return self._stacks[-1][5]

    @_last_html_tag.setter
    def _last_html_tag(self, value):
        self._stacks[-1][5] = value

    @property
    def _stack_ident(self):
        """An identifier for the current stack.

        This is based on the starting head position and context. Stacks with
        the same identifier are always parsed in the same way. This can be used
        to cache intermediate parsing info.
        """
        return self._stacks[-1][3]

    def _push(self, context=0, check=True):
        """Add a new token stack, context, and textbuffer to the list.

        If *check* is ``True``, fail if this route is known to be bad.
        """
        new_ident = (self._head, context)
        if check and new_ident in self._bad_routes:
            raise BadRoute()

        stack = _TokenList()
        stack.deepest = 0
        self._stacks.append([stack, context, [], new_ident, 0, None])
        self._depth += 1

    def _push_textbuffer(self):
        """Push the textbuffer onto the stack as a Text node and clear it."""
        if self._textbuffer:
            self._stack.append(tokens.Text(text="".join(self._textbuffer)))
            self._textbuffer = []

    def _pop(self, keep_context=False):
        """Pop the current stack/context/textbuffer, returning the stack.

        If *keep_context* is ``True``, then we will replace the underlying
        stack's context with the current stack's.
        """
        self._push_textbuffer()
        self._depth -= 1
        if keep_context:
            context = self._context
            stack = self._stacks.pop()[0]
            self._context = context
            return stack
        return self._stacks.pop()[0]

    def _can_recurse(self):
        """Return whether or not our max recursion depth has been exceeded."""
        return self._depth < self.MAX_DEPTH

    def _memoize_bad_route(self):
        """Remember that the current route (head + context at push) is invalid.

        This will be noticed when calling _push with the same head and context,
        and the route will be failed immediately.
        """
        self._bad_routes.add(self._stack_ident)

    def _fail_route(self):
        """Fail the current tokenization route.

        Discards the current stack/context/textbuffer and raises
        :exc:`.BadRoute`.
        """
        self._memoize_bad_route()
        self._pop()
        raise BadRoute()

    def _emit(self, token):
        """Write a token to the end of the current token stack."""
        self._push_textbuffer()
        self._stack.append(token)

    def _emit_first(self, token):
        """Write a token to the beginning of the current token stack."""
        self._push_textbuffer()
        self._stack.insert(0, token)

    def _emit_text(self, text):
        """Write text to the current textbuffer."""
        self._textbuffer.append(text)

    def _emit_all(self, tokenlist):
        """Write a series of tokens to the current stack at once."""
        stack = self._stack
        if tokenlist:
            stack.deepest = max(stack.deepest, tokenlist.deepest + 1)
            if isinstance(tokenlist[0], tokens.Text):
                self._emit_text(tokenlist.pop(0).text)
        self._push_textbuffer()
        stack.extend(tokenlist)

    def _emit_text_then_stack(self, text):
        """Pop the current stack, write *text*, and then write the stack."""
        stack = self._pop()
        self._emit_text(text)
        if stack:
            self._emit_all(stack)
        self._head -= 1

    @overload
    def _read(
        self, *, strict: Literal[False] = False
    ) -> str | Literal[Sentinel.END]: ...

    @overload
    def _read(self, *, strict: Literal[True]) -> str: ...

    @overload
    def _read(
        self, delta: int = 0, *, strict: Literal[False] = False
    ) -> str | Literal[Sentinel.START, Sentinel.END]: ...

    @overload
    def _read(
        self, delta: int = 0, *, strict: Literal[True]
    ) -> str | Literal[Sentinel.START]: ...

    def _read(
        self, delta: int = 0, *, strict: bool = False
    ) -> str | Literal[Sentinel.START, Sentinel.END]:
        """Read the value at a relative point in the wikicode.

        The value is read from :attr:`self._head <_head>` plus the value of
        *delta* (which can be negative). If *strict* is ``True``, the route
        will be failed (with :meth:`_fail_route`) if we try to read from past
        the end of the string; otherwise, ``END`` is returned. If we try to
        read from before the start of the string, ``START`` is returned.
        """
        index = self._head + delta
        if index < 0:
            return START
        if index < self._end:
            return self._text[index]
        if strict:
            self._fail_route()
        return END

    def _is_line_start(self):
        """Return whether nothing but comments is before the head on its line."""
        return self._read(-1) in ("\n", START) or (
            self._head == self._comment_end
            and self._comment_position == LinePosition.NOTHING
        )

    def _get_line_position(self):
        """Return what is before the head on its line, except for comments."""
        position = LinePosition.NOTHING
        index = self._head
        for can_skip, skipped in (
            (is_space, LinePosition.SPACES),
            (":".__eq__, LinePosition.COLONS),
            (is_space, LinePosition.COLONS),
        ):
            while index not in (0, self._comment_end):
                last = self._text[index - 1]
                if last == "\n" or not can_skip(last):
                    break
                index -= 1
                position = skipped
        if index == self._comment_end:
            return min(position, self._comment_position)
        if index == 0 or self._text[index - 1] == "\n":
            return position
        return LinePosition.OTHER

    def _parse_template(self, has_content):
        """Parse a template at the head of the wikicode string."""
        reset = self._head
        context = contexts.TEMPLATE_NAME
        if has_content:
            context |= contexts.HAS_TEMPLATE
        function = self._read_function_name()
        try:
            if function:
                # What follows is not the name of a page, but an argument like others:
                self._push(contexts.TEMPLATE_PARAM_VALUE)
                self._textbuffer = function
                self._head += len(function)
                template = self._parse(push=False)
            else:
                template = self._parse(context)
        except BadRoute as route:
            route.at_end = self._read() is END
            self._head = reset
            raise
        self._emit_first(tokens.TemplateOpen())
        self._emit_all(template)
        self._emit(tokens.TemplateClose())

    def _read_function_name(self):
        """Return the name of a parser function at the head, and the colon after it.

        This is a list of its parts. It is empty if there is no function whose first
        argument can be any text. ``subst:`` or ``safesubst:`` can be in front.
        """
        parts, start = [], 0
        ends = ("{", "}", "[", "]", "<", ">", "|", END)
        while (this := self._read(len(parts))) not in ends:
            parts.append(this)
            if this == ":":
                name = "".join(parts[start:-1]).lstrip(string.whitespace)
                # Every wiki has other ones with a "#", so any name will do there:
                if name.startswith("#") or is_parser_function(name):
                    return parts
                if start or name.lower() not in ("subst", "safesubst"):
                    break
                start = len(parts)
        return []

    def _parse_argument(self):
        """Parse an argument at the head of the wikicode string."""
        reset = self._head
        try:
            argument = self._parse(contexts.ARGUMENT_NAME)
        except BadRoute:
            self._head = reset
            raise
        self._emit_first(tokens.ArgumentOpen())
        self._emit_all(argument)
        self._emit(tokens.ArgumentClose())

    def _parse_template_or_argument(self):
        """Parse a template or argument at the head of the wikicode string."""
        self._head += 2
        braces = 2
        while self._read() == "{":
            self._head += 1
            braces += 1
        has_content = False
        self._push()

        while braces:
            if braces == 1:
                return self._emit_text_then_stack("{")
            nested = self._stack.deepest
            if nested > 10 and self._depth + nested > self.MAX_DEPTH:
                # With one more around them, those inside of it would be too deep. Do
                # not try it where there is room either, which could happen often. A
                # real page has no more than a few, and they do no harm at any depth
                for context in (
                    contexts.ARGUMENT_NAME,
                    contexts.TEMPLATE_NAME | contexts.HAS_TEMPLATE,
                ):
                    self._bad_routes.add((self._head, context))
                return self._handle_no_template(braces, False)
            try:
                braces -= self._parse_inner_braces(braces, has_content)
            except BadRoute as route:
                return self._handle_no_template(braces, route.at_end)
            stack = self._stack
            stack.deepest = max(stack.deepest, nested + 1)
            if braces:
                has_content = True
                self._head += 1

        self._emit_all(self._pop())
        # The braces were not text, which is what these are about
        self._context &= ~(contexts.FAIL_NEXT | contexts.FAIL_ON_LBRACE)

    def _parse_inner_braces(self, braces, has_content):
        """Parse the innermost template or argument of several *braces* in a row.

        Return the number of braces that it has.
        """
        if braces > 2:
            try:
                self._parse_argument()
                return 3
            except BadRoute:
                pass
        self._parse_template(has_content)
        return 2

    def _fail_parameter(self):
        """Fail the template or argument that the current parameter is in."""
        if self._context & contexts.DOUBLE:
            self._pop()
        self._fail_route()

    def _handle_no_template(self, braces, at_end):
        """Handle braces that are not the start of a template or an argument.

        In a parameter, they still belong together with the ``}}`` that follow.
        """
        around = self._stacks[-2][1]
        if at_end and around & contexts.TEMPLATE and not around & contexts.EXT_LINK_URI:
            # Without an end for a template in it, a template has no end either:
            self._pop()
            self._head = self._end
            self._fail_parameter()
        self._emit_text_then_stack("{" * braces)
        if around & contexts.PARAMETER:
            # A free link ends before their "}}", so they are open in what it is in:
            stack = self._stacks[-2 if around & contexts.EXT_LINK_URI else -1]
            stack[1] &= ~contexts.FAIL_ON_LBRACE
            stack[4] += braces // 2

    def _handle_template_param(self):
        """Handle a template parameter at the head of the string."""
        if self._open_braces or self._context & contexts.WIKILINK:
            self._emit_text("|")
            return
        if self._context & contexts.TEMPLATE_NAME:
            if not self._context & (contexts.HAS_TEXT | contexts.HAS_TEMPLATE):
                self._fail_route()
            self._context ^= contexts.TEMPLATE_NAME
        elif self._context & contexts.TEMPLATE_PARAM_VALUE:
            self._context ^= contexts.TEMPLATE_PARAM_VALUE
        else:
            self._emit_all(self._pop())
        self._context |= contexts.TEMPLATE_PARAM_KEY
        self._last_html_tag = None
        self._emit(tokens.TemplateParamSeparator())
        self._push(self._context)

    def _handle_template_param_value(self):
        """Handle a template parameter's value at the head of the string."""
        if self._open_braces:
            self._emit_text("=")
            return
        self._emit_all(self._pop())
        self._context ^= contexts.TEMPLATE_PARAM_KEY
        self._context |= contexts.TEMPLATE_PARAM_VALUE
        self._emit(tokens.TemplateParamEquals())

    def _handle_template_end(self):
        """Handle the end of a template at the head of the string."""
        if self._context & contexts.TEMPLATE_NAME:
            if not self._context & (contexts.HAS_TEXT | contexts.HAS_TEMPLATE):
                self._fail_route()
        elif self._context & contexts.TEMPLATE_PARAM_KEY:
            self._emit_all(self._pop())
        self._head += 1
        return self._pop()

    def _handle_argument_separator(self):
        """Handle the separator between an argument's name and default."""
        self._context ^= contexts.ARGUMENT_NAME
        self._context |= contexts.ARGUMENT_DEFAULT
        self._last_html_tag = None
        self._emit(tokens.ArgumentSeparator())

    def _handle_argument_end(self):
        """Handle the end of an argument at the head of the string."""
        self._head += 2
        return self._pop()

    def _parse_wikilink(self):
        """Parse an internal wikilink at the head of the wikicode string."""
        reset = self._head + 1
        self._head += 2
        try:
            # If the wikilink looks like an external link, parse it as such:
            link, _extra = self._really_parse_external_link(True)
        except BadRoute:
            self._head = reset + 1
            # In an attribute of a tag, there are other rules for its title:
            context = contexts.WIKILINK_TITLE | (self._context & contexts.TAG_ATTR)
            try:
                # Otherwise, actually parse it as a wikilink:
                wikilink = self._parse(context)
            except BadRoute:
                self._head = reset + 1
                self._handle_no_wikilink()
            else:
                self._emit(tokens.WikilinkOpen())
                self._emit_all(wikilink)
                self._emit(tokens.WikilinkClose())
        else:
            if self._context & contexts.EXT_LINK_TITLE:
                # In this exceptional case, an external link that looks like a
                # wikilink inside of an external link is parsed as text:
                self._head = reset
                self._emit_text("[[")
                return
            self._emit_text("[")
            self._emit(tokens.ExternalLinkOpen(brackets=True))
            self._emit_all(link)
            self._emit(tokens.ExternalLinkClose())

    def _handle_no_wikilink(self):
        """Handle the ``[[`` before the head, which does not start a wikilink.

        If this is in a parameter and a ``]]`` for it follows there, the title is
        invalid. These two belong together, so nothing between them can end the
        parameter.
        """
        reset = self._head
        content = None
        if self._context & contexts.PARAMETER:
            # No other route is in a link and in a parameter at the same time:
            context = contexts.WIKILINK_TEXT | contexts.TEMPLATE_PARAM_VALUE
            try:
                content = self._parse(context)
            except BadRoute:
                if self._read() is END or (
                    self._context & contexts.WIKILINK and not self._open_braces
                ):
                    # What it is in has no end either:
                    self._fail_parameter()
        self._emit_text("[[")
        if content is None:
            self._head = reset - 1
            return
        last = "]]"
        if content and isinstance(content[-1], tokens.Text):
            # This must become one token with the text that follows:
            last = content.pop().text + last
        if content:
            self._emit_all(content)
        self._emit_text(last)

    def _handle_wikilink_separator(self):
        """Handle the separator between a wikilink's title and its text."""
        self._context ^= contexts.WIKILINK_TITLE
        self._context |= contexts.WIKILINK_TEXT
        self._emit(tokens.WikilinkSeparator())

    def _handle_wikilink_end(self):
        """Handle the end of a wikilink at the head of the string."""
        self._head += 1
        return self._pop()

    def _parse_bracketed_uri_scheme(self):
        """Parse the URI scheme of a bracket-enclosed external link."""
        self._push(contexts.EXT_LINK_URI)
        if self._read() == self._read(1) == "/":
            self._emit_text("//")
            self._head += 2
        else:

            def all_valid(this: str):
                return all(char in self.URISCHEME for char in this)

            scheme = ""
            while (this := self._read()) is not END and all_valid(this):
                scheme += this
                self._emit_text(self._read())
                self._head += 1
            if self._read() != ":":
                self._fail_route()
            self._emit_text(":")
            self._head += 1
            slashes = self._read() == self._read(1) == "/"
            if not is_scheme(scheme, slashes):
                self._fail_route()
            # Slashes that are not required are a part of the address instead:
            if not is_scheme(scheme, slashes=False):
                self._emit_text("//")
                self._head += 2

    def _parse_free_uri_scheme(self):
        """Parse the URI scheme of a free (no brackets) external link."""
        scheme = []
        try:
            # We have to backtrack through the textbuffer looking for our
            # scheme since it was just parsed as text:
            for chunk in reversed(self._textbuffer):
                for char in reversed(chunk):
                    # Stop at the first non-word character
                    if re.fullmatch(r"\W", char):
                        raise StopIteration()
                    if char not in self.URISCHEME:
                        raise BadRoute()
                    scheme.append(char)
        except StopIteration:
            pass
        scheme = "".join(reversed(scheme))
        slashes = self._read() == self._read(1) == "/"
        if not is_scheme(scheme, slashes):
            raise BadRoute()
        self._push(self._context | contexts.EXT_LINK_URI)
        self._emit_text(scheme)
        self._emit_text(":")
        # Slashes that are not required are a part of the address instead:
        if not is_scheme(scheme, slashes=False):
            self._emit_text("//")
            self._head += 2

    def _handle_free_link_text(self, punct, tail, this):
        """Handle text in a free ext link, including trailing punctuation."""
        if "(" in this and ")" in punct:
            punct = punct[:-1]  # ')' is not longer valid punctuation
        if this.endswith(punct):
            for i in range(len(this) - 1, 0, -1):
                if this[i - 1] not in punct:
                    break
            else:
                i = 0
            stripped = this[:i]
            if stripped and tail:
                self._emit_text(tail)
                tail = ""
            tail += this[i:]
            this = stripped
        elif tail:
            self._emit_text(tail)
            tail = ""
        if this:
            self._emit_text(this)
        return punct, tail

    def _is_uri_end(self, this, nxt, brackets):
        """Return whether the current head is the end of a URI."""
        if this == "&":
            match = self.uri_entity.match(
                "".join(self._text[self._head : self._head + 4])
            )
            return match is not None and (match[1] is not None or not brackets)
        # Built from _parse()'s end sentinels:
        after, ctx = self._read(2), self._context
        return (
            this in (END, "\n", "[", "]", "<", ">", '"')
            or self.uri_space.search(this) is not None
            or this == nxt == "'"
            or (this == "|" and ctx & contexts.TEMPLATE)
            or (this == "=" and ctx & (contexts.TEMPLATE_PARAM_KEY | contexts.HEADING))
            or (this == nxt == "}" and ctx & contexts.TEMPLATE)
            or (this == nxt == after == "}" and ctx & contexts.ARGUMENT)
        )

    def _parse_ip_address(self):
        """Parse an IP address in brackets, and return whether there was one.

        No other host can have brackets.
        """
        if self._read() != "[":
            return False
        length = 1
        while isinstance(this := self._read(length), str) and all(
            char in "0123456789abcdefABCDEF.:" for char in this
        ):
            length += 1
        if length == 1 or this != "]":
            return False
        for _ in range(length + 1):
            self._emit_text(self._read())
            self._head += 1
        return True

    def _is_host_missing(self, brackets, punct):
        """Return whether nothing that can be a host follows after a URI scheme."""
        reset = self._head
        this = self._read(strict=True)
        while all(char in punct for char in this):
            # Punctuation is not a part of the link if there is nothing after it
            self._head += 1
            this = self._read(strict=True)
        nxt = self._read(1)
        if space := self.uri_space.search(this):
            missing = all(char in punct for char in this[: space.start()])
        elif this == "<" and nxt == "!" and self._read(2) == self._read(3) == "-":
            missing = False  # The host can be after a comment
        elif this == ">":
            missing = not brackets
        else:
            missing = self._is_uri_end(this, nxt, brackets)
        self._head = reset
        return missing

    def _really_parse_external_link(self, brackets):
        """Really parse an external link."""
        if brackets:
            self._parse_bracketed_uri_scheme()
            punct = ()
        else:
            self._parse_free_uri_scheme()
            punct = tuple(",;\\.:!?)")
        if not self._parse_ip_address() and self._is_host_missing(brackets, punct):
            self._fail_route()
        tail = ""
        while True:
            this, nxt = self._read(), self._read(1)
            is_end = self._is_uri_end(this, nxt, brackets)
            if this == "&" and not is_end:
                if tail:
                    self._emit_text(tail)
                    tail = ""
                self._parse_entity()
            elif this == "<" and nxt == "!" and self._read(2) == self._read(3) == "-":
                if tail:
                    self._emit_text(tail)
                    tail = ""
                self._parse_comment()
            elif this == nxt == "{" and self._can_recurse():
                if tail:
                    self._emit_text(tail)
                    tail = ""
                self._parse_template_or_argument()
            elif brackets:
                if this is END or this == "\n":
                    self._fail_route()
                if this == "]":
                    return self._pop(), None
                if is_end:
                    before, after = "", ""
                    if space := self.uri_space.search(this):
                        before, after = this[: space.start()], this[space.start() :]
                        self._head += 1
                    if before:
                        self._emit_text(before)
                    separator = tokens.ExternalLinkSeparator()
                    if after.startswith(" "):
                        after = after[1:]
                    else:
                        separator.suppress_space = True
                    self._emit(separator)
                    if after:
                        self._emit_text(after)
                    self._context ^= contexts.EXT_LINK_URI
                    self._context |= contexts.EXT_LINK_TITLE
                    return self._parse(push=False), None
                self._emit_text(this)
            else:
                if is_end:
                    if this is not END and (space := self.uri_space.search(this)):
                        before = this[: space.start()]
                        if before:
                            punct, tail = self._handle_free_link_text(
                                punct, tail, before
                            )
                        tail += this[space.start() :]
                    else:
                        self._head -= 1
                    return self._pop(), tail
                punct, tail = self._handle_free_link_text(punct, tail, this)
            self._head += 1

    def _remove_uri_scheme_from_textbuffer(self, scheme):
        """Remove the URI scheme of a new external link from the textbuffer."""
        length = len(scheme)
        while length:
            if length < len(self._textbuffer[-1]):
                self._textbuffer[-1] = self._textbuffer[-1][:-length]
                break
            length -= len(self._textbuffer[-1])
            self._textbuffer.pop()

    def _parse_external_link(self, brackets):
        """Parse an external link at the head of the wikicode string."""
        if self._context & contexts.NO_EXT_LINKS or not self._can_recurse():
            if not brackets and self._context & contexts.DL_TERM:
                self._handle_dl_term()
            else:
                self._emit_text(self._read())
            return

        reset = self._head
        self._head += 1
        try:
            link, extra = self._really_parse_external_link(brackets)
        except BadRoute:
            self._head = reset
            if not brackets and self._context & contexts.DL_TERM:
                self._handle_dl_term()
            else:
                self._emit_text(self._read())
        else:
            if not brackets:
                scheme = link[0].text.split(":", 1)[0]
                self._remove_uri_scheme_from_textbuffer(scheme)
            self._emit(tokens.ExternalLinkOpen(brackets=brackets))
            self._emit_all(link)
            self._emit(tokens.ExternalLinkClose())
            if extra:
                self._emit_text(extra)

    def _parse_heading(self):
        """Parse a section heading at the head of the wikicode string."""
        self._global |= contexts.GL_HEADING
        reset = self._head
        self._head += 1
        best = 1
        while self._read() == "=":
            best += 1
            self._head += 1
        context = contexts.HEADING_LEVEL_1 << min(best - 1, 5)

        try:
            title, level = self._parse(context)
        except BadRoute:
            self._head = reset + best - 1
            self._emit_text("=" * best)
        else:
            self._emit(tokens.HeadingStart(level=level))
            if level < best:
                self._emit_text("=" * (best - level))
            self._emit_all(title)
            self._emit(tokens.HeadingEnd())
        finally:
            self._global ^= contexts.GL_HEADING

    def _can_follow_heading(self, delta):
        """Return whether a heading can have what is at *delta* on the same line."""
        this = self._read(delta)
        # A comment, a template, a tag, or a word like __NOTOC__ may leave nothing that
        # is visible, and the heading may be at the end of a tag or link:
        if this in ("{", "<", "]") or (
            isinstance(this, str) and re.match(r"\s*__", this, re.ASCII)
        ):
            return True
        # As text, the heading would look like the name of a parameter. This can happen
        # in an argument too: without an end, it is read again as a template
        name = contexts.TEMPLATE_PARAM_KEY | contexts.ARGUMENT
        return any(stack[1] & name for stack in self._stacks)

    def _handle_heading_end(self):
        """Handle the end of a section heading at the head of the string."""
        reset = self._head
        self._head += 1
        best = 1
        while self._read() == "=":
            best += 1
            self._head += 1
        current = int(math.log2(self._context / contexts.HEADING_LEVEL_1)) + 1
        level = min(current, min(best, 6))
        rest = 0
        while isinstance(this := self._read(rest), str) and self.spaces.fullmatch(this):
            rest += 1
        check = self._read(rest) not in (END, "\n") and self._can_recurse()

        try:  # Try to check for a heading closure after this one
            if not check:
                raise BadRoute()
            after, after_level = self._parse(self._context)
        except BadRoute:
            self._head = reset + best
            if check and not self._can_follow_heading(rest):
                self._fail_route()
            if level < best:
                self._emit_text("=" * (best - level))
            self._head -= 1
            return self._pop(), level
        else:  # Found another closure
            self._emit_text("=" * best)
            after.deepest -= 1  # This is not nested, but the rest of the same title
            self._emit_all(after)
            return self._pop(), after_level

    def _really_parse_entity(self):
        """Actually parse an HTML entity and ensure that it is valid."""
        self._emit(tokens.HTMLEntityStart())
        self._head += 1

        this = self._read(strict=True)
        if this == "#":
            numeric = True
            self._emit(tokens.HTMLEntityNumeric())
            self._head += 1
            this = self._read(strict=True)
            if this[0].lower() == "x":
                hexadecimal = True
                self._emit(tokens.HTMLEntityHex(char=this[0]))
                this = this[1:]
                if not this:
                    self._fail_route()
            else:
                hexadecimal = False
        else:
            numeric = hexadecimal = False

        valid = "0123456789abcdefABCDEF" if hexadecimal else "0123456789"
        if not numeric and not hexadecimal:
            valid += "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        if not all(char in valid for char in this):
            self._fail_route()

        self._head += 1
        if self._read() != ";":
            self._fail_route()
        if numeric:
            # A longer number is too large anyway, and int() refuses very long ones
            digits = this.lstrip("0")[:8] or "0"
            test = int(digits, 16 if hexadecimal else 10)
            if test < 1 or test > 0x10FFFF:
                self._fail_route()
        else:
            if this not in html.entities.entitydefs:
                self._fail_route()

        self._emit(tokens.Text(text=this))
        self._emit(tokens.HTMLEntityEnd())

    def _parse_entity(self):
        """Parse an HTML entity at the head of the wikicode string."""
        reset = self._head
        try:
            self._push(contexts.HTML_ENTITY)
            self._really_parse_entity()
        except BadRoute:
            self._head = reset
            self._emit_text(self._read())
        else:
            self._emit_all(self._pop())

    def _parse_comment(self):
        """Parse an HTML comment at the head of the wikicode string.

        If it is never closed, it goes on to the end of the string.
        """
        position = self._get_line_position()
        self._head += 4
        self._push()
        while True:
            this = self._read()
            if this is END or (this == self._read(1) == "-" and self._read(2) == ">"):
                self._emit_first(tokens.CommentStart())
                if this is END:
                    self._emit(tokens.CommentEnd(implicit=True))
                    self._head -= 1
                else:
                    self._emit(tokens.CommentEnd())
                    self._head += 2
                self._emit_all(self._pop())
                self._comment_end = self._head + 1
                self._comment_position = position
                if self._context & contexts.FAIL_NEXT:
                    # _verify_safe() sets this flag while parsing a template
                    # or link when it encounters what might be a comment -- we
                    # must unset it to let _verify_safe() know it was correct:
                    self._context ^= contexts.FAIL_NEXT
                return
            self._emit_text(this)
            self._head += 1

    def _push_tag_buffer(self, data):
        """Write a pending tag attribute from *data* to the stack."""
        if data.context & data.CX_QUOTED:
            self._emit_first(tokens.TagAttrQuote(char=data.quoter))
            self._emit_all(self._pop())
        buf = data.padding_buffer
        self._emit_first(
            tokens.TagAttrStart(
                pad_first=buf["first"],
                pad_before_eq=buf["before_eq"],
                pad_after_eq=buf["after_eq"],
            )
        )
        self._emit_all(self._pop())
        for key in data.padding_buffer:
            data.padding_buffer[key] = ""

    def _handle_tag_space(self, data, text):
        """Handle whitespace (*text*) inside of an HTML open tag."""
        ctx = data.context
        end_of_value = ctx & data.CX_ATTR_VALUE and not ctx & (
            data.CX_QUOTED | data.CX_NOTE_QUOTE
        )
        if end_of_value or (ctx & data.CX_QUOTED and ctx & data.CX_NOTE_SPACE):
            self._push_tag_buffer(data)
            data.context = data.CX_ATTR_READY
        elif ctx & data.CX_NOTE_SPACE:
            data.context = data.CX_ATTR_READY
        elif ctx & data.CX_ATTR_NAME:
            data.context |= data.CX_NOTE_EQUALS
            data.padding_buffer["before_eq"] += text
        if ctx & data.CX_QUOTED and not ctx & data.CX_NOTE_SPACE:
            self._emit_text(text)
        elif data.context & data.CX_ATTR_READY:
            data.padding_buffer["first"] += text
        elif data.context & data.CX_ATTR_VALUE:
            data.padding_buffer["after_eq"] += text

    def _handle_tag_text(self, text):
        """Handle regular *text* inside of an HTML open tag."""
        nxt = self._read(1)
        if not self._can_recurse() or text not in self.MARKERS:
            self._emit_text(text)
        elif text == nxt == "{":
            self._parse_template_or_argument()
        elif text == nxt == "[":
            self._parse_wikilink()
        elif text == "<" and nxt == "!" and self._read(2) == self._read(3) == "-":
            self._parse_comment()
        elif text == "<":
            if nxt != "/" or not self._handle_html_end_tag():
                self._parse_tag()
        else:
            self._emit_text(text)

    def _is_end_of_single_tag(self):
        """Return whether the head is at the slash of something like ``<br/ >``."""
        if self._read() != "/" or not is_single("".join(self._textbuffer)):
            return False
        delta = 1
        while isinstance(this := self._read(delta), str) and this.isspace():
            delta += 1
        return this == ">"

    def _handle_tag_data(self, data, text):
        """Handle all sorts of *text* data inside of an HTML open tag."""
        for chunk in self.tag_splitter.split(text):
            if not chunk:
                continue
            closed = data.context & data.CX_QUOTED and data.context & data.CX_NOTE_SPACE
            if closed and chunk[0].isspace() and not is_space(chunk):
                # Another space than a normal one is a part of the next attribute's name
                self._push_tag_buffer(data)
                data.context = data.CX_ATTR_READY
            if data.context & data.CX_NAME:
                if chunk in self.MARKERS or chunk == "\\" or re.search(r"\s", chunk):
                    # Tags must start with text, and no name has another space in it
                    self._fail_route()
                data.context = data.CX_NOTE_SPACE
            elif is_space(chunk):
                self._handle_tag_space(data, chunk)
                continue
            elif data.context & data.CX_NOTE_SPACE:
                if data.context & data.CX_QUOTED:
                    data.context = data.CX_ATTR_VALUE
                    self._memoize_bad_route()
                    self._pop()
                    self._head = data.reset - 1  # Will be auto-incremented
                    return  # Break early
                if not self._is_end_of_single_tag():
                    self._fail_route()
                # Without a space before it, the slash is an attribute too
                data.context = data.CX_ATTR_NAME
                self._push(contexts.TAG_ATTR)
            elif data.context & data.CX_ATTR_READY:
                data.context = data.CX_ATTR_NAME
                # A bad route with this context is a quote that is not closed,
                # which does not matter for the start of an attribute
                self._push(contexts.TAG_ATTR, check=False)
            elif data.context & data.CX_ATTR_NAME:
                if chunk == "=":
                    data.context = data.CX_ATTR_VALUE | data.CX_NOTE_QUOTE
                    self._last_html_tag = None
                    self._emit(tokens.TagAttrEquals())
                    continue
                if data.context & data.CX_NOTE_EQUALS:
                    self._push_tag_buffer(data)
                    data.context = data.CX_ATTR_NAME
                    self._push(contexts.TAG_ATTR, check=False)
            else:  # data.context & data.CX_ATTR_VALUE assured
                escaped = self._read(-1) == "\\" and self._read(-2) != "\\"
                if data.context & data.CX_NOTE_QUOTE:
                    data.context ^= data.CX_NOTE_QUOTE
                    if chunk in "'\"" and not escaped:
                        data.context |= data.CX_QUOTED
                        data.quoter = chunk
                        data.reset = self._head
                        try:
                            self._push(self._context)
                        except BadRoute:
                            # Already failed to parse this as a quoted string
                            data.context = data.CX_ATTR_VALUE
                            self._head -= 1
                            return
                        continue
                elif (
                    data.context & data.CX_QUOTED
                    and chunk == data.quoter
                    and not escaped
                ):
                    data.context |= data.CX_NOTE_SPACE
                    continue
            self._handle_tag_text(chunk)

    def _handle_tag_close_open(self, data, token):
        """Handle the closing of a open tag (``<foo>``)."""
        if data.context & (data.CX_ATTR_NAME | data.CX_ATTR_VALUE):
            self._push_tag_buffer(data)
        self._emit(token(padding=data.padding_buffer["first"]))
        self._head += 1

    def _handle_tag_open_close(self):
        """Handle the opening of a closing tag (``</foo>``)."""
        self._emit(tokens.TagOpenClose())
        self._push(contexts.TAG_CLOSE)
        self._head += 1

    def _handle_tag_close_close(self):
        """Handle the ending of a closing tag (``</foo>``)."""

        def strip(tok):
            return get_end_tag_name(tok.text).lower()

        closing = self._pop()
        if len(closing) != 1 or (
            not isinstance(closing[0], tokens.Text)
            or strip(closing[0]) != strip(self._stack[1])
        ):
            self._fail_route()
        self._emit_all(closing)
        self._emit(tokens.TagCloseClose())
        return self._pop()

    def _handle_blacklisted_tag(self):
        """Handle the body of an HTML tag that is parser-blacklisted."""

        def strip(text):
            return text.rstrip(string.whitespace).lower()

        while True:
            this, nxt = self._read(), self._read(1)
            if this is END:
                self._fail_route()
            elif this == "<" and nxt == "/":
                self._head += 2
                length = 1
                while isinstance(this := self._read(length), str) and is_space(this):
                    length += 1  # There can be line ends after the name
                name = "".join(self._text[self._head : self._head + length])
                if this != ">" or strip(name) != strip(self._stack[1].text):
                    self._emit_text("</")
                    continue
                self._head += length
                self._emit(tokens.TagOpenClose())
                self._emit_text(name)
                self._emit(tokens.TagCloseClose())
                return self._pop()
            elif this == "&":
                self._parse_entity()
            else:
                self._emit_text(this)
            self._head += 1

    def _is_end_tag(self, index, name):
        """Return whether there is an end tag like ``</ref>`` at an index."""
        try:
            if self._text[index + 1] != "/":
                return False
            end = index + 3
            while self._text[end].isspace():
                end += 1
            if self._text[end] != ">":
                return False
        except IndexError:
            return False
        found = "".join(self._text[index + 2 : end])
        if is_separate(name) or not is_parsable(name):
            # MediaWiki cuts these out, and only knows the whitespace of ASCII there
            return found.rstrip(string.whitespace).lower() == name
        return get_end_tag_name(found).lower() == name

    def _find_end_tag(self, name):
        """Return the index of the first end tag like ``</ref>`` after the head.

        If there is none, this is the end of the whole string.
        """
        start, index = self._end_tags.get(name, (0, -1))
        if not start <= self._head <= index:
            start = self._head
            try:
                index = self._text.index("<", start)
                while not self._is_end_tag(index, name):
                    index = self._text.index("<", index + 1)
            except ValueError:
                index = len(self._text)
            self._end_tags[name] = (start, index)
        return index

    def _handle_separate_tag(self, end):
        """Handle the body of a tag like ``<ref>``, which is a text of its own.

        MediaWiki cuts it out before it looks at what is in there.
        """
        outer, self._end = self._end, end
        self._context = 0
        tag = self._parse(push=False)
        self._end = outer
        self._head = self._text.index(">", end)
        closing = "".join(self._text[end + 2 : self._head])
        tag += [
            tokens.TagOpenClose(),
            tokens.Text(text=closing),
            tokens.TagCloseClose(),
        ]
        return tag

    def _handle_single_tag_end(self):
        """Handle the end of an implicitly closing single HTML tag."""
        padding = self._stack.pop().padding
        self._emit(tokens.TagCloseSelfclose(padding=padding, implicit=True))
        self._head -= 1  # Offset displacement done by _handle_tag_close_open
        return self._pop()

    def _handle_html_end_tag(self):
        """Handle an end tag like ``</b>`` at the head, and return whether there is one.

        What it ends is found out later, when it is known where everything else ends.
        """
        name, delta = "", 2
        while isinstance(this := self._read(delta), str) and (
            not name or this.isspace()
        ):
            name += this
            delta += 1
        stripped = get_end_tag_name(name)
        if this != ">" or not is_paired_html(stripped):
            return False
        if (
            self._context & contexts.TAG_BODY
            and self._last_html_tag is None
            and len(self._stacks) > 1
            and self._stacks[-2][5] == stripped.lower()
            and not is_inclusion(self._stack[1].text)
        ):
            # In <code><foo></code>, <foo> is text, even if there is a </foo> further on
            self._fail_route()
        self._last_html_tag = ""
        self._has_html_tags = True
        self._emit(tokens.TagOpenClose())
        self._emit_text(name)
        self._emit(tokens.TagCloseClose())
        self._head += delta
        return True

    def _is_html_name(self, index):
        """Return whether the name of an HTML tag is at an index of the text."""
        # No such name has more than 10 letters, and others can be very long
        name = self.tag_splitter.split(self._text[index][:11])[0]
        # With another space in it, it cannot be the name of an extension either
        return is_paired_html(name) or is_single(name) or bool(re.search(r"\s", name))

    def _is_tag_broken(self, index):
        """Return whether the ``<`` at the head cannot be in the tag that is parsed.

        The name of the tag is at *index*. MediaWiki cuts out comments and the tags of
        extensions first. After that, an HTML tag with a ``<`` in it is text, also if
        that is in quotes.
        """
        if not self._is_html_name(index):
            return False
        this = self._read(1)
        if this == "!":
            return self._read(2) != "-" or self._read(3) != "-"
        if isinstance(this, str) and this[0].isalpha():
            return self._is_html_name(self._head + 1)
        return True

    def _really_parse_tag(self):
        """Actually parse an HTML tag, starting with the open (``<foo>``)."""
        data, start = _TagOpenData(), self._head
        self._push(contexts.TAG_OPEN)
        self._emit(tokens.TagOpenOpen())
        while True:
            this, nxt = self._read(), self._read(1)
            can_exit = (
                not data.context & (data.CX_QUOTED | data.CX_NAME)
                or data.context & data.CX_NOTE_SPACE
            )
            if this is END or (this == "<" and self._is_tag_broken(start)):
                if self._context & contexts.TAG_ATTR:
                    if data.context & data.CX_QUOTED:
                        # Unclosed attribute quote: reset, don't die
                        data.context = data.CX_ATTR_VALUE
                        if this is END:  # In another tag, a "<" can be in it
                            self._memoize_bad_route()
                        self._pop()
                        self._head = data.reset
                        continue
                    self._pop()
                self._fail_route()
            elif this == ">" and can_exit:
                self._handle_tag_close_open(data, tokens.TagCloseOpen)
                if is_paired_html(self._stack[1].text):
                    self._has_html_tags = True
                    self._head -= 1  # Its contents and its end come later
                    return self._pop()
                self._context = contexts.TAG_BODY
                if is_single(self._stack[1].text):
                    return self._handle_single_tag_end()
                end = self._find_end_tag(self._stack[1].text.lower())
                if end >= self._end:
                    self._fail_route()  # There is no need to read all that follows
                if is_separate(self._stack[1].text):
                    return self._handle_separate_tag(end)
                if is_parsable(self._stack[1].text):
                    return self._parse(push=False)
                return self._handle_blacklisted_tag()
            elif this == "/" and nxt == ">" and can_exit:
                self._handle_tag_close_open(data, tokens.TagCloseSelfclose)
                return self._pop()
            else:
                self._handle_tag_data(data, this)
            self._head += 1

    def _handle_invalid_tag_start(self):
        """Handle the (possible) start of an implicitly closing single tag."""
        reset = self._head + 1
        self._head += 2
        try:
            this = self._read()
            assert this is not END
            if not is_single_only(self.tag_splitter.split(this)[0]):
                raise BadRoute()
            tag = self._really_parse_tag()
        except BadRoute:
            self._head = reset
            self._emit_text("</")
        else:
            tag[0].invalid = True  # Set flag of TagOpenOpen
            self._emit_all(tag)

    def _parse_tag(self):
        """Parse an HTML tag at the head of the wikicode string."""
        reset = self._head
        self._head += 1
        try:
            tag = self._really_parse_tag()
        except BadRoute:
            self._head = reset
            self._emit_text("<")
        else:
            if isinstance(tag[-1], tokens.TagCloseOpen):
                self._last_html_tag = tag[1].text.lower()
            self._emit_all(tag)

    def _emit_mark(self, text, terms=None):
        """Write something whose meaning depends on the rest of the line."""
        # What is in a tag or external link is on the same line as what is around it
        inline = contexts.TAG_BODY | contexts.EXT_LINK_TITLE
        outer = (stack[1] for stack in reversed(self._stacks) if not stack[1] & inline)
        context = next(outer, 0)
        # With both, it is a "[[" in a parameter that starts no link
        is_whole = context & contexts.WIKILINK_TEXT and not context & contexts.PARAMETER
        self._emit(styles.Mark(text=text, terms=terms, is_whole=bool(is_whole)))

    def _handle_ticks(self):
        """Handle two or more ticks, which can be italics or bold."""
        count = 2
        while self._read(count) == "'":
            count += 1
        self._emit_mark("'" * count)
        self._head += count - 1

    def _handle_list_marker(self):
        """Handle a list marker at the head (``#``, ``*``, ``;``, ``:``)."""
        markup = self._read()
        assert markup is not END
        self._emit(tokens.TagOpenOpen(wiki_markup=markup))
        self._emit_text(get_html_tag(markup))
        self._emit(tokens.TagCloseSelfclose())

    def _handle_list(self):
        """Handle a wiki-style list (``#``, ``*``, ``;``, ``:``)."""
        start = self._head
        self._handle_list_marker()
        while self._read(1) in ("#", "*", ";", ":"):
            self._head += 1
            self._handle_list_marker()
        prefix = "".join(self._text[start : self._head + 1])
        if ";" in prefix:
            self._context |= contexts.DL_TERM
            self._emit_mark(";", self._count_terms(prefix, start))

    def _count_terms(self, prefix, start):
        """Return how many colons can end a term on a line that starts with *prefix*.

        One can for each ``;``. If the line before starts with the same markers, there
        is no new list here, so only the last marker counts.
        """
        if start and len(prefix) > 1:
            index = start - 1
            while index and self._text[index - 1] != "\n":
                index -= 1
            last = "".join(self._text[index : index + len(prefix) + 1])
            markers = last[: len(last) - len(last.lstrip("*#;:"))]
            if markers.replace(";", ":") == prefix.replace(";", ":"):
                return int(prefix[-1] == ";")
        return prefix.count(";")

    def _handle_hr(self):
        """Handle a wiki-style horizontal rule (``----``) in the string."""
        length = 4
        self._head += 3
        while self._read(1) == "-":
            length += 1
            self._head += 1
        self._emit(tokens.TagOpenOpen(wiki_markup="-" * length))
        self._emit_text("hr")
        self._emit(tokens.TagCloseSelfclose())

    def _handle_dl_term(self):
        """Handle the term in a description list (``foo`` in ``;foo:bar``)."""
        if self._read() == ":":
            self._emit_mark(":")  # This depends on what is open here
        else:
            self._context ^= contexts.DL_TERM
            self._emit_text("\n")

    def _emit_table_tag(
        self,
        open_open_markup,
        tag,
        style,
        padding,
        close_open_markup,
        contents,
        open_close_markup,
    ):
        """Emit a table tag."""
        self._emit(tokens.TagOpenOpen(wiki_markup=open_open_markup))
        self._emit_text(tag)
        if style:
            self._emit_all(style)
        if close_open_markup:
            self._emit(
                tokens.TagCloseOpen(wiki_markup=close_open_markup, padding=padding)
            )
        else:
            self._emit(tokens.TagCloseOpen(padding=padding))
        if contents:
            self._emit_all(contents)
        self._emit(tokens.TagOpenClose(wiki_markup=open_close_markup))
        self._emit_text(tag)
        self._emit(tokens.TagCloseClose())

    def _handle_table_style(self, end_token: str):
        """Handle style attributes for a table until ``end_token``."""
        data = _TagOpenData()
        data.context = _TagOpenData.CX_ATTR_READY
        while True:
            this = self._read()
            can_exit = (
                not data.context & data.CX_QUOTED or data.context & data.CX_NOTE_SPACE
            )
            if this == end_token and can_exit:
                assert this is not END
                if data.context & (data.CX_ATTR_NAME | data.CX_ATTR_VALUE):
                    self._push_tag_buffer(data)
                if this.isspace():
                    data.padding_buffer["first"] += this
                return data.padding_buffer["first"]
            if this is END or this == end_token:
                if self._context & contexts.TAG_ATTR:
                    if data.context & data.CX_QUOTED:
                        # Unclosed attribute quote: reset, don't die
                        data.context = data.CX_ATTR_VALUE
                        self._memoize_bad_route()
                        self._pop()
                        self._head = data.reset
                        continue
                    self._pop()
                self._fail_route()
            else:
                self._handle_tag_data(data, this)
            self._head += 1

    def _parse_table(self):
        """Parse a wikicode table by starting with the first line."""
        reset = self._head
        self._head += 2
        try:
            self._push(contexts.TABLE_OPEN)
            padding = self._handle_table_style("\n")
        except BadRoute:
            self._head = reset
            self._emit_text("{")
            return
        style = self._pop()

        self._head += 1
        restore_point = self._stack_ident
        try:
            table = self._parse(contexts.TABLE_OPEN)
        except BadRoute:
            while self._stack_ident != restore_point:
                self._memoize_bad_route()
                self._pop()
            self._head = reset
            self._emit_text("{")
            return

        self._emit_table_tag("{|", "table", style, padding, None, table, "|}")
        # Offset displacement done by _parse():
        self._head -= 1

    def _handle_table_row(self):
        """Parse as style until end of the line, then continue."""
        self._head += 2
        if not self._can_recurse():
            self._emit_text("|-")
            self._head -= 1
            return

        self._push(contexts.TABLE_OPEN | contexts.TABLE_ROW_OPEN)
        padding = self._handle_table_style("\n")
        style = self._pop()

        # Don't parse the style separator:
        self._head += 1
        row = self._parse(contexts.TABLE_OPEN | contexts.TABLE_ROW_OPEN)

        self._emit_table_tag("|-", "tr", style, padding, None, row, "")
        # Offset displacement done by parse():
        self._head -= 1

    def _handle_table_cell(self, markup, tag, line_context):
        """Parse as normal syntax unless we hit a style marker, then parse
        style as HTML attributes and the remainder as normal syntax."""
        old_context = self._context
        padding, style = "", None
        self._head += len(markup)
        reset = self._head
        if not self._can_recurse():
            self._emit_text(markup)
            self._head -= 1
            return

        cell = self._parse(
            contexts.TABLE_OPEN
            | contexts.TABLE_CELL_OPEN
            | line_context
            | contexts.TABLE_CELL_STYLE
        )
        cell_context = self._context
        self._context = old_context
        reset_for_style = cell_context & contexts.TABLE_CELL_STYLE
        if reset_for_style:
            self._head = reset
            self._push(contexts.TABLE_OPEN | contexts.TABLE_CELL_OPEN | line_context)
            padding = self._handle_table_style("|")
            style = self._pop()
            # Don't parse the style separator:
            self._head += 1
            cell = self._parse(
                contexts.TABLE_OPEN | contexts.TABLE_CELL_OPEN | line_context
            )
            cell_context = self._context
            self._context = old_context

        close_open_markup = "|" if reset_for_style else None
        self._emit_table_tag(markup, tag, style, padding, close_open_markup, cell, "")
        # Keep header/cell line contexts:
        self._context |= cell_context & (
            contexts.TABLE_TH_LINE | contexts.TABLE_TD_LINE
        )
        # Offset displacement done by parse():
        self._head -= 1

    def _handle_table_cell_end(self, reset_for_style=False):
        """Returns the current context, with the TABLE_CELL_STYLE flag set if
        it is necessary to reset and parse style attributes."""
        if reset_for_style:
            self._context |= contexts.TABLE_CELL_STYLE
        else:
            self._context &= ~contexts.TABLE_CELL_STYLE
        return self._pop(keep_context=True)

    def _handle_table_row_end(self):
        """Return the stack in order to handle the table row end."""
        return self._pop()

    def _handle_table_end(self):
        """Return the stack in order to handle the table end."""
        self._head += 2
        return self._pop()

    def _handle_end(self):
        """Handle the end of the stream of wikitext."""
        if self._context & contexts.FAIL:
            if self._context & contexts.TABLE_CELL_OPEN:
                self._pop()
            if self._context & contexts.DOUBLE:
                self._pop()
            self._fail_route()
        return self._pop()

    def _verify_safe(self, this):
        """Make sure we are not trying to write an invalid character."""
        context = self._context
        if context & contexts.FAIL_NEXT:
            return False
        if context & contexts.WIKILINK_TITLE:
            if this in ("]", "{") or (this == "<" and self._read(1) == "!"):
                self._context |= contexts.FAIL_NEXT
            elif this in ("\n", "[", "}"):
                return False
            elif this == "#":
                # The name of the page ends here, so < and > can be text after this. But
                # in an attribute of a tag, the next > ends the tag:
                if not context & contexts.TAG_ATTR:
                    self._context |= contexts.HAS_TEXT
            elif this in ("<", ">") and not context & contexts.HAS_TEXT:
                return False
            elif this == "<":
                # Do not take a tag for text. Its name starts with a letter:
                nxt = self._read(1)
                if isinstance(nxt, str) and re.match("[a-zA-Z/]", nxt):
                    return False
            return True
        if context & contexts.EXT_LINK_TITLE:
            return this != "\n"
        if context & contexts.TEMPLATE_NAME:
            if this == "{":
                self._context |= contexts.HAS_TEMPLATE | contexts.FAIL_NEXT
                return True
            if this == "}" or (this == "<" and self._read(1) == "!"):
                self._context |= contexts.FAIL_NEXT
                return True
            if this in ("[", "]", "<", ">"):
                return False
            if this == "|":
                return True
            if context & contexts.HAS_TEXT:
                if context & contexts.FAIL_ON_TEXT:
                    # With a colon, any space can follow, as in {{#if:a\n\u3000|b}}
                    if this is END or not (
                        is_space(this)
                        or (context & contexts.HAS_COLON and this.isspace())
                    ):
                        return False
                elif this == "\n":
                    self._context |= contexts.FAIL_ON_TEXT
                elif this == ":":
                    self._context |= contexts.HAS_COLON
            elif this is END or not this.isspace():
                self._context |= contexts.HAS_TEXT
                if this == ":" and context & contexts.HAS_TEMPLATE:
                    self._context |= contexts.HAS_COLON
            return True
        if context & contexts.TAG_CLOSE:
            return this != "<"
        if context & contexts.FAIL_ON_EQUALS:
            if this == "=":
                return False
        elif context & contexts.FAIL_ON_LBRACE:
            if this == "{" or (self._read(-1) == self._read(-2) == "{"):
                if context & contexts.TEMPLATE:
                    self._context |= contexts.FAIL_ON_EQUALS
                else:
                    self._context |= contexts.FAIL_NEXT
                return True
            self._context ^= contexts.FAIL_ON_LBRACE
        elif context & contexts.FAIL_ON_RBRACE:
            if this == "}":
                self._context |= contexts.FAIL_NEXT
                return True
            self._context ^= contexts.FAIL_ON_RBRACE
        elif this == "{":
            self._context |= contexts.FAIL_ON_LBRACE
        elif this == "}":
            self._context |= contexts.FAIL_ON_RBRACE
        return True

    def _parse(self, context=0, push=True):
        """Parse the wikicode string, using *context* for when to stop."""
        if push:
            self._push(context)
        while True:
            this = self._read()
            if self._context & contexts.UNSAFE and not self._verify_safe(this):
                if self._context & contexts.DOUBLE:
                    self._pop()
                self._fail_route()
            if this not in self.MARKERS:
                self._emit_text(this)
                self._head += 1
                continue
            if this is END:
                return self._handle_end()
            nxt = self._read(1)
            if this == nxt == "{":
                if self._can_recurse():
                    self._parse_template_or_argument()
                else:
                    self._emit_text("{")
            elif this == "|" and self._context & contexts.TEMPLATE:
                self._handle_template_param()
            elif this == "=" and self._context & contexts.TEMPLATE_PARAM_KEY:
                if (
                    not self._global & contexts.GL_HEADING
                    and self._read(-1) in ("\n", START)
                    and nxt == "="
                ):
                    self._parse_heading()
                else:
                    self._handle_template_param_value()
            elif this == nxt == "}" and self._open_braces:
                self._emit_text("}}")
                self._head += 1
                self._context &= ~contexts.FAIL_ON_RBRACE
                self._open_braces -= 1
            elif this == nxt == "}" and self._context & contexts.TEMPLATE:
                if self._context & contexts.WIKILINK:
                    self._fail_route()
                return self._handle_template_end()
            elif this == "|" and self._context & contexts.ARGUMENT_NAME:
                self._handle_argument_separator()
            elif this == nxt == "}" and self._context & contexts.ARGUMENT:
                if self._read(2) == "}":
                    return self._handle_argument_end()
                self._emit_text("}")
            elif this == nxt == "[" and self._can_recurse():
                # TODO: Only do this if not in a file context:
                # if self._context & contexts.WIKILINK_TEXT:
                #     self._fail_route()
                if not self._context & contexts.NO_WIKILINKS:
                    self._parse_wikilink()
                else:
                    self._emit_text("[")
            elif this == "|" and self._context & contexts.WIKILINK_TITLE:
                self._handle_wikilink_separator()
            elif (
                this == nxt == "]"
                and self._context & contexts.WIKILINK
                and not self._open_braces
            ):
                return self._handle_wikilink_end()
            elif this == "[":
                self._parse_external_link(True)
            elif this == ":" and self._read(-1) not in self.MARKERS:
                self._parse_external_link(False)
            elif this == "]" and self._context & contexts.EXT_LINK_TITLE:
                return self._pop()
            elif this == "=" and not self._global & contexts.GL_HEADING:
                if self._read(-1) in ("\n", START) or (
                    # In a template, a heading can hide a pipe, but not after a comment
                    self._is_line_start() and not self._context & contexts.TEMPLATE
                ):
                    self._parse_heading()
                else:
                    self._emit_text("=")
            elif this == "=" and self._context & contexts.HEADING:
                return self._handle_heading_end()
            elif this == "\n" and self._context & contexts.HEADING:
                self._fail_route()
            elif this == "&":
                self._parse_entity()
            elif this == "<" and nxt == "!":
                if self._read(2) == self._read(3) == "-":
                    self._parse_comment()
                else:
                    self._emit_text(this)
            elif this == "<" and nxt == "/" and self._read(2) is not END:
                if not self._handle_html_end_tag():
                    if self._context & contexts.TAG_BODY:
                        self._handle_tag_open_close()
                    else:
                        self._handle_invalid_tag_start()
            elif (
                this == "<"
                and not self._context & contexts.TAG_CLOSE
                and isinstance(nxt, str)
                and re.match(r"[a-zA-Z\x80-\U0010ffff]", nxt)
            ):
                if self._can_recurse():
                    self._parse_tag()
                else:
                    self._emit_text("<")
            elif this == ">" and self._context & contexts.TAG_CLOSE:
                return self._handle_tag_close_close()
            elif (
                this == nxt == "'"
                and not self._skip_style_tags
                and not self._context & contexts.NO_STYLES
                and self._can_recurse()
            ):
                self._handle_ticks()
            elif this in ("#", "*", ";", ":") and self._is_line_start():
                self._handle_list()
            elif (
                this == nxt == self._read(2) == self._read(3) == "-"
                and self._is_line_start()
            ):
                self._handle_hr()
            elif this in ("\n", ":") and self._context & contexts.DL_TERM:
                self._handle_dl_term()
                if this == "\n":
                    # Kill potential table contexts
                    self._context &= ~contexts.TABLE_CELL_LINE_CONTEXTS
            # Start of table parsing
            elif (
                this == "{"
                and nxt == "|"
                and self._get_line_position() >= LinePosition.COLONS
            ):
                if self._can_recurse():
                    self._parse_table()
                else:
                    self._emit_text("{")
            elif self._context & contexts.TABLE_OPEN:
                if this == nxt == "|" and self._context & contexts.TABLE_TD_LINE:
                    if self._context & contexts.TABLE_CELL_OPEN:
                        return self._handle_table_cell_end()
                    self._handle_table_cell("||", "td", contexts.TABLE_TD_LINE)
                elif this == nxt == "|" and self._context & contexts.TABLE_TH_LINE:
                    if self._context & contexts.TABLE_CELL_OPEN:
                        return self._handle_table_cell_end()
                    self._handle_table_cell("||", "th", contexts.TABLE_TH_LINE)
                elif this == nxt == "!" and self._context & contexts.TABLE_TH_LINE:
                    if self._context & contexts.TABLE_CELL_OPEN:
                        return self._handle_table_cell_end()
                    self._handle_table_cell("!!", "th", contexts.TABLE_TH_LINE)
                elif this == "|" and self._context & contexts.TABLE_CELL_STYLE:
                    if tokens.WikilinkOpen() not in self._stack:
                        return self._handle_table_cell_end(reset_for_style=True)
                    # What is before the first pipe in the text are no attributes then
                    self._context ^= contexts.TABLE_CELL_STYLE
                    self._emit_text(this)
                # on newline, clear out cell line contexts
                elif this == "\n" and self._context & contexts.TABLE_CELL_LINE_CONTEXTS:
                    self._context &= ~contexts.TABLE_CELL_LINE_CONTEXTS
                    self._emit_text(this)
                elif (
                    this in ("|", "!")
                    and self._get_line_position() >= LinePosition.SPACES
                ):
                    if this == "|" and nxt == "}":
                        if self._context & contexts.TABLE_CELL_OPEN:
                            return self._handle_table_cell_end()
                        if self._context & contexts.TABLE_ROW_OPEN:
                            return self._handle_table_row_end()
                        return self._handle_table_end()
                    if this == "|" and nxt == "-":
                        if self._context & contexts.TABLE_CELL_OPEN:
                            return self._handle_table_cell_end()
                        if self._context & contexts.TABLE_ROW_OPEN:
                            return self._handle_table_row_end()
                        self._handle_table_row()
                    elif this == "|":
                        if self._context & contexts.TABLE_CELL_OPEN:
                            return self._handle_table_cell_end()
                        self._handle_table_cell("|", "td", contexts.TABLE_TD_LINE)
                    else:
                        if self._context & contexts.TABLE_CELL_OPEN:
                            return self._handle_table_cell_end()
                        self._handle_table_cell("!", "th", contexts.TABLE_TH_LINE)
                else:
                    self._emit_text(this)

            else:
                self._emit_text(this)
            self._head += 1

    def tokenize(self, text: str, context=0, skip_style_tags=False):
        """Build a list of tokens from a string of wikicode and return it."""
        split = self.regex.split(text)
        self._text = [segment for segment in split if segment]
        self._comment_end = -1
        self._head = self._global = self._depth = 0
        self._end = len(self._text)
        self._end_tags = {}
        self._bad_routes = set()
        self._skip_style_tags = skip_style_tags
        self._has_html_tags = False

        try:
            result = self._parse(context)
        except BadRoute as exc:  # pragma: no cover (untestable/exceptional case)
            raise ParserError("Python tokenizer exited with BadRoute") from exc
        if self._stacks:  # pragma: no cover (untestable/exceptional case)
            err = "Python tokenizer exited with non-empty token stack"
            raise ParserError(err)
        if self._has_html_tags:
            result = tags.pair_tags(result, self.MAX_DEPTH)
        return styles.read_styles(result, self.MAX_DEPTH)
