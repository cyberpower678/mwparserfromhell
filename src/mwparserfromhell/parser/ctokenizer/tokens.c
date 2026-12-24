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

#include "tokens.h"

/* Names of the values stored in token objects */

#define FOR_EACH_FIELD(X)                                                              \
    X(brackets)                                                                        \
    X(char)                                                                            \
    X(implicit)                                                                        \
    X(invalid)                                                                         \
    X(level)                                                                           \
    X(pad_after_eq)                                                                    \
    X(pad_before_eq)                                                                   \
    X(pad_first)                                                                       \
    X(padding)                                                                         \
    X(suppress_space)                                                                  \
    X(text)                                                                            \
    X(wiki_markup)

/* Globals */

static const char *const token_names[] = {
#define TOKEN_NAME(name) #name,
    FOR_EACH_TOKEN(TOKEN_NAME)
#undef TOKEN_NAME
};

static PyObject *token_types[NUM_TOKEN_KINDS];

#define DEFINE_FIELD(name) static PyObject *field_##name;
FOR_EACH_FIELD(DEFINE_FIELD)
#undef DEFINE_FIELD

#define DEFINE_STRING(name, value) PyObject *str_##name;
FOR_EACH_STRING(DEFINE_STRING)
#undef DEFINE_STRING

/*
    Load the token classes, and create the strings that are used with them.
*/
int
load_tokens(void)
{
    PyObject *module = PyImport_ImportModule("mwparserfromhell.parser.tokens");

    if (!module) {
        return -1;
    }
#define LOAD_TYPE(name)                                                                \
    if (!(token_types[name] = PyObject_GetAttrString(module, #name))) {                \
        Py_DECREF(module);                                                             \
        return -1;                                                                     \
    }
    FOR_EACH_TOKEN(LOAD_TYPE)
#undef LOAD_TYPE
    Py_DECREF(module);

#define LOAD_FIELD(name)                                                               \
    if (!(field_##name = PyUnicode_InternFromString(#name))) {                         \
        return -1;                                                                     \
    }
    FOR_EACH_FIELD(LOAD_FIELD)
#undef LOAD_FIELD

#define LOAD_STRING(name, value)                                                       \
    if (!(str_##name = PyUnicode_InternFromString(value))) {                           \
        return -1;                                                                     \
    }
    FOR_EACH_STRING(LOAD_STRING)
#undef LOAD_STRING
    return 0;
}

/*
    Return the name of a kind of token.
*/
const char *
get_token_name(TokenKind kind)
{
    return token_names[kind];
}

/*
    Store a value in a token object, unless it is NULL.
*/
static int
set_field(PyObject *object, PyObject *name, PyObject *value)
{
    return value ? PyDict_SetItem(object, name, value) : 0;
}

/*
    Store a value in a token object. Steals the reference to it. The value may be NULL
    if creating it failed.
*/
static int
set_new_field(PyObject *object, PyObject *name, PyObject *value)
{
    int retval;

    if (!value) {
        return -1;
    }
    retval = PyDict_SetItem(object, name, value);
    Py_DECREF(value);
    return retval;
}

/*
    Store the values of a token in an object.
*/
static int
set_fields(PyObject *object, const Token *token, const TokenizerInput *text)
{
    PyObject *flag = token->number ? Py_True : NULL;
    Textbuffer slice;

    switch (token->kind) {
    case Text:
        if (token->number) {
            return set_field(object, field_text, token->as.string);
        }
        slice = (Textbuffer){token->as.text.start, token->as.text.length};
        return set_new_field(object, field_text, Textbuffer_render(&slice, text));
    case ExternalLinkOpen:
        return set_field(object, field_brackets, flag ? Py_True : Py_False);
    case ExternalLinkSeparator:
        return set_field(object, field_suppress_space, flag);
    case HTMLEntityHex:
    case TagAttrQuote:
        return set_new_field(object, field_char, PyUnicode_FromOrdinal(token->number));
    case HeadingStart:
        return set_new_field(object, field_level, PyLong_FromLong(token->number));
    case TagAttrStart:
        return set_field(object, field_pad_first, token->as.pad.first) ||
               set_field(object, field_pad_before_eq, token->as.pad.before_eq) ||
               set_field(object, field_pad_after_eq, token->as.pad.after_eq);
    case TagOpenOpen:
        return set_field(object, field_wiki_markup, token->as.tag.wiki_markup) ||
               set_field(object, field_invalid, flag);
    case TagCloseOpen:
    case TagCloseSelfclose:
    case TagOpenClose:
        return set_field(object, field_wiki_markup, token->as.tag.wiki_markup) ||
               set_field(object, field_padding, token->as.tag.padding) ||
               set_field(object, field_implicit, flag);
    default:
        return 0;
    }
}

/*
    Return a new object of a token class with the values of a token.
*/
PyObject *
Token_to_object(const Token *token, const TokenizerInput *text)
{
    PyTypeObject *type = (PyTypeObject *) token_types[token->kind];
    // The classes are subclasses of dict, and calling one would only do this too
    PyObject *object = type->tp_new(type, NOARGS, NULL);

    if (object && set_fields(object, token, text)) {
        Py_CLEAR(object);
    }
    return object;
}

/*
    Release the objects owned by a token.
*/
void
Token_clear(Token *token)
{
    switch (token->kind) {
    case Text:
        if (token->number) {
            Py_CLEAR(token->as.string);
        }
        break;
    case TagAttrStart:
        Py_CLEAR(token->as.pad.first);
        Py_CLEAR(token->as.pad.before_eq);
        Py_CLEAR(token->as.pad.after_eq);
        break;
    case TagOpenOpen:
    case TagCloseOpen:
    case TagCloseSelfclose:
    case TagOpenClose:
        Py_CLEAR(token->as.tag.wiki_markup);
        Py_CLEAR(token->as.tag.padding);
        break;
    default:
        break;
    }
}
