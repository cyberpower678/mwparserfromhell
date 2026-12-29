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
#define URISCHEME "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+.-"

#define MAX_ENTITY_SIZE   8
#define MAX_FUNCTION_SIZE 19 // Length of the longest one in definitions.c

typedef struct {
    PyObject *title;
    int level;
} HeadingData;

/* Forward declarations */

static PyObject *Tokenizer_really_parse_external_link(Tokenizer *, int, Textbuffer *);
static int Tokenizer_parse_entity(Tokenizer *);
static int Tokenizer_parse_comment(Tokenizer *);
static int Tokenizer_handle_dl_term(Tokenizer *);
static int Tokenizer_close_single_tag(Tokenizer *);
static int Tokenizer_parse_tag(Tokenizer *);
static int Tokenizer_is_end_around_style(Tokenizer *);

/*
    Determine whether the given code point is a marker.
*/
static int
is_marker(Py_UCS4 this)
{
    int i;

    // Out-of-range codepoints are tokenizer boundaries; NUL is input text.
    if (this > 0x10FFFF) {
        return 1;
    }
    if (this == '\0') {
        return 0;
    }

    for (i = 0; i < NUM_MARKERS; i++) {
        if (MARKERS[i] == this) {
            return 1;
        }
    }
    return 0;
}

/*
    Return whether a character is a space of any width, which ends a URI. This leaves
    out U+2028 and U+2029, which MediaWiki allows in a URI.
*/
static int
is_uri_space(Py_UCS4 this)
{
    if (this < 128) {
        return Py_ISSPACE(this);
    }
    return this == 0xA0 || this == 0x1680 || (this >= 0x2000 && this <= 0x200A) ||
           this == 0x202F || this == 0x205F || this == 0x3000;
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
    Sanitize the name of a tag so it can be compared with others for equality.
*/
static PyObject *
strip_tag_name(PyObject *token, int take_attr)
{
    PyObject *text, *rstripped, *lowered;

    if (take_attr) {
        text = PyObject_GetAttrString(token, "text");
        if (!text) {
            return NULL;
        }
        rstripped = PyObject_CallMethod(text, "rstrip", NULL);
        Py_DECREF(text);
    } else {
        rstripped = PyObject_CallMethod(token, "rstrip", NULL);
    }
    if (!rstripped) {
        return NULL;
    }
    lowered = PyObject_CallMethod(rstripped, "lower", NULL);
    Py_DECREF(rstripped);
    return lowered;
}

/*
    Fail the template or argument that the current parameter is in. Always return -1.
*/
static int
Tokenizer_fail_parameter(Tokenizer *self)
{
    if (self->topstack->context & AGG_DOUBLE) {
        Tokenizer_delete_top_of_stack(self);
    }
    Tokenizer_fail_route(self);
    return -1;
}

/*
    Return the length of the name of a parser function at the head, including the colon
    after it, or 0 if there is none whose first argument can be any text. "subst:" or
    "safesubst:" can be in front.
*/
static Py_ssize_t
Tokenizer_read_function_name(Tokenizer *self)
{
    char name[MAX_FUNCTION_SIZE + 1], lowered[MAX_FUNCTION_SIZE + 1];
    Py_ssize_t end = 0, length;
    int has_subst = 0;
    Py_UCS4 this;

    while (1) {
        while (Py_UNICODE_ISSPACE(Tokenizer_read(self, end))) {
            end++;
        }
        if (Tokenizer_read(self, end) == '#') {
            // Every wiki has other ones of these, so any name will do
            while (self->head + ++end < self->text.length) {
                this = Tokenizer_read(self, end);
                if (this == ':') {
                    return end + 1;
                }
                if (this == '{' || this == '}' || this == '[' || this == ']' ||
                    this == '<' || this == '>' || this == '|') {
                    return 0;
                }
            }
            return 0;
        }
        length = 0;
        while ((this = Tokenizer_read(self, end + length)) < 128 && Py_ISALPHA(this)) {
            if (length == MAX_FUNCTION_SIZE) {
                return 0;
            }
            name[length] = (char) this;
            lowered[length++] = (char) Py_TOLOWER(this);
        }
        name[length] = lowered[length] = '\0';
        if (this != ':') {
            return 0;
        }
        end += length + 1;
        if (is_parser_function(name, lowered)) {
            return end;
        }
        if (has_subst || (strcmp(lowered, "subst") && strcmp(lowered, "safesubst"))) {
            return 0;
        }
        has_subst = 1;
    }
}

/*
    Parse a template at the head of the wikicode string.
*/
static int
Tokenizer_parse_template(Tokenizer *self, int has_content)
{
    PyObject *template = NULL;
    Py_ssize_t reset = self->head, length = Tokenizer_read_function_name(self);
    uint64_t context = LC_TEMPLATE_NAME;

    if (has_content) {
        context |= LC_HAS_TEMPLATE;
    }
    if (!length) {
        template = Tokenizer_parse(self, context, 1);
    } else if (!Tokenizer_check_route(self, LC_TEMPLATE_PARAM_VALUE)) {
        // What follows is not the name of a page, but an argument like the others
        if (Tokenizer_push(self, LC_TEMPLATE_PARAM_VALUE)) {
            return -1;
        }
        for (; length > 0; length--) {
            if (Tokenizer_emit_char(self, Tokenizer_read(self, 0))) {
                return -1;
            }
            self->head++;
        }
        template = Tokenizer_parse(self, 0, 0);
    }
    if (BAD_ROUTE) {
        context = self->topstack->next->context;
        if (self->head >= self->text.length && context & LC_TEMPLATE &&
            !(context & LC_EXT_LINK_URI) && !(self->global & GL_SECOND_PASS)) {
            // Without an end for a template in it, a template has no end either
            Tokenizer_delete_top_of_stack(self);
            return Tokenizer_fail_parameter(self);
        }
        self->head = reset;
        return 0;
    }
    if (!template) {
        return -1;
    }
    if (Tokenizer_emit_first(self, TemplateOpen)) {
        Py_DECREF(template);
        return -1;
    }
    if (Tokenizer_emit_all(self, template)) {
        Py_DECREF(template);
        return -1;
    }
    Py_DECREF(template);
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
    PyObject *argument;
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
        Py_DECREF(argument);
        return -1;
    }
    if (Tokenizer_emit_all(self, argument)) {
        Py_DECREF(argument);
        return -1;
    }
    Py_DECREF(argument);
    if (Tokenizer_emit(self, ArgumentClose)) {
        return -1;
    }
    return 0;
}

/*
    Parse the innermost template or argument of several braces in a row, and return the
    number of braces that it has. If it is none, there is a bad route.
*/
static int
Tokenizer_parse_inner_braces(Tokenizer *self, Py_ssize_t braces, int has_content)
{
    if (braces > 2) {
        if (Tokenizer_parse_argument(self)) {
            return -1;
        }
        if (!BAD_ROUTE) {
            return 3;
        }
        RESET_ROUTE();
    }
    return Tokenizer_parse_template(self, has_content) ? -1 : 2;
}

/*
    Pop the current stack, write braces as text, and then write the stack.
*/
static int
Tokenizer_emit_braces_then_stack(Tokenizer *self, Py_ssize_t braces)
{
    for (; braces > 1; braces--) {
        if (Textbuffer_write(self->topstack->next->textbuffer, '{')) {
            return -1;
        }
    }
    return Tokenizer_emit_text_then_stack(self, "{");
}

/*
    Remember that no template or argument starts at the head.
*/
static int
Tokenizer_fail_braces(Tokenizer *self)
{
    if (Tokenizer_push(self, LC_ARGUMENT_NAME)) {
        return -1;
    }
    Tokenizer_fail_route(self);
    RESET_ROUTE();
    if (Tokenizer_push(self, LC_TEMPLATE_NAME | LC_HAS_TEMPLATE)) {
        return -1;
    }
    Tokenizer_fail_route(self);
    RESET_ROUTE();
    return 0;
}

/*
    Handle braces that are not the start of a template or an argument. In a parameter,
    they still belong together with the "}}" that follow, and in italics and bold too,
    because these can be in one.
*/
static int
Tokenizer_handle_no_template(Tokenizer *self, Py_ssize_t braces)
{
    Stack *stack;

    if (Tokenizer_emit_braces_then_stack(self, braces)) {
        return -1;
    }
    stack = self->topstack;
    if (stack->context & (AGG_PARAMETER | LC_STYLE)) {
        if (stack->context & LC_EXT_LINK_URI) {
            // A free link ends before their "}}", so they are open in what it is in
            stack = stack->next;
        }
        stack->context &= ~LC_FAIL_ON_LBRACE;
        stack->open_braces += braces / 2;
    }
    return 0;
}

/*
    Parse a template or argument at the head of the wikicode string.
*/
static int
Tokenizer_parse_template_or_argument(Tokenizer *self)
{
    Py_ssize_t braces = 2;
    int has_content = 0, used, nested;
    PyObject *tokenlist;

    self->head += 2;
    while (Tokenizer_read(self, 0) == '{') {
        self->head++;
        braces++;
    }
    if (Tokenizer_push(self, 0)) {
        return -1;
    }
    while (braces) {
        if (braces == 1) {
            return Tokenizer_emit_text_then_stack(self, "{");
        }
        nested = self->topstack->nested;
        if (nested > 10 && self->depth + nested > MAX_DEPTH) {
            // With one more around them, those inside of it would be too deep. Do not
            // try it where there is room either, which could happen again and again.
            // A real page has no more than a few, and they do no harm at any depth
            if (Tokenizer_fail_braces(self)) {
                return -1;
            }
            return Tokenizer_handle_no_template(self, braces);
        }
        used = Tokenizer_parse_inner_braces(self, braces, has_content);
        if (used < 0) {
            return -1;
        }
        if (BAD_ROUTE) {
            RESET_ROUTE();
            return Tokenizer_handle_no_template(self, braces);
        }
        self->topstack->nested = Py_MAX(self->topstack->nested, nested + 1);
        self->topstack->deepest = self->topstack->nested;
        braces -= used;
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
        Py_DECREF(tokenlist);
        return -1;
    }
    Py_DECREF(tokenlist);
    // The braces were not text, which is what these are about
    self->topstack->context &= ~(LC_FAIL_NEXT | LC_FAIL_ON_LBRACE);
    return 0;
}

/*
    Handle a template parameter at the head of the string.
*/
static int
Tokenizer_handle_template_param(Tokenizer *self)
{
    PyObject *stack;

    if (self->topstack->open_braces || self->topstack->context & LC_WIKILINK) {
        return Tokenizer_emit_char(self, '|');
    }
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
            Py_DECREF(stack);
            return -1;
        }
        Py_DECREF(stack);
    } else {
        self->topstack->context |= LC_TEMPLATE_PARAM_KEY;
    }
    Stack_drop_single_tags(self->topstack, NULL);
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
    PyObject *stack;

    if (self->topstack->open_braces) {
        return Tokenizer_emit_char(self, '=');
    }
    stack = Tokenizer_pop(self);
    if (!stack) {
        return -1;
    }
    if (Tokenizer_emit_all(self, stack)) {
        Py_DECREF(stack);
        return -1;
    }
    Py_DECREF(stack);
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
static PyObject *
Tokenizer_handle_template_end(Tokenizer *self)
{
    PyObject *stack;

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
            Py_DECREF(stack);
            return NULL;
        }
        Py_DECREF(stack);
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
    Stack_drop_single_tags(self->topstack, NULL);
    if (Tokenizer_emit(self, ArgumentSeparator)) {
        return -1;
    }
    return 0;
}

/*
    Handle the end of an argument at the head of the string.
*/
static PyObject *
Tokenizer_handle_argument_end(Tokenizer *self)
{
    PyObject *stack = Tokenizer_pop(self);

    self->head += 2;
    return stack;
}

/*
    If the last token of a list is text, take it off the list and set text to a new
    reference to what it says. Otherwise, set text to NULL.
*/
static int
take_last_text(PyObject *tokens, PyObject **text)
{
    Py_ssize_t last = PyList_GET_SIZE(tokens) - 1;
    int is_text =
        last < 0 ? 0 : PyObject_IsInstance(PyList_GET_ITEM(tokens, last), Text);

    *text = NULL;
    if (is_text <= 0) {
        return is_text;
    }
    *text = PyObject_GetAttrString(PyList_GET_ITEM(tokens, last), "text");
    return *text ? PyList_SetSlice(tokens, last, last + 1, NULL) : -1;
}

/*
    Handle the "[[" before the head, which does not start a wikilink. If this is in a
    parameter and a "]]" for it follows there, the title is invalid. These two belong
    together, so nothing between them can end the parameter.
*/
static int
Tokenizer_handle_no_wikilink(Tokenizer *self)
{
    Py_ssize_t reset = self->head, i;
    PyObject *content = NULL, *text;
    int failed;

    if (self->topstack->context & AGG_PARAMETER) {
        // No other route is in a link and in a parameter at the same time
        content = Tokenizer_parse(self, LC_WIKILINK_TEXT | LC_TEMPLATE_PARAM_VALUE, 1);
        if (BAD_ROUTE) {
            if (!(self->global & GL_SECOND_PASS) &&
                (self->head >= self->text.length ||
                 (self->topstack->context & LC_WIKILINK &&
                  !self->topstack->open_braces))) {
                // What it is in has no end either
                return Tokenizer_fail_parameter(self);
            }
            RESET_ROUTE();
        } else if (!content) {
            return -1;
        }
    }
    if (Tokenizer_emit_text(self, "[[")) {
        Py_XDECREF(content);
        return -1;
    }
    if (!content) {
        self->head = reset - 1;
        return 0;
    }
    // The last text must become one token with the text that follows
    failed = take_last_text(content, &text) ||
             (PyList_GET_SIZE(content) > 0 && Tokenizer_emit_all(self, content));
    Py_DECREF(content);
    for (i = 0; !failed && text && i < PyUnicode_GET_LENGTH(text); i++) {
        failed = Tokenizer_emit_char(self, PyUnicode_READ_CHAR(text, i));
    }
    Py_XDECREF(text);
    return failed ? -1 : Tokenizer_emit_text(self, "]]");
}

/*
    Parse an internal wikilink at the head of the wikicode string.
*/
static int
Tokenizer_parse_wikilink(Tokenizer *self)
{
    Py_ssize_t reset;
    PyObject *extlink, *wikilink, *kwargs;

    reset = self->head + 1;
    self->head += 2;
    // If the wikilink looks like an external link, parse it as such:
    extlink = Tokenizer_really_parse_external_link(self, 1, NULL);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset + 1;
        // Otherwise, actually parse it as a wikilink. In an attribute of a tag, there
        // are other rules for its title:
        wikilink = Tokenizer_parse(
            self, LC_WIKILINK_TITLE | (self->topstack->context & LC_TAG_ATTR), 1);
        if (BAD_ROUTE) {
            RESET_ROUTE();
            self->head = reset + 1;
            return Tokenizer_handle_no_wikilink(self);
        }
        if (!wikilink) {
            return -1;
        }
        if (Tokenizer_emit(self, WikilinkOpen)) {
            Py_DECREF(wikilink);
            return -1;
        }
        if (Tokenizer_emit_all(self, wikilink)) {
            Py_DECREF(wikilink);
            return -1;
        }
        Py_DECREF(wikilink);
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
        Py_DECREF(extlink);
        self->head = reset;
        if (Tokenizer_emit_text(self, "[[")) {
            return -1;
        }
        return 0;
    }
    if (Tokenizer_emit_text(self, "[")) {
        Py_DECREF(extlink);
        return -1;
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        Py_DECREF(extlink);
        return -1;
    }
    PyDict_SetItemString(kwargs, "brackets", Py_True);
    if (Tokenizer_emit_kwargs(self, ExternalLinkOpen, kwargs)) {
        Py_DECREF(extlink);
        return -1;
    }
    if (Tokenizer_emit_all(self, extlink)) {
        Py_DECREF(extlink);
        return -1;
    }
    Py_DECREF(extlink);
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
static PyObject *
Tokenizer_handle_wikilink_end(Tokenizer *self)
{
    PyObject *stack = Tokenizer_pop(self);
    self->head += 1;
    return stack;
}

/*
    Parse the URI scheme of a bracket-enclosed external link.
*/
static int
Tokenizer_parse_bracketed_uri_scheme(Tokenizer *self)
{
    static const char *valid = URISCHEME;
    Textbuffer *buffer;
    PyObject *scheme;
    Py_UCS4 this;
    int slashes, known, optional, i;

    if (Tokenizer_check_route(self, LC_EXT_LINK_URI) < 0) {
        return 0;
    }
    if (Tokenizer_push(self, LC_EXT_LINK_URI)) {
        return -1;
    }
    if (Tokenizer_read(self, 0) == '/' && Tokenizer_read(self, 1) == '/') {
        if (Tokenizer_emit_text(self, "//")) {
            return -1;
        }
        self->head += 2;
    } else {
        buffer = Textbuffer_new(&self->text);
        if (!buffer) {
            return -1;
        }
        while ((this = Tokenizer_read(self, 0)), 1) {
            i = 0;
            while (1) {
                if (!valid[i]) {
                    goto end_of_loop;
                }
                if (this == (Py_UCS4) valid[i]) {
                    break;
                }
                i++;
            }
            if (Textbuffer_write(buffer, this) || Tokenizer_emit_char(self, this)) {
                Textbuffer_dealloc(buffer);
                return -1;
            }
            self->head++;
        }
    end_of_loop:
        if (this != ':') {
            Textbuffer_dealloc(buffer);
            Tokenizer_fail_route(self);
            return 0;
        }
        if (Tokenizer_emit_char(self, ':')) {
            Textbuffer_dealloc(buffer);
            return -1;
        }
        self->head++;
        slashes = (Tokenizer_read(self, 0) == '/' && Tokenizer_read(self, 1) == '/');
        scheme = Textbuffer_render(buffer);
        Textbuffer_dealloc(buffer);
        if (!scheme) {
            return -1;
        }
        known = is_scheme(scheme, slashes);
        optional = known > 0 ? is_scheme(scheme, 0) : 0;
        Py_DECREF(scheme);
        if (known < 0 || optional < 0) {
            return -1;
        }
        if (!known) {
            Tokenizer_fail_route(self);
            return 0;
        }
        if (slashes && !optional) { // Else they are a part of the address
            if (Tokenizer_emit_text(self, "//")) {
                return -1;
            }
            self->head += 2;
        }
    }
    return 0;
}

/*
    Parse the URI scheme of a free (no brackets) external link.
*/
static int
Tokenizer_parse_free_uri_scheme(Tokenizer *self)
{
    static const char *valid = URISCHEME;
    Textbuffer *scheme_buffer = Textbuffer_new(&self->text);
    PyObject *scheme;
    Py_UCS4 ch;
    Py_ssize_t i;
    int slashes, known, optional, j;
    uint64_t new_context;

    if (!scheme_buffer) {
        return -1;
    }
    // We have to backtrack through the textbuffer looking for our scheme since
    // it was just parsed as text:
    for (i = self->topstack->textbuffer->length - 1; i >= 0; i--) {
        ch = Textbuffer_read(self->topstack->textbuffer, i);
        // Stop at the first non-word character (equivalent to \W in regex)
        if (!Py_UNICODE_ISALNUM(ch) && ch != '_') {
            break;
        }
        j = 0;
        do {
            if (!valid[j]) {
                Textbuffer_dealloc(scheme_buffer);
                FAIL_ROUTE(0);
                return 0;
            }
        } while (ch != (Py_UCS4) valid[j++]);
        if (Textbuffer_write(scheme_buffer, ch)) {
            Textbuffer_dealloc(scheme_buffer);
            return -1;
        }
    }
    Textbuffer_reverse(scheme_buffer);
    scheme = Textbuffer_render(scheme_buffer);
    if (!scheme) {
        Textbuffer_dealloc(scheme_buffer);
        return -1;
    }
    slashes = (Tokenizer_read(self, 0) == '/' && Tokenizer_read(self, 1) == '/');
    known = is_scheme(scheme, slashes);
    optional = known > 0 ? is_scheme(scheme, 0) : 0;
    Py_DECREF(scheme);
    if (known < 0 || optional < 0) {
        Textbuffer_dealloc(scheme_buffer);
        return -1;
    }
    if (!known) {
        Textbuffer_dealloc(scheme_buffer);
        FAIL_ROUTE(0);
        return 0;
    }
    if (optional) {
        slashes = 0; // They are not required, so they are a part of the address
    }
    new_context = self->topstack->context | LC_EXT_LINK_URI;
    if (Tokenizer_check_route(self, new_context) < 0) {
        Textbuffer_dealloc(scheme_buffer);
        return 0;
    }
    if (Tokenizer_push(self, new_context)) {
        Textbuffer_dealloc(scheme_buffer);
        return -1;
    }
    if (Tokenizer_emit_textbuffer(self, scheme_buffer)) {
        return -1;
    }
    if (Tokenizer_emit_char(self, ':')) {
        return -1;
    }
    if (slashes) {
        if (Tokenizer_emit_text(self, "//")) {
            return -1;
        }
        self->head += 2;
    }
    return 0;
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
            if (Textbuffer_concat(self->topstack->textbuffer, tail)) {                 \
                return error;                                                          \
            }                                                                          \
            Textbuffer_reset(tail);                                                    \
        }                                                                              \
    } while (0)

    if (this == '(' && !(*parens)) {
        *parens = 1;
        PUSH_TAIL_BUFFER(tail, -1);
    } else if (this == ',' || this == ';' || this == '\\' || this == '.' ||
               this == ':' || this == '!' || this == '?' ||
               (!(*parens) && this == ')')) {
        return Textbuffer_write(tail, this);
    } else {
        PUSH_TAIL_BUFFER(tail, -1);
    }
    return Tokenizer_emit_char(self, this);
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

    return (self->head >= self->text.length || this == '\n' || this == '[' ||
            this == ']' || this == '<' || this == '>' || this == '"' ||
            is_uri_space(this) || (this == '\'' && next == '\'') ||
            (this == '|' && ctx & LC_TEMPLATE) ||
            (this == '=' && ctx & (LC_TEMPLATE_PARAM_KEY | LC_HEADING)) ||
            (this == '}' && next == '}' &&
             (ctx & LC_TEMPLATE || (after == '}' && ctx & LC_ARGUMENT) ||
              (ctx & LC_STYLE && Tokenizer_is_end_around_style(self)))));
}

/*
    Return the length of the IP address in brackets at the head, or 0 if there is none.
    No other host can have brackets.
*/
static Py_ssize_t
Tokenizer_read_ip_address(Tokenizer *self)
{
    Py_ssize_t length = 1;
    Py_UCS4 this;

    if (Tokenizer_read(self, 0) != '[') {
        return 0;
    }
    while ((this = Tokenizer_read(self, length)) < 128 &&
           (Py_ISXDIGIT(this) || this == '.' || this == ':')) {
        length++;
    }
    return length > 1 && this == ']' ? length + 1 : 0;
}

/*
    Return whether nothing that can be a host follows after a URI scheme.
*/
static int
Tokenizer_is_host_missing(Tokenizer *self, int brackets)
{
    Py_ssize_t reset = self->head;
    Py_UCS4 this = Tokenizer_read(self, 0), next;
    int missing;

    while (!brackets && (this == ',' || this == ';' || this == '\\' || this == '.' ||
                         this == ':' || this == '!' || this == '?' || this == ')')) {
        // Punctuation is not a part of the link if there is nothing after it
        self->head++;
        this = Tokenizer_read(self, 0);
    }
    next = Tokenizer_read(self, 1);
    if (this == '<' && next == '!' && Tokenizer_read(self, 2) == '-' &&
        Tokenizer_read(self, 3) == '-') {
        missing = 0; // The host can be after a comment
    } else if (this == '>') {
        missing = !brackets;
    } else {
        missing = Tokenizer_is_uri_end(self, this, next);
    }
    self->head = reset;
    return missing;
}

/*
    Really parse an external link.
*/
static PyObject *
Tokenizer_really_parse_external_link(Tokenizer *self, int brackets, Textbuffer *extra)
{
    Py_UCS4 this, next;
    Py_ssize_t length;
    int parens = 0;

    if (brackets ? Tokenizer_parse_bracketed_uri_scheme(self)
                 : Tokenizer_parse_free_uri_scheme(self)) {
        return NULL;
    }
    if (BAD_ROUTE) {
        return NULL;
    }
    length = Tokenizer_read_ip_address(self);
    if (!length && Tokenizer_is_host_missing(self, brackets)) {
        return Tokenizer_fail_route(self);
    }
    for (; length; length--) {
        if (Tokenizer_emit_char(self, Tokenizer_read(self, 0))) {
            return NULL;
        }
        self->head++;
    }
    while (1) {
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
            if (self->head >= self->text.length || this == '\n') {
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
                    PyObject *kwargs = PyDict_New();
                    if (!kwargs) {
                        return NULL;
                    }
                    PyDict_SetItemString(kwargs, "suppress_space", Py_True);
                    if (Tokenizer_emit_kwargs(self, ExternalLinkSeparator, kwargs)) {
                        return NULL;
                    }
                }
                self->topstack->context ^= LC_EXT_LINK_URI;
                self->topstack->context |= LC_EXT_LINK_TITLE;
                return Tokenizer_parse(self, 0, 0);
            }
            if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
        } else {
            if (Tokenizer_is_uri_end(self, this, next)) {
                if (this == ' ') {
                    if (Textbuffer_write(extra, this)) {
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
static int
Tokenizer_remove_uri_scheme_from_textbuffer(Tokenizer *self, PyObject *link)
{
    PyObject *text = PyObject_GetAttrString(PyList_GET_ITEM(link, 0), "text");
    Py_ssize_t length;

    if (!text) {
        return -1;
    }
    // The text always starts with the scheme and a colon
    length = PyUnicode_FindChar(text, ':', 0, PyUnicode_GET_LENGTH(text), 1);
    Py_DECREF(text);
    if (length < 0) {
        return -1;
    }
    self->topstack->textbuffer->length -= length;
    return 0;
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
        return Tokenizer_emit_char(self, Tokenizer_read(self, 0));                     \
    } while (0)

    Py_ssize_t reset = self->head;
    PyObject *link, *kwargs;
    Textbuffer *extra;

    if (self->topstack->context & AGG_NO_EXT_LINKS || !(Tokenizer_CAN_RECURSE(self))) {
        NOT_A_LINK;
    }
    extra = Textbuffer_new(&self->text);
    if (!extra) {
        return -1;
    }
    self->head++;
    link = Tokenizer_really_parse_external_link(self, brackets, extra);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        Textbuffer_dealloc(extra);
        NOT_A_LINK;
    }
    if (!link) {
        Textbuffer_dealloc(extra);
        return -1;
    }
    if (!brackets) {
        if (Tokenizer_remove_uri_scheme_from_textbuffer(self, link)) {
            Textbuffer_dealloc(extra);
            Py_DECREF(link);
            return -1;
        }
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        Textbuffer_dealloc(extra);
        Py_DECREF(link);
        return -1;
    }
    PyDict_SetItemString(kwargs, "brackets", brackets ? Py_True : Py_False);
    if (Tokenizer_emit_kwargs(self, ExternalLinkOpen, kwargs)) {
        Textbuffer_dealloc(extra);
        Py_DECREF(link);
        return -1;
    }
    if (Tokenizer_emit_all(self, link)) {
        Textbuffer_dealloc(extra);
        Py_DECREF(link);
        return -1;
    }
    Py_DECREF(link);
    if (Tokenizer_emit(self, ExternalLinkClose)) {
        Textbuffer_dealloc(extra);
        return -1;
    }
    if (extra->length > 0) {
        return Tokenizer_emit_textbuffer(self, extra);
    }
    Textbuffer_dealloc(extra);
    return 0;
}

/*
    Parse a section heading at the head of the wikicode string.
*/
static int
Tokenizer_parse_heading(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    int best = 1, i, context, diff;
    HeadingData *heading;
    PyObject *level, *kwargs;

    self->global |= GL_HEADING;
    self->head += 1;
    while (Tokenizer_read(self, 0) == '=') {
        best++;
        self->head++;
    }
    context = LC_HEADING_LEVEL_1 << (best > 5 ? 5 : best - 1);
    heading = (HeadingData *) Tokenizer_parse(self, context, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset + best - 1;
        for (i = 0; i < best; i++) {
            if (Tokenizer_emit_char(self, '=')) {
                return -1;
            }
        }
        self->global ^= GL_HEADING;
        return 0;
    }
    if (!heading) {
        return -1;
    }
    level = PyLong_FromSsize_t(heading->level);
    if (!level) {
        Py_DECREF(heading->title);
        free(heading);
        return -1;
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        Py_DECREF(level);
        Py_DECREF(heading->title);
        free(heading);
        return -1;
    }
    PyDict_SetItemString(kwargs, "level", level);
    Py_DECREF(level);
    if (Tokenizer_emit_kwargs(self, HeadingStart, kwargs)) {
        Py_DECREF(heading->title);
        free(heading);
        return -1;
    }
    if (heading->level < best) {
        diff = best - heading->level;
        for (i = 0; i < diff; i++) {
            if (Tokenizer_emit_char(self, '=')) {
                Py_DECREF(heading->title);
                free(heading);
                return -1;
            }
        }
    }
    if (Tokenizer_emit_all(self, heading->title)) {
        Py_DECREF(heading->title);
        free(heading);
        return -1;
    }
    Py_DECREF(heading->title);
    free(heading);
    if (Tokenizer_emit(self, HeadingEnd)) {
        return -1;
    }
    self->global ^= GL_HEADING;
    return 0;
}

/*
    Return whether a heading can have what is this far after the head on the same line.
*/
static int
Tokenizer_can_follow_heading(Tokenizer *self, Py_ssize_t delta)
{
    Py_UCS4 this = Tokenizer_read(self, delta);
    Stack *stack;

    // A comment, a template, a tag, or a word like __NOTOC__ may leave nothing that is
    // visible, and the heading may be at the end of a tag or link:
    if (this == '{' || this == '<' || this == ']' ||
        (this == '_' && Tokenizer_read(self, delta + 1) == '_')) {
        return 1;
    }
    // As text, the heading would look like the name of a parameter. This can happen in
    // an argument too: without an end, it is read again as a template
    for (stack = self->topstack; stack; stack = stack->next) {
        if (stack->context & (LC_TEMPLATE_PARAM_KEY | LC_ARGUMENT)) {
            return 1;
        }
    }
    return 0;
}

/*
    Handle the end of a section heading at the head of the string.
*/
static HeadingData *
Tokenizer_handle_heading_end(Tokenizer *self)
{
    Py_ssize_t reset = self->head, rest = 0;
    int best, i, current, level, diff, check;
    Py_UCS4 next;
    HeadingData *after = NULL, *heading;
    PyObject *stack;

    self->head += 1;
    best = 1;
    while (Tokenizer_read(self, 0) == '=') {
        best++;
        self->head++;
    }
    current = heading_level_from_context(self->topstack->context);
    level = current > best ? (best > 6 ? 6 : best) : (current > 6 ? 6 : current);
    while ((next = Tokenizer_read(self, rest)) != '\n' && next < 128 &&
           Py_ISSPACE(next)) {
        rest++;
    }
    check = self->head + rest < self->text.length && next != '\n' &&
            Tokenizer_CAN_RECURSE(self);
    // Try to check for a heading closure after this one:
    if (check) {
        after = (HeadingData *) Tokenizer_parse(self, self->topstack->context, 1);
    } else {
        FAIL_ROUTE(self->topstack->context);
    }
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset + best;
        if (check && !Tokenizer_can_follow_heading(self, rest)) {
            return Tokenizer_fail_route(self);
        }
        if (level < best) {
            diff = best - level;
            for (i = 0; i < diff; i++) {
                if (Tokenizer_emit_char(self, '=')) {
                    return NULL;
                }
            }
        }
        self->head--;
    } else {
        if (!after) {
            return NULL;
        }
        for (i = 0; i < best; i++) {
            if (Tokenizer_emit_char(self, '=')) {
                Py_DECREF(after->title);
                free(after);
                return NULL;
            }
        }
        self->nested--; // This is not nested, but the rest of the same title
        if (Tokenizer_emit_all(self, after->title)) {
            Py_DECREF(after->title);
            free(after);
            return NULL;
        }
        Py_DECREF(after->title);
        level = after->level;
        free(after);
    }
    stack = Tokenizer_pop(self);
    if (!stack) {
        return NULL;
    }
    heading = malloc(sizeof(HeadingData));
    if (!heading) {
        Py_DECREF(stack);
        PyErr_NoMemory();
        return NULL;
    }
    heading->title = stack;
    heading->level = level;
    return heading;
}

/*
    Actually parse an HTML entity and ensure that it is valid.
*/
static int
Tokenizer_really_parse_entity(Tokenizer *self)
{
    PyObject *kwargs, *charobj, *textobj;
    Py_UCS4 this;
    int numeric, hexadecimal, i, j, zeroes, test;
    char *valid, *text, *buffer, *def;

#define FAIL_ROUTE_AND_EXIT()                                                          \
    do {                                                                               \
        Tokenizer_fail_route(self);                                                    \
        free(text);                                                                    \
        return 0;                                                                      \
    } while (0)

    if (Tokenizer_emit(self, HTMLEntityStart)) {
        return -1;
    }
    self->head++;
    this = Tokenizer_read(self, 0);
    if (self->head >= self->text.length) {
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
        if (self->head >= self->text.length) {
            Tokenizer_fail_route(self);
            return 0;
        }
        if (this == 'x' || this == 'X') {
            hexadecimal = 1;
            kwargs = PyDict_New();
            if (!kwargs) {
                return -1;
            }
            if (!(charobj = PyUnicode_FROM_SINGLE(this))) {
                Py_DECREF(kwargs);
                return -1;
            }
            PyDict_SetItemString(kwargs, "char", charobj);
            Py_DECREF(charobj);
            if (Tokenizer_emit_kwargs(self, HTMLEntityHex, kwargs)) {
                return -1;
            }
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
    text = calloc(MAX_ENTITY_SIZE + 1, sizeof(char)); // With its terminating null
    if (!text) {
        PyErr_NoMemory();
        return -1;
    }
    i = 0;
    zeroes = 0;
    while (1) {
        this = Tokenizer_read(self, 0);
        if (this == ';') {
            if (i == 0) {
                FAIL_ROUTE_AND_EXIT();
            }
            break;
        }
        if (i == 0 && numeric && this == '0') {
            zeroes++;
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
    if (zeroes) {
        buffer = calloc(strlen(text) + zeroes + 1, sizeof(char));
        if (!buffer) {
            free(text);
            PyErr_NoMemory();
            return -1;
        }
        memset(buffer, '0', zeroes);
        strcpy(buffer + zeroes, text);
        free(text);
        text = buffer;
    }
    textobj = PyUnicode_FromString(text);
    if (!textobj) {
        free(text);
        return -1;
    }
    free(text);
    kwargs = PyDict_New();
    if (!kwargs) {
        Py_DECREF(textobj);
        return -1;
    }
    PyDict_SetItemString(kwargs, "text", textobj);
    Py_DECREF(textobj);
    if (Tokenizer_emit_kwargs(self, Text, kwargs)) {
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
    PyObject *tokenlist;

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
        if (Tokenizer_emit_char(self, '&')) {
            return -1;
        }
        return 0;
    }
    tokenlist = Tokenizer_pop(self);
    if (!tokenlist) {
        return -1;
    }
    if (Tokenizer_emit_all(self, tokenlist)) {
        Py_DECREF(tokenlist);
        return -1;
    }
    Py_DECREF(tokenlist);
    return 0;
}

/*
    Return whether nothing but comments is before the head on its line.
*/
static int
Tokenizer_is_line_start(Tokenizer *self)
{
    return self->head == 0 || Tokenizer_read_backwards(self, 1) == '\n' ||
           (self->head == self->comment_end &&
            self->comment_position == NOTHING_BEFORE);
}

/*
    Return what is before the head on its line, except for comments.
*/
static int
Tokenizer_get_line_position(Tokenizer *self)
{
#define SKIP_BACKWARDS(condition, skipped)                                             \
    while (index > 0 && index != self->comment_end) {                                  \
        last = PyUnicode_READ(self->text.kind, self->text.data, index - 1);            \
        if (last == '\n' || !(condition)) {                                            \
            break;                                                                     \
        }                                                                              \
        index--;                                                                       \
        position = skipped;                                                            \
    }

    Py_ssize_t index = self->head;
    int position = NOTHING_BEFORE;
    Py_UCS4 last = 0;

    SKIP_BACKWARDS(Py_UNICODE_ISSPACE(last), SPACES_BEFORE)
    SKIP_BACKWARDS(last == ':', COLONS_BEFORE)
    SKIP_BACKWARDS(Py_UNICODE_ISSPACE(last), COLONS_BEFORE)
    if (index == self->comment_end) {
        return Py_MIN(position, self->comment_position);
    }
    return index == 0 || last == '\n' ? position : OTHER_BEFORE;

#undef SKIP_BACKWARDS
}

/*
    Parse an HTML comment at the head of the wikicode string. If it is never closed, it
    goes on to the end of the text.
*/
static int
Tokenizer_parse_comment(Tokenizer *self)
{
    int position = Tokenizer_get_line_position(self);
    PyObject *comment, *kwargs;
    Py_UCS4 this;
    int closed;

    self->head += 4;
    if (Tokenizer_push(self, 0)) {
        return -1;
    }
    while (1) {
        this = Tokenizer_read(self, 0);
        closed = this == '-' && Tokenizer_read(self, 1) == this &&
                 Tokenizer_read(self, 2) == '>';
        if (closed || self->head >= self->text.length) {
            if (Tokenizer_emit_first(self, CommentStart)) {
                return -1;
            }
            if (closed) {
                if (Tokenizer_emit(self, CommentEnd)) {
                    return -1;
                }
            } else {
                kwargs = PyDict_New();
                if (!kwargs) {
                    return -1;
                }
                PyDict_SetItemString(kwargs, "implicit", Py_True);
                if (Tokenizer_emit_kwargs(self, CommentEnd, kwargs)) {
                    return -1;
                }
            }
            comment = Tokenizer_pop(self);
            if (!comment) {
                return -1;
            }
            if (Tokenizer_emit_all(self, comment)) {
                Py_DECREF(comment);
                return -1;
            }
            Py_DECREF(comment);
            self->head += closed ? 2 : -1;
            self->comment_end = self->head + 1;
            self->comment_position = position;
            if (self->topstack->context & LC_FAIL_NEXT) {
                /* _verify_safe() sets this flag while parsing a template or
                   link when it encounters what might be a comment -- we must
                   unset it to let _verify_safe() know it was correct: */
                self->topstack->context ^= LC_FAIL_NEXT;
            }
            return 0;
        }
        if (Tokenizer_emit_char(self, this)) {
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
    PyObject *tokens, *kwargs, *tmp, *pad_first, *pad_before_eq, *pad_after_eq;
    int failed;

    if (data->context & TAG_QUOTED) {
        kwargs = PyDict_New();
        if (!kwargs) {
            return -1;
        }
        tmp = PyUnicode_FROM_SINGLE(data->quoter);
        if (!tmp) {
            return -1;
        }
        PyDict_SetItemString(kwargs, "char", tmp);
        Py_DECREF(tmp);
        if (Tokenizer_emit_first_kwargs(self, TagAttrQuote, kwargs)) {
            return -1;
        }
        tokens = Tokenizer_pop(self);
        if (!tokens) {
            return -1;
        }
        if (Tokenizer_emit_all(self, tokens)) {
            Py_DECREF(tokens);
            return -1;
        }
        Py_DECREF(tokens);
    }
    pad_first = Textbuffer_render(data->pad_first);
    pad_before_eq = pad_first ? Textbuffer_render(data->pad_before_eq) : NULL;
    pad_after_eq = pad_before_eq ? Textbuffer_render(data->pad_after_eq) : NULL;
    kwargs = pad_after_eq ? PyDict_New() : NULL;
    failed = !kwargs || PyDict_SetItemString(kwargs, "pad_first", pad_first) ||
             PyDict_SetItemString(kwargs, "pad_before_eq", pad_before_eq) ||
             PyDict_SetItemString(kwargs, "pad_after_eq", pad_after_eq);
    Py_XDECREF(pad_first);
    Py_XDECREF(pad_before_eq);
    Py_XDECREF(pad_after_eq);
    if (failed) {
        Py_XDECREF(kwargs);
        return -1;
    }
    if (Tokenizer_emit_first_kwargs(self, TagAttrStart, kwargs)) {
        return -1;
    }
    tokens = Tokenizer_pop(self);
    if (!tokens) {
        return -1;
    }
    if (Tokenizer_emit_all(self, tokens)) {
        Py_DECREF(tokens);
        return -1;
    }
    Py_DECREF(tokens);
    TagData_reset_buffers(data);
    return 0;
}

/*
    Handle whitespace inside of an HTML open tag.
*/
static int
Tokenizer_handle_tag_space(Tokenizer *self, TagData *data, Py_UCS4 text)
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
        if (Textbuffer_write(data->pad_before_eq, text)) {
            return -1;
        }
    }
    if (ctx & TAG_QUOTED && !(ctx & TAG_NOTE_SPACE)) {
        if (Tokenizer_emit_char(self, text)) {
            return -1;
        }
    } else if (data->context & TAG_ATTR_READY) {
        return Textbuffer_write(data->pad_first, text);
    } else if (data->context & TAG_ATTR_VALUE) {
        return Textbuffer_write(data->pad_after_eq, text);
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
    int closed;

    if (!is_marker(text) || !Tokenizer_CAN_RECURSE(self)) {
        return Tokenizer_emit_char(self, text);
    } else if (text == next && next == '{') {
        return Tokenizer_parse_template_or_argument(self);
    } else if (text == next && next == '[') {
        return Tokenizer_parse_wikilink(self);
    } else if (text == '<') {
        if (next == '/' && (closed = Tokenizer_close_single_tag(self))) {
            return closed < 0 ? -1 : 0;
        }
        return Tokenizer_parse_tag(self);
    }
    return Tokenizer_emit_char(self, text);
}

/*
    Return whether the head is at the slash of something like <br/ >, or -1 if there was
    an error.
*/
static int
Tokenizer_is_end_of_single_tag(Tokenizer *self)
{
    Py_ssize_t delta = 1;
    PyObject *name;
    int single;

    if (Tokenizer_read(self, 0) != '/') {
        return 0;
    }
    while (Py_UNICODE_ISSPACE(Tokenizer_read(self, delta))) {
        delta++;
    }
    if (Tokenizer_read(self, delta) != '>') {
        return 0;
    }
    name = Textbuffer_render(self->topstack->textbuffer);
    if (!name) {
        return -1;
    }
    single = is_single(name);
    Py_DECREF(name);
    return single < 0 ? -1 : single > 0;
}

/*
    Handle all sorts of text data inside of an HTML open tag.
*/
static int
Tokenizer_handle_tag_data(Tokenizer *self, TagData *data, Py_UCS4 chunk)
{
    int first_time, escaped, at_end;

    if (data->context & TAG_NAME) {
        first_time = !(data->context & TAG_NOTE_SPACE);
        if (Py_UNICODE_ISSPACE(chunk) && !first_time) {
            // Any whitespace ends the name, including a newline (also a marker)
            data->context = TAG_ATTR_READY;
            return Tokenizer_handle_tag_space(self, data, chunk);
        } else if (is_marker(chunk) || chunk == '\\' || Py_UNICODE_ISSPACE(chunk)) {
            at_end = Tokenizer_is_end_of_single_tag(self);
            if (at_end < 0) {
                return -1;
            }
            if (!at_end) {
                // Tags must start with text, not spaces
                Tokenizer_fail_route(self);
                return 0;
            }
            // Without a space before it, the slash is an attribute too
            data->context = TAG_ATTR_NAME;
            if (Tokenizer_push(self, LC_TAG_ATTR)) {
                return -1;
            }
        } else if (first_time) {
            data->context |= TAG_NOTE_SPACE;
        }
    } else if (Py_UNICODE_ISSPACE(chunk)) {
        return Tokenizer_handle_tag_space(self, data, chunk);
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
            Stack_drop_single_tags(self->topstack, NULL);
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
Tokenizer_handle_tag_close_open(Tokenizer *self, TagData *data, PyObject *cls)
{
    PyObject *padding, *kwargs;

    if (data->context & (TAG_ATTR_NAME | TAG_ATTR_VALUE)) {
        if (Tokenizer_push_tag_buffer(self, data)) {
            return -1;
        }
    }
    padding = Textbuffer_render(data->pad_first);
    if (!padding) {
        return -1;
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        Py_DECREF(padding);
        return -1;
    }
    PyDict_SetItemString(kwargs, "padding", padding);
    Py_DECREF(padding);
    if (Tokenizer_emit_kwargs(self, cls, kwargs)) {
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
static PyObject *
Tokenizer_handle_tag_close_close(Tokenizer *self)
{
    PyObject *closing, *first, *so, *sc;
    int valid = 1;

    closing = Tokenizer_pop(self);
    if (!closing) {
        return NULL;
    }
    if (PyList_GET_SIZE(closing) != 1) {
        valid = 0;
    } else {
        first = PyList_GET_ITEM(closing, 0);
        switch (PyObject_IsInstance(first, Text)) {
        case 0:
            valid = 0;
            break;
        case 1: {
            so = strip_tag_name(first, 1);
            sc = so ? strip_tag_name(PyList_GET_ITEM(self->topstack->stack, 1), 1)
                    : NULL;
            if (so && sc) {
                if (PyUnicode_Compare(so, sc)) {
                    valid = 0;
                }
                Py_DECREF(so);
                Py_DECREF(sc);
                break;
            }
            Py_XDECREF(so);
            Py_XDECREF(sc);
            // One of `so` or `sc` failed to allocate so we clean up the
            // closing tag and propagate the error by returning NULL.
            Py_DECREF(closing);
            return NULL;
        }
        case -1:
            Py_DECREF(closing);
            return NULL;
        }
    }
    if (!valid) {
        Py_DECREF(closing);
        return Tokenizer_fail_route(self);
    }
    if (Tokenizer_emit_all(self, closing)) {
        Py_DECREF(closing);
        return NULL;
    }
    Py_DECREF(closing);
    if (Tokenizer_emit(self, TagCloseClose)) {
        return NULL;
    }
    return Tokenizer_pop(self);
}

/*
    Handle the body of an HTML tag that is parser-blacklisted.
*/
static PyObject *
Tokenizer_handle_blacklisted_tag(Tokenizer *self)
{
    Textbuffer *buffer;
    PyObject *buf_tmp, *end_tag, *start_tag;
    Py_UCS4 this, next;
    Py_ssize_t reset;
    int cmp;

    while (1) {
        this = Tokenizer_read(self, 0);
        next = Tokenizer_read(self, 1);
        if (self->head >= self->text.length) {
            return Tokenizer_fail_route(self);
        } else if (this == '<' && next == '/') {
            self->head += 2;
            reset = self->head - 1;
            buffer = Textbuffer_new(&self->text);
            if (!buffer) {
                return NULL;
            }
            while ((this = Tokenizer_read(self, 0)), 1) {
                if (this == '>') {
                    buf_tmp = Textbuffer_render(buffer);
                    if (!buf_tmp) {
                        Textbuffer_dealloc(buffer);
                        return NULL;
                    }
                    end_tag = strip_tag_name(buf_tmp, 0);
                    Py_DECREF(buf_tmp);
                    if (!end_tag) {
                        Textbuffer_dealloc(buffer);
                        return NULL;
                    }
                    start_tag =
                        strip_tag_name(PyList_GET_ITEM(self->topstack->stack, 1), 1);
                    if (!start_tag) {
                        Py_DECREF(end_tag);
                        Textbuffer_dealloc(buffer);
                        return NULL;
                    }
                    cmp = PyUnicode_Compare(start_tag, end_tag);
                    Py_DECREF(end_tag);
                    Py_DECREF(start_tag);
                    if (cmp) {
                        goto no_matching_end;
                    }
                    if (Tokenizer_emit(self, TagOpenClose)) {
                        Textbuffer_dealloc(buffer);
                        return NULL;
                    }
                    if (Tokenizer_emit_textbuffer(self, buffer)) {
                        return NULL;
                    }
                    if (Tokenizer_emit(self, TagCloseClose)) {
                        return NULL;
                    }
                    return Tokenizer_pop(self);
                }
                // No name has a marker, but it can have line ends after it. The end of
                // the text counts as a marker too.
                if (is_marker(this) && this != '\n') {
                no_matching_end:
                    Textbuffer_dealloc(buffer);
                    self->head = reset;
                    if (Tokenizer_emit_text(self, "</")) {
                        return NULL;
                    }
                    break;
                }
                if (Textbuffer_write(buffer, this)) {
                    Textbuffer_dealloc(buffer);
                    return NULL;
                }
                self->head++;
            }
        } else if (this == '&') {
            if (Tokenizer_parse_entity(self)) {
                return NULL;
            }
        } else if (Tokenizer_emit_char(self, this)) {
            return NULL;
        }
        self->head++;
    }
}

/*
    Return the position of the first end tag like </ref> after the head, or the length
    of the whole text if there is none. This takes what is_separate() returned.
*/
static Py_ssize_t
Tokenizer_find_end_tag(Tokenizer *self, int separate)
{
    EndTag *found = &self->end_tags[separate - 1];
    PyObject *text = self->text.object;
    Py_ssize_t length = PyUnicode_GET_LENGTH(text), index = self->head;

    if (index < found->start || index > found->end) {
        index = PyUnicode_FindChar(text, '<', index, length, 1);
        while (index >= 0 && !is_end_tag(&self->text, index, separate)) {
            index = PyUnicode_FindChar(text, '<', index + 1, length, 1);
        }
        found->start = self->head;
        found->end = index < 0 ? length : index;
    }
    return found->end;
}

/*
    Handle the body of a tag like <ref>, which is a text of its own. MediaWiki cuts it
    out before it looks at what is in there.
*/
static PyObject *
Tokenizer_handle_separate_tag(Tokenizer *self, int separate)
{
    Py_ssize_t length = self->text.length, end = Tokenizer_find_end_tag(self, separate);
    PyObject *tag;
    Py_UCS4 this;

    if (end >= length) {
        return Tokenizer_fail_route(self);
    }
    self->text.length = end;
    self->topstack->context = 0;
    tag = Tokenizer_parse(self, 0, 0);
    self->text.length = length;
    if (!tag) {
        return NULL;
    }
    if (Tokenizer_push(self, 0)) {
        Py_DECREF(tag);
        return NULL;
    }
    self->nested--; // This is not nested, but the rest of the same tag
    if (Tokenizer_emit_all(self, tag)) {
        Py_DECREF(tag);
        return NULL;
    }
    Py_DECREF(tag);
    if (Tokenizer_emit(self, TagOpenClose)) {
        return NULL;
    }
    self->head = end + 2;
    while ((this = Tokenizer_read(self, 0)) != '>') {
        if (Tokenizer_emit_char(self, this)) {
            return NULL;
        }
        self->head++;
    }
    if (Tokenizer_emit(self, TagCloseClose)) {
        return NULL;
    }
    return Tokenizer_pop(self);
}

/*
    Handle the end of an implicitly closing single HTML tag.
*/
static PyObject *
Tokenizer_handle_single_tag_end(Tokenizer *self)
{
    PyObject *top, *padding, *kwargs;

    top = PyObject_CallMethod(self->topstack->stack, "pop", NULL);
    if (!top) {
        return NULL;
    }
    padding = PyObject_GetAttrString(top, "padding");
    Py_DECREF(top);
    if (!padding) {
        return NULL;
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        Py_DECREF(padding);
        return NULL;
    }
    if (PyDict_SetItemString(kwargs, "padding", padding) ||
        PyDict_SetItemString(kwargs, "implicit", Py_True)) {
        Py_DECREF(padding);
        Py_DECREF(kwargs);
        return NULL;
    }
    Py_DECREF(padding);
    if (Tokenizer_emit_kwargs(self, TagCloseSelfclose, kwargs)) {
        return NULL;
    }
    self->head--; // Offset displacement done by handle_tag_close_open
    return Tokenizer_pop(self);
}

/*
    Turn a tag like <li> that was a tag by itself into a start tag, because its end tag
    follows. The index is that of its last token in the current stack.
*/
static int
Tokenizer_open_single_tag(Tokenizer *self, Py_ssize_t index)
{
    PyObject *stack = self->topstack->stack, *padding, *kwargs, *token;

    padding = PyObject_GetAttrString(PyList_GET_ITEM(stack, index), "padding");
    if (!padding) {
        return -1;
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        Py_DECREF(padding);
        return -1;
    }
    if (PyDict_SetItemString(kwargs, "padding", padding)) {
        Py_DECREF(padding);
        Py_DECREF(kwargs);
        return -1;
    }
    Py_DECREF(padding);
    token = PyObject_Call(TagCloseOpen, NOARGS, kwargs);
    Py_DECREF(kwargs);
    if (!token) {
        return -1;
    }
    return PyList_SetItem(stack, index, token);
}

/*
    Handle an end tag like </li> if its start tag is in this stack. Until now, that was
    a tag by itself. Return whether there was one, or -1 if there was an error.
*/
static int
Tokenizer_close_single_tag(Tokenizer *self)
{
    Stack *top = self->topstack;
    SingleTag *tag = top->single_tag;
    Py_ssize_t delta = 2, end, index, i;
    Py_UCS4 this = Tokenizer_read(self, delta);
    PyObject *name;
    int single, steps, nested = top->nested + 1;

    if (!tag) {
        return 0;
    }
    while (!is_marker(this) && !Py_UNICODE_ISSPACE(this)) {
        this = Tokenizer_read(self, ++delta);
    }
    end = delta;
    while (Py_UNICODE_ISSPACE(this)) {
        this = Tokenizer_read(self, ++delta);
    }
    if (this != '>') {
        return 0;
    }
    name = PyUnicode_Substring(self->text.object, self->head + 2, self->head + end);
    if (!name) {
        return -1;
    }
    single = is_single(name);
    Py_DECREF(name);
    if (single < 0) {
        return -1;
    }
    for (steps = 1; tag && tag->kind != single; steps++) {
        nested = Py_MAX(nested, tag->nested + 1);
        tag = steps < MAX_DEPTH ? tag->previous : NULL;
    }
    if (!tag) {
        return 0;
    }
    if (self->depth + nested > MAX_DEPTH) {
        // As text, it does not end the tag around it
        return Tokenizer_emit_char(self, '<') ? -1 : 1;
    }
    top->nested = Py_MAX(tag->nested, nested);
    top->deepest = Py_MAX(top->deepest, top->nested);
    index = tag->size - 1;
    Stack_drop_single_tags(top, tag->previous); // Those after it are inside of it now
    if (Tokenizer_open_single_tag(self, index) || Tokenizer_emit(self, TagOpenClose)) {
        return -1;
    }
    for (i = 2; i < delta; i++) {
        if (Tokenizer_emit_char(self, Tokenizer_read(self, i))) {
            return -1;
        }
    }
    if (Tokenizer_emit(self, TagCloseClose)) {
        return -1;
    }
    self->head += delta;
    return 1;
}

/*
    Return whether the head is at a tag like <li>, which needs no end tag, or -1 if
    there was an error.
*/
static int
Tokenizer_is_start_of_optional_tag(Tokenizer *self)
{
    Py_ssize_t end = 1;
    Py_UCS4 this = Tokenizer_read(self, end);
    PyObject *name;
    int single;

    while (!is_marker(this) && this != '\\' && !Py_UNICODE_ISSPACE(this)) {
        this = Tokenizer_read(self, ++end);
    }
    name = PyUnicode_Substring(self->text.object, self->head + 1, self->head + end);
    if (!name) {
        return -1;
    }
    single = is_single(name);
    Py_DECREF(name);
    return single < 0 ? -1 : single > NUM_SINGLE_ONLY;
}

/*
    Actually parse an HTML tag, starting with the open (<foo>). If it is one that needs
    no end tag, single is set to what is_single() returned for its name.
*/
static PyObject *
Tokenizer_really_parse_tag(Tokenizer *self, int *single)
{
    TagData *data = TagData_new(&self->text);
    PyObject *token, *text;
    Py_UCS4 this, next;
    int can_exit, separate, optional, parsable;

    if (!data) {
        return NULL;
    }
    if (Tokenizer_check_route(self, LC_TAG_OPEN) < 0) {
        TagData_dealloc(data);
        return NULL;
    }
    if (Tokenizer_push(self, LC_TAG_OPEN)) {
        TagData_dealloc(data);
        return NULL;
    }
    if (Tokenizer_emit(self, TagOpenOpen)) {
        TagData_dealloc(data);
        return NULL;
    }
    while (1) {
        this = Tokenizer_read(self, 0);
        if (is_marker(this) && PyErr_CheckSignals()) {
            TagData_dealloc(data);
            return NULL;
        }
        next = Tokenizer_read(self, 1);
        can_exit = (!(data->context & (TAG_QUOTED | TAG_NAME)) ||
                    data->context & TAG_NOTE_SPACE);
        if (self->head >= self->text.length) {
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
            TagData_dealloc(data);
            return Tokenizer_fail_route(self);
        } else if (this == '>' && can_exit) {
            if (Tokenizer_handle_tag_close_open(self, data, TagCloseOpen)) {
                TagData_dealloc(data);
                return NULL;
            }
            TagData_dealloc(data);
            self->topstack->context = LC_TAG_BODY;
            token = PyList_GET_ITEM(self->topstack->stack, 1);
            text = PyObject_GetAttrString(token, "text");
            if (!text) {
                return NULL;
            }
            separate = is_separate(text);
            *single = separate ? 0 : is_single(text);
            parsable = separate || *single ? 0 : is_parsable(text);
            Py_DECREF(text);
            if (separate < 0 || *single < 0 || parsable < 0) {
                return NULL;
            }
            if (separate) {
                return Tokenizer_handle_separate_tag(self, separate);
            }
            if (*single) {
                return Tokenizer_handle_single_tag_end(self);
            }
            if (parsable) {
                return Tokenizer_parse(self, 0, 0);
            }
            return Tokenizer_handle_blacklisted_tag(self);
        } else if (this == '/' && next == '>' && can_exit) {
            if (Tokenizer_handle_tag_close_open(self, data, TagCloseSelfclose)) {
                TagData_dealloc(data);
                return NULL;
            }
            TagData_dealloc(data);
            return Tokenizer_pop(self);
        } else if (this == '<' && !(data->context & TAG_QUOTED) &&
                   (optional = Tokenizer_is_start_of_optional_tag(self))) {
            TagData_dealloc(data);
            if (optional < 0) {
                return NULL;
            }
            // No attribute has this in it, so the end of the open tag is missing
            if (self->topstack->context & LC_TAG_ATTR) {
                Tokenizer_delete_top_of_stack(self);
            }
            return Tokenizer_fail_route(self);
        } else {
            if (Tokenizer_handle_tag_data(self, data, this) || BAD_ROUTE) {
                TagData_dealloc(data);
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
    Textbuffer *buf;
    PyObject *name, *tag;
    Py_UCS4 this;
    int single_only, single;

    self->head += 2;
    buf = Textbuffer_new(&self->text);
    if (!buf) {
        return -1;
    }
    while (1) {
        this = Tokenizer_read(self, pos);
        if (Py_UNICODE_ISSPACE(this) || is_marker(this)) {
            name = Textbuffer_render(buf);
            if (!name) {
                Textbuffer_dealloc(buf);
                return -1;
            }
            single_only = is_single_only(name);
            Py_DECREF(name);
            if (single_only < 0) {
                Textbuffer_dealloc(buf);
                return -1;
            }
            if (!single_only) {
                FAIL_ROUTE(0);
            }
            break;
        }
        if (Textbuffer_write(buf, this)) {
            Textbuffer_dealloc(buf);
            return -1;
        }
        pos++;
    }
    Textbuffer_dealloc(buf);
    if (!BAD_ROUTE) {
        tag = Tokenizer_really_parse_tag(self, &single); // Never one with an end tag
    }
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        return Tokenizer_emit_text(self, "</");
    }
    if (!tag) {
        return -1;
    }
    // Set invalid=True flag of TagOpenOpen
    if (PyObject_SetAttrString(PyList_GET_ITEM(tag, 0), "invalid", Py_True)) {
        Py_DECREF(tag);
        return -1;
    }
    if (Tokenizer_emit_all(self, tag)) {
        Py_DECREF(tag);
        return -1;
    }
    Py_DECREF(tag);
    return 0;
}

/*
    Parse an HTML tag at the head of the wikicode string.
*/
static int
Tokenizer_parse_tag(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    PyObject *tag;
    int single = 0;

    self->head++;
    tag = Tokenizer_really_parse_tag(self, &single);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        return Tokenizer_emit_char(self, '<');
    }
    if (!tag) {
        return -1;
    }
    if (Tokenizer_emit_all(self, tag)) {
        Py_DECREF(tag);
        return -1;
    }
    Py_DECREF(tag);
    if (single > NUM_SINGLE_ONLY) {
        return Tokenizer_add_single_tag(self, single);
    }
    return 0;
}

/*
    Write the body of a tag and the tokens that should surround it.
*/
static int
Tokenizer_emit_style_tag(Tokenizer *self,
                         const char *tag,
                         const char *ticks,
                         PyObject *body)
{
    PyObject *markup, *kwargs;

    markup = PyUnicode_FromString(ticks);
    if (!markup) {
        return -1;
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        Py_DECREF(markup);
        return -1;
    }
    PyDict_SetItemString(kwargs, "wiki_markup", markup);
    Py_DECREF(markup);
    if (Tokenizer_emit_kwargs(self, TagOpenOpen, kwargs)) {
        return -1;
    }
    if (Tokenizer_emit_text(self, tag)) {
        return -1;
    }
    if (Tokenizer_emit(self, TagCloseOpen)) {
        return -1;
    }
    if (Tokenizer_emit_all(self, body)) {
        return -1;
    }
    Py_DECREF(body);
    if (Tokenizer_emit(self, TagOpenClose)) {
        return -1;
    }
    if (Tokenizer_emit_text(self, tag)) {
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
    PyObject *stack;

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
                return Tokenizer_emit_text(self, "''");
            }
            // If this is read again, the marks are text, and a "}}" between them can
            // end a template
            self->global |= GL_SECOND_PASS;
        } else {
            return Tokenizer_emit_text(self, "''");
        }
    }
    if (!stack) {
        return -1;
    }
    return Tokenizer_emit_style_tag(self, "i", "''", stack);
}

/*
    Parse wiki-style bold.
*/
static int
Tokenizer_parse_bold(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    PyObject *stack;

    stack = Tokenizer_parse(self, LC_STYLE_BOLD, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        if (self->topstack->context & LC_STYLE_SECOND_PASS) {
            return Tokenizer_emit_char(self, '\'') ? -1 : 1;
        }
        if (self->topstack->context & LC_STYLE_ITALICS) {
            self->topstack->context |= LC_STYLE_PASS_AGAIN;
            return Tokenizer_emit_text(self, "'''");
        }
        if (Tokenizer_emit_char(self, '\'')) {
            return -1;
        }
        return Tokenizer_parse_italics(self);
    }
    if (!stack) {
        return -1;
    }
    return Tokenizer_emit_style_tag(self, "b", "'''", stack);
}

/*
    Parse wiki-style italics and bold together (i.e., five ticks).
*/
static int
Tokenizer_parse_italics_and_bold(Tokenizer *self)
{
    Py_ssize_t reset = self->head;
    PyObject *stack, *stack2;
    int nested;

    stack = Tokenizer_parse(self, LC_STYLE_BOLD, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        stack = Tokenizer_parse(self, LC_STYLE_ITALICS, 1);
        if (BAD_ROUTE) {
            RESET_ROUTE();
            self->head = reset;
            return Tokenizer_emit_text(self, "'''''");
        }
        if (!stack) {
            return -1;
        }
        reset = self->head;
        nested = self->nested;
        stack2 = Tokenizer_parse(self, LC_STYLE_BOLD, 1);
        if (BAD_ROUTE) {
            RESET_ROUTE();
            self->head = reset;
            self->nested = nested;
            if (Tokenizer_emit_text(self, "'''")) {
                return -1;
            }
            return Tokenizer_emit_style_tag(self, "i", "''", stack);
        }
        if (!stack2) {
            return -1;
        }
        self->nested = Py_MAX(self->nested, nested); // Both go into one stack
        if (Tokenizer_push(self, 0)) {
            return -1;
        }
        if (Tokenizer_emit_style_tag(self, "i", "''", stack)) {
            return -1;
        }
        if (Tokenizer_emit_all(self, stack2)) {
            return -1;
        }
        Py_DECREF(stack2);
        stack2 = Tokenizer_pop(self);
        if (!stack2) {
            return -1;
        }
        return Tokenizer_emit_style_tag(self, "b", "'''", stack2);
    }
    if (!stack) {
        return -1;
    }
    reset = self->head;
    nested = self->nested;
    stack2 = Tokenizer_parse(self, LC_STYLE_ITALICS, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        self->head = reset;
        self->nested = nested;
        if (Tokenizer_emit_text(self, "''")) {
            return -1;
        }
        return Tokenizer_emit_style_tag(self, "b", "'''", stack);
    }
    if (!stack2) {
        return -1;
    }
    self->nested = Py_MAX(self->nested, nested); // Both go into one stack
    if (Tokenizer_push(self, 0)) {
        return -1;
    }
    if (Tokenizer_emit_style_tag(self, "b", "'''", stack)) {
        return -1;
    }
    if (Tokenizer_emit_all(self, stack2)) {
        return -1;
    }
    Py_DECREF(stack2);
    stack2 = Tokenizer_pop(self);
    if (!stack2) {
        return -1;
    }
    return Tokenizer_emit_style_tag(self, "i", "''", stack2);
}

/*
    Return whether what the current italics or bold are in ends at the head.
*/
static int
Tokenizer_is_end_around_style(Tokenizer *self)
{
    Py_UCS4 this = Tokenizer_read(self, 0);
    Stack *stack = self->topstack;

    if (this != Tokenizer_read(self, 1) || (this != '}' && this != ']')) {
        return 0;
    }
    while (stack->context & LC_STYLE && stack->next) {
        stack = stack->next;
    }
    if (this == ']') {
        return (stack->context & LC_WIKILINK) != 0;
    }
    return stack->context & LC_TEMPLATE ||
           (stack->context & LC_ARGUMENT && Tokenizer_read(self, 2) == '}');
}

/*
    Parse wiki-style formatting (''/''' for italics/bold).
*/
static PyObject *
Tokenizer_parse_style(Tokenizer *self)
{
    uint64_t context = self->topstack->context, ticks = 2, i;

    self->head += 2;
    while (Tokenizer_read(self, 0) == '\'') {
        self->head++;
        ticks++;
    }
    if (ticks > 5) {
        for (i = 0; i < ticks - 5; i++) {
            if (Tokenizer_emit_char(self, '\'')) {
                return NULL;
            }
        }
        ticks = 5;
    } else if (ticks == 4) {
        if (Tokenizer_emit_char(self, '\'')) {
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
                if (Tokenizer_emit_char(self, '\'')) {
                    return NULL;
                }
                return Tokenizer_pop(self);
            }
            if (context & LC_STYLE_ITALICS) {
                self->topstack->context |= LC_STYLE_PASS_AGAIN;
            }
        }
        for (i = 0; i < ticks; i++) {
            if (Tokenizer_emit_char(self, '\'')) {
                return NULL;
            }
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
    return Py_None;
}

/*
    Handle a list marker at the head (#, *, ;, :).
*/
static int
Tokenizer_handle_list_marker(Tokenizer *self)
{
    PyObject *kwargs, *markup;
    Py_UCS4 code = Tokenizer_read(self, 0);

    if (code == ';') {
        self->topstack->context |= LC_DLTERM;
        self->topstack->term = PyList_GET_SIZE(self->topstack->stack);
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        return -1;
    }
    if (!(markup = PyUnicode_FROM_SINGLE(code))) {
        Py_DECREF(kwargs);
        return -1;
    }
    PyDict_SetItemString(kwargs, "wiki_markup", markup);
    Py_DECREF(markup);
    if (Tokenizer_emit_kwargs(self, TagOpenOpen, kwargs)) {
        return -1;
    }
    if (Tokenizer_emit_text(self, GET_HTML_TAG(code))) {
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
    PyObject *markup, *kwargs;
    Textbuffer *buffer = Textbuffer_new(&self->text);
    int i;

    if (!buffer) {
        return -1;
    }
    self->head += 3;
    for (i = 0; i < 4; i++) {
        if (Textbuffer_write(buffer, '-')) {
            return -1;
        }
    }
    while (Tokenizer_read(self, 1) == '-') {
        if (Textbuffer_write(buffer, '-')) {
            return -1;
        }
        self->head++;
    }
    markup = Textbuffer_render(buffer);
    Textbuffer_dealloc(buffer);
    if (!markup) {
        return -1;
    }
    kwargs = PyDict_New();
    if (!kwargs) {
        return -1;
    }
    PyDict_SetItemString(kwargs, "wiki_markup", markup);
    Py_DECREF(markup);
    if (Tokenizer_emit_kwargs(self, TagOpenOpen, kwargs)) {
        return -1;
    }
    if (Tokenizer_emit_text(self, "hr")) {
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
    SingleTag *tag = self->topstack->single_tag;

    if (Tokenizer_read(self, 0) == ':' && tag && tag->size > self->topstack->term) {
        // A tag began after the ";" and has no end yet
        return Tokenizer_emit_char(self, ':');
    }
    self->topstack->context ^= LC_DLTERM;
    if (Tokenizer_read(self, 0) == ':') {
        return Tokenizer_handle_list_marker(self);
    }
    return Tokenizer_emit_char(self, '\n');
}

/*
    Emit a table tag.
*/
static int
Tokenizer_emit_table_tag(Tokenizer *self,
                         const char *open_open_markup,
                         const char *tag,
                         PyObject *style,
                         PyObject *padding,
                         const char *close_open_markup,
                         PyObject *contents,
                         const char *open_close_markup)
{
    PyObject *open_open_kwargs, *open_open_markup_unicode, *close_open_kwargs,
        *close_open_markup_unicode, *open_close_kwargs, *open_close_markup_unicode;
    int failed;

    open_open_kwargs = PyDict_New();
    if (!open_open_kwargs) {
        goto fail_decref_all;
    }
    open_open_markup_unicode = PyUnicode_FromString(open_open_markup);
    if (!open_open_markup_unicode) {
        Py_DECREF(open_open_kwargs);
        goto fail_decref_all;
    }
    PyDict_SetItemString(open_open_kwargs, "wiki_markup", open_open_markup_unicode);
    Py_DECREF(open_open_markup_unicode);
    if (Tokenizer_emit_kwargs(self, TagOpenOpen, open_open_kwargs)) {
        goto fail_decref_all;
    }
    if (Tokenizer_emit_text(self, tag)) {
        goto fail_decref_all;
    }

    if (style) {
        if (Tokenizer_emit_all(self, style)) {
            goto fail_decref_all;
        }
        Py_DECREF(style);
    }

    close_open_kwargs = PyDict_New();
    if (!close_open_kwargs) {
        goto fail_decref_padding_contents;
    }
    if (close_open_markup && strlen(close_open_markup) != 0) {
        close_open_markup_unicode = PyUnicode_FromString(close_open_markup);
        if (!close_open_markup_unicode) {
            Py_DECREF(close_open_kwargs);
            goto fail_decref_padding_contents;
        }
        failed = PyDict_SetItemString(
            close_open_kwargs, "wiki_markup", close_open_markup_unicode);
        Py_DECREF(close_open_markup_unicode);
        if (failed) {
            Py_DECREF(close_open_kwargs);
            goto fail_decref_padding_contents;
        }
    }
    PyDict_SetItemString(close_open_kwargs, "padding", padding);
    Py_DECREF(padding);
    if (Tokenizer_emit_kwargs(self, TagCloseOpen, close_open_kwargs)) {
        goto fail_decref_contents;
    }

    if (contents) {
        if (Tokenizer_emit_all(self, contents)) {
            goto fail_decref_contents;
        }
        Py_DECREF(contents);
    }

    open_close_kwargs = PyDict_New();
    if (!open_close_kwargs) {
        return -1;
    }
    open_close_markup_unicode = PyUnicode_FromString(open_close_markup);
    if (!open_close_markup_unicode) {
        Py_DECREF(open_close_kwargs);
        return -1;
    }
    PyDict_SetItemString(open_close_kwargs, "wiki_markup", open_close_markup_unicode);
    Py_DECREF(open_close_markup_unicode);
    if (Tokenizer_emit_kwargs(self, TagOpenClose, open_close_kwargs)) {
        return -1;
    }
    if (Tokenizer_emit_text(self, tag)) {
        return -1;
    }
    if (Tokenizer_emit(self, TagCloseClose)) {
        return -1;
    }
    return 0;

fail_decref_all:
    Py_XDECREF(style);
fail_decref_padding_contents:
    Py_DECREF(padding);
fail_decref_contents:
    Py_DECREF(contents);
    return -1;
}

/*
    Handle style attributes for a table until an ending token.
*/
static PyObject *
Tokenizer_handle_table_style(Tokenizer *self, Py_UCS4 end_token)
{
    TagData *data = TagData_new(&self->text);
    PyObject *padding;
    Py_UCS4 this;
    int can_exit;

    if (!data) {
        return NULL;
    }
    data->context = TAG_ATTR_READY;

    while (1) {
        this = Tokenizer_read(self, 0);
        can_exit = (!(data->context & TAG_QUOTED) || data->context & TAG_NOTE_SPACE);
        if (this == end_token && can_exit) {
            if (data->context & (TAG_ATTR_NAME | TAG_ATTR_VALUE)) {
                if (Tokenizer_push_tag_buffer(self, data)) {
                    TagData_dealloc(data);
                    return NULL;
                }
            }
            if (Py_UNICODE_ISSPACE(this) && Textbuffer_write(data->pad_first, this)) {
                TagData_dealloc(data);
                return NULL;
            }
            padding = Textbuffer_render(data->pad_first);
            TagData_dealloc(data);
            if (!padding) {
                return NULL;
            }
            return padding;
        } else if (self->head >= self->text.length || this == end_token) {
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
            TagData_dealloc(data);
            return Tokenizer_fail_route(self);
        } else {
            if (Tokenizer_handle_tag_data(self, data, this) || BAD_ROUTE) {
                TagData_dealloc(data);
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
    PyObject *style, *padding;
    PyObject *table = NULL;
    StackIdent restore_point;
    int style_nested;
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
        if (Tokenizer_emit_char(self, '{')) {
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
    style_nested = self->nested;
    restore_point = self->topstack->ident;
    table = Tokenizer_parse(self, LC_TABLE_OPEN, 1);
    if (BAD_ROUTE) {
        RESET_ROUTE();
        Py_DECREF(padding);
        Py_DECREF(style);
        while (!Tokenizer_IS_CURRENT_STACK(self, restore_point)) {
            Tokenizer_memoize_bad_route(self);
            Tokenizer_delete_top_of_stack(self);
        }
        self->head = reset;
        if (Tokenizer_emit_char(self, '{')) {
            return -1;
        }
        return 0;
    }
    if (!table) {
        Py_DECREF(padding);
        Py_DECREF(style);
        return -1;
    }

    self->nested = Py_MAX(self->nested, style_nested); // Both go into one stack
    if (Tokenizer_emit_table_tag(
            self, "{|", "table", style, padding, NULL, table, "|}")) {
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
    PyObject *padding, *style, *row;
    int style_nested;
    self->head += 2;

    if (!Tokenizer_CAN_RECURSE(self)) {
        if (Tokenizer_emit_text(self, "|-")) {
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
    style_nested = self->nested;
    row = Tokenizer_parse(self, LC_TABLE_OPEN | LC_TABLE_ROW_OPEN, 1);
    if (!row) {
        Py_DECREF(padding);
        Py_DECREF(style);
        return -1;
    }

    self->nested = Py_MAX(self->nested, style_nested); // Both go into one stack
    if (Tokenizer_emit_table_tag(self, "|-", "tr", style, padding, NULL, row, "")) {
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
                            const char *markup,
                            const char *tag,
                            uint64_t line_context)
{
    uint64_t old_context = self->topstack->context;
    uint64_t cell_context;
    Py_ssize_t reset;
    PyObject *padding, *cell, *style = NULL;
    const char *close_open_markup = NULL;
    int style_nested;

    self->head += strlen(markup);
    reset = self->head;

    if (!Tokenizer_CAN_RECURSE(self)) {
        if (Tokenizer_emit_text(self, markup)) {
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
        Py_DECREF(cell);
        self->head = reset;
        cell_context = LC_TABLE_OPEN | LC_TABLE_CELL_OPEN | line_context;
        if (Tokenizer_check_route(self, cell_context) < 0 ||
            Tokenizer_push(self, cell_context)) {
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
        style_nested = self->nested;
        cell = Tokenizer_parse(self, cell_context, 1);
        if (!cell) {
            Py_DECREF(padding);
            Py_DECREF(style);
            return -1;
        }
        self->nested = Py_MAX(self->nested, style_nested); // Both go into one stack
        cell_context = self->topstack->context;
        self->topstack->context = old_context;
    } else {
        padding = PyUnicode_FromString("");
        if (!padding) {
            Py_DECREF(cell);
            return -1;
        }
    }

    if (style) {
        close_open_markup = "|";
    }
    if (Tokenizer_emit_table_tag(
            self, markup, tag, style, padding, close_open_markup, cell, "")) {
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
static PyObject *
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
static PyObject *
Tokenizer_handle_table_row_end(Tokenizer *self)
{
    return Tokenizer_pop(self);
}

/*
    Return the stack in order to handle the table end.
*/
static PyObject *
Tokenizer_handle_table_end(Tokenizer *self)
{
    self->head += 2;
    return Tokenizer_pop(self);
}

/*
    Handle the end of the stream of wikitext.
*/
static PyObject *
Tokenizer_handle_end(Tokenizer *self, uint64_t context)
{

    if (context & AGG_FAIL) {
        if (context & LC_TABLE_CELL_OPEN) {
            Tokenizer_delete_top_of_stack(self);
            context = self->topstack->context;
        }
        if (context & AGG_DOUBLE) {
            Tokenizer_delete_top_of_stack(self);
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
    Py_UCS4 next;

    if (context & LC_FAIL_NEXT) {
        return -1;
    }
    if (context & LC_WIKILINK_TITLE) {
        if (data == ']' || data == '{' ||
            (data == '<' && Tokenizer_read(self, 1) == '!')) {
            self->topstack->context |= LC_FAIL_NEXT;
        } else if (data == '\n' || data == '[' || data == '}') {
            return -1;
        } else if (data == '#') {
            // The name of the page ends here, so < and > can be text after this. But in
            // an attribute of a tag, the next > ends the tag
            if (!(context & LC_TAG_ATTR)) {
                self->topstack->context |= LC_HAS_TEXT;
            }
        } else if ((data == '<' || data == '>') && !(context & LC_HAS_TEXT)) {
            return -1;
        } else if (data == '<') {
            // Do not take a tag for text. Its name starts with a letter
            next = Tokenizer_read(self, 1);
            if (next == '/' || (next < 128 && Py_ISALPHA(next))) {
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
    Parse the wikicode string, using context for when to stop. If push is true,
    we will push a new context, otherwise we won't and context will be ignored.
*/
PyObject *
Tokenizer_parse(Tokenizer *self, uint64_t context, int push)
{
    uint64_t this_context;
    Py_UCS4 this, next, next_next, last;
    PyObject *temp;
    int closed;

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
            Py_UCS4 data = self->head >= self->text.length ? '\0' : this;
            if (Tokenizer_verify_safe(self, this_context, data) < 0) {
                if (this_context & AGG_DOUBLE) {
                    Tokenizer_delete_top_of_stack(self);
                }
                return Tokenizer_fail_route(self);
            }
        }
        if (self->head >= self->text.length) {
            return Tokenizer_handle_end(self, this_context);
        }
        if (!is_marker(this)) {
            if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
            self->head++;
            continue;
        }
        if (PyErr_CheckSignals()) {
            return NULL;
        }
        next = Tokenizer_read(self, 1);
        last = Tokenizer_read_backwards(self, 1);
        if (this == next && next == '{') {
            if (Tokenizer_CAN_RECURSE(self)) {
                if (Tokenizer_parse_template_or_argument(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
        } else if (this == '|' && this_context & LC_TEMPLATE) {
            if (Tokenizer_handle_template_param(self)) {
                return NULL;
            }
        } else if (this == '=' && this_context & LC_TEMPLATE_PARAM_KEY) {
            if (!(self->global & GL_HEADING) && (self->head == 0 || last == '\n') &&
                next == '=') {
                if (Tokenizer_parse_heading(self)) {
                    return NULL;
                }
            } else if (Tokenizer_handle_template_param_value(self)) {
                return NULL;
            }
        } else if (this == next && next == '}' && self->topstack->open_braces) {
            if (Tokenizer_emit_text(self, "}}")) {
                return NULL;
            }
            self->head++;
            self->topstack->context &= ~LC_FAIL_ON_RBRACE;
            self->topstack->open_braces--;
        } else if (this == next && next == '}' && this_context & LC_TEMPLATE) {
            if (this_context & LC_WIKILINK) {
                return Tokenizer_fail_route(self);
            }
            return Tokenizer_handle_template_end(self);
        } else if (this == '|' && this_context & LC_ARGUMENT_NAME) {
            if (Tokenizer_handle_argument_separator(self)) {
                return NULL;
            }
        } else if (this == next && next == '}' && this_context & LC_ARGUMENT) {
            if (Tokenizer_read(self, 2) == '}') {
                return Tokenizer_handle_argument_end(self);
            }
            if (Tokenizer_emit_char(self, this)) {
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
            } else if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
        } else if (this == '|' && this_context & LC_WIKILINK_TITLE) {
            if (Tokenizer_handle_wikilink_separator(self)) {
                return NULL;
            }
        } else if (this == next && next == ']' && this_context & LC_WIKILINK &&
                   !self->topstack->open_braces) {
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
                   (self->topstack->single_tag || !(this_context & LC_TEMPLATE))) {
            if (Tokenizer_is_line_start(self)) {
                if (Tokenizer_parse_heading(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
        } else if (this == '=' && this_context & LC_HEADING) {
            return (PyObject *) Tokenizer_handle_heading_end(self);
        } else if (this == '\n' && this_context & (LC_HEADING | LC_STYLE)) {
            return Tokenizer_fail_route(self);
        } else if (this_context & LC_STYLE && Tokenizer_is_end_around_style(self)) {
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
            } else if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
        } else if (this == '<' && next == '/' && self->head + 2 < self->text.length) {
            closed = Tokenizer_close_single_tag(self);
            if (closed < 0) {
                return NULL;
            }
            if (!closed && (this_context & LC_TAG_BODY
                                ? Tokenizer_handle_tag_open_close(self)
                                : Tokenizer_handle_invalid_tag_start(self))) {
                return NULL;
            }
        } else if (this == '<' && !(this_context & LC_TAG_CLOSE) &&
                   (next >= 128 || Py_ISALPHA(next))) {
            if (Tokenizer_CAN_RECURSE(self)) {
                if (Tokenizer_parse_tag(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
        } else if (this == '>' && this_context & LC_TAG_CLOSE) {
            return Tokenizer_handle_tag_close_close(self);
        } else if (this == next && next == '\'' && !self->skip_style_tags) {
            temp = Tokenizer_parse_style(self);
            if (temp != Py_None) {
                return temp;
            }
        } else if ((this == '#' || this == '*' || this == ';' || this == ':') &&
                   Tokenizer_is_line_start(self)) {
            if (Tokenizer_handle_list(self)) {
                return NULL;
            }
        } else if (this == '-' && this == next && this == Tokenizer_read(self, 2) &&
                   this == Tokenizer_read(self, 3) && Tokenizer_is_line_start(self)) {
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
        else if (this == '{' && next == '|' &&
                 Tokenizer_get_line_position(self) >= COLONS_BEFORE) {
            if (Tokenizer_CAN_RECURSE(self)) {
                if (Tokenizer_parse_table(self)) {
                    return NULL;
                }
            } else if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
        } else if (this_context & LC_TABLE_OPEN) {
            if (this == '|' && next == '|' && this_context & LC_TABLE_TD_LINE) {
                if (this_context & LC_TABLE_CELL_OPEN) {
                    return Tokenizer_handle_table_cell_end(self, 0);
                } else if (Tokenizer_handle_table_cell(
                               self, "||", "td", LC_TABLE_TD_LINE)) {
                    return NULL;
                }
            } else if (this == '|' && next == '|' && this_context & LC_TABLE_TH_LINE) {
                if (this_context & LC_TABLE_CELL_OPEN) {
                    return Tokenizer_handle_table_cell_end(self, 0);
                } else if (Tokenizer_handle_table_cell(
                               self, "||", "th", LC_TABLE_TH_LINE)) {
                    return NULL;
                }
            } else if (this == '!' && next == '!' && this_context & LC_TABLE_TH_LINE) {
                if (this_context & LC_TABLE_CELL_OPEN) {
                    return Tokenizer_handle_table_cell_end(self, 0);
                } else if (Tokenizer_handle_table_cell(
                               self, "!!", "th", LC_TABLE_TH_LINE)) {
                    return NULL;
                }
            } else if (this == '|' && this_context & LC_TABLE_CELL_STYLE) {
                return Tokenizer_handle_table_cell_end(self, 1);
            }
            // On newline, clear out cell line contexts
            else if (this == '\n' && this_context & LC_TABLE_CELL_LINE_CONTEXTS) {
                self->topstack->context &= ~LC_TABLE_CELL_LINE_CONTEXTS;
                if (Tokenizer_emit_char(self, this)) {
                    return NULL;
                }
            } else if ((this == '|' || this == '!') &&
                       Tokenizer_get_line_position(self) >= SPACES_BEFORE) {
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
                    } else if (Tokenizer_handle_table_cell(
                                   self, "|", "td", LC_TABLE_TD_LINE)) {
                        return NULL;
                    }
                } else {
                    if (this_context & LC_TABLE_CELL_OPEN) {
                        return Tokenizer_handle_table_cell_end(self, 0);
                    } else if (Tokenizer_handle_table_cell(
                                   self, "!", "th", LC_TABLE_TH_LINE)) {
                        return NULL;
                    }
                }
            } else if (Tokenizer_emit_char(self, this)) {
                return NULL;
            }
            // Raise BadRoute to table start
            if (BAD_ROUTE) {
                return NULL;
            }
        } else if (Tokenizer_emit_char(self, this)) {
            return NULL;
        }
        self->head++;
    }
}
