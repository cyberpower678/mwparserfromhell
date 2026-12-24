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
#include "textbuffer.h"

/* Strings that are written to tokens without being in the text */

#define FOR_EACH_STRING(X)                                                             \
    X(empty, "")                                                                       \
    X(tag_b, "b")                                                                      \
    X(tag_dd, "dd")                                                                    \
    X(tag_dt, "dt")                                                                    \
    X(tag_hr, "hr")                                                                    \
    X(tag_i, "i")                                                                      \
    X(tag_li, "li")                                                                    \
    X(tag_table, "table")                                                              \
    X(tag_td, "td")                                                                    \
    X(tag_th, "th")                                                                    \
    X(tag_tr, "tr")                                                                    \
    X(markup_bold, "'''")                                                              \
    X(markup_italics, "''")                                                            \
    X(markup_table_open, "{|")                                                         \
    X(markup_table_close, "|}")                                                        \
    X(markup_row, "|-")                                                                \
    X(markup_cell, "|")                                                                \
    X(markup_cell_inline, "||")                                                        \
    X(markup_header, "!")                                                              \
    X(markup_header_inline, "!!")

#define DECLARE_STRING(name, value) extern PyObject *str_##name;
FOR_EACH_STRING(DECLARE_STRING)
#undef DECLARE_STRING

/* Functions */

int load_tokens(void);
const char *get_token_name(TokenKind);
PyObject *Token_to_object(const Token *, const TokenizerInput *);
void Token_clear(Token *);
