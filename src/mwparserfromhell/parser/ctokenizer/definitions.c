/*
Copyright (C) 2012-2025 Ben Kurtovic <ben.kurtovic@gmail.com>

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies
of the Software, and to permit persons to whom the Software is furnished to do
so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/

#include "definitions.h"

/*
    This file should be kept up to date with mwparserfromhell/definitions.py.
    See the Python version for data sources.
*/

// clang-format off
static const char *URI_SCHEMES[] = {
    "bitcoin",
    "ftp",
    "ftps",
    "geo",
    "git",
    "gopher",
    "http",
    "https",
    "irc",
    "ircs",
    "magnet",
    "mailto",
    "matrix",
    "mms",
    "news",
    "nntp",
    "redis",
    "sftp",
    "sip",
    "sips",
    "sms",
    "ssh",
    "svn",
    "tel",
    "telnet",
    "urn",
    "wikipedia",
    "worldwind",
    "xmpp",
    NULL,
};

static const char *URI_SCHEMES_AUTHORITY_OPTIONAL[] = {
    "bitcoin",
    "geo",
    "magnet",
    "mailto",
    "matrix",
    "news",
    "sip",
    "sips",
    "sms",
    "tel",
    "urn",
    "xmpp",
    NULL,
};

static const char *PARSER_BLACKLIST[] = {
    "categorytree",
    "ce",
    "chem",
    "gallery",
    "graph",
    "hiero",
    "imagemap",
    "inputbox",
    "math",
    "nowiki",
    "pre",
    "score",
    "section",
    "source",
    "syntaxhighlight",
    "templatedata",
    "timeline",
    NULL,
};

static const char *PARSER_FUNCTIONS[] = {
    "anchorencode",
    "bidi",
    "formatnum",
    "gender",
    "grammar",
    "int",
    "lc",
    "lcfirst",
    "padleft",
    "padright",
    "plural",
    "uc",
    "ucfirst",
    "urlencode",
    "DEFAULTCATEGORYSORT",
    "DEFAULTSORT",
    "DEFAULTSORTKEY",
    "DISPLAYTITLE",
    NULL,
};
// clang-format on

static const char *SEPARATE_TAGS[] = {"indicator", "poem", "ref", "references", NULL};

static const char *SINGLE[] = {
    "br", "wbr", "hr", "meta", "link", "img", "li", "dt", "dd", "th", "td", "tr", NULL};

static const char *SINGLE_ONLY[] = {"br", "wbr", "hr", "meta", "link", "img", NULL};

static const char *INCLUSION_TAGS[] = {"includeonly", "noinclude", "onlyinclude", NULL};

// clang-format off
static const char *HTML_FORMATTING[] = {
    "b",
    "big",
    "code",
    "em",
    "font",
    "i",
    "s",
    "small",
    "strike",
    "strong",
    "tt",
    "u",
    NULL,
};

static const char *HTML_INLINE[] = {
    "abbr",
    "bdi",
    "bdo",
    "cite",
    "data",
    "del",
    "dfn",
    "ins",
    "kbd",
    "mark",
    "q",
    "rb",
    "rp",
    "rt",
    "rtc",
    "ruby",
    "samp",
    "span",
    "sub",
    "sup",
    "time",
    "var",
    NULL,
};

static const char *HTML_BLOCKS[] = {
    "blockquote",
    "caption",
    "center",
    "div",
    "dl",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ol",
    "p",
    "table",
    "ul",
    NULL,
};
// clang-format on

static const char *HTML_OPTIONAL[] = {"dd", "dt", "li", "td", "th", "tr", NULL};

/*
    Convert a PyUnicodeObject to a lowercase ASCII char* array and store it in
    the second argument. The caller must free the return value when finished.
    If the return value is NULL, the conversion failed and *string is not set.
*/
static PyObject *
unicode_to_lcase_ascii(PyObject *input, const char **string)
{
    PyObject *lower = PyObject_CallMethod(input, "lower", NULL), *bytes;

    if (!lower) {
        return NULL;
    }
    bytes = PyUnicode_AsASCIIString(lower);
    Py_DECREF(lower);
    if (!bytes) {
        if (PyErr_Occurred() && PyErr_ExceptionMatches(PyExc_UnicodeEncodeError)) {
            PyErr_Clear();
        }
        return NULL;
    }
    *string = PyBytes_AS_STRING(bytes);
    return bytes;
}

/*
    Return the place of a PyUnicodeObject in a list of lowercase ASCII strings, which is
    1 for the first one, 0 if it is not in it, or -1 with an exception set if that could
    not be determined. The functions below do the same.
*/
static int
unicode_in_string_list(PyObject *input, const char **list)
{
    const char *string;
    PyObject *temp = unicode_to_lcase_ascii(input, &string);
    int place;

    if (!temp) {
        return PyErr_Occurred() ? -1 : 0;
    }

    for (place = 1; *list; list++, place++) {
        // If the name has a NUL, only the part before it is compared here
        if (!strcmp(*list, string) &&
            (Py_ssize_t) strlen(string) == PyBytes_GET_SIZE(temp)) {
            goto end;
        }
    }
    place = 0;

end:
    Py_DECREF(temp);
    return place;
}

/*
    Return if the given tag's contents should be passed to the parser.
*/
int
is_parsable(PyObject *tag)
{
    int blacklisted = unicode_in_string_list(tag, PARSER_BLACKLIST);

    return blacklisted < 0 ? -1 : !blacklisted;
}

/*
    Return if the given tag's contents are a text of their own. They always end at the
    first end tag, and nothing in them can go on after that.
*/
int
is_separate(PyObject *tag)
{
    Py_BUILD_ASSERT(sizeof(SEPARATE_TAGS) / sizeof(SEPARATE_TAGS[0]) ==
                    NUM_SEPARATE_TAGS + 1);
    return unicode_in_string_list(tag, SEPARATE_TAGS);
}

/*
    Return whether the end tag of such a tag is at a position in the whole text. This
    takes what is_separate() returned.
*/
int
is_end_tag(const TokenizerInput *text, Py_ssize_t index, int separate)
{
#define READ(index)                                                                    \
    ((index) < length ? PyUnicode_READ(text->kind, text->data, index) : '\0')

    Py_ssize_t length = PyUnicode_GET_LENGTH(text->object);
    const char *name = SEPARATE_TAGS[separate - 1];

    if (READ(index + 1) != '/') {
        return 0;
    }
    for (index += 2; *name; index++, name++) {
        if (READ(index) >= 128 || Py_TOLOWER(READ(index)) != *name) {
            return 0;
        }
    }
    while (Py_UNICODE_ISSPACE(READ(index))) {
        index++;
    }
    return READ(index) == '>';

#undef READ
}

/*
    Return whether or not the given tag can exist without a close tag.
*/
int
is_single(PyObject *tag)
{
    return unicode_in_string_list(tag, SINGLE);
}

/*
    Return whether or not the given tag must exist without a close tag.
*/
int
is_single_only(PyObject *tag)
{
    return unicode_in_string_list(tag, SINGLE_ONLY);
}

/*
    Return the number of an HTML tag that can have a close tag, or 0 if a part of a text
    is not the name of one. Where it ends is only known after everything else, such as
    templates and links.
*/
int
is_paired_html(PyObject *text, Py_ssize_t start, Py_ssize_t end)
{
#define CHECK_LENGTH(list, first, next)                                                \
    Py_BUILD_ASSERT(sizeof(list) / sizeof(list[0]) == (next) - (first) + 1)

    static const char **const lists[] = {
        HTML_FORMATTING, HTML_INLINE, HTML_BLOCKS, HTML_OPTIONAL};
    char name[sizeof("blockquote")]; // The longest one
    Py_ssize_t length = end - start, i;
    int number = HTML_FIRST_FORMATTING, k;
    const char **list;
    Py_UCS4 this;

    CHECK_LENGTH(HTML_FORMATTING, HTML_FIRST_FORMATTING, HTML_FIRST_INLINE);
    CHECK_LENGTH(HTML_INLINE, HTML_FIRST_INLINE, HTML_FIRST_BLOCK);
    CHECK_LENGTH(HTML_BLOCKS, HTML_FIRST_BLOCK, HTML_FIRST_OPTIONAL);
    CHECK_LENGTH(HTML_OPTIONAL, HTML_FIRST_OPTIONAL, HTML_END);

    if (length >= (Py_ssize_t) sizeof(name)) {
        return NOT_HTML;
    }
    for (i = 0; i < length; i++) {
        this = PyUnicode_READ_CHAR(text, start + i);
        if (this == 0x212A) {
            this = 'k'; // The Kelvin sign is the only other letter that becomes ASCII
        }
        if (this == '\0' || this >= 128) {
            return NOT_HTML;
        }
        name[i] = (char) Py_TOLOWER(this);
    }
    name[length] = '\0';
    for (k = 0; k < 4; k++) {
        for (list = lists[k]; *list; list++, number++) {
            if ((*list)[0] == name[0] && !strcmp(*list, name)) {
                return number;
            }
        }
    }
    return NOT_HTML;

#undef CHECK_LENGTH
}

/*
    Return whether the given tag is one like <includeonly>.
*/
int
is_inclusion(PyObject *tag)
{
    return unicode_in_string_list(tag, INCLUSION_TAGS);
}

/*
    Return whether the given scheme is valid for external links.
*/
int
is_scheme(PyObject *scheme, int slashes)
{
    if (slashes) {
        return unicode_in_string_list(scheme, URI_SCHEMES);
    } else {
        return unicode_in_string_list(scheme, URI_SCHEMES_AUTHORITY_OPTIONAL);
    }
}

/*
    Return whether a name, given as it is and in lowercase, is that of a parser function
    whose first argument can be any text.
*/
int
is_parser_function(const char *name, const char *lowered)
{
    const char **list = PARSER_FUNCTIONS;

    for (; *list; list++) {
        if (!strcmp(*list, name) || !strcmp(*list, lowered)) {
            return 1;
        }
    }
    return 0;
}
