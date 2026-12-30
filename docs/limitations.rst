Limitations
===========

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

.. _Word-ending links:      https://www.mediawiki.org/wiki/Help:Links#linktrail
