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

More examples
-------------

To get the sections of a page, use :meth:`.get_sections`. A section includes its
subsections, unless you pass *flat=True*. Changing a section changes the page::

    >>> text = "== History ==\nText.\n=== [[Early history|Early years]] ===\nMore text."
    >>> code = mwparserfromhell.parse(text)
    >>> code.get_sections(levels=[2])
    ['== History ==\nText.\n=== [[Early history|Early years]] ===\nMore text.']
    >>> code.get_sections(levels=[2], flat=True)
    ['== History ==\nText.\n']
    >>> section = code.get_sections(matches="Early")[0]
    >>> section.append(" {{citation needed}}")
    >>> print(code)
    == History ==
    Text.
    === [[Early history|Early years]] ===
    More text. {{citation needed}}

To get the text of a page without its markup, use :meth:`.strip_code`.
Templates are left out, unless you pass *keep_template_params=True* to keep the
values of their parameters. Links to categories and images are treated like all
others, which leaves text like ``Category:Foo`` or ``thumb|Caption``::

    >>> text = "'''Foo''' is a [[village]] {{convert|5|km}} from [[Bar (town)|Bar]]."
    >>> code = mwparserfromhell.parse(text)
    >>> code.strip_code()
    'Foo is a village  from Bar.'
    >>> code.strip_code(keep_template_params=True)
    'Foo is a village 5 km from Bar.'

There is a filter method for every type of node, such as links, tags and
comments::

    >>> text = "[[Foo|bar]] [https://example.org Site] <ref name=a>Baz</ref> <!--old-->"
    >>> code = mwparserfromhell.parse(text)
    >>> link = code.filter_wikilinks()[0]
    >>> link.title, link.text
    ('Foo', 'bar')
    >>> link = code.filter_external_links()[0]
    >>> link.url, link.title
    ('https://example.org', 'Site')
    >>> ref = code.filter_tags(matches=lambda node: node.tag == "ref")[0]
    >>> ref.contents, ref.get("name").value
    ('Baz', 'a')
    >>> code.filter_comments()
    ['<!--old-->']

When you replace several nodes, start with the inner ones. They are no longer
in the page once the node around them was replaced::

    >>> code = mwparserfromhell.parse("{{big|a {{big|b}}}} {{other}}")
    >>> templates = code.filter_templates(matches=lambda node: node.name.matches("big"))
    >>> for template in reversed(templates):
    ...     code.replace(template, f"<big>{template.get(1).value}</big>")
    ...
    >>> print(code)
    <big>a <big>b</big></big> {{other}}

A loop over a :class:`.Wikicode` object gives characters, as with any ``str``.
Its nodes are in :attr:`~.Wikicode.nodes`, and :meth:`.get_tree` shows how
everything was parsed::

    >>> code = mwparserfromhell.parse("{{foo|bar}}baz")
    >>> code.nodes
    ['{{foo|bar}}', 'baz']
    >>> print(code.get_tree())
    {{
          foo
        | 1
        = bar
    }}
    baz

For more tips, check out :class:`Wikicode's full method list <.Wikicode>` and
the :mod:`list of Nodes <.nodes>`.
