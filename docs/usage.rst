Usage
=====

Normal usage is rather straightforward (where ``text`` is page text)::

    >>> import mwparserfromhell
    >>> wikicode = mwparserfromhell.parse(text)

``wikicode`` is a :class:`mwparserfromhell.Wikicode <.Wikicode>` object, which
acts like an ordinary ``str`` object with some extra methods. For example::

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

Since nodes can contain other nodes, getting nested templates is trivial::

    >>> text = "{{foo|{{bar}}={{baz|{{spam}}}}}}"
    >>> mwparserfromhell.parse(text).filter_templates()
    ['{{foo|{{bar}}={{baz|{{spam}}}}}}', '{{bar}}', '{{baz|{{spam}}}}', '{{spam}}']

You can also pass *recursive=False* to :meth:`.filter_templates` and explore
templates manually. This is possible because nodes can contain additional
:class:`.Wikicode` objects::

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

Templates can be easily modified to add, remove, or alter params.
:class:`.Wikicode` objects can be treated like lists, with
:meth:`~.Wikicode.append`, :meth:`~.Wikicode.insert`,
:meth:`~.Wikicode.remove`, :meth:`~.Wikicode.replace`, and more. They also have
a :meth:`~.Wikicode.matches` method for comparing page or template names, which
takes care of capitalization and whitespace::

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

You can then convert ``code`` back into a regular :class:`str` object (for
saving the page!) by calling :func:`str` on it::

    >>> text = str(code)
    >>> print(text)
    {{cleanup|date=July 2012}} '''Foo''' is a [[bar]]. {{bar-stub}}
    >>> text == code
    True


To get section headings, use :meth:`.filter_headings`. Each :class:`.Heading`
has a ``level`` and a ``title`` (a :class:`.Wikicode` object):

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
as well as headings, use :meth:`.get_sections`.

For more tips, check out :class:`Wikicode's full method list <.Wikicode>` and
the :mod:`list of Nodes <.nodes>`.

Tables
------

A table is a :class:`.Tag`, and so are its rows and cells, as in HTML: ``{|``
is a ``table``, ``|-`` a ``tr``, ``|`` a ``td`` and ``!`` a ``th``. Pass
*recursive=False* to leave out the rows of tables inside of a cell::

    >>> text = """{| class="wikitable"
    ... |+ Places
    ... ! Name !! Year
    ... |-
    ... | [[Foo]] || 2012
    ... |-
    ... | style="color: red;" | Bar || 2014
    ... |}"""
    >>> code = mwparserfromhell.parse(text)
    >>> table = code.filter_tags(matches=lambda node: node.tag == "table")[0]
    >>> print(table.get("class").value)
    wikitable
    >>> rows = table.contents.filter_tags(
    ...     recursive=False, matches=lambda node: node.tag == "tr"
    ... )
    >>> for row in rows:
    ...     cells = row.contents.filter_tags(recursive=False)
    ...     print([cell.contents.strip_code().strip() for cell in cells])
    ...
    ['Foo', '2012']
    ['Bar', '2014']

What comes before the first ``|-`` is not in a row, but directly in the table.
A caption (``|+``) is read as a cell that starts with a plus sign. If it has
attributes, the name of the first one starts with the plus sign instead::

    >>> cells = table.contents.filter_tags(
    ...     recursive=False, matches=lambda node: node.tag != "tr"
    ... )
    >>> print([cell.contents.strip_code().strip() for cell in cells])
    ['+ Places', 'Name', 'Year']

The last cell of a line includes the line break after it, so keep that when you
change the cell. A new row can be added as text. It becomes a tag when you
parse the page again::

    >>> cells = rows[0].contents.filter_tags(recursive=False)
    >>> cells[1].contents = " 2013\n"
    >>> table.contents.append("|-\n| Baz || 2016\n")
    >>> print(code)
    {| class="wikitable"
    |+ Places
    ! Name !! Year
    |-
    | [[Foo]] || 2013
    |-
    | style="color: red;" | Bar || 2014
    |-
    | Baz || 2016
    |}
