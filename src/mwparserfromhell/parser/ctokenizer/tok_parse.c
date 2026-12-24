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

#include "tok_parse.h"
#include "contexts.h"
#include "definitions.h"
#include "tag_data.h"
#include "tok_support.h"
#include "tokens.h"

#define DIGITS    "0123456789"
#define HEXDIGITS "0123456789abcdefABCDEF"
#define ALPHANUM  "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

/* Limits */

#define MAX_BRACES      255
#define MAX_ENTITY_SIZE 8
#define MAX_SCHEME_SIZE 9 // Length of the longest one in definitions.c

/* What Tokenizer_parse_style() returns when the stack it was in goes on. */
static Stack NOT_FINISHED;

/* Forward declarations */

static Stack *Tokenizer_really_parse_external_link(Tokenizer *, int, Textbuffer *);
static int Tokenizer_parse_entity(Tokenizer *);
static int Tokenizer_parse_comment(Tokenizer *);
static int Tokenizer_handle_dl_term(Tokenizer *);
static int Tokenizer_parse_tag(Tokenizer *);

/*
    Determine whether the given code point is a marker.
*/
static int
is_marker(Py_UCS4 this)
{
    return this < sizeof(MARKERS) && MARKERS[this];
}

/*
    Return the position of the first character that has any of the given bits in a table
    of ASCII characters, starting at the given index, or the length of the text if there
    are none left.
*/
static inline Py_ssize_t
find_character(const TokenizerInput *text,
               Py_ssize_t index,
               const char *table,
               int bits)
{
#define FIND_CHARACTER(type)                                                           \
    do {                                                                               \
        const type *data = text->data;                                                 \
        while (index < text->length &&                                                 \
               (data[index] >= 128 || !(table[data[index]] & bits))) {                 \
            index++;                                                                   \
        }                                                                              \
        return index;                                                                  \
    } while (0)

    switch (text->kind) {
    case PyUnicode_1BYTE_KIND:
        FIND_CHARACTER(Py_UCS1);
    case PyUnicode_2BYTE_KIND:
        FIND_CHARACTER(Py_UCS2);
    default:
        FIND_CHARACTER(Py_UCS4);
    }

#undef FIND_CHARACTER
}

/*
    Write everything up to the next marker to the current textbuffer.
*/
static int
Tokenizer_emit_until_marker(Tokenizer *self)
{
    Py_ssize_t start = self->head;

    if (Tokenizer_count_work(self)) {
        return -1;
    }
    self->head = find_character(&self->text, start, MARKERS, 1);
    return self->head > start ? Tokenizer_emit_input(self, start, self->head - start)
                              : 0;
}

/*
    Given a context, return the heading level encoded within it.
*/
static int
heading_level_from_context(uint64_t n)
{
    int level;

    n /= LC_HEADING_LEVEL_1;
    for (level = 1; n > 1; n >>= 1) {
        level++;
    }
    return level;
}

/*
    Return the name of a tag, which is a part of the input, in lowercase.
*/
static PyObject *
lower_tag_name(Tokenizer *self, const Textbuffer *name)
{
    PyObject *text = Textbuffer_render(name, &self->text), *lowered;

    if (!text) {
        return NULL;
    }
    lowered = PyObject_CallMethod(text, "lower", NULL);
    Py_DECREF(text);
    return lowered;
}

/*
    Return whether two tag names are the same, ignoring their case and any whitespace
    after them, or -1 if there was an error.
*/
static int
is_same_tag_name(Tokenizer *self, Textbuffer first, Textbuffer second)
{
#define READ_NAME(name, index)                                                         \
    PyUnicode_READ(self->text.kind, self->text.data, (name).start + (index))
#define STRIP_NAME(name)                                                               \
    while ((name).length > 0 &&                                                        \
           Py_UNICODE_ISSPACE(READ_NAME(name, (name).length - 1))) {                   \
        (name).length--;                                                               \
    }

    PyObject *first_lowered, *second_lowered;
    int is_ascii = 1, retval = -1;
    Py_ssize_t i;

    STRIP_NAME(first);
    STRIP_NAME(second);
    for (i = 0; is_ascii && i < first.length; i++) {
        is_ascii = READ_NAME(first, i) < 128;
    }
    for (i = 0; is_ascii && i < second.length; i++) {
        is_ascii = READ_NAME(second, i) < 128;
    }
    if (is_ascii) {
        if (first.length != second.length) {
            return 0;
        }
        for (i = 0; i < first.length; i++) {
            if (Py_TOLOWER(READ_NAME(first, i)) != Py_TOLOWER(READ_NAME(second, i))) {
                return 0;
            }
        }
        return 1;
    }

    first_lowered = lower_tag_name(self, &first);
    second_lowered = first_lowered ? lower_tag_name(self, &second) : NULL;
    if (second_lowered) {
        retval = !PyUnicode_Compare(first_lowered, second_lowered);
    }
    Py_XDECREF(first_lowered);
    Py_XDECREF(second_lowered);
    return retval;

#undef READ_NAME
#undef STRIP_NAME
}

/*
    Return where the text of a Text token is in the input.
*/
static Textbuffer
get_text(const Token *token)
{
    return (Textbuffer){token->as.text.start, token->as.text.length};
}

/*
    Return where the name of the HTML tag the current stack is in is in the input.
*/
static Textbuffer
Tokenizer_get_tag_name(Tokenizer *self)
{
    return get_text(&self->topstack->tokens[1]);
}

/*
    Parse a template at the head of the wikicode string.
*/
static int
Tokenizer_parse_template(Tokenizer *self, int has_content)
{
    Stack *template;
    Py_ssize_t reset = self->head;
    uint64_t context = LC_TEMPLATE_NAME;

    if (has_content) {
        context |= LC_HAS_TEMPLATE;
    }

    template = Tokenizer_parse(self, context, 1);
    if (BAD_ROUTE) {
        self->head = reset;
        return 0;
    }
    if (!template) {
        return -1;
    }
    if (Tokenizer_emit_first(self, TemplateOpen)) {
        return -1;
    }
    if (Tokenizer_emit_all(self, template)) {
        return -1;
    }
    if (Tokenizer_emit(self, TemplateClose)) {
        return -1;
    }
    return 0;
}

/*
    Parse an argument at the head of the wikicode string.
*/
static int
Tokenizer_parse_argument(Tokenizer *self)
{
    Stack *argument;
    Py_ssize_t reset = self->head;

    argument = Tokenizer_parse(self, LC_ARGUMENT_NAME, 1);
    if (BAD_ROUTE) {
        self->head = reset;
        return 0;
    }
    if (!argument) {
        return -1;
    }
    if (Tokenizer_emit_first(self, ArgumentOpen)) {
        return -1;
    }
    if (Tokenizer_emit_all(self, argument)) {
        return -1;
    }
    if (Tokenizer_emit(self, ArgumentClose)) {
        return -1;
    }
    return 0;
}

/*
    Parse a template or argument at the head of the wikicode string.
*/
static int
Tokenizer_parse_template_or_argument(Tokenizer *self)
{
    Py_ssize_t start = self->head;
    int braces = 2, has_content = 0;
    Stack *tokenlist;

    self->head += 2;
    while (Tokenizer_read(self, 0) == '{' && braces < MAX_BRACES) {
        self->head++;
        braces++;
    }
    if (Tokenizer_push(self, 0)) {
        return -1;
    }
    while (braces) {
        if (braces == 1) {
            if (Tokenizer_emit_input_then_stack(self, start, 1)) {
                return -1;
            }
            return 0;
        }
        if (braces == 2) {
            if (Tokenizer_parse_template(self, has_content)) {
                return -1;
            }
            if (BAD_ROUTE) {
                RESET_ROUTE();
                if (Tokenizer_emit_input_then_stack(self, start, 2)) {
                    return -1;
                }
                return 0;
            }
            break;
        }
        if (Tokenizer_parse_argument(self)) {
            return -1;
        }
        if (BAD_ROUTE) {
            RESET_ROUTE();
            if (Tokenizer_parse_template(self, has_content)) {
                return -1;
            }
            if (BAD_ROUTE) {
                RESET_ROUTE();
                if (Tokenizer_emit_input_then_stack(self, start, braces)) {
                    return -1;
                }
                return 0;
            } else {
                braces -= 2;
            }
        } else {
            braces -= 3;
        }
        if (braces) {
            has_content = 1;
            self->head++;
        }
    }
    tokenlist = Tokenizer_pop(self);
    if (!tokenlist) {
        return -1;
    }
    if (Tokenizer_emit_all(self, tokenlist)) {
        return -1;
    }
    if (self->topstack->context & LC_FAIL_NEXT) {
        self->topstack->context ^= LC_FAIL_NEXT;
    }
    return 0;
}

/*
    Handle a template parameter at the head of the string.
*/
static int
Tokenizer_handle_template_param(Tokenizer *self)
{
    Stack *stack;

    if (self->topstack->context & LC_TEMPLATE_NAME) {
        if (!(self->topstack->context & (LC_HAS_TEXT | LC_HAS_TEMPLATE))) {
            Tokenizer_fail_route(self);
            return -1;
        }
        self->topstack->context ^= LC_TEMPLATE_NAME;
    } else if (self->topstack->context & LC_TEMPLATE_PARAM_VALUE) {
        self->topstack->context ^= LC_TEMPLATE_PARAM_VALUE;
    }
    if (self->topstack->context & LC_TEMPLATE_PARAM_KEY) {
        stack = Tokenizer_pop(self);
        if (!stack) {
            return -1;
        }
        if (Tokenizer_emit_all(self, stack)) {
            return -1;
        }
    } else {
        self->topstack->context |= LC_TEMPLATE_PARAM_KEY;
    }
    if (Tokenizer_emit(self, TemplateParamSeparator)) {
        return -1;
    }
    if (Tokenizer_push(self, self->topstack->context)) {
        return -1;
    }
    return 0;
}

/*
    Handle a template parameter's value at the head of the string.
*/
static int
Tokenizer_handle_template_param_value(Tokenizer *self)
{
    Stack *stack;

    stack = Tokenizer_pop(self);
    if (!stack) {
        return -1;
    }
    if (Tokenizer_emit_all(self, stack)) {
        return -1;
    }
    self->topstack->context ^= LC_TEMPLATE_PARAM_KEY;
    self->topstack->context |= LC_TEMPLATE_PARAM_VALUE;
    if (Tokenizer_emit(self, TemplateParamEquals)) {
        return -1;
    }
    return 0;
}

/*
    Handle the end of a template at the head of the string.
*/
static Stack *
Tokenizer_handle_template_end(Tokenizer *self)
{
    Stack *stack;

    if (self->topstack->context & LC_TEMPLATE_NAME) {
        if (!(self->topstack->context & (LC_HAS_TEXT | LC_HAS_TEMPLATE))) {
            return Tokenizer_fail_route(self);
        }
    } else if (self->topstack->context & LC_TEMPLATE_PARAM_KEY) {
        stack = Tokenizer_pop(self);
        if (!stack) {
            return NULL;
        }
        if (Tokenizer_emit_all(self, stack)) {
            return NULL;
        }
    }
    self->head++;
    stack = Tokenizer_pop(self);
    return stack;
}

/*
    Handle the separator between an argument's name and default.
*/
static int
Tokenizer_handle_argument_separator(Tokenizer *self)
{
    self->topstack->context ^= LC_ARGUMENT_NAME;
    self->topstack->context |= LC_ARGUMENT_DEFAULT;
    if (Tokenizer_emit(self, ArgumentSeparator)) {
        return -1;
    }
    return 0;
}

/*
    Handle the end of an argument at the head of the string.
*/
static Stack *
Tokenizer_handle_argument_end(Tokenizer *self)
{
    Stack *stack = Tokenizer_pop(self);

    self->head += 2;
    return stack;
}

/*
    Parse an internal wikilink at the head of the wikicode string.
*/
static int
Tokenizer_parse_wikilink(Tokenizer *self)
{
    Py_ssize_t reset;
    Stack *extlink, *wikilink;
    Token *token;

    reset = self->head + 1;
    self->head += 2;
    // If the wikilink looks like an external link, parse it as such:
    extlink = Tokenizer_really_parse_external_link(self, 1, NULL);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset + 1;
        // Otherwise, actually parse it as a wikilink:
        wikilink = Tokenizer_parse(self, LC_WIKILINK_TITLE, 1);
        if (BAD_ROUTE) {
            RESET_ROUTE();
            self->head = reset;
            if (Tokenizer_emit_input(self, reset - 1, 2)) {
                return -1;
            }
            return 0;
        }
        if (!wikilink) {
            return -1;
        }
        if (Tokenizer_emit(self, WikilinkOpen)) {
            return -1;
        }
        if (Tokenizer_emit_all(self, wikilink)) {
            return -1;
        }
        if (Tokenizer_emit(self, WikilinkClose)) {
            return -1;
        }
        return 0;
    }
    if (!extlink) {
        return -1;
    }
    if (self->topstack->context & LC_EXT_LINK_TITLE) {
        // In this exceptional case, an external link that looks like a
        // wikilink inside of an external link is parsed as text:
        Tokenizer_discard(self, extlink);
        self->head = reset;
        if (Tokenizer_emit_input(self, reset - 1, 2)) {
            return -1;
        }
        return 0;
    }
    if (Tokenizer_emit_input(self, reset - 1, 1)) {
        return -1;
    }
    token = Tokenizer_add(self, ExternalLinkOpen);
    if (!token) {
        return -1;
    }
    token->number = 1;
    if (Tokenizer_emit_all(self, extlink)) {
        return -1;
    }
    if (Tokenizer_emit(self, ExternalLinkClose)) {
        return -1;
    }
    return 0;
}

/*
    Handle the separator between a wikilink's title and its text.
*/
static int
Tokenizer_handle_wikilink_separator(Tokenizer *self)
{
    self->topstack->context ^= LC_WIKILINK_TITLE;
    self->topstack->context |= LC_WIKILINK_TEXT;
    if (Tokenizer_emit(self, WikilinkSeparator)) {
        return -1;
    }
    return 0;
}

/*
    Handle the end of a wikilink at the head of the string.
*/
static Stack *
Tokenizer_handle_wikilink_end(Tokenizer *self)
{
    Stack *stack = Tokenizer_pop(self);
    self->head += 1;
    return stack;
}

/*
    Return the length of the URI scheme at the head, including the colon and the slashes
    after it, or 0 if there is none that is valid for external links. Two slashes alone
    are valid too.
*/
static Py_ssize_t
Tokenizer_read_uri_scheme(Tokenizer *self)
{
    char scheme[MAX_SCHEME_SIZE + 1];
    Py_ssize_t length = 0;
    Py_UCS4 this;
    int slashes;

    if (Tokenizer_read(self, 0) == '/' && Tokenizer_read(self, 1) == '/') {
        return 2;
    }
    while ((this = Tokenizer_read(self, length)) < 128 &&
           (Py_ISALNUM(this) || this == '+' || this == '.' || this == '-')) {
        if (length == MAX_SCHEME_SIZE) {
            return 0;
        }
        scheme[length++] = (char) Py_TOLOWER(this);
    }
    scheme[length] = '\0';
    slashes = Tokenizer_read(self, length + 1) == '/' &&
              Tokenizer_read(self, length + 2) == '/';
    if (this != ':' || !is_scheme(scheme, slashes)) {
        return 0;
    }
    return length + (slashes ? 3 : 1);
}

/*
    Parse the URI scheme of a bracket-enclosed external link.
*/
static int
Tokenizer_parse_bracketed_uri_scheme(Tokenizer *self)
{
    Py_ssize_t length = Tokenizer_read_uri_scheme(self);

    if (!length) {
        // This is by far the most common case, since every wikilink gets here first
        FAIL_ROUTE(LC_EXT_LINK_URI);
        return 0;
    }
    if (Tokenizer_check_route(self, LC_EXT_LINK_URI) < 0) {
        return 0;
    }
    if (Tokenizer_push(self, LC_EXT_LINK_URI)) {
        return -1;
    }
    if (Tokenizer_emit_input(self, self->head, length)) {
        return -1;
    }
    self->head += length;
    return 0;
}

/*
    Return the length of the word at the end of the current textbuffer, right before the
    colon that was just read, if it is a URI scheme that is valid for external links, or
    0 if it is not.
*/
static Py_ssize_t
Tokenizer_find_free_uri_scheme(Tokenizer *self, int slashes)
{
    Py_ssize_t limit = self->topstack->textbuffer.length;
    char scheme[MAX_SCHEME_SIZE + 1];
    Py_ssize_t length = 0;
    Py_UCS4 this;

    scheme[MAX_SCHEME_SIZE] = '\0';
    while (length < limit) {
        this = Tokenizer_read_backwards(self, length + 2);
        // Stop at the first non-word character (equivalent to \W in regex)
        if (!Py_UNICODE_ISALNUM(this) && this != '_') {
            break;
        }
        if (this >= 128 || this == '_' || length == MAX_SCHEME_SIZE) {
            return 0;
        }
        scheme[MAX_SCHEME_SIZE - ++length] = (char) Py_TOLOWER(this);
    }
    return is_scheme(scheme + MAX_SCHEME_SIZE - length, slashes) ? length : 0;
}

/*
    Parse the URI scheme of a free (no brackets) external link.
*/
static int
Tokenizer_parse_free_uri_scheme(Tokenizer *self)
{
    int slashes = Tokenizer_read(self, 0) == '/' && Tokenizer_read(self, 1) == '/';
    // The scheme was just parsed as text, so it is in the textbuffer:
    Py_ssize_t length = Tokenizer_find_free_uri_scheme(self, slashes);
    uint64_t new_context = self->topstack->context | LC_EXT_LINK_URI;

    if (!length) {
        FAIL_ROUTE(0);
        return 0;
    }
    if (Tokenizer_check_route(self, new_context) < 0) {
        return 0;
    }
    if (Tokenizer_push(self, new_context)) {
        return -1;
    }
    if (slashes) {
        self->head += 2;
    }
    length += slashes ? 3 : 1;
    return Tokenizer_emit_input(self, self->head - length, length);
}

/*
    Handle text in a free external link, including trailing punctuation.
*/
static int
Tokenizer_handle_free_link_text(Tokenizer *self,
                                int *parens,
                                Textbuffer *tail,
                                Py_UCS4 this)
{
#define PUSH_TAIL_BUFFER(tail, error)                                                  \
    do {                                                                               \
        if (tail && tail->length > 0) {                                                \
            if (Tokenizer_emit_input(self, tail->start, tail->length)) {               \
                return error;                                                          \
            }                                                                          \
            tail->length = 0;                                                          \
        }                                                                              \
    } while (0)

    if (this == '(' && !(*parens)) {
        *parens = 1;
        PUSH_TAIL_BUFFER(tail, -1);
    } else if (this == ',' || this == ';' || this == '\\' || this == '.' ||
               this == ':' || this == '!' || this == '?' ||
               (!(*parens) && this == ')')) {
        return Textbuffer_append(tail, self->head, 1);
    } else {
        PUSH_TAIL_BUFFER(tail, -1);
    }
    return Tokenizer_emit_head(self);
}

/*
    Return whether the current head is the end of a URI.
*/
static int
Tokenizer_is_uri_end(Tokenizer *self, Py_UCS4 this, Py_UCS4 next)
{
    // Built from Tokenizer_parse()'s end sentinels:
    Py_UCS4 after = Tokenizer_read(self, 2);
    uint64_t ctx = self->topstack->context;

    return (!this || this == '\n' || this == '[' || this == ']' || this == '<' ||
            this == '>' || this == '"' || this == ' ' ||
            (this == '\'' && next == '\'') || (this == '|' && ctx & LC_TEMPLATE) ||
            (this == '=' && ctx & (LC_TEMPLATE_PARAM_KEY | LC_HEADING)) ||
            (this == '}' && next == '}' &&
             (ctx & LC_TEMPLATE || (after == '}' && ctx & LC_ARGUMENT))));
}

/*
    Really parse an external link.
*/
static Stack *
Tokenizer_really_parse_external_link(Tokenizer *self, int brackets, Textbuffer *extra)
{
    Py_UCS4 this, next;
    Py_ssize_t start;
    int parens = 0;

    if (brackets ? Tokenizer_parse_bracketed_uri_scheme(self)
                 : Tokenizer_parse_free_uri_scheme(self)) {
        return NULL;
    }
    if (BAD_ROUTE) {
        return NULL;
    }
    this = Tokenizer_read(self, 0);
    if (!this || this == '\n' || this == ' ' || this == ']') {
        return Tokenizer_fail_route(self);
    }
    if (!brackets && this == '[') {
        return Tokenizer_fail_route(self);
    }
    while (1) {
        start = self->head;
        self->head = find_character(&self->text, start, URI_MARKERS, brackets ? 1 : 3);
        if (self->head > start) {
            PUSH_TAIL_BUFFER(extra, NULL);
            if (Tokenizer_emit_input(self, start, self->head - start)) {
                return NULL;
            }
        }
        this = Tokenizer_read(self, 0);
        next = Tokenizer_read(self, 1);
        if (this == '&') {
            PUSH_TAIL_BUFFER(extra, NULL);
            if (Tokenizer_parse_entity(self)) {
                return NULL;
            }
        } else if (this == '<' && next == '!' && Tokenizer_read(self, 2) == '-' &&
                   Tokenizer_read(self, 3) == '-') {
            PUSH_TAIL_BUFFER(extra, NULL);
            if (Tokenizer_parse_comment(self)) {
                return NULL;
            }
        } else if (this == '{' && next == '{' && Tokenizer_CAN_RECURSE(self)) {
            PUSH_TAIL_BUFFER(extra, NULL);
            if (Tokenizer_parse_template_or_argument(self)) {
                return NULL;
            }
        } else if (brackets) {
            if (!this || this == '\n') {
                return Tokenizer_fail_route(self);
            }
            if (this == ']') {
                return Tokenizer_pop(self);
            }
            if (Tokenizer_is_uri_end(self, this, next)) {
                if (this == ' ') {
                    if (Tokenizer_emit(self, ExternalLinkSeparator)) {
                        return NULL;
                    }
                    self->head++;
                } else {
                    Token *token = Tokenizer_add(self, ExternalLinkSeparator);
                    if (!token) {
                        return NULL;
                    }
                    token->number = 1;
                }
                self->topstack->context ^= LC_EXT_LINK_URI;
                self->topstack->context |= LC_EXT_LINK_TITLE;
                return Tokenizer_parse(self, 0, 0);
            }
            if (Tokenizer_emit_head(self)) {
                return NULL;
            }
        } else {
            if (Tokenizer_is_uri_end(self, this, next)) {
                if (this == ' ') {
                    if (Textbuffer_append(extra, self->head, 1)) {
                        return NULL;
                    }
                } else {
                    self->head--;
                }
                return Tokenizer_pop(self);
            }
            if (Tokenizer_handle_free_link_text(self, &parens, extra, this)) {
                return NULL;
            }
        }
        self->head++;
    }
}

/*
    Remove the URI scheme of a new external link from the textbuffer.
*/
static void
Tokenizer_remove_uri_scheme_from_textbuffer(Tokenizer *self, Stack *link)
{
    Py_ssize_t index = link->tokens[0].as.text.start;

    while (PyUnicode_READ(self->text.kind, self->text.data, index) != ':') {
        self->topstack->textbuffer.length--;
        index++;
    }
}

/*
    Parse an external link at the head of the wikicode string.
*/
static int
Tokenizer_parse_external_link(Tokenizer *self, int brackets)
{
#define NOT_A_LINK                                                                     \
    do {                                                                               \
        if (!brackets && self->topstack->context & LC_DLTERM) {                        \
            return Tokenizer_handle_dl_term(self);                                     \
        }                                                                              \
        return Tokenizer_emit_head(self);                                              \
    } while (0)

    Py_ssize_t reset = self->head;
    Stack *link;
    Token *token;
    Textbuffer extra = {0};

    if (self->topstack->context & AGG_NO_EXT_LINKS || !(Tokenizer_CAN_RECURSE(self))) {
        NOT_A_LINK;
    }
    self->head++;
    link = Tokenizer_really_parse_external_link(self, brackets, &extra);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        NOT_A_LINK;
    }
    if (!link) {
        return -1;
    }
    if (!brackets) {
        Tokenizer_remove_uri_scheme_from_textbuffer(self, link);
    }
    token = Tokenizer_add(self, ExternalLinkOpen);
    if (!token) {
        return -1;
    }
    token->number = brackets;
    if (Tokenizer_emit_all(self, link)) {
        return -1;
    }
    if (Tokenizer_emit(self, ExternalLinkClose)) {
        return -1;
    }
    if (extra.length > 0) {
        return Tokenizer_emit_input(self, extra.start, extra.length);
    }
    return 0;
}

/*
    Parse a section heading at the head of the wikicode string.
*/
static int
Tokenizer_parse_heading(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    int best = 1, context, level;
    Stack *title;
    Token *token;

    self->global |= GL_HEADING;
    self->head += 1;
    while (Tokenizer_read(self, 0) == '=') {
        best++;
        self->head++;
    }
    context = LC_HEADING_LEVEL_1 << (best > 5 ? 5 : best - 1);
    title = Tokenizer_parse(self, context, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset + best - 1;
        if (Tokenizer_emit_input(self, reset, best)) {
            return -1;
        }
        self->global ^= GL_HEADING;
        return 0;
    }
    if (!title) {
        return -1;
    }
    level = title->heading_level;
    token = Tokenizer_add(self, HeadingStart);
    if (!token) {
        return -1;
    }
    token->number = level;
    if (level < best) {
        if (Tokenizer_emit_input(self, reset + level, best - level)) {
            return -1;
        }
    }
    if (Tokenizer_emit_all(self, title)) {
        return -1;
    }
    if (Tokenizer_emit(self, HeadingEnd)) {
        return -1;
    }
    self->global ^= GL_HEADING;
    return 0;
}

/*
    Handle the end of a section heading at the head of the string.
*/
static Stack *
Tokenizer_handle_heading_end(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    int best, current, level;
    Stack *after = NULL, *title;

    self->head += 1;
    best = 1;
    while (Tokenizer_read(self, 0) == '=') {
        best++;
        self->head++;
    }
    current = heading_level_from_context(self->topstack->context);
    level = current > best ? (best > 6 ? 6 : best) : (current > 6 ? 6 : current);
    // Try to check for a heading closure after this one:
    if (Tokenizer_CAN_RECURSE(self)) {
        after = Tokenizer_parse(self, self->topstack->context, 1);
    } else {
        FAIL_ROUTE(self->topstack->context);
    }
    if (BAD_ROUTE) {
        RESET_ROUTE();
        if (level < best) {
            if (Tokenizer_emit_input(self, reset, best - level)) {
                return NULL;
            }
        }
        self->head = reset + best - 1;
    } else {
        if (!after) {
            return NULL;
        }
        level = after->heading_level;
        if (Tokenizer_emit_input(self, reset, best)) {
            return NULL;
        }
        if (Tokenizer_emit_all(self, after)) {
            return NULL;
        }
    }
    title = Tokenizer_pop(self);
    if (title) {
        title->heading_level = level;
    }
    return title;
}

/*
    Actually parse an HTML entity and ensure that it is valid.
*/
static int
Tokenizer_really_parse_entity(Tokenizer *self)
{
    Py_ssize_t start;
    Token *token;
    Py_UCS4 this;
    int numeric, hexadecimal, i, j, test;
    char *valid, *def;
    char text[MAX_ENTITY_SIZE + 1] = {0};

#define FAIL_ROUTE_AND_EXIT()                                                          \
    do {                                                                               \
        Tokenizer_fail_route(self);                                                    \
        return 0;                                                                      \
    } while (0)

    if (Tokenizer_emit(self, HTMLEntityStart)) {
        return -1;
    }
    self->head++;
    this = Tokenizer_read(self, 0);
    if (!this) {
        Tokenizer_fail_route(self);
        return 0;
    }
    if (this == '#') {
        numeric = 1;
        if (Tokenizer_emit(self, HTMLEntityNumeric)) {
            return -1;
        }
        self->head++;
        this = Tokenizer_read(self, 0);
        if (!this) {
            Tokenizer_fail_route(self);
            return 0;
        }
        if (this == 'x' || this == 'X') {
            hexadecimal = 1;
            token = Tokenizer_add(self, HTMLEntityHex);
            if (!token) {
                return -1;
            }
            token->number = this;
            self->head++;
        } else {
            hexadecimal = 0;
        }
    } else {
        numeric = hexadecimal = 0;
    }
    if (hexadecimal) {
        valid = HEXDIGITS;
    } else if (numeric) {
        valid = DIGITS;
    } else {
        valid = ALPHANUM;
    }
    start = self->head;
    i = 0;
    while (1) {
        this = Tokenizer_read(self, 0);
        if (this == ';') {
            if (i == 0) {
                FAIL_ROUTE_AND_EXIT();
            }
            break;
        }
        if (i == 0 && numeric && this == '0') {
            self->head++;
            continue;
        }
        if (i >= MAX_ENTITY_SIZE) {
            FAIL_ROUTE_AND_EXIT();
        }
        if (is_marker(this)) {
            FAIL_ROUTE_AND_EXIT();
        }
        j = 0;
        while (1) {
            if (!valid[j]) {
                FAIL_ROUTE_AND_EXIT();
            }
            if (this == (Py_UCS4) valid[j]) {
                break;
            }
            j++;
        }
        text[i] = (char) this;
        self->head++;
        i++;
    }
    if (numeric) {
        sscanf(text, (hexadecimal ? "%x" : "%d"), &test);
        if (test < 1 || test > 0x10FFFF) {
            FAIL_ROUTE_AND_EXIT();
        }
    } else {
        i = 0;
        while (1) {
            def = entitydefs[i];
            if (!def) { // We've reached the end of the defs without finding it
                FAIL_ROUTE_AND_EXIT();
            }
            if (strcmp(text, def) == 0) {
                break;
            }
            i++;
        }
    }
    if (Tokenizer_emit_input(self, start, self->head - start)) {
        return -1;
    }
    if (Tokenizer_emit(self, HTMLEntityEnd)) {
        return -1;
    }
    return 0;
}

/*
    Parse an HTML entity at the head of the wikicode string.
*/
static int
Tokenizer_parse_entity(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    Stack *tokenlist;

    if (Tokenizer_check_route(self, LC_HTML_ENTITY) < 0) {
        goto on_bad_route;
    }
    if (Tokenizer_push(self, LC_HTML_ENTITY)) {
        return -1;
    }
    if (Tokenizer_really_parse_entity(self)) {
        return -1;
    }
    if (BAD_ROUTE) {
    on_bad_route:
        RESET_ROUTE();
        self->head = reset;
        if (Tokenizer_emit_head(self)) {
            return -1;
        }
        return 0;
    }
    tokenlist = Tokenizer_pop(self);
    if (!tokenlist) {
        return -1;
    }
    if (Tokenizer_emit_all(self, tokenlist)) {
        return -1;
    }
    return 0;
}

/*
    Parse an HTML comment at the head of the wikicode string.
*/
static int
Tokenizer_parse_comment(Tokenizer *self)
{
    Py_ssize_t reset = self->head + 3;
    Stack *comment;
    Py_UCS4 this;

    self->head += 4;
    if (Tokenizer_push(self, 0)) {
        return -1;
    }
    while (1) {
        this = Tokenizer_read(self, 0);
        if (!this) {
            Tokenizer_delete_top_of_stack(self);
            self->head = reset;
            return Tokenizer_emit_input(self, reset - 3, 4);
        }
        if (this == '-' && Tokenizer_read(self, 1) == this &&
            Tokenizer_read(self, 2) == '>') {
            if (Tokenizer_emit_first(self, CommentStart)) {
                return -1;
            }
            if (Tokenizer_emit(self, CommentEnd)) {
                return -1;
            }
            comment = Tokenizer_pop(self);
            if (!comment) {
                return -1;
            }
            if (Tokenizer_emit_all(self, comment)) {
                return -1;
            }
            self->head += 2;
            if (self->topstack->context & LC_FAIL_NEXT) {
                /* _verify_safe() sets this flag while parsing a template or
                   link when it encounters what might be a comment -- we must
                   unset it to let _verify_safe() know it was correct: */
                self->topstack->context ^= LC_FAIL_NEXT;
            }
            return 0;
        }
        if (Tokenizer_emit_head(self)) {
            return -1;
        }
        self->head++;
    }
}

/*
    Write a pending tag attribute from data to the stack.
*/
static int
Tokenizer_push_tag_buffer(Tokenizer *self, TagData *data)
{
    Stack *tokens;
    Token *token;

    if (data->context & TAG_QUOTED) {
        token = Tokenizer_add_first(self, TagAttrQuote);
        if (!token) {
            return -1;
        }
        token->number = data->quoter;
        tokens = Tokenizer_pop(self);
        if (!tokens) {
            return -1;
        }
        if (Tokenizer_emit_all(self, tokens)) {
            return -1;
        }
    }
    token = Tokenizer_add_first(self, TagAttrStart);
    if (!token) {
        return -1;
    }
    token->as.pad.first = Textbuffer_render(&data->pad_first, &self->text);
    if (!token->as.pad.first) {
        return -1;
    }
    token->as.pad.before_eq = Textbuffer_render(&data->pad_before_eq, &self->text);
    if (!token->as.pad.before_eq) {
        return -1;
    }
    token->as.pad.after_eq = Textbuffer_render(&data->pad_after_eq, &self->text);
    if (!token->as.pad.after_eq) {
        return -1;
    }
    tokens = Tokenizer_pop(self);
    if (!tokens) {
        return -1;
    }
    if (Tokenizer_emit_all(self, tokens)) {
        return -1;
    }
    data->pad_first.length = 0;
    data->pad_before_eq.length = 0;
    data->pad_after_eq.length = 0;
    return 0;
}

/*
    Handle whitespace inside of an HTML open tag.
*/
static int
Tokenizer_handle_tag_space(Tokenizer *self, TagData *data)
{
    uint64_t ctx = data->context;
    uint64_t end_of_value =
        (ctx & TAG_ATTR_VALUE && !(ctx & (TAG_QUOTED | TAG_NOTE_QUOTE)));

    if (end_of_value || (ctx & TAG_QUOTED && ctx & TAG_NOTE_SPACE)) {
        if (Tokenizer_push_tag_buffer(self, data)) {
            return -1;
        }
        data->context = TAG_ATTR_READY;
    } else if (ctx & TAG_NOTE_SPACE) {
        data->context = TAG_ATTR_READY;
    } else if (ctx & TAG_ATTR_NAME) {
        data->context |= TAG_NOTE_EQUALS;
        if (Textbuffer_append(&data->pad_before_eq, self->head, 1)) {
            return -1;
        }
    }
    if (ctx & TAG_QUOTED && !(ctx & TAG_NOTE_SPACE)) {
        if (Tokenizer_emit_head(self)) {
            return -1;
        }
    } else if (data->context & TAG_ATTR_READY) {
        return Textbuffer_append(&data->pad_first, self->head, 1);
    } else if (data->context & TAG_ATTR_VALUE) {
        return Textbuffer_append(&data->pad_after_eq, self->head, 1);
    }
    return 0;
}

/*
    Handle regular text inside of an HTML open tag.
*/
static int
Tokenizer_handle_tag_text(Tokenizer *self, Py_UCS4 text)
{
    Py_UCS4 next = Tokenizer_read(self, 1);

    if (!is_marker(text) || !Tokenizer_CAN_RECURSE(self)) {
        return Tokenizer_emit_head(self);
    } else if (text == next && next == '{') {
        return Tokenizer_parse_template_or_argument(self);
    } else if (text == next && next == '[') {
        return Tokenizer_parse_wikilink(self);
    } else if (text == '<') {
        return Tokenizer_parse_tag(self);
    }
    return Tokenizer_emit_head(self);
}

/*
    Handle all sorts of text data inside of an HTML open tag.
*/
static int
Tokenizer_handle_tag_data(Tokenizer *self, TagData *data, Py_UCS4 chunk)
{
    int first_time, escaped;

    if (data->context & TAG_NAME) {
        first_time = !(data->context & TAG_NOTE_SPACE);
        if (Py_UNICODE_ISSPACE(chunk) && !first_time) {
            // Any whitespace ends the name, including a newline (also a marker)
            data->context = TAG_ATTR_READY;
            return Tokenizer_handle_tag_space(self, data);
        } else if (is_marker(chunk) || Py_UNICODE_ISSPACE(chunk)) {
            // Tags must start with text, not spaces
            Tokenizer_fail_route(self);
            return 0;
        } else if (first_time) {
            data->context |= TAG_NOTE_SPACE;
        }
    } else if (Py_UNICODE_ISSPACE(chunk)) {
        return Tokenizer_handle_tag_space(self, data);
    } else if (data->context & TAG_NOTE_SPACE) {
        if (data->context & TAG_QUOTED) {
            data->context = TAG_ATTR_VALUE;
            Tokenizer_memoize_bad_route(self);
            Tokenizer_delete_top_of_stack(self);
            self->head = data->reset - 1; // Will be auto-incremented
        } else {
            Tokenizer_fail_route(self);
        }
        return 0;
    } else if (data->context & TAG_ATTR_READY) {
        data->context = TAG_ATTR_NAME;
        if (Tokenizer_push(self, LC_TAG_ATTR)) {
            return -1;
        }
    } else if (data->context & TAG_ATTR_NAME) {
        if (chunk == '=') {
            data->context = TAG_ATTR_VALUE | TAG_NOTE_QUOTE;
            if (Tokenizer_emit(self, TagAttrEquals)) {
                return -1;
            }
            return 0;
        }
        if (data->context & TAG_NOTE_EQUALS) {
            if (Tokenizer_push_tag_buffer(self, data)) {
                return -1;
            }
            data->context = TAG_ATTR_NAME;
            if (Tokenizer_push(self, LC_TAG_ATTR)) {
                return -1;
            }
        }
    } else { // data->context & TAG_ATTR_VALUE assured
        escaped = (Tokenizer_read_backwards(self, 1) == '\\' &&
                   Tokenizer_read_backwards(self, 2) != '\\');
        if (data->context & TAG_NOTE_QUOTE) {
            data->context ^= TAG_NOTE_QUOTE;
            if ((chunk == '"' || chunk == '\'') && !escaped) {
                data->context |= TAG_QUOTED;
                data->quoter = chunk;
                data->reset = self->head;
                if (Tokenizer_check_route(self, self->topstack->context) < 0) {
                    RESET_ROUTE();
                    data->context = TAG_ATTR_VALUE;
                    self->head--;
                } else if (Tokenizer_push(self, self->topstack->context)) {
                    return -1;
                }
                return 0;
            }
        } else if (data->context & TAG_QUOTED) {
            if (chunk == data->quoter && !escaped) {
                data->context |= TAG_NOTE_SPACE;
                return 0;
            }
        }
    }
    return Tokenizer_handle_tag_text(self, chunk);
}

/*
    Handle the closing of a open tag (<foo>).
*/
static int
Tokenizer_handle_tag_close_open(Tokenizer *self, TagData *data, TokenKind kind)
{
    Token *token;

    if (data->context & (TAG_ATTR_NAME | TAG_ATTR_VALUE)) {
        if (Tokenizer_push_tag_buffer(self, data)) {
            return -1;
        }
    }
    token = Tokenizer_add(self, kind);
    if (!token) {
        return -1;
    }
    token->as.tag.padding = Textbuffer_render(&data->pad_first, &self->text);
    if (!token->as.tag.padding) {
        return -1;
    }
    self->head++;
    return 0;
}

/*
    Handle the opening of a closing tag (</foo>).
*/
static int
Tokenizer_handle_tag_open_close(Tokenizer *self)
{
    if (Tokenizer_emit(self, TagOpenClose)) {
        return -1;
    }
    if (Tokenizer_push(self, LC_TAG_CLOSE)) {
        return -1;
    }
    self->head++;
    return 0;
}

/*
    Handle the ending of a closing tag (</foo>).
*/
static Stack *
Tokenizer_handle_tag_close_close(Tokenizer *self)
{
    Stack *closing;
    Token *first;
    int valid = 0;

    closing = Tokenizer_pop(self);
    if (!closing) {
        return NULL;
    }
    first = closing->tokens;
    if (closing->size == 1 && first->kind == Text) {
        valid = is_same_tag_name(self, get_text(first), Tokenizer_get_tag_name(self));
        if (valid < 0) {
            return NULL;
        }
    }
    if (!valid) {
        Tokenizer_discard(self, closing);
        return Tokenizer_fail_route(self);
    }
    if (Tokenizer_emit_all(self, closing)) {
        return NULL;
    }
    if (Tokenizer_emit(self, TagCloseClose)) {
        return NULL;
    }
    return Tokenizer_pop(self);
}

/*
    Handle the body of an HTML tag that is parser-blacklisted.
*/
static Stack *
Tokenizer_handle_blacklisted_tag(Tokenizer *self)
{
    Textbuffer buffer;
    Py_UCS4 this, next;
    Py_ssize_t reset;
    int same;

    while (1) {
        if (Tokenizer_emit_until_marker(self)) {
            return NULL;
        }
        this = Tokenizer_read(self, 0);
        next = Tokenizer_read(self, 1);
        if (!this) {
            return Tokenizer_fail_route(self);
        } else if (this == '<' && next == '/') {
            self->head += 2;
            reset = self->head - 1;
            buffer = (Textbuffer){self->head, 0};
            while ((this = Tokenizer_read(self, 0)), 1) {
                if (this == '>') {
                    same = is_same_tag_name(self, Tokenizer_get_tag_name(self), buffer);
                    if (same < 0) {
                        return NULL;
                    }
                    if (!same) {
                        goto no_matching_end;
                    }
                    if (Tokenizer_emit(self, TagOpenClose)) {
                        return NULL;
                    }
                    if (Tokenizer_emit_input(self, buffer.start, buffer.length)) {
                        return NULL;
                    }
                    if (Tokenizer_emit(self, TagCloseClose)) {
                        return NULL;
                    }
                    return Tokenizer_pop(self);
                }
                if (!this || this == '\n') {
                no_matching_end:
                    self->work += buffer.length; // This text will be read again
                    self->head = reset;
                    if (Tokenizer_emit_input(self, reset - 1, 2)) {
                        return NULL;
                    }
                    break;
                }
                if (Textbuffer_append(&buffer, self->head, 1)) {
                    return NULL;
                }
                self->head++;
            }
        } else if (this == '&') {
            if (Tokenizer_parse_entity(self)) {
                return NULL;
            }
        } else if (Tokenizer_emit_head(self)) {
            return NULL;
        }
        self->head++;
    }
}

/*
    Handle the end of an implicitly closing single-only HTML tag.
*/
static Stack *
Tokenizer_handle_single_only_tag_end(Tokenizer *self)
{
    // The last token is the TagCloseOpen that handle_tag_close_open just added
    Token *token = &self->topstack->tokens[self->topstack->size - 1];

    token->kind = TagCloseSelfclose;
    token->number = 1;
    self->head--; // Offset displacement done by handle_tag_close_open
    return Tokenizer_pop(self);
}

/*
    Handle the stream end when inside a single-supporting HTML tag.
*/
static Stack *
Tokenizer_handle_single_tag_end(Tokenizer *self)
{
    Stack *stack = self->topstack;
    Token *token = NULL;
    Py_ssize_t index;
    int depth = 1;

    for (index = 2; index < stack->size; index++) {
        token = &stack->tokens[index];
        if (token->kind == TagOpenOpen) {
            depth++;
        } else if (token->kind == TagCloseOpen) {
            depth--;
            if (depth == 0) {
                break;
            }
        } else if (token->kind == TagCloseSelfclose) {
            depth--;
            if (depth == 0) { // Should never happen
                return NULL;
            }
        }
    }
    if (!token || depth > 0) {
        return NULL;
    }
    token->kind = TagCloseSelfclose;
    token->number = 1;
    Py_CLEAR(token->as.tag.wiki_markup);
    return Tokenizer_pop(self);
}

/*
    Actually parse an HTML tag, starting with the open (<foo>).
*/
static Stack *
Tokenizer_really_parse_tag(Tokenizer *self)
{
    TagData tag_data = {.context = TAG_NAME}, *data = &tag_data;
    Textbuffer name;
    Py_UCS4 this, next;
    int can_exit, single_only, parsable;

    if (Tokenizer_check_route(self, LC_TAG_OPEN) < 0) {
        return NULL;
    }
    if (Tokenizer_push(self, LC_TAG_OPEN)) {
        return NULL;
    }
    if (Tokenizer_emit(self, TagOpenOpen)) {
        return NULL;
    }
    while (1) {
        if (data->context == TAG_IN_QUOTES && Tokenizer_emit_until_marker(self)) {
            return NULL;
        }
        this = Tokenizer_read(self, 0);
        next = Tokenizer_read(self, 1);
        can_exit = (!(data->context & (TAG_QUOTED | TAG_NAME)) ||
                    data->context & TAG_NOTE_SPACE);
        if (!this) {
            if (self->topstack->context & LC_TAG_ATTR) {
                if (data->context & TAG_QUOTED) {
                    // Unclosed attribute quote: reset, don't die
                    data->context = TAG_ATTR_VALUE;
                    Tokenizer_memoize_bad_route(self);
                    Tokenizer_delete_top_of_stack(self);
                    self->head = data->reset;
                    continue;
                }
                Tokenizer_delete_top_of_stack(self);
            }
            return Tokenizer_fail_route(self);
        } else if (this == '>' && can_exit) {
            if (Tokenizer_handle_tag_close_open(self, data, TagCloseOpen)) {
                return NULL;
            }
            self->topstack->context = LC_TAG_BODY;
            name = Tokenizer_get_tag_name(self);
            single_only = is_single_only(&self->text, &name);
            parsable = single_only ? 0 : is_parsable(&self->text, &name);
            if (single_only < 0 || parsable < 0) {
                return NULL;
            }
            if (single_only) {
                return Tokenizer_handle_single_only_tag_end(self);
            }
            if (parsable) {
                return Tokenizer_parse(self, 0, 0);
            }
            return Tokenizer_handle_blacklisted_tag(self);
        } else if (this == '/' && next == '>' && can_exit) {
            if (Tokenizer_handle_tag_close_open(self, data, TagCloseSelfclose)) {
                return NULL;
            }
            return Tokenizer_pop(self);
        } else {
            if (Tokenizer_handle_tag_data(self, data, this) || BAD_ROUTE) {
                return NULL;
            }
        }
        self->head++;
    }
}

/*
    Handle the (possible) start of an implicitly closing single tag.
*/
static int
Tokenizer_handle_invalid_tag_start(Tokenizer *self)
{
    Py_ssize_t reset = self->head + 1, pos = 0;
    Textbuffer name = {reset + 1, 0};
    Stack *tag = NULL;
    Py_UCS4 this;
    int single_only;

    self->head += 2;
    while (1) {
        this = Tokenizer_read(self, pos);
        if (Py_UNICODE_ISSPACE(this) || is_marker(this)) {
            name.length = pos;
            single_only = is_single_only(&self->text, &name);
            if (single_only < 0) {
                return -1;
            }
            if (!single_only) {
                FAIL_ROUTE(0);
            }
            break;
        }
        pos++;
    }
    if (!BAD_ROUTE) {
        tag = Tokenizer_really_parse_tag(self);
    }
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        return Tokenizer_emit_input(self, reset - 1, 2);
    }
    if (!tag) {
        return -1;
    }
    // Set invalid=True flag of TagOpenOpen
    tag->tokens[0].number = 1;
    if (Tokenizer_emit_all(self, tag)) {
        return -1;
    }
    return 0;
}

/*
    Parse an HTML tag at the head of the wikicode string.
*/
static int
Tokenizer_parse_tag(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    Stack *tag;

    self->head++;
    tag = Tokenizer_really_parse_tag(self);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        return Tokenizer_emit_head(self);
    }
    if (!tag) {
        return -1;
    }
    if (Tokenizer_emit_all(self, tag)) {
        return -1;
    }
    return 0;
}

/*
    Write the body of a tag and the tokens that should surround it.
*/
static int
Tokenizer_emit_style_tag(Tokenizer *self, PyObject *tag, PyObject *ticks, Stack *body)
{
    Token *token = Tokenizer_add(self, TagOpenOpen);

    if (!token) {
        return -1;
    }
    token->as.tag.wiki_markup = Py_NewRef(ticks);
    if (Tokenizer_emit_string(self, tag)) {
        return -1;
    }
    if (Tokenizer_emit(self, TagCloseOpen)) {
        return -1;
    }
    if (Tokenizer_emit_all(self, body)) {
        return -1;
    }
    if (Tokenizer_emit(self, TagOpenClose)) {
        return -1;
    }
    if (Tokenizer_emit_string(self, tag)) {
        return -1;
    }
    if (Tokenizer_emit(self, TagCloseClose)) {
        return -1;
    }
    return 0;
}

/*
    Parse wiki-style italics.
*/
static int
Tokenizer_parse_italics(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    uint64_t context;
    Stack *stack;

    stack = Tokenizer_parse(self, LC_STYLE_ITALICS, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        if (BAD_ROUTE_CONTEXT & LC_STYLE_PASS_AGAIN) {
            context = LC_STYLE_ITALICS | LC_STYLE_SECOND_PASS;
            stack = Tokenizer_parse(self, context, 1);
            if (BAD_ROUTE) {
                RESET_ROUTE();
                self->head = reset;
                return Tokenizer_emit_input(self, reset - 2, 2);
            }
        } else {
            return Tokenizer_emit_input(self, reset - 2, 2);
        }
    }
    if (!stack) {
        return -1;
    }
    return Tokenizer_emit_style_tag(self, str_tag_i, str_markup_italics, stack);
}

/*
    Parse wiki-style bold.
*/
static int
Tokenizer_parse_bold(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    Stack *stack;

    stack = Tokenizer_parse(self, LC_STYLE_BOLD, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        if (self->topstack->context & LC_STYLE_SECOND_PASS) {
            return Tokenizer_emit_input(self, reset - 3, 1) ? -1 : 1;
        }
        if (self->topstack->context & LC_STYLE_ITALICS) {
            self->topstack->context |= LC_STYLE_PASS_AGAIN;
            return Tokenizer_emit_input(self, reset - 3, 3);
        }
        if (Tokenizer_emit_input(self, reset - 3, 1)) {
            return -1;
        }
        return Tokenizer_parse_italics(self);
    }
    if (!stack) {
        return -1;
    }
    return Tokenizer_emit_style_tag(self, str_tag_b, str_markup_bold, stack);
}

/*
    Parse wiki-style italics and bold together (i.e., five ticks).
*/
static int
Tokenizer_parse_italics_and_bold(Tokenizer *self)
{
    Py_ssize_t start = self->head - 5, reset = self->head;
    Stack *stack, *stack2;

    stack = Tokenizer_parse(self, LC_STYLE_BOLD, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        stack = Tokenizer_parse(self, LC_STYLE_ITALICS, 1);
        if (BAD_ROUTE) {
            RESET_ROUTE();
            self->head = reset;
            return Tokenizer_emit_input(self, start, 5);
        }
        if (!stack) {
            return -1;
        }
        reset = self->head;
        stack2 = Tokenizer_parse(self, LC_STYLE_BOLD, 1);
        if (BAD_ROUTE) {
            RESET_ROUTE();
            self->head = reset;
            if (Tokenizer_emit_input(self, start, 3)) {
                return -1;
            }
            return Tokenizer_emit_style_tag(self, str_tag_i, str_markup_italics, stack);
        }
        if (!stack2) {
            return -1;
        }
        if (Tokenizer_push(self, 0)) {
            return -1;
        }
        if (Tokenizer_emit_style_tag(self, str_tag_i, str_markup_italics, stack)) {
            return -1;
        }
        if (Tokenizer_emit_all(self, stack2)) {
            return -1;
        }
        stack2 = Tokenizer_pop(self);
        if (!stack2) {
            return -1;
        }
        return Tokenizer_emit_style_tag(self, str_tag_b, str_markup_bold, stack2);
    }
    if (!stack) {
        return -1;
    }
    reset = self->head;
    stack2 = Tokenizer_parse(self, LC_STYLE_ITALICS, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        if (Tokenizer_emit_input(self, start, 2)) {
            return -1;
        }
        return Tokenizer_emit_style_tag(self, str_tag_b, str_markup_bold, stack);
    }
    if (!stack2) {
        return -1;
    }
    if (Tokenizer_push(self, 0)) {
        return -1;
    }
    if (Tokenizer_emit_style_tag(self, str_tag_b, str_markup_bold, stack)) {
        return -1;
    }
    if (Tokenizer_emit_all(self, stack2)) {
        return -1;
    }
    stack2 = Tokenizer_pop(self);
    if (!stack2) {
        return -1;
    }
    return Tokenizer_emit_style_tag(self, str_tag_i, str_markup_italics, stack2);
}

/*
    Parse wiki-style formatting (''/''' for italics/bold). Return NOT_FINISHED if this
    did not end the current stack.
*/
static Stack *
Tokenizer_parse_style(Tokenizer *self)
{
    Py_ssize_t start = self->head, ticks = 2;
    uint64_t context = self->topstack->context;

    self->head += 2;
    while (Tokenizer_read(self, 0) == '\'') {
        self->head++;
        ticks++;
    }
    if (ticks > 5) {
        if (Tokenizer_emit_input(self, start, ticks - 5)) {
            return NULL;
        }
        ticks = 5;
    } else if (ticks == 4) {
        if (Tokenizer_emit_input(self, start, 1)) {
            return NULL;
        }
        ticks = 3;
    }
    if ((context & LC_STYLE_ITALICS && (ticks == 2 || ticks == 5)) ||
        (context & LC_STYLE_BOLD && (ticks == 3 || ticks == 5))) {
        if (ticks == 5) {
            self->head -= context & LC_STYLE_ITALICS ? 3 : 2;
        }
        return Tokenizer_pop(self);
    }
    if (!Tokenizer_CAN_RECURSE(self)) {
        if (ticks == 3) {
            if (context & LC_STYLE_SECOND_PASS) {
                if (Tokenizer_emit_input(self, self->head - ticks, 1)) {
                    return NULL;
                }
                return Tokenizer_pop(self);
            }
            if (context & LC_STYLE_ITALICS) {
                self->topstack->context |= LC_STYLE_PASS_AGAIN;
            }
        }
        if (Tokenizer_emit_input(self, self->head - ticks, ticks)) {
            return NULL;
        }
    } else if (ticks == 2) {
        if (Tokenizer_parse_italics(self)) {
            return NULL;
        }
    } else if (ticks == 3) {
        switch (Tokenizer_parse_bold(self)) {
        case 1:
            return Tokenizer_pop(self);
        case -1:
            return NULL;
        }
    } else {
        if (Tokenizer_parse_italics_and_bold(self)) {
            return NULL;
        }
    }
    self->head--;
    return &NOT_FINISHED;
}

/*
    Handle a list marker at the head (#, *, ;, :).
*/
static int
Tokenizer_handle_list_marker(Tokenizer *self)
{
    Token *token;
    Py_UCS4 code = Tokenizer_read(self, 0);

    if (code == ';') {
        self->topstack->context |= LC_DLTERM;
    }
    token = Tokenizer_add(self, TagOpenOpen);
    if (!token) {
        return -1;
    }
    if (!(token->as.tag.wiki_markup = PyUnicode_FROM_SINGLE(code))) {
        return -1;
    }
    if (Tokenizer_emit_string(self, GET_HTML_TAG(code))) {
        return -1;
    }
    if (Tokenizer_emit(self, TagCloseSelfclose)) {
        return -1;
    }
    return 0;
}

/*
    Handle a wiki-style list (#, *, ;, :).
*/
static int
Tokenizer_handle_list(Tokenizer *self)
{
    Py_UCS4 marker = Tokenizer_read(self, 1);

    if (Tokenizer_handle_list_marker(self)) {
        return -1;
    }
    while (marker == '#' || marker == '*' || marker == ';' || marker == ':') {
        self->head++;
        if (Tokenizer_handle_list_marker(self)) {
            return -1;
        }
        marker = Tokenizer_read(self, 1);
    }
    return 0;
}

/*
    Handle a wiki-style horizontal rule (----) in the string.
*/
static int
Tokenizer_handle_hr(Tokenizer *self)
{
    Textbuffer buffer = {self->head, 4};
    Token *token;

    self->head += 3;
    while (Tokenizer_read(self, 1) == '-') {
        buffer.length++;
        self->head++;
    }
    token = Tokenizer_add(self, TagOpenOpen);
    if (!token) {
        return -1;
    }
    token->as.tag.wiki_markup = Textbuffer_render(&buffer, &self->text);
    if (!token->as.tag.wiki_markup) {
        return -1;
    }
    if (Tokenizer_emit_string(self, str_tag_hr)) {
        return -1;
    }
    if (Tokenizer_emit(self, TagCloseSelfclose)) {
        return -1;
    }
    return 0;
}

/*
    Handle the term in a description list ('foo' in ';foo:bar').
*/
static int
Tokenizer_handle_dl_term(Tokenizer *self)
{
    self->topstack->context ^= LC_DLTERM;
    if (Tokenizer_read(self, 0) == ':') {
        return Tokenizer_handle_list_marker(self);
    }
    return Tokenizer_emit_head(self);
}

/*
    Emit a table tag. Steals the reference to the padding. The markup before the
    contents may be NULL if there is none.
*/
static int
Tokenizer_emit_table_tag(Tokenizer *self,
                         PyObject *open_open_markup,
                         PyObject *tag,
                         Stack *style,
                         PyObject *padding,
                         PyObject *close_open_markup,
                         Stack *contents,
                         PyObject *open_close_markup)
{
    Token *token = Tokenizer_add(self, TagOpenOpen);

    if (!token) {
        goto fail;
    }
    token->as.tag.wiki_markup = Py_NewRef(open_open_markup);
    if (Tokenizer_emit_string(self, tag)) {
        goto fail;
    }
    if (style) {
        if (Tokenizer_emit_all(self, style)) {
            goto fail;
        }
    }
    token = Tokenizer_add(self, TagCloseOpen);
    if (!token) {
        goto fail;
    }
    token->as.tag.wiki_markup = Py_XNewRef(close_open_markup);
    token->as.tag.padding = padding;
    if (Tokenizer_emit_all(self, contents)) {
        return -1;
    }
    token = Tokenizer_add(self, TagOpenClose);
    if (!token) {
        return -1;
    }
    token->as.tag.wiki_markup = Py_NewRef(open_close_markup);
    if (Tokenizer_emit_string(self, tag)) {
        return -1;
    }
    if (Tokenizer_emit(self, TagCloseClose)) {
        return -1;
    }
    return 0;

fail:
    Py_DECREF(padding);
    return -1;
}

/*
    Handle style attributes for a table until an ending token.
*/
static PyObject *
Tokenizer_handle_table_style(Tokenizer *self, Py_UCS4 end_token)
{
    TagData tag_data = {.context = TAG_ATTR_READY}, *data = &tag_data;
    PyObject *padding;
    Py_UCS4 this;
    int can_exit;

    while (1) {
        if (data->context == TAG_IN_QUOTES && Tokenizer_emit_until_marker(self)) {
            return NULL;
        }
        this = Tokenizer_read(self, 0);
        can_exit = (!(data->context & TAG_QUOTED) || data->context & TAG_NOTE_SPACE);
        if (this == end_token && can_exit) {
            if (data->context & (TAG_ATTR_NAME | TAG_ATTR_VALUE)) {
                if (Tokenizer_push_tag_buffer(self, data)) {
                    return NULL;
                }
            }
            if (Py_UNICODE_ISSPACE(this)) {
                if (Textbuffer_append(&data->pad_first, self->head, 1)) {
                    return NULL;
                }
            }
            padding = Textbuffer_render(&data->pad_first, &self->text);
            if (!padding) {
                return NULL;
            }
            return padding;
        } else if (!this || this == end_token) {
            if (self->topstack->context & LC_TAG_ATTR) {
                if (data->context & TAG_QUOTED) {
                    // Unclosed attribute quote: reset, don't die
                    data->context = TAG_ATTR_VALUE;
                    Tokenizer_memoize_bad_route(self);
                    Tokenizer_delete_top_of_stack(self);
                    self->head = data->reset;
                    continue;
                }
                Tokenizer_delete_top_of_stack(self);
            }
            return Tokenizer_fail_route(self);
        } else {
            if (Tokenizer_handle_tag_data(self, data, this) || BAD_ROUTE) {
                return NULL;
            }
        }
        self->head++;
    }
}

/*
    Parse a wikicode table by starting with the first line.
*/
static int
Tokenizer_parse_table(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    PyObject *padding;
    Stack *style, *table;
    StackIdent restore_point;
    self->head += 2;

    if (Tokenizer_check_route(self, LC_TABLE_OPEN) < 0) {
        goto on_bad_route;
    }
    if (Tokenizer_push(self, LC_TABLE_OPEN)) {
        return -1;
    }
    padding = Tokenizer_handle_table_style(self, '\n');
    if (BAD_ROUTE) {
    on_bad_route:
        RESET_ROUTE();
        self->head = reset;
        if (Tokenizer_emit_head(self)) {
            return -1;
        }
        return 0;
    }
    if (!padding) {
        return -1;
    }
    style = Tokenizer_pop(self);
    if (!style) {
        Py_DECREF(padding);
        return -1;
    }

    self->head++;
    restore_point = self->topstack->ident;
    table = Tokenizer_parse(self, LC_TABLE_OPEN, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        Py_DECREF(padding);
        Tokenizer_discard(self, style);
        while (!Tokenizer_IS_CURRENT_STACK(self, restore_point)) {
            Tokenizer_memoize_bad_route(self);
            Tokenizer_delete_top_of_stack(self);
        }
        self->head = reset;
        if (Tokenizer_emit_head(self)) {
            return -1;
        }
        return 0;
    }
    if (!table) {
        Py_DECREF(padding);
        return -1;
    }

    if (Tokenizer_emit_table_tag(self,
                                 str_markup_table_open,
                                 str_tag_table,
                                 style,
                                 padding,
                                 NULL,
                                 table,
                                 str_markup_table_close)) {
        return -1;
    }
    // Offset displacement done by _parse()
    self->head--;
    return 0;
}

/*
    Parse as style until end of the line, then continue.
*/
static int
Tokenizer_handle_table_row(Tokenizer *self)
{
    PyObject *padding;
    Stack *style, *row;
    self->head += 2;

    if (!Tokenizer_CAN_RECURSE(self)) {
        if (Tokenizer_emit_input(self, self->head - 2, 2)) {
            return -1;
        }
        self->head -= 1;
        return 0;
    }

    if (Tokenizer_check_route(self, LC_TABLE_OPEN | LC_TABLE_ROW_OPEN) < 0) {
        return 0;
    }
    if (Tokenizer_push(self, LC_TABLE_OPEN | LC_TABLE_ROW_OPEN)) {
        return -1;
    }
    padding = Tokenizer_handle_table_style(self, '\n');
    if (BAD_ROUTE) {
        return 0;
    }
    if (!padding) {
        return -1;
    }
    style = Tokenizer_pop(self);
    if (!style) {
        Py_DECREF(padding);
        return -1;
    }

    // Don't parse the style separator
    self->head++;
    row = Tokenizer_parse(self, LC_TABLE_OPEN | LC_TABLE_ROW_OPEN, 1);
    if (!row) {
        Py_DECREF(padding);
        Tokenizer_discard(self, style);
        return -1;
    }

    if (Tokenizer_emit_table_tag(
            self, str_markup_row, str_tag_tr, style, padding, NULL, row, str_empty)) {
        return -1;
    }
    // Offset displacement done by _parse()
    self->head--;
    return 0;
}

/*
    Parse as normal syntax unless we hit a style marker, then parse style
    as HTML attributes and the remainder as normal syntax.
*/
static int
Tokenizer_handle_table_cell(Tokenizer *self,
                            PyObject *markup,
                            PyObject *tag,
                            uint64_t line_context)
{
    uint64_t old_context = self->topstack->context;
    uint64_t cell_context;
    Py_ssize_t reset, length = PyUnicode_GET_LENGTH(markup);
    PyObject *padding, *close_open_markup = NULL;
    Stack *cell, *style = NULL;

    self->head += length;
    reset = self->head;

    if (!Tokenizer_CAN_RECURSE(self)) {
        if (Tokenizer_emit_input(self, reset - length, length)) {
            return -1;
        }
        self->head--;
        return 0;
    }

    cell = Tokenizer_parse(self,
                           LC_TABLE_OPEN | LC_TABLE_CELL_OPEN | LC_TABLE_CELL_STYLE |
                               line_context,
                           1);
    if (!cell) {
        return -1;
    }
    cell_context = self->topstack->context;
    self->topstack->context = old_context;

    if (cell_context & LC_TABLE_CELL_STYLE) {
        Tokenizer_discard(self, cell);
        self->head = reset;
        if (Tokenizer_push(self, LC_TABLE_OPEN | LC_TABLE_CELL_OPEN | line_context)) {
            return -1;
        }
        padding = Tokenizer_handle_table_style(self, '|');
        if (!padding) {
            return -1;
        }
        style = Tokenizer_pop(self);
        if (!style) {
            Py_DECREF(padding);
            return -1;
        }
        // Don't parse the style separator
        self->head++;
        cell =
            Tokenizer_parse(self, LC_TABLE_OPEN | LC_TABLE_CELL_OPEN | line_context, 1);
        if (!cell) {
            Py_DECREF(padding);
            Tokenizer_discard(self, style);
            return -1;
        }
        cell_context = self->topstack->context;
        self->topstack->context = old_context;
    } else {
        padding = Py_NewRef(str_empty);
    }

    if (style) {
        close_open_markup = str_markup_cell;
    }
    if (Tokenizer_emit_table_tag(
            self, markup, tag, style, padding, close_open_markup, cell, str_empty)) {
        return -1;
    }
    // Keep header/cell line contexts
    self->topstack->context |= cell_context & (LC_TABLE_TH_LINE | LC_TABLE_TD_LINE);
    // Offset displacement done by parse()
    self->head--;
    return 0;
}

/*
    Returns the context, stack, and whether to reset the cell for style
    in a tuple.
*/
static Stack *
Tokenizer_handle_table_cell_end(Tokenizer *self, int reset_for_style)
{
    if (reset_for_style) {
        self->topstack->context |= LC_TABLE_CELL_STYLE;
    } else {
        self->topstack->context &= ~LC_TABLE_CELL_STYLE;
    }
    return Tokenizer_pop_keeping_context(self);
}

/*
    Return the stack in order to handle the table row end.
*/
static Stack *
Tokenizer_handle_table_row_end(Tokenizer *self)
{
    return Tokenizer_pop(self);
}

/*
    Return the stack in order to handle the table end.
*/
static Stack *
Tokenizer_handle_table_end(Tokenizer *self)
{
    self->head += 2;
    return Tokenizer_pop(self);
}

/*
    Handle the end of the stream of wikitext.
*/
static Stack *
Tokenizer_handle_end(Tokenizer *self, uint64_t context)
{
    if (context & AGG_FAIL) {
        if (context & LC_TAG_BODY) {
            Textbuffer name = Tokenizer_get_tag_name(self);
            int single = is_single(&self->text, &name);
            if (single < 0) {
                return NULL;
            }
            if (single) {
                return Tokenizer_handle_single_tag_end(self);
            }
        } else {
            if (context & LC_TABLE_CELL_OPEN) {
                Tokenizer_delete_top_of_stack(self);
                context = self->topstack->context;
            }
            if (context & AGG_DOUBLE) {
                Tokenizer_delete_top_of_stack(self);
            }
        }
        return Tokenizer_fail_route(self);
    }
    return Tokenizer_pop(self);
}

/*
    Make sure we are not trying to write an invalid character. Return 0 if
    everything is safe, or -1 if the route must be failed.
*/
static int
Tokenizer_verify_safe(Tokenizer *self, uint64_t context, Py_UCS4 data)
{
    if (context & LC_FAIL_NEXT) {
        return -1;
    }
    if (context & LC_WIKILINK_TITLE) {
        if (data == ']' || data == '{') {
            self->topstack->context |= LC_FAIL_NEXT;
        } else if (data == '\n' || data == '[' || data == '}' || data == '>') {
            return -1;
        } else if (data == '<') {
            if (Tokenizer_read(self, 1) == '!') {
                self->topstack->context |= LC_FAIL_NEXT;
            } else {
                return -1;
            }
        }
        return 0;
    }
    if (context & LC_EXT_LINK_TITLE) {
        return (data == '\n') ? -1 : 0;
    }
    if (context & LC_TAG_CLOSE) {
        return (data == '<') ? -1 : 0;
    }
    if (context & LC_TEMPLATE_NAME) {
        if (data == '{') {
            self->topstack->context |= LC_HAS_TEMPLATE | LC_FAIL_NEXT;
            return 0;
        }
        if (data == '}' || (data == '<' && Tokenizer_read(self, 1) == '!')) {
            self->topstack->context |= LC_FAIL_NEXT;
            return 0;
        }
        if (data == '[' || data == ']' || data == '<' || data == '>') {
            return -1;
        }
        if (data == '|') {
            return 0;
        }
        if (context & LC_HAS_TEXT) {
            if (context & LC_FAIL_ON_TEXT) {
                if (!Py_UNICODE_ISSPACE(data)) {
                    return -1;
                }
            } else if (data == '\n') {
                self->topstack->context |= LC_FAIL_ON_TEXT;
            }
        } else if (!Py_UNICODE_ISSPACE(data)) {
            self->topstack->context |= LC_HAS_TEXT;
        }
    } else {
        if (context & LC_FAIL_ON_EQUALS) {
            if (data == '=') {
                return -1;
            }
        } else if (context & LC_FAIL_ON_LBRACE) {
            if (data == '{' || (Tokenizer_read_backwards(self, 1) == '{' &&
                                Tokenizer_read_backwards(self, 2) == '{')) {
                if (context & LC_TEMPLATE) {
                    self->topstack->context |= LC_FAIL_ON_EQUALS;
                } else {
                    self->topstack->context |= LC_FAIL_NEXT;
                }
                return 0;
            }
            self->topstack->context ^= LC_FAIL_ON_LBRACE;
        } else if (context & LC_FAIL_ON_RBRACE) {
            if (data == '}') {
                self->topstack->context |= LC_FAIL_NEXT;
                return 0;
            }
            self->topstack->context ^= LC_FAIL_ON_RBRACE;
        } else if (data == '{') {
            self->topstack->context |= LC_FAIL_ON_LBRACE;
        } else if (data == '}') {
            self->topstack->context |= LC_FAIL_ON_RBRACE;
        }
    }
    return 0;
}

/*
    Return whether Tokenizer_verify_safe() accepts every character that is not a marker
    in this context, without changing the context.
*/
static int
is_safe_until_marker(uint64_t context)
{
    if (!(context & AGG_UNSAFE)) {
        return 1;
    }
    if (context & LC_FAIL_NEXT) {
        return 0;
    }
    if (context & (LC_WIKILINK_TITLE | LC_EXT_LINK_TITLE | LC_TAG_CLOSE)) {
        return 1;
    }
    if (context & LC_TEMPLATE_NAME) {
        return (context & (LC_HAS_TEXT | LC_FAIL_ON_TEXT)) == LC_HAS_TEXT;
    }
    return context & LC_FAIL_ON_EQUALS ||
           !(context & (LC_FAIL_ON_LBRACE | LC_FAIL_ON_RBRACE));
}

/*
    Returns whether the current head has leading whitespace.
    TODO: treat comments and templates as whitespace, allow fail on non-newline spaces.
*/
static int
Tokenizer_has_leading_whitespace(Tokenizer *self)
{
    int offset = 1;
    Py_UCS4 current_character;
    while (1) {
        current_character = Tokenizer_read_backwards(self, offset);
        if (!current_character || current_character == '\n') {
            return 1;
        } else if (!Py_UNICODE_ISSPACE(current_character)) {
            return 0;
        }
        offset++;
    }
}

/*
    Parse the wikicode string, using context for when to stop. If push is true,
    we will push a new context, otherwise we won't and context will be ignored.
*/
Stack *
Tokenizer_parse(Tokenizer *self, uint64_t context, int push)
{
    uint64_t this_context;
    Py_UCS4 this, next, next_next, last;
    Stack *stack;

    if (push) {
        if (Tokenizer_check_route(self, context) < 0) {
            return NULL;
        }
        if (Tokenizer_push(self, context)) {
            return NULL;
        }
    }
    while (1) {
        this = Tokenizer_read(self, 0);
        this_context = self->topstack->context;
        if (this_context & AGG_UNSAFE) {
            if (Tokenizer_verify_safe(self, this_context, this) < 0) {
                if (this_context & AGG_DOUBLE) {
                    Tokenizer_delete_top_of_stack(self);
                }
                return Tokenizer_fail_route(self);
            }
        }
        if (!is_marker(this)) {
            // Take everything up to the next marker, unless this could be unsafe
            Py_ssize_t start = self->head++;
            if (is_safe_until_marker(self->topstack->context)) {
                self->head = find_character(&self->text, self->head, MARKERS, 1);
            }
            if (Tokenizer_emit_input(self, start, self->head - start)) {
                return NULL;
            }
            continue;
        }
        if (!this) {
            return Tokenizer_handle_end(self, this_context);
        }
        if (Tokenizer_count_work(self)) {
            return NULL;
        }
        next = Tokenizer_read(self, 1);
        last = Tokenizer_read_backwards(self, 1);
        if (this == next && next == '{') {
            if (Tokenizer_CAN_RECURSE(self)) {
                if (Tokenizer_parse_template_or_argument(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_head(self)) {
                return NULL;
            }
        } else if (this == '|' && this_context & LC_TEMPLATE) {
            if (Tokenizer_handle_template_param(self)) {
                return NULL;
            }
        } else if (this == '=' && this_context & LC_TEMPLATE_PARAM_KEY) {
            if (!(self->global & GL_HEADING) && (!last || last == '\n') &&
                next == '=') {
                if (Tokenizer_parse_heading(self)) {
                    return NULL;
                }
            } else if (Tokenizer_handle_template_param_value(self)) {
                return NULL;
            }
        } else if (this == next && next == '}' && this_context & LC_TEMPLATE) {
            return Tokenizer_handle_template_end(self);
        } else if (this == '|' && this_context & LC_ARGUMENT_NAME) {
            if (Tokenizer_handle_argument_separator(self)) {
                return NULL;
            }
        } else if (this == next && next == '}' && this_context & LC_ARGUMENT) {
            if (Tokenizer_read(self, 2) == '}') {
                return Tokenizer_handle_argument_end(self);
            }
            if (Tokenizer_emit_head(self)) {
                return NULL;
            }
        } else if (this == next && next == '[' && Tokenizer_CAN_RECURSE(self)) {
            // TODO: Only do this if not in a file context:
            // if (this_context & LC_WIKILINK_TEXT) {
            //     return Tokenizer_fail_route(self);
            // }
            if (!(this_context & AGG_NO_WIKILINKS)) {
                if (Tokenizer_parse_wikilink(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_head(self)) {
                return NULL;
            }
        } else if (this == '|' && this_context & LC_WIKILINK_TITLE) {
            if (Tokenizer_handle_wikilink_separator(self)) {
                return NULL;
            }
        } else if (this == next && next == ']' && this_context & LC_WIKILINK) {
            return Tokenizer_handle_wikilink_end(self);
        } else if (this == '[') {
            if (Tokenizer_parse_external_link(self, 1)) {
                return NULL;
            }
        } else if (this == ':' && !is_marker(last)) {
            if (Tokenizer_parse_external_link(self, 0)) {
                return NULL;
            }
        } else if (this == ']' && this_context & LC_EXT_LINK_TITLE) {
            return Tokenizer_pop(self);
        } else if (this == '=' && !(self->global & GL_HEADING) &&
                   !(this_context & LC_TEMPLATE)) {
            if (!last || last == '\n') {
                if (Tokenizer_parse_heading(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_head(self)) {
                return NULL;
            }
        } else if (this == '=' && this_context & LC_HEADING) {
            return Tokenizer_handle_heading_end(self);
        } else if (this == '\n' && this_context & LC_HEADING) {
            return Tokenizer_fail_route(self);
        } else if (this == '&') {
            if (Tokenizer_parse_entity(self)) {
                return NULL;
            }
        } else if (this == '<' && next == '!') {
            next_next = Tokenizer_read(self, 2);
            if (next_next == Tokenizer_read(self, 3) && next_next == '-') {
                if (Tokenizer_parse_comment(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_head(self)) {
                return NULL;
            }
        } else if (this == '<' && next == '/' && Tokenizer_read(self, 2)) {
            if (this_context & LC_TAG_BODY ? Tokenizer_handle_tag_open_close(self)
                                           : Tokenizer_handle_invalid_tag_start(self)) {
                return NULL;
            }
        } else if (this == '<' && !(this_context & LC_TAG_CLOSE)) {
            if (Tokenizer_CAN_RECURSE(self)) {
                if (Tokenizer_parse_tag(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_head(self)) {
                return NULL;
            }
        } else if (this == '>' && this_context & LC_TAG_CLOSE) {
            return Tokenizer_handle_tag_close_close(self);
        } else if (this == next && next == '\'' && !self->skip_style_tags) {
            stack = Tokenizer_parse_style(self);
            if (stack != &NOT_FINISHED) {
                return stack;
            }
        } else if ((!last || last == '\n') &&
                   (this == '#' || this == '*' || this == ';' || this == ':')) {
            if (Tokenizer_handle_list(self)) {
                return NULL;
            }
        } else if ((!last || last == '\n') &&
                   (this == '-' && this == next && this == Tokenizer_read(self, 2) &&
                    this == Tokenizer_read(self, 3))) {
            if (Tokenizer_handle_hr(self)) {
                return NULL;
            }
        } else if ((this == '\n' || this == ':') && this_context & LC_DLTERM) {
            if (Tokenizer_handle_dl_term(self)) {
                return NULL;
            }
            // Kill potential table contexts
            if (this == '\n') {
                self->topstack->context &= ~LC_TABLE_CELL_LINE_CONTEXTS;
            }
        }

        // Start of table parsing
        else if (this == '{' && next == '|' && Tokenizer_has_leading_whitespace(self)) {
            if (Tokenizer_CAN_RECURSE(self)) {
                if (Tokenizer_parse_table(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_head(self)) {
                return NULL;
            }
        } else if (this_context & LC_TABLE_OPEN) {
            if (this == '|' && next == '|' && this_context & LC_TABLE_TD_LINE) {
                if (this_context & LC_TABLE_CELL_OPEN) {
                    return Tokenizer_handle_table_cell_end(self, 0);
                } else if (Tokenizer_handle_table_cell(self,
                                                       str_markup_cell_inline,
                                                       str_tag_td,
                                                       LC_TABLE_TD_LINE)) {
                    return NULL;
                }
            } else if (this == '|' && next == '|' && this_context & LC_TABLE_TH_LINE) {
                if (this_context & LC_TABLE_CELL_OPEN) {
                    return Tokenizer_handle_table_cell_end(self, 0);
                } else if (Tokenizer_handle_table_cell(self,
                                                       str_markup_cell_inline,
                                                       str_tag_th,
                                                       LC_TABLE_TH_LINE)) {
                    return NULL;
                }
            } else if (this == '!' && next == '!' && this_context & LC_TABLE_TH_LINE) {
                if (this_context & LC_TABLE_CELL_OPEN) {
                    return Tokenizer_handle_table_cell_end(self, 0);
                } else if (Tokenizer_handle_table_cell(self,
                                                       str_markup_header_inline,
                                                       str_tag_th,
                                                       LC_TABLE_TH_LINE)) {
                    return NULL;
                }
            } else if (this == '|' && this_context & LC_TABLE_CELL_STYLE) {
                return Tokenizer_handle_table_cell_end(self, 1);
            }
            // On newline, clear out cell line contexts
            else if (this == '\n' && this_context & LC_TABLE_CELL_LINE_CONTEXTS) {
                self->topstack->context &= ~LC_TABLE_CELL_LINE_CONTEXTS;
                if (Tokenizer_emit_head(self)) {
                    return NULL;
                }
            } else if (Tokenizer_has_leading_whitespace(self)) {
                if (this == '|' && next == '}') {
                    if (this_context & LC_TABLE_CELL_OPEN) {
                        return Tokenizer_handle_table_cell_end(self, 0);
                    }
                    if (this_context & LC_TABLE_ROW_OPEN) {
                        return Tokenizer_handle_table_row_end(self);
                    } else {
                        return Tokenizer_handle_table_end(self);
                    }
                } else if (this == '|' && next == '-') {
                    if (this_context & LC_TABLE_CELL_OPEN) {
                        return Tokenizer_handle_table_cell_end(self, 0);
                    }
                    if (this_context & LC_TABLE_ROW_OPEN) {
                        return Tokenizer_handle_table_row_end(self);
                    } else if (Tokenizer_handle_table_row(self)) {
                        return NULL;
                    }
                } else if (this == '|') {
                    if (this_context & LC_TABLE_CELL_OPEN) {
                        return Tokenizer_handle_table_cell_end(self, 0);
                    } else if (Tokenizer_handle_table_cell(self,
                                                           str_markup_cell,
                                                           str_tag_td,
                                                           LC_TABLE_TD_LINE)) {
                        return NULL;
                    }
                } else if (this == '!') {
                    if (this_context & LC_TABLE_CELL_OPEN) {
                        return Tokenizer_handle_table_cell_end(self, 0);
                    } else if (Tokenizer_handle_table_cell(self,
                                                           str_markup_header,
                                                           str_tag_th,
                                                           LC_TABLE_TH_LINE)) {
                        return NULL;
                    }
                } else if (Tokenizer_emit_head(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_head(self)) {
                return NULL;
            }
            // Raise BadRoute to table start
            if (BAD_ROUTE) {
                return NULL;
            }
        } else if (Tokenizer_emit_head(self)) {
            return NULL;
        }
        self->head++;
    }
}
