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

/* Functions */

int Tokenizer_count_work(Tokenizer *);
int Tokenizer_push(Tokenizer *, uint64_t);
void Tokenizer_delete_top_of_stack(Tokenizer *);
Stack *Tokenizer_pop(Tokenizer *);
Stack *Tokenizer_pop_keeping_context(Tokenizer *);
void Tokenizer_discard(Tokenizer *, Stack *);
void Tokenizer_free_stacks(Tokenizer *);
void Tokenizer_memoize_bad_route(Tokenizer *);
void *Tokenizer_fail_route(Tokenizer *);
int Tokenizer_check_route(Tokenizer *, uint64_t);
void Tokenizer_free_bad_route_tree(Tokenizer *);

Token *Tokenizer_add_token(Tokenizer *, TokenKind, int);
int Tokenizer_emit_string(Tokenizer *, PyObject *);
int Tokenizer_emit_all(Tokenizer *, Stack *);
int Tokenizer_emit_input_then_stack(Tokenizer *, Py_ssize_t, Py_ssize_t);

/* The functions below are called for every character and are here to be inlined. */

/*
    Read the value at a relative point in the wikicode, forwards.
*/
static inline Py_UCS4
Tokenizer_read(const Tokenizer *self, Py_ssize_t delta)
{
    Py_ssize_t index = self->head + delta;

    if (index >= self->text.length) {
        return '\0';
    }
    return PyUnicode_READ(self->text.kind, self->text.data, index);
}

/*
    Read the value at a relative point in the wikicode, backwards.
*/
static inline Py_UCS4
Tokenizer_read_backwards(const Tokenizer *self, Py_ssize_t delta)
{
    if (delta > self->head) {
        return '\0';
    }
    return PyUnicode_READ(self->text.kind, self->text.data, self->head - delta);
}

/*
    Write part of the input to the current textbuffer.
*/
static inline int
Tokenizer_emit_input(Tokenizer *self, Py_ssize_t start, Py_ssize_t length)
{
    return Textbuffer_append(&self->topstack->textbuffer, start, length);
}

/* Macros */

#define MAX_DEPTH                   100
#define Tokenizer_CAN_RECURSE(self) (self->depth < MAX_DEPTH)
#define Tokenizer_IS_CURRENT_STACK(self, id)                                           \
    (self->topstack->ident.head == (id).head &&                                        \
     self->topstack->ident.context == (id).context)

/* Write the codepoint at the head to the current textbuffer. */
#define Tokenizer_emit_head(self) Tokenizer_emit_input(self, self->head, 1)

/* Add a token and return it to have its values set, or return NULL if this failed. */
#define Tokenizer_add(self, kind)       Tokenizer_add_token(self, kind, 0)
#define Tokenizer_add_first(self, kind) Tokenizer_add_token(self, kind, 1)

/* Add a token without any values. */
#define Tokenizer_emit(self, kind)       (Tokenizer_add(self, kind) ? 0 : -1)
#define Tokenizer_emit_first(self, kind) (Tokenizer_add_first(self, kind) ? 0 : -1)
