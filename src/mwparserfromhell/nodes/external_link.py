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
from collections.abc import Callable, Generator
from typing import TYPE_CHECKING, Any

from ..utils import parse_anything
from ._base import Node

if TYPE_CHECKING:
    from ..wikicode import Wikicode

__all__ = ["ExternalLink"]

# What can come right after the URL as the start of the title, or no title at all.
# These are the same spaces as in the tokenizer, and a comment does not end a URL
_ENDS_URL = re.compile(
    r"[\t-\r \xa0\u1680\u2000-\u200a\u202f\u205f\u3000\[\]>\"]|<(?!!--)|''|&[lg]t;|\Z"
)


class ExternalLink(Node):
    """Represents an external link, like ``[http://example.com/ Example]``."""

    def __init__(
        self,
        url: Any,
        title: Any = None,
        brackets: bool = True,
        suppress_space: bool = False,
    ):
        super().__init__()
        self.url = url
        self.title = title  # pyright: ignore[reportIncompatibleMethodOverride]
        self.brackets = brackets
        self.suppress_space = suppress_space

    def __str__(self) -> str:
        if self.brackets:
            if self.title is not None:
                title = str(self.title)
                # A new title may not end the URL by itself like the old one
                no_space = self.suppress_space is True and _ENDS_URL.match(title)
                return "[" + str(self.url) + ("" if no_space else " ") + title + "]"
            return "[" + str(self.url) + "]"
        return str(self.url)

    def __children__(self) -> Generator[Wikicode, None, None]:
        yield self.url
        if self.title is not None:
            yield self.title

    def __strip__(self, **kwargs: Any) -> str | None:
        if self.brackets:
            if self.title:
                return self.title._strip_nodes(**kwargs)
            return None
        return self.url._strip_nodes(**kwargs)

    def __showtree__(
        self,
        write: Callable[[str], None],
        get: Callable[[Wikicode], None],
        mark: Callable[[], None],
    ) -> None:
        if self.brackets:
            write("[")
        get(self.url)
        if self.title is not None:
            get(self.title)
        if self.brackets:
            write("]")

    @property
    def url(self) -> Wikicode:
        """The URL of the link target, as a :class:`.Wikicode` object."""
        return self._url

    @url.setter
    def url(self, value: Any) -> None:
        # pylint: disable=import-outside-toplevel
        from ..parser import contexts

        self._url = parse_anything(value, contexts.EXT_LINK_URI)

    @property
    def title(self) -> Wikicode | None:
        """The link title (if given), as a :class:`.Wikicode` object."""
        return self._title

    @title.setter
    def title(self, value: Any) -> None:
        self._title = None if value is None else parse_anything(value)

    @property
    def brackets(self) -> bool:
        """Whether to enclose the URL in brackets or display it straight."""
        return self._brackets

    @brackets.setter
    def brackets(self, value: bool) -> None:
        self._brackets = bool(value)
