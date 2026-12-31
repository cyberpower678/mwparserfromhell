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

from collections import Counter, defaultdict
from collections.abc import Callable, Generator, Mapping
from copy import copy
from string import whitespace
from typing import (
    TYPE_CHECKING,
    Any,
    TypeVar,
    overload,
)

from ..definitions import is_parsable, is_separate
from ..utils import parse_anything
from ._base import Node
from .argument import Argument
from .external_link import ExternalLink
from .extras import Parameter
from .html_entity import HTMLEntity
from .tag import Tag, is_open, is_transparent
from .text import Text

if TYPE_CHECKING:
    from ..wikicode import Wikicode

__all__ = ["Template"]

# Used to allow None as a valid fallback value
_UNSET = object()

T = TypeVar("T")


class Template(Node):
    """Represents a template in wikicode, like ``{{foo}}``.

    The parameters can be given as a list of :class:`.Parameter` objects, or as a
    dictionary mapping names to values, which are added as by :meth:`update`.
    """

    def __init__(
        self, name: Any, params: list[Parameter] | Mapping[Any, Any] | None = None
    ):
        super().__init__()
        self.name = name
        self._params: list[Parameter] = []
        if isinstance(params, Mapping):
            self.update(params)
        elif params:
            self._params = params

    def __str__(self) -> str:
        if self.params:
            params = "|".join([str(param) for param in self.params])
            return "{{" + str(self.name) + "|" + params + "}}"
        return "{{" + str(self.name) + "}}"

    def __children__(self) -> Generator[Wikicode]:
        yield self.name
        for param in self.params:
            if param.showkey:
                yield param.name
            yield param.value

    def __strip__(self, **kwargs: Any) -> str | None:
        if kwargs.get("keep_template_params"):
            parts = [param.value.strip_code(**kwargs) for param in self.params]
            return " ".join(part for part in parts if part)
        return None

    def __showtree__(
        self,
        write: Callable[[str], None],
        get: Callable[[Wikicode], None],
        mark: Callable[[], None],
    ) -> None:
        write("{{")
        get(self.name)
        for param in self.params:
            write("    | ")
            mark()
            get(param.name)
            write("    = ")
            mark()
            get(param.value)
        write("}}")

    @staticmethod
    def _clean_name(name: Any) -> str:
        """Return the *name* of a parameter as MediaWiki reads it.

        This is without any comments in it and without whitespace around it. Another
        space, like the wide one (U+3000), is a part of the name.
        """
        name = str(name)
        start = name.find("<!--")
        if start < 0:
            return name.strip(whitespace)
        parts, end = [], 0
        while start >= 0 and (stop := name.find("-->", start + 4)) >= 0:
            parts.append(name[end:start])
            end = stop + 3
            start = name.find("<!--", end)
        return ("".join(parts) + name[end:]).strip(whitespace)

    @classmethod
    def _surface_escape(cls, code: Wikicode, char: str) -> Wikicode:
        """Return *code* with *char* escaped as an HTML entity.

        The main use of this is to escape pipes (``|``) or equal signs (``=``)
        in parameter names or values so they are not mistaken for new
        parameters. The object itself stays as it is, because it can be in use
        elsewhere.
        """
        if char not in code:
            return code
        nodes: list[Node] = []
        for node in code.nodes:
            if isinstance(node, ExternalLink) and char in node:
                node = copy(node)  # It can be of a class with more in it
                node.url = cls._surface_escape(node.url, char)
                node.title = node.title and cls._surface_escape(node.title, char)
            elif is_transparent(node) and char in node.contents:
                node = copy(node)
                node.contents = cls._surface_escape(node.contents, char)
            elif isinstance(node, Text) and char in node:
                first, *rest = str(node).split(char)
                nodes.append(Text(first))
                for text in rest:
                    nodes += [HTMLEntity(value=ord(char)), Text(text)]
                continue
            nodes.append(node)
        return parse_anything([node for node in nodes if str(node)])

    @staticmethod
    def _select_theory(theories: Mapping[T, int]) -> T | None:
        """Return the most likely spacing convention given different options.

        Given a dictionary of convention options as keys and their occurrence
        as values, return the convention that occurs the most, or ``None`` if
        there is no clear preferred style.
        """
        if theories:
            values = tuple(theories.values())
            best = max(values)
            confidence = float(best) / sum(values)
            if confidence > 0.5:
                return tuple(theories.keys())[values.index(best)]
        return None

    @staticmethod
    def _blank_param_value(value: Wikicode) -> None:
        """Remove the content from *value* while keeping its whitespace.

        Replace *value*\\ 's nodes with two text nodes, the first containing
        whitespace from before its content and the second containing whitespace
        from after its content.
        """
        text = str(value)
        after = text[len(text.rstrip()) :]
        text = text[: len(text) - len(after)]
        before = text[: len(text) - len(text.lstrip())]
        value.nodes = [Text(before), Text(after)]

    @staticmethod
    def _get_spacing(code: Wikicode | str) -> tuple[str, str]:
        """Return the whitespace before and after the content of *code*.

        Spaces in front of a line end do not count, as nobody sees them. Neither
        does whitespace that MediaWiki keeps, such as a non-breaking space.
        """
        text = str(code)
        content = text.rstrip(whitespace)
        after = text[len(content) :]
        if "\n" in after:
            after = after.lstrip(" \t")
            content = text[: len(text) - len(after)]
        before = content[: len(content) - len(content.lstrip(whitespace))]
        return before, after

    @staticmethod
    def _ends_with_heading(text: str) -> bool:
        """Return whether the last line of *text* starts with an equal sign.

        MediaWiki does not see a pipe or closing braces in such a line.
        """
        _, line_end, line = text.rpartition("\n")
        return bool(line_end) and line.startswith("=")

    @classmethod
    def _add_spacing(
        cls, before: str | None, code: Wikicode, after: str | None
    ) -> Wikicode:
        """Return *code* with whitespace *before* and *after* it.

        Whitespace that *code* has of its own is used instead, except where only the
        other one has a line end. If both have one, the next line is still indented.
        """
        own_before, own_after = cls._get_spacing(code)
        before, after = before or "", after or ""
        if own_after and not code.strip(whitespace):
            before = ""  # There is nothing in between
        if own_before and ("\n" in own_before or "\n" not in before):
            before = ""
        if own_after and (
            "\n" not in after or ("\n" in own_after and not after.startswith(own_after))
        ):
            after = ""
        before = before.removesuffix(own_before)
        after = after.removeprefix(own_after)  # This leaves an indentation
        if cls._ends_with_heading(f"{before}{code}{after}"):
            after = "\n"
        parts: list[Wikicode | Text] = [code]
        if before:
            parts.insert(0, Text(before))
        if after:
            parts.append(Text(after))
        return parse_anything(parts)

    @classmethod
    def _change_end(cls, value: Wikicode, space: str) -> None:
        """Change the whitespace after the content of *value* to *space*."""
        before, end = cls._get_spacing(value)
        if "\n" not in space and cls._ends_with_heading(str(value).removesuffix(end)):
            space = "\n"
        if space and "\n" not in space and value == before + end:
            end = str(value)  # One of them is enough if nothing is in between
        if space.startswith(end):
            value.append(space[len(end) :])
            return
        cls._cut_end(value.nodes, len(end))
        value.append(space)

    @classmethod
    def _cut_end(cls, nodes: list[Node], length: int) -> None:
        """Remove so many characters of text from the end of a list of nodes.

        The old nodes stay as they are, because others can use them too.
        """
        while length > 0 and nodes and isinstance(nodes[-1], Text):
            text = str(nodes.pop())
            if len(text) > length:
                nodes.append(Text(text[:-length]))
            length -= len(text)
        if length > 0 and nodes and is_open(nodes[-1]):
            nodes[-1] = node = copy(nodes[-1])
            node.contents = parse_anything([node.contents])  # With a list of its own
            cls._cut_end(node.contents.nodes, length)

    def _get_spacing_conventions(
        self, use_names: bool
    ) -> tuple[str | None, str | None]:
        """Try to determine the whitespace conventions for parameters.

        This will examine the existing parameters and use
        :meth:`_select_theory` to determine if there are any preferred styles
        for how much whitespace to put before or after the value.
        """
        before_theories: defaultdict[str, int] = defaultdict(int)
        after_theories: defaultdict[str, int] = defaultdict(int)
        for param in self.params:
            if not param.showkey:
                continue
            text = str(param.name if use_names else param.value)
            before, after = self._get_spacing(text)
            if before or text.strip(whitespace):
                # The space in front of an empty value is often left out
                before_theories[before] += 1
            elif after and "\n" not in after:
                continue  # This can also be the space in front of an empty value
            if not use_names and param is self.params[-1]:
                # Unlike the other values and the name of the template, the last one
                # has no pipe after it, so its whitespace says little about them
                if after_theories:
                    continue
                after = self._get_spacing(self.name)[1] or after
            after_theories[after] += 1

        before = self._select_theory(before_theories)
        after = self._select_theory(after_theories)
        return before, after

    def _align_name(self, name: str, space: str | None) -> str | None:
        """Return the whitespace between a new *name* and its equal sign.

        If the equal signs of the other parameters are in one column, the new one
        goes there too. Otherwise, this is *space*, the most common whitespace.
        """
        names = [str(param.name) for param in self.params if param.showkey]
        widths = Counter(len(other) for other in names)
        width = self._select_theory(widths)
        same = sum(self._get_spacing(other)[1] == space for other in names)
        if width is None or widths[width] <= same or "\n" not in str(self):
            return space
        return " " * max(width - len(name), 1)

    def _move_end(self, space: str | None, value: Wikicode) -> str | None:
        """Return the whitespace before the closing braces for a new *value*.

        The parameter that has been the last one gets *space* there instead, since
        a pipe follows it now. If its key is hidden, it keeps the whitespace, which
        is a part of its value then.
        """
        if not self.params:
            return None
        last = self.params[-1]
        end = self._get_spacing(last.value)[1]
        if not last.showkey:
            return end
        if "\n" in self._get_spacing(value)[1]:  # That can be in front of the braces
            if space is not None and not (space and end.endswith(space)):
                self._change_end(last.value, space)
            return None
        if not space and "\n" not in end and last.value == end:
            return ""  # This is in front of an empty value
        if space is None:
            return end.lstrip(" \t")  # Only keep the line end
        self._change_end(last.value, space)
        return end

    @classmethod
    def _has_markup_with_equals(cls, code: Wikicode, in_tag: bool = False) -> bool:
        """Return whether *code* has a tag with an equal sign that counts.

        It cannot be escaped there, so the parameter has to show its key. This leaves
        out templates, wikilinks, comments, and tags like ``<ref>``, also inside of
        another tag, because MediaWiki knows them before it looks for one.
        """
        for node in code.nodes:
            if isinstance(node, Tag):
                if not is_parsable(str(node.tag)) or is_separate(str(node.tag)):
                    continue
                if any(attr.value is not None for attr in node.attributes):
                    return True
                parts, inside = [node.contents], in_tag or not is_transparent(node)
            elif isinstance(node, ExternalLink):
                parts, inside = [node.url, node.title], in_tag
            elif in_tag and isinstance(node, Text) and "=" in node:
                return True
            else:
                continue
            if any(p and cls._has_markup_with_equals(p, inside) for p in parts):
                return True
        return False

    @classmethod
    def _ends_with_brace(cls, code: Wikicode) -> bool:
        """Return whether *code* ends with a brace that could close the template."""
        if not code.nodes:
            return False
        node = code.nodes[-1]
        if isinstance(node, ExternalLink) and not node.brackets:
            return cls._ends_with_brace(node.url)
        if is_open(node):
            return cls._ends_with_brace(node.contents)
        return not isinstance(node, (Argument, Template)) and node.endswith("}")

    def _fix_dependendent_params(self, i: int) -> None:
        """Unhide keys if necessary after removing the param at index *i*."""
        if not self.params[i].showkey:
            for param in self.params[i + 1 :]:
                if not param.showkey:
                    param.showkey = True

    def _index_of(self, needle: Parameter | str) -> int:
        """Return the index of *needle*, either a parameter or a name.

        Other parameters can have the same text, so *needle* itself comes first.
        """
        if not isinstance(needle, Parameter):
            needle = self.get(needle)
        for i, param in enumerate(self.params):
            if param is needle:
                return i
        return self.params.index(needle)

    def _needs_shown_key(self, number: int, index: int) -> bool:
        """Return whether parameter *number* needs a visible key at *index*.

        Parameters with hidden keys are numbered by their position. If one with
        a lower number would follow the new parameter, hiding the new key too
        would swap their numbers.
        """
        return any(
            not param.showkey and int(str(param.name)) < number
            for param in self.params[index:]
        )

    def _remove_all(self, indexes: list[int]) -> None:
        """Remove the parameters at *indexes*, which are in ascending order.

        If the last one is among them, the closing braces keep the whitespace in front
        of them, unless it would become a part of a value with a hidden key. If there
        is only a pipe, as in ``|}}`` on a line of its own, they keep that line.
        """
        if not indexes:
            return
        at_end = indexes[-1] == len(self.params) - 1
        end = self._get_spacing(self.params[-1].value)[1] if at_end else ""
        only_pipe = not self.params[-1].strip()
        for i in indexes:
            self._fix_dependendent_params(i)
        for i in reversed(indexes):
            self.params.pop(i)
        if at_end and self.params and self.params[-1].showkey:
            value = self.params[-1].value
            if not only_pipe or "\n" not in self._get_spacing(value)[1]:
                self._change_end(value, end)
            if self._ends_with_brace(value):
                value.append(" ")

    @property
    def name(self) -> Wikicode:
        """The name of the template, as a :class:`.Wikicode` object."""
        return self._name

    @name.setter
    def name(self, value: Any) -> None:
        self._name = parse_anything(value)

    @property
    def params(self) -> list[Parameter]:
        """The list of parameters contained within the template."""
        return self._params

    def has(self, name: str | Any, ignore_empty: bool = False) -> bool:
        """Return ``True`` if any parameter in the template is named *name*.

        Plain whitespace around the name is ignored. As in MediaWiki, a no-break
        space or a wide one is a part of the name.

        With *ignore_empty*, ``False`` will be returned even if the template
        contains a parameter with the name *name*, if the parameter's value
        is empty. Note that a template may have multiple parameters with the
        same name, but only the last one is read by the MediaWiki parser.
        Comments in a name are ignored, as by MediaWiki.
        """
        name = self._clean_name(name)
        for param in self.params:
            if self._clean_name(param.name) == name:
                if ignore_empty and not param.value.strip():
                    continue
                return True
        return False

    def has_param(self, name: str | Any, ignore_empty: bool = False) -> bool:
        """Alias for :meth:`has`."""
        return self.has(name, ignore_empty)

    @overload
    def get(self, name: str | Any) -> Parameter: ...

    @overload
    def get(self, name: str | Any, default: T) -> Parameter | T: ...

    def get(self, name: str | Any, default: T = _UNSET) -> Parameter | T:
        """Get the parameter whose name is *name*.

        The returned object is a :class:`.Parameter` instance. Raises
        :exc:`ValueError` if no parameter has this name. If *default* is set,
        returns that instead. Since multiple parameters can have the same name,
        we'll return the last match, since the last parameter is the only one
        read by the MediaWiki parser. Spaces around the name are treated as in
        :meth:`has`.
        """
        name = self._clean_name(name)
        for param in reversed(self.params):
            if self._clean_name(param.name) == name:
                return param
        if default is _UNSET:
            raise ValueError(name)
        return default

    def __getitem__(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, name: str | Any
    ) -> Parameter:
        return self.get(name)

    def add(
        self,
        name: Any,
        value: Any,
        showkey: bool | None = None,
        before: Parameter | str | None = None,
        after: Parameter | str | None = None,
        preserve_spacing: bool = True,
    ) -> Parameter:
        """Add a parameter to the template with a given *name* and *value*.

        *name* and *value* can be anything parsable by
        :func:`.utils.parse_anything`; pipes and equal signs are automatically
        escaped from *value* when appropriate. This is only done in text, links,
        italics, bold, and the contents of HTML tags like ``<b>``. A pipe in an
        attribute of a tag or in a table still ends the parameter on the wiki, and all
        other markup in *value* works as usual. So escape a text first if it comes from
        somewhere else, like the title of a web page.

        If *name* is already a parameter in the template, we'll replace its
        value.

        If *showkey* is given, this will determine whether or not to show the
        parameter's name (e.g., ``{{foo|bar}}``'s parameter has a name of
        ``"1"`` but it is hidden); otherwise, we'll make a safe and intelligent
        guess.

        If *before* is given (either a :class:`.Parameter` object or a name),
        then we will place the parameter immediately before this one.
        Otherwise, it will be added at the end. If *before* is a name and
        exists multiple times in the template, we will place it before the last
        occurrence. If *before* is not in the template, :exc:`ValueError` is
        raised. The argument is ignored if *name* is an existing parameter.

        If *after* is given (either a :class:`.Parameter` object or a name),
        then we will place the parameter immediately after this one. If *after*
        is a name and exists multiple times in the template, we will place it
        after the last occurrence. If *after* is not in the template,
        :exc:`ValueError` is raised. The argument is ignored if *name* is an
        existing parameter. Only one of *before* and *after* can be given.

        If *preserve_spacing* is ``True``, we will try to preserve whitespace
        conventions around the parameter, whether it is new or we are updating
        an existing value. It is disabled for parameters with hidden keys,
        since MediaWiki doesn't strip whitespace in this case. Whitespace that
        *name* or *value* has at an end is used there instead. A new parameter at
        the end can also change the whitespace after the value before it, which
        has a pipe after it from then on.
        """
        # The given object stays as it is, because it can be in use elsewhere
        name, value = parse_anything(name), parse_anything([value])
        value = self._surface_escape(value, "|")
        # Functions like {{#if:}} and {{gender:}} have no names, and print the key
        if (
            showkey is None
            and ":" not in self.name
            and self._has_markup_with_equals(value)
        ):
            showkey = True

        if self.has(name):
            for param in self.params:
                if self._clean_name(param.name) == self._clean_name(name):
                    # The old value stays as it is, because it can be used elsewhere too
                    param.value = [param.value]
            self.remove(name, keep_field=True)
            existing = self.get(name)
            if showkey is not None:
                if showkey:  # Hidden numbers after this one would change
                    self._fix_dependendent_params(self._index_of(existing))
                existing.showkey = showkey
            if not existing.showkey:
                value = self._surface_escape(value, "=")
            if preserve_spacing and existing.showkey:
                before_v, after_v = map(str, existing.value.nodes)
                if existing is self.params[-1] and self._ends_with_brace(value):
                    after_v = after_v or " "
                value = self._add_spacing(before_v, value, after_v)
            existing.value = value
            return existing

        if before is not None:
            assert after is None, "Cannot set a value for both 'before' and 'after'"
            index = self._index_of(before)
        elif after is not None:
            index = self._index_of(after) + 1
        else:
            index = len(self.params)

        if showkey is None:
            if Parameter.can_hide_key(name):
                int_keys = set()
                for param in self.params:
                    if not param.showkey:
                        int_keys.add(int(str(param.name)))
                expected = min(set(range(1, len(int_keys) + 2)) - int_keys)
                if str(expected) == name.strip():
                    showkey = self._needs_shown_key(expected, index)
                else:
                    showkey = True
            else:
                showkey = True
        if not showkey:
            value = self._surface_escape(value, "=")

        if preserve_spacing and showkey:
            before_n, after_n = self._get_spacing_conventions(use_names=True)
            before_v, after_v = self._get_spacing_conventions(use_names=False)
            name = self._add_spacing(before_n, name, None)
            name = self._add_spacing(None, name, self._align_name(str(name), after_n))
            if index == len(self.params):
                after_v = self._move_end(after_v, value)
                if not after_v and self._ends_with_brace(value):
                    after_v = " "
            if not value and after_v and "\n" not in after_v:
                before_v = None  # One of them is enough if nothing is in between
            value = self._add_spacing(before_v, value, after_v)

        param = Parameter(name, value, showkey)
        self.params.insert(index, param)
        return param

    def update(self, params: Mapping[Any, Any], **kwargs: Any) -> None:
        """Update the template with multiple parameters at once.

        - *params*: A dictionary mapping parameter names to values.
        - *kwargs*: Optional arguments that will be applied to all parameters, matching
          the same arguments in :meth:`add` (*showkey*, *before*, *after*,
          *preserve_spacing*). New parameters are added in the order of *params*.
        """
        for name, value in params.items():
            count = len(self.params)
            param = self.add(name, value, **kwargs)
            if kwargs.get("after") is not None and len(self.params) > count:
                kwargs["after"] = param  # The next one goes behind this one

    def __setitem__(self, name: Any, value: Any) -> Parameter:
        return self.add(name, value)

    def remove(self, param: Parameter | str | int, keep_field: bool = False) -> None:
        """Remove a parameter from the template, identified by *param*.

        If *param* is a :class:`.Parameter` object, it will be matched exactly,
        otherwise it will be treated like the *name* argument to :meth:`has`
        and :meth:`get`.

        If *keep_field* is ``True``, we will keep the parameter's name, but
        blank its value. Otherwise, we will remove the parameter completely.

        When removing a parameter with a hidden name, subsequent parameters
        with hidden names will be made visible. For example, removing ``bar``
        from ``{{foo|bar|baz}}`` produces ``{{foo|2=baz}}`` because
        ``{{foo|baz}}`` is incorrect. When removing the last parameter, the
        closing braces keep the whitespace in front of them.

        If the parameter shows up multiple times in the template and *param* is
        not a :class:`.Parameter` object, we will remove all instances of it
        (and keep only one if *keep_field* is ``True`` - either the one with a
        hidden name, if it exists, or the first instance).
        """
        if isinstance(param, Parameter):
            indexes = next(
                ([i] for i, par in enumerate(self.params) if par is param), []
            )
        else:
            param = self._clean_name(param)
            indexes = [
                i
                for i, par in enumerate(self.params)
                if self._clean_name(par.name) == param
            ]
        if not indexes:
            raise ValueError(param)
        kept = None
        if keep_field:
            hidden = [i for i in indexes if not self.params[i].showkey]
            index = hidden[0] if hidden else indexes[0]
            indexes.remove(index)
            kept = self.params[index]
        self._remove_all(indexes)
        if kept is not None:
            self._blank_param_value(kept.value)

    def __delitem__(self, param: Parameter | str) -> None:
        return self.remove(param)
