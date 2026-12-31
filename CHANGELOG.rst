Changelog
=========

v0.7.4
------

Unreleased

Existing code can notice some of these changes:

- Italics and bold are read line by line, with the rules of MediaWiki. Without an
  end on their line, they go on to the end of it, or of the parameter, table cell,
  or link they are in. ``strip_code()`` leaves out such ticks, and filters with
  ``recursive=False`` do not find what follows them, because it is in the ``Tag``.
  Its ``closing_wiki_markup`` is ``None``, and it can be empty.
- HTML tags like ``<b>`` are read with the rules of MediaWiki too, after everything
  else. Without an end tag, they are ``Tag`` nodes that go on to the end of what they
  are in. ``implicit`` is ``True`` for these, which now also matters for a tag with
  contents. To remove such a tag is to remove all of that, and filters with
  ``recursive=False`` do not find what is in it. An end tag without a start tag is a
  ``Tag`` with ``invalid`` set. ``strip_code()`` leaves out these tags, but not what is
  in them.
- Tags around a large part of a page are found more often, even if something in them is
  broken. ``get_sections()`` does not find the headings in them.
- A pipe or an equals sign in italics, bold, or such a tag separates parameters, so
  ``{{foo|<b>a|b</b>}}`` has two of them.
- Italics, bold, and tags like ``<b>`` that overlap with something are split. So are
  tags without an end tag before a heading, which go on in its title and after it, so
  that ``get_sections()`` finds all sections. The parts after the first one have the new
  attribute ``continued``, and no start in the text.
- A line like ``== foo ==`` in the value of a template parameter is a ``Heading``.
- A comment without an end is a ``Comment`` that holds the rest of the page.
  Nothing in it is found, and to remove it is to remove all of that.
- Tags like ``<li>`` and ``<td>`` without an end tag are ``Tag`` nodes, and what
  follows them is not in their contents.
- The title of an external link can start with a space of another kind, like
  the wide one (U+3000), because the URL ends there now.
- Such a space is a part of the names of parameters and attributes, so ``has("bar")``
  is false for ``{{foo|\u3000bar=baz}}``. After a line end in the name of a template,
  like in ``{{foo\n\u3000|bar}}``, it makes the template text, unless there is a colon in
  the name. Both are as in MediaWiki.
- The first argument of a parser function is read like the others, so
  ``{{#if:http://example.com|a}}`` has an external link in it.
- ``strip_code()`` keeps line ends inside of tags, links, and table cells, so
  cells on lines of their own are not stuck together any more.
- ``Template.add()`` and ``update()`` space and line up a new parameter like the
  others, which can also change the whitespace at the end of the one before it.
  ``remove()`` keeps the whitespace before the closing braces if it takes the
  last parameter.
- ``Template.add()`` copies the list of nodes of its value. What is appended to a
  ``Wikicode`` object after it was given to ``add()`` is not in the template.
- A loop over ``ifilter()`` does not visit what it adds next to the current node
  any more, also inside of other nodes and with ``recursive=False``. One that
  replaces the first match in a text, and counts on meeting the rest of the text
  again, now changes only this first match.
- ``Wikicode.insert()`` and ``Template.update()`` with ``after`` keep the order
  of what they are given. Code that turns it around itself is wrong now.
- ``replace()``, ``insert_before()``, and ``insert_after()`` take the same values
  for a part of a node as for a whole one, so ``None`` writes nothing there, and
  a ``float`` raises a ``ValueError``.
- ``Template.add()`` shows the number of a new parameter if hiding it would swap
  it with another one: ``add("2", "c", before="1")`` makes ``{{a|2=c|b}}`` of
  ``{{a|b}}`` instead of ``{{a|c|b}}``. ``showkey=False`` still hides it.
- ``Template.add()`` raises a ``ValueError`` if ``before`` or ``after`` is an
  empty string, and ``Wikicode.insert()`` a ``TypeError`` for ``None``.

All changes:

- Fix C tokenizer rejecting tags with a newline after the name. (#379)
- Fix the pure-Python tokenizer treating some trailing punctuation as part of
  free external links. (#378)
- Fix C tokenizer allowing double quotes in tag names, like ``<ref"/>``. (#381)
- Fix C tokenizer reading past a buffer for HTML entities with eight letters or
  digits. It treated ``&thetasym;`` as an entity or as text at random, and could
  write other characters into numbers.
- Fix a line with very many equals signs overflowing the stack, which crashed the
  process with the C tokenizer.
- Fix crashes and wrong results when the C tokenizer runs out of memory. After
  any error it can be used again.
- Fix the pure-Python tokenizer raising a ``ValueError`` for HTML entities with
  thousands of digits.
- Speed up parsing HTML entities with very many zeros.
- Fix ``strip_code()`` and ``matches()`` raising a ``ValueError`` for HTML entities
  with thousands of zeros, and ``strip_code()`` returning characters for entities
  like ``&#xD800;`` that cannot be saved as UTF-8.
- Fix signals such as Ctrl-C not stopping the C tokenizer inside of tags.
- Speed up ``Template.add()`` and ``remove()`` with ``keep_field=True`` if a value has
  very many spaces in it.
- Fix the pure-Python tokenizer raising a ``ParserError`` for some unfinished
  tags.
- Fix pages with a thousand or more braces in a row raising a ``RecursionError``
  when they are parsed or turned back into text, and the C tokenizer reading more
  than 255 of them in another way than the pure-Python one.
- Fix ``Wikicode.get_sections()`` returning only the first section when ``levels`` is a generator. (#383)
- Fix ifilter/filter skipping the next sibling when a matched node is removed
  during iteration, for nested nodes and with ``recursive=False``. (#241)
- Fix editing a section from ``Wikicode.get_sections()`` causing the sections next
  to it to gain or lose nodes, which could corrupt the page in later edits. (#384)
- Fix ``Template.add()`` swapping the numbers of parameters when a new one is put
  before others with hidden keys. (#385)
- Fix ``Template.add()`` ignoring ``before`` and ``after`` when the parameter has an empty value. (#382)
- Fix slices of a list of nodes that go past its ends, like ``code.nodes[0:2]``
  for a single node, and ``copy()`` and ``clear()`` of a slice. A slice with a
  step is a copy now. (#226, #227)
- Fix ``Wikicode.insert()`` turning several nodes around at a negative index or
  one past the end, and ``Wikicode.append()`` never ending when a page or its
  last section is appended to the page.
- Fix ``replace``, ``insert_before``, and ``insert_after`` writing the Python
  text of a value, like ``None`` or a list, when only a part of a node is
  replaced. Values that cannot be parsed raise a ``ValueError`` there too.
- Fix ``Wikicode.matches()`` not matching a name with its own text if it starts
  with ``#``, ``:``, ``*``, or ``;``, like ``#invoke:Foo``. (#231, #287)
- Fix ``Wikicode.matches()`` not knowing most of the spaces that MediaWiki allows in
  page names, like the no-break space, and several spaces or underscores in a row.
- Fix tags, table markup, and names of parameters being found next to other spaces than
  those of ASCII, like the wide one (U+3000), and templates with such a space after a
  line end in their name. MediaWiki takes these for text there.
- Fix ``Wikicode.strip_code()`` joining words that only a line end separates,
  like the cells of a table.
- Fix ``Template.add()`` putting a parameter next to the first one with the
  same text instead of the one given as ``before`` or ``after``.
- Space and line up a new parameter from ``Template.add()`` like the others,
  and keep the whitespace before the closing braces there. Whitespace that a name
  or value has itself is used instead of being added to. (#155)
- Accept a mapping of names to values as ``params`` of ``Template()``. (#319)
- Fix ``Template.update()`` adding parameters in reverse order with ``after``.
- Fix setting ``Tag.wiki_markup`` changing only one half of bold and italics,
  and adding markup after table cells and rows.
- Fix the first attribute of a table cell or caption being added without the
  pipe after it. (#215)
- Fix ``copy.deepcopy()`` raising a ``RecursionError`` for deeply nested
  wikicode, and make it faster. (#317)
- Fix ``Template.has()``, ``get()``, ``add()``, and ``remove()`` not finding a
  parameter with a comment in its name.
- Fix ``Template.add()`` losing a value that is in the template already, like
  the changed value of the same parameter.
- Fix ``Template.add()`` not escaping pipes and equal signs in external links,
  which ended the parameter or gave it another name.
- Fix ``Template.add()`` with ``showkey=True`` changing the numbers of the
  parameters after it.
- Keep the whitespace before the closing braces when ``Template.remove()``
  takes the last parameter.
- Fix the pure-Python tokenizer adding empty ``Text`` nodes to external links.
- Document how to work with tables. (#93)
- Add more examples to the documentation, such as for sections, links, tags,
  and text without markup. (#298, #300, #366)
- Say in the documentation of ``Text`` what the parser reads as text. (#346)
- Correct the documentation of ``strip_code()``, ``get_sections()``,
  ``Template.add()``, and ``ifilter()``, and explain ``matches``, copying a
  page, and punctuation at the end of a URL in a template. (#52, #241, #293,
  #317, #333)
- Give the class ``Wikicode`` its real name in the documentation.
- Run the examples of the README and the usage page as tests.
- Fix a compiled regex raising a ``ValueError`` as ``matches`` of the
  ``filter`` methods and of ``get_sections()``.
- Show the key of a value in ``Template.add()`` if a tag in it has an equal
  sign, which gave the parameter another name.
- Fix ``Tag.add()`` and setting ``Attribute.value`` writing a value that ends at a
  quotation mark inside of it. The other kind of quotes is used now.
- Fix ``Template.add()`` raising a ``ValueError`` for a new parameter whose name is
  a number with thousands of digits.
- Speed up parsing, the ``filter`` methods, finding what to replace or remove, and
  getting a node of a section by its index. The ``filter`` methods can also
  search trees that are nested deeper than Python's recursion limit.
- Fix ``replace`` and the methods like it finding a string across the end and the
  start of a list of nodes, or raising an ``IndexError`` for a string of
  several nodes.
- Fix ``replace`` and the methods like it not finding a node without text inside of
  a value without text.
- Fix a crash if ``__init__()`` of a C tokenizer is called while it works.
- Fix C tokenizer dropping everything after a NUL character. (#355, #367)
- Add the URI schemes ``matrix:`` and ``wikipedia://``. (#201)
- Fix external links being made from a URI scheme without a host, like
  ``http://.`` or ``[http://"a" b]``. (#196)
- Fix parsing of external links with an IP address in brackets, like
  ``http://[2001:db8::1]/``. (#203)
- Fix C tokenizer losing italics after a closing tag with a ``<`` in it.
- Fix tags with a backslash in the name, like ``<b\>``, being parsed as tags.
- Speed up the C tokenizer on pages with many unfinished end tags in tags like
  ``<nowiki>``.
- Fix something like ``<1%`` being tried as a tag, which could hide templates after
  it and leave the quotes in the values of attributes.
- Fix tags like ``<br/ >`` and ``<hr/ >``, with a space between the slash and
  the bracket, being read as text.
- Fix a template being read as text if a parameter has two templates or
  arguments next to each other before an equals sign or a heading, like
  ``{{a|{{b}}{{c}}=d}}``.
- Fix ``<li>``, ``<dd>``, ``<dt>``, ``<td>``, ``<th>``, and ``<tr>`` without an
  end tag hiding the end of the template, link, or table around them, and all
  markup after a hundred of them. (#282)
- Fix markup without an end inside of ``<ref>``, ``<references>``, ``<poem>``,
  and ``<indicator>`` going on after their end tag, which hid the reference and
  sometimes the template around it. (#249)
- Fix comments that are never closed being read as text, so that what they hide
  on the wiki was found. ``Comment`` has the new attribute ``closed`` for them.
  (#255, #256)
- Speed up parsing pages on which templates inside of each other have no end.
  (#364)
- Fix parser functions being treated as text if their first argument has
  brackets, angle brackets, or line breaks in it, like ``{{#ifexpr:1<=2|a}}``.
  (#211, #251, #370, #371, #372, #375)
- Fix templates ending too early after something in a parameter that looks like
  a template or link but is none, like ``{{A}, {B}}``. (#137, #186, #290)
- Fix links being treated as text if there is a ``<`` or ``>`` after the ``#``
  in their title. (#211)
- Fix italics and bold hiding the end of what they are in, such as a line, a
  template, a parameter, a link, or a table cell. They could go on over the
  headings, templates, and tables after them. (#40, #168, #217, #311, #332, #353)
- Fix lines with an apostrophe before or after italics or bold, and italics and
  bold that overlap or have no end, being read in another way than by MediaWiki.
  (#40, #353)
- Fix HTML tags that cross each other or have no end being read as text, and pipes,
  links, headings, and table cells in tags being hidden by them. (#40)
- Fix an HTML tag with a quote that is not closed going on over other tags. As in
  MediaWiki, no HTML tag can have a ``<`` in it.
- Fix a start tag ending with a comment that is in it.
- Fix only one colon ending a term if there are several ``;`` at the start of the
  line. (#40)
- Fix external links going on after ``&lt;`` and ``&gt;``, and those without brackets
  after ``&nbsp;``. (#40)
- Fix table cells losing the text before a pipe if there is a link in it.
- ``get_tree()`` leaves out the start or end of a tag if it is not in the text.
- Speed up parsing pages with many tags that have no end tag.
- Fix ``''`` in the title of a wikilink, or in the name of a template or argument,
  being read as italics. It is a part of the name there.
- ``Template.add()`` escapes pipes and equals signs in italics, bold, and HTML tags
  too.
- Fix lines with text after the last equals sign being treated as headings.
  (#55)
- Fix tables after colons being treated as text, and the same for lists,
  headings, horizontal rules, and tables after a comment at the start of a
  line. (#144, #271)
- Fix URLs going on after other spaces than a normal one, like the wide space
  on Japanese pages (U+3000).
- Fix a new title of an external link being joined to its URL if there was no
  space before the old one, as in ``[http://a.b''c'']``.
- Fix the C tokenizer reading some very deeply nested tables in another way
  than the pure-Python one.
- Fix ``<nowiki>`` and tags like it going on after an end tag that has a line break
  in front of its bracket.
- Document more differences to MediaWiki, such as pipes in tags and very
  deeply nested markup.

v0.7.3
------

Released December 8, 2026

- Add support for Python 3.14 and 3.15.
- Drop support for end-of-life Python 3.9 and 3.10.
- Allow the C tokenizer to run without the GIL on free-threaded Python builds.
  (#343, #376)
- Fix C tokenizer bugs. (#352, #356, #360, #361)

v0.7.2
------

Released July 1, 2025

- Fix building on non-CPython implementations like PyPy. (#341)
- Improve typing.

v0.7.1
------

Released June 30, 2025

- Modernize packaging.
- Explicitly support ``$WITH_EXTENSION`` / ``$WITHOUT_EXTENSION`` to control
  whether the C tokenizer should be built.
- Fix building in C23 (e.g. in GCC 15). (#340)

v0.7.0
------

Released June 28, 2025

- Dropped support for end-of-life Python 3.8.
- Added support for Python 3.13.
- Added type hints and fixed various type-checker complaints. (#338)
- Added ``after`` parameter to ``Template.add()``. (#281, #315)
- Added ``Template.update()`` method to set multiple parameters at once. (#337)

v0.6.6
------

Released January 4, 2024

- Dropped support for end-of-life Python 3.7.
- Added support for Python 3.12.
- Raised nested node depth limit from 40 to 100 to match current MediaWiki.
  (#313)

v0.6.5
------

Released September 5, 2023

- Dropped support for end-of-life Python 3.6.
- Added support for Python 3.11.
- Fixed parsing of leading zeros in named HTML entities. (#288)
- Fixed memory leak parsing tags. (#303)
- Fixed pickling ``SmartList`` objects. (#289)

v0.6.4
------

Released February 14, 2022

- Dropped support for end-of-life Python 3.5.
- Added support for Python 3.10. (#278)
- Fixed a regression in v0.6.2 that broke parsing of nested wikilinks in file
  captions. For now, the parser will interpret nested wikilinks in normal links
  as well, even though this differs from MediaWiki. (#270)

v0.6.3
------

Released September 2, 2021

- Added Linux AArch64 wheels. (#276)
- Fixed C integer conversion, manifesting as parsing errors on big-endian
  platforms. (#277)

v0.6.2
------

Released May 16, 2021

- Improved parsing of external links. (#232)
- Fixed parsing of nested wikilinks.
- Ported tests to pytest. (#237)
- Moved mwparserfromhell package to src/ dir.
- There was no 0.6.1 release due to a packaging error.

v0.6
----

Released December 21, 2020

Thanks to everyone for their patience with this release!

- Breaking change: dropped support for end-of-life Python 2.7 and 3.4.
- Added support for Python 3.8 and 3.9.
- Added binary wheels for Linux and macOS.
- Updated ``Wikicode.matches()`` to recognize underscores as being equivalent
  to spaces. (#216)
- Added a ``default`` parameter to ``Template.get()``, and implement dict-style
  item access for template parameters. (#252)
- Fixed a rare parsing bug involving deeply nested style tags. (#224)
- Fixed parsing of section headings inside templates. (#233)
- Updated HTML tag definitions.
- Internal refactoring and cleanup.

v0.5.4
------

Released May 15, 2019

- Fixed an unlikely crash in the C tokenizer when interrupted while parsing
  a heading.

v0.5.3
------

Released March 30, 2019

- Fixed manual construction of ``Node`` objects, previously unsupported. (#214)
- Fixed ``Wikicode`` transformation methods (``Wikicode.replace()``,
  ``Wikicode.remove()``, etc.) when passed an empty section as an argument.
  (#212)
- Fixed the parser getting stuck inside malformed tables. (#206)

v0.5.2
------

Released November 1, 2018

- Dropped support for end-of-life Python versions 2.6, 3.2, 3.3. (#199, #204)
- Fixed signals getting stuck inside the C tokenizer until parsing finishes,
  in pathological cases. (#206)
- Fixed ``<wbr>`` not being considered a single-only tag. (#200)
- Fixed a C tokenizer crash on Python 3.7 when compiled with assertions. (#208)
- Cleaned up some minor documentation issues. (#207)

v0.5.1
------

Released March 3, 2018

- Improved behavior when adding parameters to templates (via ``Template.add()``)
  with poorly formatted whitespace conventions. (#185)
- Fixed the parser getting stuck in deeply nested HTML tags with unclosed,
  quoted attributes. (#190)

v0.5
----

Released June 23, 2017

- Added ``Wikicode.contains()`` to determine whether a ``Node`` or ``Wikicode``
  object is contained within another ``Wikicode`` object.
- Added ``Wikicode.get_ancestors()`` and ``Wikicode.get_parent()`` to find all
  ancestors and the direct parent of a ``Node``, respectively.
- Fixed a long-standing performance issue with deeply nested, invalid syntax
  (issue #42). The parser should be much faster on certain complex pages. The
  "max cycle" restriction has also been removed, so some situations where
  templates at the end of a page were being skipped are now resolved.
- Made ``Template.remove(keep_field=True)`` behave more reasonably when the
  parameter is already empty.
- Added the ``keep_template_params`` argument to ``Wikicode.strip_code()``. If
  ``True``, then template parameters will be preserved in the output.
- ``Wikicode`` objects can now be pickled properly (fixed infinite recursion
  error on incompletely-constructed ``StringMixIn`` subclasses).
- Fixed the behavior of ``Wikicode.matches()`` on iterables besides lists and
  tuples.
- Fixed ``len()`` sometimes raising ``ValueError`` on empty node lists.
- Fixed a rare parsing bug involving self-closing tags inside the attributes of
  unpaired tags.
- Fixed release script after changes to PyPI.

v0.4.4
------

Released December 30, 2016

- Added support for Python 3.6.
- Fixed parsing bugs involving:

  - wikitables nested in templates;
  - wikitable error recovery when unable to recurse;
  - templates nested in template parameters before other parameters.
- Fixed parsing file-like objects.
- Made builds deterministic.
- Documented caveats.

v0.4.3
------

Released October 29, 2015

- Added Windows binaries for Python 3.5.
- Fixed edge cases involving wikilinks inside of external links and vice versa.
- Fixed a C tokenizer crash when a keyboard interrupt happens while parsing.

v0.4.2
------

Released July 30, 2015

- Fixed setup script not including header files in releases.
- Fixed Windows binary uploads.

v0.4.1
------

Released July 30, 2015

- The process for building Windows binaries has been fixed, and these should be
  distributed along with new releases. Windows users can now take advantage of
  C speedups without having a compiler of their own.
- Added support for Python 3.5.
- ``<`` and ``>`` are now disallowed in wikilink titles and template names. This
  includes when denoting tags, but not comments.
- Fixed the behavior of ``preserve_spacing`` in ``Template.add()`` and
  ``keep_field`` in ``Template.remove()`` on parameters with hidden keys.
- Removed ``_ListProxy.detach()``. ``SmartList`` objects now use weak
  references and their children are garbage-collected properly.
- Fixed parser bugs involving:

  - templates with completely blank names;
  - templates with newlines and comments.
- Heavy refactoring and fixes to the C tokenizer, including:

  - corrected a design flaw in text handling, allowing for substantial speed
    improvements when parsing long strings of plain text;
  - implemented new Python 3.3
    `PEP 393 <https://peps.python.org/pep-0393/>`_ Unicode APIs.
- Fixed various bugs in ``SmartList``, including one that was causing memory
  issues on 64-bit builds of Python 2 on Windows.
- Fixed some bugs in the release scripts.

v0.4
----

Released May 23, 2015

- The parser now falls back on pure Python mode if C extensions cannot be
  built. This fixes an issue that prevented some Windows users from installing
  the parser.
- Added support for parsing wikicode tables (patches by David Winegar).
- Added a script to test for memory leaks in ``scripts/memtest.py``.
- Added a script to do releases in ``scripts/release.sh``.
- ``skip_style_tags`` can now be passed to ``mwparserfromhell.parse()``
  (previously, only ``Parser.parse()`` allowed it).
- The ``recursive`` argument to the filter methods of ``Wikicode`` now accepts
  a third option, ``RECURSE_OTHERS``, which recurses over all children except
  instances of ``forcetype`` (for example,
  ``code.filter_templates(code.RECURSE_OTHERS)`` returns all un-nested
  templates).
- The parser now understands HTML tag attributes quoted with single quotes.
  When setting a tag attribute's value, quotes will be added if necessary. As
  part of this, the ``quoted`` attribute of ``Attribute`` has been changed to
  ``quotes``, and is now either a string or ``None``.
- Calling ``Template.remove()`` with a ``Parameter`` object that is not part of
  the template now raises ``ValueError`` instead of doing nothing.
- Parameters with non-integer keys can no longer be created with
  ``showkey=False``, nor have the value of this attribute be set to ``False``
  later.
- ``_ListProxy.destroy()`` has been changed to ``_ListProxy.detach()``, and now
  works in a more useful way.
- If something goes wrong while parsing, ``ParserError`` will now be raised.
  Previously, the parser would produce an unclear ``BadRoute`` exception or
  allow an incorrect node tree to be built.
- Fixed parser bugs involving:

  - nested tags;
  - comments in template names;
  - tags inside of ``<nowiki>`` tags.
- Added tests to ensure that parsed trees convert back to wikicode without
  unintentional modifications.
- Added support for a ``NOWEB`` environment variable, which disables a unit test
  that makes a web call.
- Test coverage has been improved, and some minor related bugs have been fixed.
- Updated and fixed some documentation.

v0.3.3
------

Released April 22, 2014

- Added support for Python 2.6 and 3.4.
- ``Template.has()`` is now passed ``ignore_empty=False`` by default instead of
  ``True``. This fixes a bug when adding parameters to templates with empty
  fields, and is a breaking change if you rely on the default behavior.
- The ``matches`` argument of the filter methods of ``Wikicode`` now accepts a
  function (taking one argument, a ``Node``, and returning a bool) in addition
  to a regex.
- Re-added ``flat`` argument to ``Wikicode.get_sections()``, fixed the order in
  which it returns sections, and made it faster.
- ``Wikicode.matches()`` now accepts a tuple or list of strings or ``Wikicode``
  objects instead of just a single string or ``Wikicode``.
- Given the frequency of issues with the (admittedly insufficient) tag parser,
  there's a temporary ``skip_style_tags`` argument to ``Parser.parse()`` that
  ignores ``''`` and ``'''`` until these issues are corrected.
- Fixed a parser bug involving nested wikilinks and external links.
- C code cleanup and speed improvements.

v0.3.2
------

Released September 1, 2013

- Added support for Python 3.2 (along with current support for 3.3 and 2.7).
- Renamed the first argument of ``Template.remove()`` from ``name`` to
  ``param``, which now accepts ``Parameter`` objects in addition to parameter
  name strings.

v0.3.1
------

Released August 29, 2013

- Fixed a parser bug involving URLs nested inside other markup.
- Fixed some typos.

v0.3
----

Released August 24, 2013

- Added complete support for HTML Tags, including forms like ``<ref>foo</ref>``,
  ``<ref name="bar"/>``, and wiki-markup tags like bold ('''), italics (''), and
  lists (``*``, ``#``, ``;`` and ``:``).
- Added support for ExternalLinks (``http://example.com/`` and
  ``[http://example.com/ Example]``).
- The filter methods of ``Wikicode`` are now passed ``recursive=True`` by
  default instead of ``False``. This is a breaking change if you rely on any
  ``filter()`` methods being non-recursive by default.
- Added ``Wikicode.matches()`` for page/template name comparisons.
- The ``obj`` param of ``Wikicode.insert_before()``,
  ``Wikicode.insert_after()``, ``Wikicode.replace()``, and
  ``Wikicode.remove()`` now accepts other ``Wikicode`` objects and strings
  representing parts of wikitext, instead of just nodes. These methods also
  make all possible substitutions instead of just one.
- Renamed ``Template.has_param()`` to ``Template.has()`` for consistency with
  other methods of ``Template``; ``Template.has_param()`` is now an alias.
- The C tokenizer extension now works on Python 3 in addition to Python 2.7.
- Various bugfixes, internal changes, and cleanup.

v0.2
----

Released June 20, 2013

- The parser now fully supports Python 3 in addition to Python 2.7.
- Added a C tokenizer extension that is significantly faster than its Python
  equivalent. It is enabled by default (if available) and can be toggled by
  setting ``mwparserfromhell.parser.use_c`` to a boolean value.
- Added a complete set of unit tests covering parsing and wikicode
  manipulation.
- Renamed ``Wikicode.filter_links()`` to ``Wikicode.filter_wikilinks()``
  (applies to ifilter as well).
- Added filter methods for Arguments, Comments, Headings, and HTMLEntities.
- Added ``before`` param to ``Template.add()``; renamed ``force_nonconformity``
  to ``preserve_spacing``.
- Added ``include_lead`` param to ``Wikicode.get_sections()``.
- Removed ``flat`` param from ``Wikicode.get_sections()``.
- Removed ``force_no_field`` param from ``Template.remove()``.
- Added support for Travis CI.
- Added note about Windows build issue in the README.
- The tokenizer will limit itself to a realistic recursion depth to prevent
  errors and unreasonably long parse times.
- Fixed how some nodes' attribute setters handle input.
- Fixed multiple bugs in the tokenizer's handling of invalid markup.
- Fixed bugs in the implementation of ``SmartList`` and ``StringMixIn``.
- Fixed some broken example code in the README; other copyedits.
- Other bugfixes and code cleanup.

v0.1.1
------

Released September 21, 2012

- Added support for Comments (``<!-- foo -->``) and Wikilinks (``[[foo]]``).
- Added ``Wikicode.ifilter_links()`` and ``Wikicode.filter_links()``.
- Fixed a bug when parsing incomplete templates.
- Fixed ``Wikicode.strip_code()`` to affect the contents of headings.
- Various copyedits in documentation and comments.

v0.1
----

Released August 23, 2012

- Initial release.
