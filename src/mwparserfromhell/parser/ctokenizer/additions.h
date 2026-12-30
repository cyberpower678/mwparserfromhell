/*
Copyright (C) 2026 Ben Kurtovic <ben.kurtovic@gmail.com>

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

/*
    What tags.c and styles.c add to the tokens, which happens after all of these are
    known. Until then, it is only noted, and all of it is written at once.
*/

/* Structs */

/* A list that grows */
typedef struct {
    void *items;
    Py_ssize_t count;
    Py_ssize_t capacity;
} Array;

/* Where tokens can be added */
typedef struct {
    Py_ssize_t index;  /* that of the token which they are added before */
    Py_ssize_t offset; /* how much of the text of this token comes before them */
    int is_mark;       /* whether this token is a mark, which is left out */
    Py_ssize_t first;  /* the number of the first one that is added here */
    Py_ssize_t count;  /* how many are added here */
} Place;

typedef struct {
    PyObject *tokens; /* the list that they are added to */
    Array places;     /* in the order of the list, and each of them only once. So their
                         numbers say which one comes first */
    Array added;      /* the new tokens */
    /* While these are written, there is a gap in the list. What is before it is done,
       and what is after it has still to be read. */
    Py_ssize_t gap;
    Py_ssize_t next;
    int is_text;     /* whether the last token before the gap is text */
    PyObject *texts; /* all strings that this text is made of, if there are several */
} Additions;

/* Functions */

void *add_item(Array *, size_t);
Py_ssize_t add_place(Additions *, Py_ssize_t, Py_ssize_t);
int add_token(Additions *, Py_ssize_t, PyObject *);
int add_tag_part(Additions *,
                 Py_ssize_t,
                 PyObject *,
                 PyObject *,
                 PyObject *,
                 PyObject *,
                 PyObject *);
int write_additions(Additions *);
void free_additions(Additions *);

/* Macros */

#define GET_PLACE(additions, number) ((Place *) (additions)->places.items + (number))
