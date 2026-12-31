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

/* This file should be kept up to date with mwparserfromhell/definitions.py. */

/* What is_paired_html() returns: a number for each tag, in the order of these lists. */
// clang-format off
enum {
    NOT_HTML,

    /* HTML_FORMATTING */
    HTML_B, HTML_BIG, HTML_CODE, HTML_EM, HTML_FONT, HTML_I, HTML_S, HTML_SMALL,
    HTML_STRIKE, HTML_STRONG, HTML_TT, HTML_U,

    /* HTML_INLINE */
    HTML_ABBR, HTML_BDI, HTML_BDO, HTML_CITE, HTML_DATA, HTML_DEL, HTML_DFN, HTML_INS,
    HTML_KBD, HTML_MARK, HTML_Q, HTML_RB, HTML_RP, HTML_RT, HTML_RTC, HTML_RUBY,
    HTML_SAMP, HTML_SPAN, HTML_SUB, HTML_SUP, HTML_TIME, HTML_VAR,

    /* HTML_BLOCKS */
    HTML_BLOCKQUOTE, HTML_CAPTION, HTML_CENTER, HTML_DIV, HTML_DL, HTML_H1, HTML_H2,
    HTML_H3, HTML_H4, HTML_H5, HTML_H6, HTML_OL, HTML_P, HTML_TABLE, HTML_UL,

    /* HTML_OPTIONAL */
    HTML_DD, HTML_DT, HTML_LI, HTML_TD, HTML_TH, HTML_TR,

    HTML_END
};
// clang-format on

/* The first one of each list */
#define HTML_FIRST_FORMATTING HTML_B
#define HTML_FIRST_INLINE     HTML_ABBR
#define HTML_FIRST_BLOCK      HTML_BLOCKQUOTE
#define HTML_FIRST_OPTIONAL   HTML_DD

/* Functions */

int is_parsable(PyObject *);
int is_separate(PyObject *);
int is_end_tag(const TokenizerInput *, Py_ssize_t, int);
int is_single(PyObject *);
int is_single_only(PyObject *);
int is_paired_html(PyObject *, Py_ssize_t, Py_ssize_t);
int is_inclusion(PyObject *);
int is_scheme(PyObject *, int);
int is_parser_function(const char *, const char *);

/* Whitespace around markup. The other spaces of Unicode are text there. */
static inline int
is_space(Py_UCS4 character)
{
    return character < 128 && Py_ISSPACE(character);
}

/* Macros */

#define GET_HTML_TAG(markup) (markup == ':' ? "dd" : markup == ';' ? "dt" : "li")
