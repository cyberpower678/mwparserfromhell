mwparserfromhell
================

.. image:: https://img.shields.io/coveralls/earwig/mwparserfromhell/main.svg
  :alt: Coverage Status
  :target: https://coveralls.io/r/earwig/mwparserfromhell

**mwparserfromhell** (the *MediaWiki Parser from Hell*) is a Python package
that provides an easy-to-use and outrageously powerful parser for MediaWiki_
wikicode. It supports Python 3.11+.

Developed by Earwig_ with contributions from `Σ`_, Legoktm_, and others.
Full documentation is available on ReadTheDocs_. Development occurs on GitHub_.

Installation
------------

The easiest way to install the parser is from `PyPI`_; you can install the
latest release with ``pip install mwparserfromhell``.

Prebuilt wheels are available on PyPI with a fast, compiled C tokenizer
extension for most environments (Linux x86_64 and arm64, macOS x86_64 and
arm64, Windows x86 and x86_64). If building from source and the C tokenizer
cannot be built, you can fall back to the slower pure-Python implementation by
setting the environment variable ``WITH_EXTENSION=0`` when installing.

To get the latest development version (with `uv`_):

.. code-block:: sh

    git clone https://github.com/earwig/mwparserfromhell.git
    cd mwparserfromhell
    uv sync
    uv run python -c 'import mwparserfromhell; print(mwparserfromhell.__version__)'

The comprehensive test suite can be run with ``pytest``. If using ``uv``, pass
``--reinstall-package`` so updates to the extension module are properly tested:

.. code-block:: sh

    uv run --reinstall-package mwparserfromhell pytest

Usage
-----

Normal usage is rather straightforward (where ``text`` is page text):

.. code-block:: python

  >>> import mwparserfromhell
  >>> wikicode = mwparserfromhell.parse(text)

``wikicode`` is a ``mwparserfromhell.wikicode.Wikicode`` object, which acts
like an ordinary ``str`` object with some extra methods. For example:

.. code-block:: python

  >>> text = "I has a template! {{foo|bar|baz|eggs=spam}} See it?"
  >>> wikicode = mwparserfromhell.parse(text)
  >>> print(wikicode)
  I has a template! {{foo|bar|baz|eggs=spam}} See it?
  >>> templates = wikicode.filter_templates()
  >>> print(templates)
  ['{{foo|bar|baz|eggs=spam}}']
  >>> template = templates[0]
  >>> print(template.name)
  foo
  >>> print(template.params)
  ['bar', 'baz', 'eggs=spam']
  >>> print(template.get(1).value)
  bar
  >>> print(template.get("eggs").value)
  spam

Since nodes can contain other nodes, getting nested templates is trivial:

.. code-block:: python

  >>> text = "{{foo|{{bar}}={{baz|{{spam}}}}}}"
  >>> mwparserfromhell.parse(text).filter_templates()
  ['{{foo|{{bar}}={{baz|{{spam}}}}}}', '{{bar}}', '{{baz|{{spam}}}}', '{{spam}}']

You can also pass ``recursive=False`` to ``filter_templates()`` and explore
templates manually. This is possible because nodes can contain additional
``Wikicode`` objects:

.. code-block:: python

  >>> code = mwparserfromhell.parse("{{foo|this {{includes a|template}}}}")
  >>> print(code.filter_templates(recursive=False))
  ['{{foo|this {{includes a|template}}}}']
  >>> foo = code.filter_templates(recursive=False)[0]
  >>> print(foo.get(1).value)
  this {{includes a|template}}
  >>> print(foo.get(1).value.filter_templates()[0])
  {{includes a|template}}
  >>> print(foo.get(1).value.filter_templates()[0].get(1).value)
  template

Templates can be easily modified to add, remove, or alter params. ``Wikicode``
objects can be treated like lists, with ``append()``, ``insert()``,
``remove()``, ``replace()``, and more. They also have a ``matches()`` method
for comparing page or template names, which takes care of capitalization and
whitespace:

.. code-block:: python

  >>> text = "{{cleanup}} '''Foo''' is a [[bar]]. {{uncategorized}}"
  >>> code = mwparserfromhell.parse(text)
  >>> for template in code.filter_templates():
  ...     if template.name.matches("Cleanup") and not template.has("date"):
  ...         template.add("date", "July 2012")
  ...
  'date=July 2012'
  >>> print(code)
  {{cleanup|date=July 2012}} '''Foo''' is a [[bar]]. {{uncategorized}}
  >>> code.replace("{{uncategorized}}", "{{bar-stub}}")
  >>> print(code)
  {{cleanup|date=July 2012}} '''Foo''' is a [[bar]]. {{bar-stub}}
  >>> print(code.filter_templates())
  ['{{cleanup|date=July 2012}}', '{{bar-stub}}']

You can then convert ``code`` back into a regular ``str`` object (for
saving the page!) by calling ``str()`` on it:

.. code-block:: python

  >>> text = str(code)
  >>> print(text)
  {{cleanup|date=July 2012}} '''Foo''' is a [[bar]]. {{bar-stub}}
  >>> text == code
  True

To get section headings, use ``filter_headings()``. Each ``Heading`` has a
``level`` and a ``title`` (a ``Wikicode`` object):

.. code-block:: python

  >>> text = "== History ==\nText.\n=== [[Early history|Early years]] ===\nMore text."
  >>> code = mwparserfromhell.parse(text)
  >>> headings = code.filter_headings()
  >>> [(heading.level, str(heading.title).strip()) for heading in headings]
  [(2, 'History'), (3, '[[Early history|Early years]]')]
  >>> [heading.title.strip_code().strip() for heading in headings]
  ['History', 'Early years']

Calling ``str()`` on the title preserves its wikitext; ``strip_code()`` removes
markup, and ``strip()`` removes surrounding whitespace. To get section content
as well as headings, use ``get_sections()``.

There are more examples in the documentation on ReadTheDocs_, such as for
sections, links and tables.

Limitations
-----------

While the MediaWiki parser generates HTML and has access to the contents of
templates, among other things, mwparserfromhell acts as a direct interface to
the source code only. This has several implications:

* Syntax elements produced by a template transclusion cannot be detected. For
  example, imagine a hypothetical page ``"Template:End-bold"`` that contained
  the text ``</b>``. While MediaWiki would correctly understand that
  ``<b>foobar{{end-bold}}`` translates to ``<b>foobar</b>``, mwparserfromhell
  has no way of examining the contents of ``{{end-bold}}``. Instead, it would
  treat the bold tag as unfinished, possibly extending further down the page.

* Punctuation at the end of a URL without brackets, such as a colon or a full
  stop, is not read as part of it. This is what MediaWiki does in the text of a
  page. In the value of a template parameter it can be wrong, because the
  template may put the URL in brackets, where the punctuation belongs to it.
  Use ``template.get("url").value`` to get the whole URL.

* Templates adjacent to external links, as in ``http://example.com{{foo}}``,
  are considered part of the link. In reality, this would depend on the
  contents of the template.

* MediaWiki first looks for comments, for templates with their parameters, and for
  tags like ``<ref>``. Links and all other tags come after that, when the comments
  are gone. mwparserfromhell reads everything in one go but italics, bold, and the end
  of HTML tags. So a URL with a comment inside of ``http://`` is not found, nor is
  ``''`` with one between the ticks. In ``{{foo|<b id="a">b</b>}}``, the equal sign
  belongs to the tag here and ends the name of a parameter on the wiki. This is so for
  all tags, also for those without an end.

* A ``>`` between quotes does not end a tag. On the wiki, ``<ref name="a>b">``
  ends after the ``a``.

* Markup that is nested very deeply is treated as plain text, such as what is in a
  hundred tags like ``<ref>`` or in 33 to 50 templates, one inside of the other.

* The contents of tags with a syntax of their own, like ``<gallery>``, are not
  parsed, so links in them are not found. The contents of ``<includeonly>``,
  ``<noinclude>``, and ``<onlyinclude>`` always are, although MediaWiki leaves out
  some of them, depending on whether the page is shown or transcluded.

* HTML tags are read with the rules of MediaWiki, which are those of HTML. If the end
  tag is missing, formatting like ``<b>`` goes on to the end of the text, the template
  parameter, or the table cell it is in. Other tags also end with the tag or link they
  are in, and tags like ``<span>`` with their paragraph. A heading does not end an open
  ``<b>`` or ``<div>``, but it splits them, so that ``get_sections()`` finds all
  sections: One tag ends in front of the heading, one is in its title, and one starts
  after it. An end tag without a start tag is a ``Tag`` without contents. But a table
  without a ``|}`` is plain text.

* When different syntax elements cross over each other, as in
  ``<b>foo<i>bar</b>baz</i>``, this cannot be represented by an ordinary syntax tree.
  Instead, formatting is split, like in the HTML of MediaWiki. So there are two tags for
  italics here: one with ``bar`` in the bold one, and another one with ``baz`` after it.
  The first one has no end in the text, and the second one no start. If the end tag is
  in a link, as in ``<b>[[Hello|Hello</b>, world!]]``, the second one is in there too.
  With templates and links that cross over each other, as in ``{{foo|[[bar}}]]``, only
  one of them is parsed, and the other one is plain text.

  A future version of mwparserfromhell may include multiple parsing modes to
  get around this restriction more sensibly.

* ``''`` and ``'''`` never get in the way of other syntax elements. Each line is
  read with the rules of MediaWiki, so italics and bold without an end go on to the
  end of the line, or of the template parameter, table cell, or wikilink they are in.
  If they overlap with each other, with a tag, or with an external link, they are split.
  An empty tag stands for ticks that are left over. Do not remove it, because on the
  wiki these ticks still end something.

  If you are not interested in text formatting, you may pass
  *skip_style_tags=True* to ``mwparserfromhell.parse()``. This treats ``''``
  and ``'''`` as plain text.

Additionally, the parser lacks awareness of certain wiki-specific settings:

* `Word-ending links`_ are not supported, since the linktrail rules are
  language-specific.

* Localized namespace names aren't recognized, so file links (such as
  ``[[File:...]]``) are treated as regular wikilinks.

* Localized names of parser functions are only recognized if they start with a
  ``#``. Others, such as ``{{SORTIERUNG:...}}``, are treated as templates, so
  their first argument cannot have characters like ``[`` or ``<``.

* Anything that looks like an XML tag is treated as a tag, even if it is not a
  recognized tag name, since the list of valid tags depends on loaded MediaWiki
  extensions.

Integration
-----------

``mwparserfromhell`` is used by and originally developed for EarwigBot_;
``Page`` objects have a ``parse`` method that essentially calls
``mwparserfromhell.parse()`` on ``page.get()``.

If you're using Pywikibot_, your code might look like this:

.. code-block:: python

    import mwparserfromhell
    import pywikibot

    def parse(title):
        site = pywikibot.Site()
        page = pywikibot.Page(site, title)
        text = page.get()
        return mwparserfromhell.parse(text)

If you're not using a library, you can parse any page with the following
Python 3 code (using the API_ and the requests_ library):

.. code-block:: python

    import mwparserfromhell
    import requests

    API_URL = "https://en.wikipedia.org/w/api.php"

    def parse(title):
        params = {
            "action": "query",
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "rvlimit": 1,
            "titles": title,
            "format": "json",
            "formatversion": "2",
        }
        headers = {"User-Agent": "My-Bot-Name/1.0"}
        req = requests.get(API_URL, headers=headers, params=params)
        res = req.json()
        revision = res["query"]["pages"][0]["revisions"][0]
        text = revision["slots"]["main"]["content"]
        return mwparserfromhell.parse(text)

.. _MediaWiki:              https://www.mediawiki.org
.. _ReadTheDocs:            https://mwparserfromhell.readthedocs.io
.. _Earwig:                 https://en.wikipedia.org/wiki/User:The_Earwig
.. _Σ:                      https://en.wikipedia.org/wiki/User:%CE%A3
.. _Legoktm:                https://en.wikipedia.org/wiki/User:Legoktm
.. _GitHub:                 https://github.com/earwig/mwparserfromhell
.. _PyPI:                   https://pypi.org/project/mwparserfromhell/
.. _uv:                     https://docs.astral.sh/uv/
.. _pytest:                 https://docs.pytest.org/
.. _Word-ending links:      https://www.mediawiki.org/wiki/Help:Links#linktrail
.. _EarwigBot:              https://github.com/earwig/earwigbot
.. _Pywikibot:              https://www.mediawiki.org/wiki/Manual:Pywikibot
.. _API:                    https://www.mediawiki.org/wiki/API:Main_page
.. _requests:               https://pypi.org/project/requests/
