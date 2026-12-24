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

#pragma once

#include <Python.h>

/*
    Tokens as they are kept while parsing. Python code gets to see them as objects of
    the classes in tokens.py, which are named like the kinds below. Creating those
    objects takes longer than parsing the text, so it is done only if somebody asks.
*/

#define FOR_EACH_TOKEN(X)                                                              \
    X(Text)                                                                            \
    X(TemplateOpen)                                                                    \
    X(TemplateParamSeparator)                                                          \
    X(TemplateParamEquals)                                                             \
    X(TemplateClose)                                                                   \
    X(ArgumentOpen)                                                                    \
    X(ArgumentSeparator)                                                               \
    X(ArgumentClose)                                                                   \
    X(WikilinkOpen)                                                                    \
    X(WikilinkSeparator)                                                               \
    X(WikilinkClose)                                                                   \
    X(ExternalLinkOpen)                                                                \
    X(ExternalLinkSeparator)                                                           \
    X(ExternalLinkClose)                                                               \
    X(HTMLEntityStart)                                                                 \
    X(HTMLEntityNumeric)                                                               \
    X(HTMLEntityHex)                                                                   \
    X(HTMLEntityEnd)                                                                   \
    X(HeadingStart)                                                                    \
    X(HeadingEnd)                                                                      \
    X(CommentStart)                                                                    \
    X(CommentEnd)                                                                      \
    X(TagOpenOpen)                                                                     \
    X(TagAttrStart)                                                                    \
    X(TagAttrEquals)                                                                   \
    X(TagAttrQuote)                                                                    \
    X(TagCloseOpen)                                                                    \
    X(TagCloseSelfclose)                                                               \
    X(TagOpenClose)                                                                    \
    X(TagCloseClose)

typedef enum {
#define DEFINE_KIND(name) name,
    FOR_EACH_TOKEN(DEFINE_KIND)
#undef DEFINE_KIND
        NUM_TOKEN_KINDS
} TokenKind;

typedef struct {
    TokenKind kind;
    /*
        ExternalLinkOpen: brackets, ExternalLinkSeparator: suppress_space,
        HTMLEntityHex and TagAttrQuote: char, HeadingStart: level,
        TagOpenOpen: invalid, TagCloseSelfclose: implicit,
        Text: whether it is a string instead of part of the input
    */
    int number;
    /* All objects are owned by the token, and NULL if it does not have the value. */
    union {
        struct {
            Py_ssize_t start;
            Py_ssize_t length;
        } text;
        PyObject *string;
        struct {
            PyObject *wiki_markup;
            PyObject *padding;
        } tag; /* TagOpenOpen, TagCloseOpen, TagCloseSelfclose, and TagOpenClose */
        struct {
            PyObject *first;
            PyObject *before_eq;
            PyObject *after_eq;
        } pad; /* TagAttrStart */
    } as;
} Token;
