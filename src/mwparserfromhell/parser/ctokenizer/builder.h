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

#include "common.h"
#include "tokens.h"

/* This compatibility function returns a new reference, and was added in 3.13. */

#if PY_VERSION_HEX < 0x030D0000
static inline PyObject *
PyList_GetItemRef(PyObject *list, Py_ssize_t index)
{
    return Py_XNewRef(PyList_GetItem(list, index));
}
#endif

/* The library's own classes, and the names of their private attributes */

#define FOR_EACH_NODE(X)                                                               \
    X(Argument)                                                                        \
    X(Comment)                                                                         \
    X(ExternalLink)                                                                    \
    X(Heading)                                                                         \
    X(HTMLEntity)                                                                      \
    X(Tag)                                                                             \
    X(Template)                                                                        \
    X(Text)                                                                            \
    X(Wikilink)

#define FOR_EACH_NAME(X)                                                               \
    X(_attrs)                                                                          \
    X(_brackets)                                                                       \
    X(_children)                                                                       \
    X(_closing_tag)                                                                    \
    X(_closing_wiki_markup)                                                            \
    X(_contents)                                                                       \
    X(_default)                                                                        \
    X(_hex_char)                                                                       \
    X(_hexadecimal)                                                                    \
    X(_implicit)                                                                       \
    X(_invalid)                                                                        \
    X(_level)                                                                          \
    X(_name)                                                                           \
    X(_named)                                                                          \
    X(_nodes)                                                                          \
    X(_pad_after_eq)                                                                   \
    X(_pad_before_eq)                                                                  \
    X(_pad_first)                                                                      \
    X(_padding)                                                                        \
    X(_params)                                                                         \
    X(_quotes)                                                                         \
    X(_self_closing)                                                                   \
    X(_showkey)                                                                        \
    X(_tag)                                                                            \
    X(_text)                                                                           \
    X(_title)                                                                          \
    X(_url)                                                                            \
    X(_value)                                                                          \
    X(_wiki_markup)                                                                    \
    X(_wiki_style_separator)                                                           \
    X(nodes)                                                                           \
    X(suppress_space)

#define DECLARE_NODE(name) extern PyTypeObject *name##Type;
FOR_EACH_NODE(DECLARE_NODE)
#undef DECLARE_NODE

#define DECLARE_NAME(name) extern PyObject *str_##name;
FOR_EACH_NAME(DECLARE_NAME)
#undef DECLARE_NAME

extern PyTypeObject *AttributeType, *ParameterType, *SmartListType, *WikicodeType;

/* Functions */

int load_builder(void);
int load_literals(void);
PyObject *build_wikicode(const Stack *, const TokenizerInput *);
PyObject *render(PyObject *, PyObject *);
