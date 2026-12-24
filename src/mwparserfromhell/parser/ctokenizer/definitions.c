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
#include "textbuffer.h"

#define MAX_NAME_SIZE 15 // Length of the longest tag name below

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
    "worldwind",
    "xmpp",
    NULL,
};

static const char *URI_SCHEMES_AUTHORITY_OPTIONAL[] = {
    "bitcoin",
    "geo",
    "magnet",
    "mailto",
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
// clang-format on

static const char *SINGLE[] = {
    "br", "wbr", "hr", "meta", "link", "img", "li", "dt", "dd", "th", "td", "tr", NULL};

static const char *SINGLE_ONLY[] = {"br", "wbr", "hr", "meta", "link", "img", NULL};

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
    Return whether a name in the input is in a list of lowercase ASCII strings, or -1
    with an exception set if that could not be determined. The functions below that take
    a name do the same.
*/
static int
name_in_string_list(const TokenizerInput *text,
                    const Textbuffer *name,
                    const char **list)
{
    char ascii[MAX_NAME_SIZE + 1];
    const char *string = ascii;
    PyObject *temp = NULL;
    Py_ssize_t i;
    int retval = 0;

    if (name->length > MAX_NAME_SIZE) {
        return 0;
    }
    for (i = 0; i < name->length; i++) {
        Py_UCS4 this = PyUnicode_READ(text->kind, text->data, name->start + i);
        if (this >= 128) {
            break;
        }
        ascii[i] = (char) Py_TOLOWER(this);
    }
    ascii[i] = '\0';
    if (i < name->length) {
        // Some other characters are ASCII in lowercase, so this still has to be tried
        PyObject *input = Textbuffer_render(name, text);
        if (!input) {
            return -1;
        }
        temp = unicode_to_lcase_ascii(input, &string);
        Py_DECREF(input);
        if (!temp) {
            return PyErr_Occurred() ? -1 : 0;
        }
    }
    for (; *list; list++) {
        if (!strcmp(*list, string)) {
            retval = 1;
            break;
        }
    }
    Py_XDECREF(temp);
    return retval;
}

/*
    Return if the given tag's contents should be passed to the parser.
*/
int
is_parsable(const TokenizerInput *text, const Textbuffer *name)
{
    int blacklisted = name_in_string_list(text, name, PARSER_BLACKLIST);

    return blacklisted < 0 ? -1 : !blacklisted;
}

/*
    Return whether or not the given tag can exist without a close tag.
*/
int
is_single(const TokenizerInput *text, const Textbuffer *name)
{
    return name_in_string_list(text, name, SINGLE);
}

/*
    Return whether or not the given tag must exist without a close tag.
*/
int
is_single_only(const TokenizerInput *text, const Textbuffer *name)
{
    return name_in_string_list(text, name, SINGLE_ONLY);
}

/*
    Return whether the given scheme, in lowercase, is valid for external links.
*/
int
is_scheme(const char *scheme, int slashes)
{
    const char **list = slashes ? URI_SCHEMES : URI_SCHEMES_AUTHORITY_OPTIONAL;

    for (; *list; list++) {
        if (!strcmp(*list, scheme)) {
            return 1;
        }
    }
    return 0;
}
