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
#include "token_list.h"

/* Compatibility macros */

#ifndef uint64_t
#    define uint64_t unsigned PY_LONG_LONG
#endif

/* Critical sections are no-ops with the GIL and were added in Python 3.13. */
#ifndef Py_BEGIN_CRITICAL_SECTION
#    define Py_BEGIN_CRITICAL_SECTION(op) {
#    define Py_END_CRITICAL_SECTION()     }
#endif

/*
    Not PyObject_Malloc(): on free-threaded builds that is for Python objects only, and
    memory given back to it cannot be used again while no Python code runs.
*/
#define malloc  PyMem_Malloc // XXX: yuck
#define calloc  PyMem_Calloc
#define realloc PyMem_Realloc
#define free    PyMem_Free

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

/* Shared globals */

extern char **entitydefs;

extern PyObject *NOARGS;
extern PyObject *definitions;
extern PyObject *ParserError;
extern PyObject *do_nothing; /* a Python function without arguments */

/* Structs */

/* Text is not copied to a buffer while parsing. This says where it is in the input. */
typedef struct {
    Py_ssize_t start;
    Py_ssize_t length;
} Textbuffer;

typedef struct {
    Py_ssize_t head;
    uint64_t context;
} StackIdent;

/*
    A list of tokens, and the state of the route that adds to it. Stacks are used again
    after the tokens were moved to another one, together with the memory for the tokens.
*/
struct Stack {
    Token *tokens;
    Py_ssize_t size;
    Py_ssize_t capacity;
    uint64_t context;
    Textbuffer textbuffer;
    StackIdent ident;
    int heading_level;       /* set when the title of a heading is popped */
    struct Stack *next;      /* the one below this, or the next one that is unused */
    struct Stack *allocated; /* the one that was allocated before this */
};
typedef struct Stack Stack;

typedef struct {
    PyObject *object;  /* base PyUnicodeObject object */
    Py_ssize_t length; /* length of object, in code points */
    int kind;          /* object's kind value */
    void *data;        /* object's raw unicode buffer */
} TokenizerInput;

typedef struct avl_tree_node avl_tree;

typedef struct {
    StackIdent id;
    struct avl_tree_node node;
} route_tree_node;

typedef struct {
    PyObject_HEAD
    TokenizerInput text;    /* text to tokenize */
    Stack *topstack;        /* topmost stack */
    Stack *unused;          /* stacks that can be used again */
    Stack *allocated;       /* all stacks, linked by their allocated field */
    Py_ssize_t head;        /* current position in text */
    int global;             /* global context */
    int depth;              /* stack recursion depth */
    int route_state;        /* whether a BadRoute has been triggered */
    uint64_t route_context; /* context when the last BadRoute was triggered */
    avl_tree *bad_routes;   /* stack idents for routes known to fail */
    int forgot_route;       /* whether there was no memory to add a route to them */
    int skip_style_tags;    /* temp fix for the sometimes broken tag parser */
    int busy;               /* whether a tokenize() call is in progress */
    Py_ssize_t work;        /* done since other threads could last run */
} Tokenizer;
