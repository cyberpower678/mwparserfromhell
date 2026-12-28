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

#ifndef PY_SSIZE_T_CLEAN
#    define PY_SSIZE_T_CLEAN // See: https://docs.python.org/3/c-api/arg.html
#endif

#include <Python.h>
#include <bytesobject.h>
#include <structmember.h>

#include "avl_tree.h"

/* Compatibility macros */

#ifndef uint64_t
#    define uint64_t unsigned PY_LONG_LONG
#endif

/* Critical sections are no-ops with the GIL and were added in Python 3.13. */
#ifndef Py_BEGIN_CRITICAL_SECTION
#    define Py_BEGIN_CRITICAL_SECTION(op) {
#    define Py_END_CRITICAL_SECTION()     }
#endif

#define malloc  PyObject_Malloc // XXX: yuck
#define calloc  PyObject_Calloc
#define realloc PyObject_Realloc
#define free    PyObject_Free

/* Unicode support macros */

#define PyUnicode_FROM_SINGLE(chr)                                                     \
    PyUnicode_FromKindAndData(PyUnicode_4BYTE_KIND, &(chr), 1)

/* Error handling macros */

#define BAD_ROUTE         self->route_state
#define BAD_ROUTE_CONTEXT self->route_context
#define FAIL_ROUTE(context)                                                            \
    do {                                                                               \
        self->route_state = 1;                                                         \
        self->route_context = context;                                                 \
    } while (0)
#define RESET_ROUTE() self->route_state = 0

/* The number of tags that is_separate() knows */
#define NUM_SEPARATE_TAGS 4

/* Shared globals */

extern char **entitydefs;

extern PyObject *NOARGS;
extern PyObject *definitions;

/* Structs */

typedef struct {
    Py_ssize_t capacity;
    Py_ssize_t length;
    PyObject *object;
    int kind;
    void *data;
} Textbuffer;

typedef struct {
    Py_ssize_t head;
    uint64_t context;
} StackIdent;

/* A tag like <li>, which is a tag by itself until its end tag follows. */
struct SingleTag {
    int kind;                   /* what is_single() returned for its name */
    int nested;                 /* the nested of the stack before this tag */
    Py_ssize_t size;            /* the size of the stack after this tag */
    struct SingleTag *previous; /* the one before it in the same stack */
};
typedef struct SingleTag SingleTag;

struct Stack {
    PyObject *stack;
    uint64_t context;
    Textbuffer *textbuffer;
    Py_ssize_t open_braces; /* how many "{{" in this parameter are text, and not closed
                               yet by a "}}", before which it cannot end */
    StackIdent ident;
    SingleTag *single_tag; /* the last tag like <li> whose end tag may follow, if any */
    Py_ssize_t term;       /* the size before the last ";" of a description list */
    int nested;            /* how deep other stacks and tags like <li> with an end tag
                              were nested in this one after single_tag */
    int deepest;           /* the same for all of this stack */
    struct Stack *next;
};
typedef struct Stack Stack;

typedef struct {
    PyObject *object;  /* base PyUnicodeObject object */
    Py_ssize_t length; /* where the text ends, in code points; inside of a <ref>, this
                          is before the end of object */
    int kind;          /* object's kind value */
    void *data;        /* object's raw unicode buffer */
} TokenizerInput;

typedef struct {
    Py_ssize_t start; /* where the last search for an end tag like </ref> began */
    Py_ssize_t end;   /* where the end tag is, or the length of the whole text */
} EndTag;

typedef struct avl_tree_node avl_tree;

typedef struct {
    StackIdent id;
    struct avl_tree_node node;
} route_tree_node;

/*
    What is before something on its line, except for comments. It decides what can start
    there: a table after colons, its rows and cells after spaces, and also a list, a
    heading, or a horizontal rule after nothing at all.
*/
enum LinePosition { OTHER_BEFORE, COLONS_BEFORE, SPACES_BEFORE, NOTHING_BEFORE };

typedef struct {
    PyObject_HEAD
    TokenizerInput text;    /* text to tokenize */
    Stack *topstack;        /* topmost stack */
    Py_ssize_t head;        /* current position in text */
    Py_ssize_t comment_end; /* position after the last comment */
    int comment_position;   /* what is before that comment, a LinePosition */
    int global;             /* global context */
    int depth;              /* stack recursion depth */
    int nested;             /* the deepest of the stack that was popped last */
    int route_state;        /* whether a BadRoute has been triggered */
    uint64_t route_context; /* context when the last BadRoute was triggered */
    avl_tree *bad_routes;   /* stack idents for routes known to fail */
    int forgot_route;       /* whether there was no memory to add a route to them */
    int skip_style_tags;    /* temp fix for the sometimes broken tag parser */
    int busy;               /* whether a tokenize() call is in progress */
    EndTag end_tags[NUM_SEPARATE_TAGS]; /* the last one found for each of these tags */
} Tokenizer;
