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

#include "tok_support.h"
#include "textbuffer.h"
#include "tokens.h"

/* The most tokens an unused stack keeps memory for. */
#define MAX_SPARE_CAPACITY 1024

/*
    How many markers are handled, routes started, or characters read for nothing, before
    other threads can run and signals are handled. That takes a few hundredths of a
    millisecond.
*/
#define WORK_WITHOUT_BREAK 1024

/*
    Count a step of the work. Now and then, let the interpreter do what it does between
    instructions: run signal handlers, let another thread run if one waits, or stop for
    another thread's garbage collector. The C API has no function for this, but calling
    any Python function does it.

    Fail if there was no memory to remember a bad route. The result would be thrown
    away, and trying such routes again and again could take very long.
*/
int
Tokenizer_count_work(Tokenizer *self)
{
    PyObject *result;

    if (self->forgot_route) {
        PyErr_NoMemory();
        return -1;
    }
    if (++self->work < WORK_WITHOUT_BREAK) {
        return 0;
    }
    self->work = 0;
    result = PyObject_CallNoArgs(do_nothing);
    Py_XDECREF(result);
    return result ? 0 : -1;
}

/*
    Add a new token stack, context, and textbuffer to the list.
*/
int
Tokenizer_push(Tokenizer *self, uint64_t context)
{
    Stack *top = self->unused;

    // Everything that may be tried again and again starts with a push
    if (Tokenizer_count_work(self)) {
        return -1;
    }
    if (top) {
        self->unused = top->next;
    } else {
        top = calloc(1, sizeof(Stack));
        if (!top) {
            PyErr_NoMemory();
            return -1;
        }
        top->allocated = self->allocated;
        self->allocated = top;
    }
    top->context = context;
    top->textbuffer.length = 0;
    top->ident.head = self->head;
    top->ident.context = context;
    top->next = self->topstack;
    self->topstack = top;
    self->depth++;
    return 0;
}

/*
    Make room for more tokens in a stack.
*/
static int
reserve_tokens(Stack *stack, Py_ssize_t count)
{
    Py_ssize_t capacity = stack->capacity ? stack->capacity * 2 : 16;
    Token *tokens;

    if (stack->size + count <= stack->capacity) {
        return 0;
    }
    if (capacity < stack->size + count) {
        capacity = stack->size + count;
    }
    tokens = realloc(stack->tokens, capacity * sizeof(Token));
    if (!tokens) {
        PyErr_NoMemory();
        return -1;
    }
    stack->tokens = tokens;
    stack->capacity = capacity;
    return 0;
}

/*
    Add the text in the textbuffer to the tokens of its stack, and clear it.
*/
static int
push_textbuffer(Stack *stack)
{
    Token *token;

    if (stack->textbuffer.length == 0) {
        return 0;
    }
    if (reserve_tokens(stack, 1)) {
        return -1;
    }
    token = &stack->tokens[stack->size++];
    token->kind = Text;
    token->number = 0;
    token->as.text.start = stack->textbuffer.start;
    token->as.text.length = stack->textbuffer.length;
    stack->textbuffer.length = 0;
    return 0;
}

/*
    Take the top token stack/context/textbuffer off the list.
*/
static Stack *
remove_top_of_stack(Tokenizer *self)
{
    Stack *top = self->topstack;

    self->topstack = top->next;
    self->depth--;
    return top;
}

/*
    Delete the tokens of a stack that was popped, and keep the stack to be used again.
*/
void
Tokenizer_discard(Tokenizer *self, Stack *stack)
{
    while (stack->size > 0) {
        Token_clear(&stack->tokens[--stack->size]);
    }
    if (stack->capacity > MAX_SPARE_CAPACITY) {
        // In a deep nest, every level would keep memory for all that is inside it
        free(stack->tokens);
        stack->tokens = NULL;
        stack->capacity = 0;
    }
    stack->next = self->unused;
    self->unused = stack;
}

/*
    Pop and delete the top token stack/context/textbuffer.
*/
void
Tokenizer_delete_top_of_stack(Tokenizer *self)
{
    // This text will be read again, which is what makes some pages slow
    self->work += self->head - self->topstack->ident.head;
    Tokenizer_discard(self, remove_top_of_stack(self));
}

/*
    Pop the current stack/context/textbuffer, returing the stack. The tokenizer keeps
    track of it, so nothing has to be done to free it when there is an error.
*/
Stack *
Tokenizer_pop(Tokenizer *self)
{
    if (push_textbuffer(self->topstack)) {
        return NULL;
    }
    return remove_top_of_stack(self);
}

/*
    Pop the current stack/context/textbuffer, returing the stack. We will also
    replace the underlying stack's context with the current stack's.
*/
Stack *
Tokenizer_pop_keeping_context(Tokenizer *self)
{
    Stack *stack = Tokenizer_pop(self);

    if (stack) {
        self->topstack->context = stack->context;
    }
    return stack;
}

/*
    Free all stacks and the tokens that are left in them. Intended to be called by the
    main tokenizer function after parsing is finished, or has failed.
*/
void
Tokenizer_free_stacks(Tokenizer *self)
{
    Stack *stack = self->allocated, *next;

    while (stack) {
        while (stack->size > 0) {
            Token_clear(&stack->tokens[--stack->size]);
        }
        next = stack->allocated;
        free(stack->tokens);
        free(stack);
        stack = next;
    }
    self->topstack = self->unused = self->allocated = NULL;
}

/*
    Compare two route_tree_nodes that are in their avl_tree_node forms.
*/
static int
compare_nodes(const struct avl_tree_node *na, const struct avl_tree_node *nb)
{
    route_tree_node *a = avl_tree_entry(na, route_tree_node, node);
    route_tree_node *b = avl_tree_entry(nb, route_tree_node, node);

    if (a->id.head < b->id.head) {
        return -1;
    }
    if (a->id.head > b->id.head) {
        return 1;
    }
    return (a->id.context > b->id.context) - (a->id.context < b->id.context);
}

/*
    Remember that the current route (head + context at push) is invalid.

    This will be noticed when calling Tokenizer_check_route with the same head
    and context, and the route will be failed immediately. That can change the
    result, so without memory to remember a route, the main tokenizer function
    raises a MemoryError.
*/
void
Tokenizer_memoize_bad_route(Tokenizer *self)
{
    route_tree_node *node = malloc(sizeof(route_tree_node));
    if (!node) {
        self->forgot_route = 1;
        return;
    }
    node->id = self->topstack->ident;
    if (avl_tree_insert(&self->bad_routes, &node->node, compare_nodes)) {
        free(node);
    }
}

/*
    Fail the current tokenization route. Discards the current
    stack/context/textbuffer and sets the BAD_ROUTE flag. Also records the
    ident of the failed stack so future parsing attempts down this route can be
    stopped early.
*/
void *
Tokenizer_fail_route(Tokenizer *self)
{
    uint64_t context = self->topstack->context;

    Tokenizer_memoize_bad_route(self);
    Tokenizer_delete_top_of_stack(self);
    FAIL_ROUTE(context);
    return NULL;
}

/*
    Check if a route with the given context failed here before, based on a
    previous call to Tokenizer_fail_route() with the same stack. (Or any other
    call to Tokenizer_memoize_bad_route().)

    Return 0 if safe and -1 if unsafe. The BAD_ROUTE flag will be set in the
    latter case.

    Leaving out a call can change the result, because the route could work now,
    for example outside of a heading. (The Python tokenizer checks every route
    on push, but this would introduce too much overhead in C tokenizer due to
    the need to check for a bad route after every call to Tokenizer_push.)
*/
int
Tokenizer_check_route(Tokenizer *self, uint64_t context)
{
    StackIdent ident = {self->head, context};
    struct avl_tree_node *node = (struct avl_tree_node *) (&ident + 1);

    if (avl_tree_lookup_node(self->bad_routes, node, compare_nodes)) {
        FAIL_ROUTE(context);
        return -1;
    }
    return 0;
}

/*
    Free the tokenizer's bad route cache tree. Intended to be called by the
    main tokenizer function after parsing is finished.
*/
void
Tokenizer_free_bad_route_tree(Tokenizer *self)
{
    struct avl_tree_node *cur = avl_tree_first_in_postorder(self->bad_routes);
    struct avl_tree_node *parent;
    while (cur) {
        route_tree_node *node = avl_tree_entry(cur, route_tree_node, node);
        parent = avl_get_parent(cur);
        free(node);
        cur = avl_tree_next_in_postorder(cur, parent);
    }
    self->bad_routes = NULL;
}

/*
    Add a token to the end or the beginning of the current token stack. Return it for
    its values to be set, which has to be done before adding another one.
*/
Token *
Tokenizer_add_token(Tokenizer *self, TokenKind kind, int first)
{
    Stack *top = self->topstack;
    Token *token;

    if (push_textbuffer(top) || reserve_tokens(top, 1)) {
        return NULL;
    }
    if (first) {
        token = top->tokens;
        memmove(token + 1, token, top->size * sizeof(Token));
    } else {
        token = &top->tokens[top->size];
    }
    top->size++;
    memset(token, 0, sizeof(Token));
    token->kind = kind;
    return token;
}

/*
    Write a string that is not from the input to the current token stack.
*/
int
Tokenizer_emit_string(Tokenizer *self, PyObject *string)
{
    Token *token = Tokenizer_add(self, Text);

    if (!token) {
        return -1;
    }
    token->number = 1;
    token->as.string = Py_NewRef(string);
    return 0;
}

/*
    Move the tokens of another stack to the current one. The other one must not be used
    after this.
*/
int
Tokenizer_emit_all(Tokenizer *self, Stack *stack)
{
    Stack *top = self->topstack;
    Token *first = stack->tokens;

    if (stack->size > 0 && first->kind == Text && !first->number) {
        // The text in the textbuffer continues in the first token
        if (top->textbuffer.length > 0) {
            if (Textbuffer_append(
                    &top->textbuffer, first->as.text.start, first->as.text.length)) {
                return -1;
            }
            first->as.text.start = top->textbuffer.start;
            first->as.text.length = top->textbuffer.length;
            top->textbuffer.length = 0;
        }
    } else if (push_textbuffer(top)) {
        return -1;
    }
    if (reserve_tokens(top, stack->size)) {
        return -1;
    }
    if (stack->size > 0) {
        memcpy(&top->tokens[top->size], stack->tokens, stack->size * sizeof(Token));
    }
    top->size += stack->size;
    stack->size = 0;
    Tokenizer_discard(self, stack);
    return 0;
}

/*
    Pop the current stack, write part of the input, and then write the stack.
*/
int
Tokenizer_emit_input_then_stack(Tokenizer *self, Py_ssize_t start, Py_ssize_t length)
{
    Stack *stack = Tokenizer_pop(self);

    if (!stack || Tokenizer_emit_input(self, start, length)) {
        return -1;
    }
    if (stack->size > 0) {
        if (Tokenizer_emit_all(self, stack)) {
            return -1;
        }
    } else {
        Tokenizer_discard(self, stack);
    }
    self->head--;
    return 0;
}
