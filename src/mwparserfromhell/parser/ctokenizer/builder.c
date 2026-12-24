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

#include "builder.h"
#include "tokens.h"

/*
    A C version of the Builder class in builder.py, which stays the reference for what
    is done here.

    The nodes are instances of the same Python classes. Rather than calling a class, the
    functions below allocate the object and set the private attributes its __init__()
    would set, in the same order. Tokens need none of the parsing or checking that
    __init__() does for other values.
*/

/* Globals */

#define DEFINE_NODE(name) PyTypeObject *name##Type;
FOR_EACH_NODE(DEFINE_NODE)
#undef DEFINE_NODE

#define DEFINE_NAME(name) PyObject *str_##name;
FOR_EACH_NAME(DEFINE_NAME)
#undef DEFINE_NAME

PyTypeObject *AttributeType, *ParameterType, *SmartListType, *WikicodeType;

static PyObject *str_x;

/* Structs */

typedef struct {
    const Token *head;          /* the next token */
    const Token *end;           /* the end of the tokens */
    const TokenizerInput *text; /* what the positions in the tokens refer to */
} Builder;

typedef struct {
    PyObject *name;
    PyObject *value; /* a new reference, or NULL if making it failed */
} Field;

static PyObject *build_node(Builder *, const Token *);

/* Helpers */

/*
    Create an object with the given attributes without calling its class. This always
    takes over the references to the values, and returns NULL if one of them is NULL.
*/
static PyObject *
new_object(PyTypeObject *type, const Field *fields, size_t count)
{
    PyObject *obj = NULL;
    size_t i;

    for (i = 0; i < count && fields[i].value; i++)
        ;
    if (i == count) {
        /* This is object.__new__(). Before Python 3.13, tp_alloc() alone makes no room
           for attributes, and each object would get a dictionary of its own. */
        obj = PyBaseObject_Type.tp_new(type, NOARGS, NULL);
    }
    for (i = 0; i < count; i++) {
        if (obj && type->tp_setattro(obj, fields[i].name, fields[i].value)) {
            Py_CLEAR(obj);
        }
        Py_XDECREF(fields[i].value);
    }
    return obj;
}

#define NEW_OBJECT(type, fields)                                                       \
    new_object(type, fields, sizeof(fields) / sizeof((fields)[0]))

static PyObject *
new_nodes(void)
{
    Field fields[] = {{str__children, PyDict_New()}};
    return NEW_OBJECT(SmartListType, fields);
}

static PyObject *
new_code(PyObject *nodes)
{
    Field fields[] = {{str__nodes, nodes}};
    return NEW_OBJECT(WikicodeType, fields);
}

static PyObject *
new_text(PyObject *value)
{
    Field fields[] = {{str__value, value}};
    return NEW_OBJECT(TextType, fields);
}

/*
    Append to a list, taking over the reference to the item, which may be NULL.
*/
static int
append_new(PyObject *list, PyObject *item)
{
    int result = item ? PyList_Append(list, item) : -1;

    Py_XDECREF(item);
    return result;
}

/*
    Return a new reference to a text if it is set and not empty, else to another value.
*/
static PyObject *
text_or(PyObject *text, PyObject *other)
{
    return Py_NewRef(text && PyUnicode_GET_LENGTH(text) > 0 ? text : other);
}

/*
    Return the string of a Text token.
*/
static PyObject *
get_text(const Builder *self, const Token *token)
{
    Textbuffer slice = {token->as.text.start, token->as.text.length};

    return token->number ? Py_NewRef(token->as.string)
                         : Textbuffer_render(&slice, self->text);
}

/*
    Return the next token and move past it, or NULL if there are none left.
*/
static const Token *
next_token(Builder *self)
{
    return self->head < self->end ? self->head++ : NULL;
}

/*
    Return whether a token is of the given kind. The token may be NULL.
*/
static int
is_kind(const Token *token, TokenKind kind)
{
    return token && token->kind == kind;
}

/*
    Check that a token is of the type that has to come next, and set an error if not.
*/
static int
expect(const Token *token, TokenKind kind)
{
    if (is_kind(token, kind)) {
        return 1;
    }
    if (!PyErr_Occurred()) {
        PyErr_Format(ParserError,
                     "_handle_token() got unexpected %s",
                     token ? get_token_name(token->kind) : "end of tokens");
    }
    return 0;
}

/*
    Build nodes up to the next token that does not start a node, such as a separator or
    a closing token. Move past that token and store it in *stop. At the end of all
    tokens or after an error, *stop is NULL.
*/
static PyObject *
build_code(Builder *self, const Token **stop)
{
    PyObject *nodes = new_nodes(), *node, *code;
    const Token *token;

    *stop = NULL;
    while (nodes && (token = next_token(self))) {
        node = build_node(self, token);
        if (!node && !PyErr_Occurred()) {
            *stop = token;
            break;
        }
        if (append_new(nodes, node)) {
            Py_CLEAR(nodes);
        }
    }
    code = new_code(nodes);
    if (!code) {
        *stop = NULL;
    }
    return code;
}

/* Nodes */

/*
    Build the name that a parameter has if it is only known by its number.
*/
static PyObject *
build_number(Py_ssize_t number)
{
    PyObject *value = PyLong_FromSsize_t(number), *nodes = value ? new_nodes() : NULL;

    if (nodes && append_new(nodes, new_text(PyObject_Str(value)))) {
        Py_CLEAR(nodes);
    }
    Py_XDECREF(value);
    return new_code(nodes);
}

static PyObject *
build_parameter(Builder *self, Py_ssize_t *number, const Token **stop)
{
    PyObject *name, *value = build_code(self, stop);
    int showkey = is_kind(*stop, TemplateParamEquals);

    if (!value) {
        return NULL;
    }
    if (showkey) {
        name = value;
        value = build_code(self, stop);
    } else {
        name = build_number((*number)++);
    }
    Field fields[] = {
        {str__name, name},
        {str__value, value},
        {str__showkey, PyBool_FromLong(showkey)},
    };
    return NEW_OBJECT(ParameterType, fields);
}

static PyObject *
build_template(Builder *self)
{
    const Token *stop;
    PyObject *name = build_code(self, &stop), *params = name ? PyList_New(0) : NULL;
    Py_ssize_t number = 1;

    if (!params) {
        goto error;
    }
    while (is_kind(stop, TemplateParamSeparator)) {
        if (append_new(params, build_parameter(self, &number, &stop))) {
            goto error;
        }
    }
    if (!expect(stop, TemplateClose)) {
        goto error;
    }
    Field fields[] = {{str__name, name}, {str__params, params}};
    return NEW_OBJECT(TemplateType, fields);

error:
    Py_XDECREF(name);
    Py_XDECREF(params);
    return NULL;
}

/*
    Build an argument or a wikilink, which have one part, or two with a separator.
*/
static PyObject *
build_pair(Builder *self,
           TokenKind separator,
           TokenKind close,
           PyTypeObject *type,
           PyObject *first_name,
           PyObject *second_name)
{
    const Token *stop;
    PyObject *first = build_code(self, &stop);
    PyObject *second =
        is_kind(stop, separator) ? build_code(self, &stop) : Py_NewRef(Py_None);

    if (!expect(stop, close)) {
        Py_XDECREF(first);
        Py_XDECREF(second);
        return NULL;
    }
    Field fields[] = {{first_name, first}, {second_name, second}};
    return NEW_OBJECT(type, fields);
}

static PyObject *
build_external_link(Builder *self, const Token *open)
{
    const Token *stop;
    PyObject *url = build_code(self, &stop), *title = Py_NewRef(Py_None);
    int suppress_space = 0;

    if (is_kind(stop, ExternalLinkSeparator)) {
        suppress_space = stop->number;
        Py_SETREF(title, build_code(self, &stop));
    }
    if (!expect(stop, ExternalLinkClose)) {
        Py_XDECREF(url);
        Py_XDECREF(title);
        return NULL;
    }
    Field fields[] = {
        {str__url, url},
        {str__title, title},
        {str__brackets, PyBool_FromLong(open->number)},
        {str_suppress_space, PyBool_FromLong(suppress_space)},
    };
    return NEW_OBJECT(ExternalLinkType, fields);
}

static PyObject *
build_entity(Builder *self)
{
    const Token *token = next_token(self), *hex = NULL;
    int named = !is_kind(token, HTMLEntityNumeric);
    PyObject *value;

    if (!named) {
        token = next_token(self);
        if (is_kind(token, HTMLEntityHex)) {
            hex = token;
            token = next_token(self);
        }
    }
    if (!expect(token, Text) || !expect(next_token(self), HTMLEntityEnd)) {
        return NULL;
    }
    value = get_text(self, token);
    if (!value) {
        return NULL;
    }
    Field fields[] = {
        {str__value, value},
        {str__named, PyBool_FromLong(named)},
        {str__hexadecimal, PyBool_FromLong(hex != NULL)},
        {str__hex_char, hex ? PyUnicode_FromOrdinal(hex->number) : Py_NewRef(str_x)},
    };
    return NEW_OBJECT(HTMLEntityType, fields);
}

static PyObject *
build_heading(Builder *self, const Token *start)
{
    const Token *stop;
    PyObject *title = build_code(self, &stop);

    if (!expect(stop, HeadingEnd)) {
        Py_XDECREF(title);
        return NULL;
    }
    Field fields[] = {{str__title, title},
                      {str__level, PyLong_FromLong(start->number)}};
    return NEW_OBJECT(HeadingType, fields);
}

static PyObject *
build_comment(Builder *self)
{
    const Token *token = next_token(self), *text = NULL;

    if (is_kind(token, Text)) {
        text = token;
        token = next_token(self);
    }
    if (!expect(token, CommentEnd)) {
        return NULL;
    }
    Field fields[] = {
        {str__contents, text ? get_text(self, text) : Py_NewRef(str_empty)},
    };
    return NEW_OBJECT(CommentType, fields);
}

/*
    Return whether there is whitespace in any text between two tokens.
*/
static int
has_whitespace(const Builder *self, const Token *token, const Token *end)
{
    const TokenizerInput *text = self->text;
    Py_ssize_t i;

    for (; token < end; token++) {
        if (token->kind != Text || token->number) {
            continue;
        }
        for (i = 0; i < token->as.text.length; i++) {
            if (Py_UNICODE_ISSPACE(
                    PyUnicode_READ(text->kind, text->data, token->as.text.start + i))) {
                return 1;
            }
        }
    }
    return 0;
}

/*
    Build an attribute from the token at its start. It has no closing token, so *stop is
    the start of the next attribute, or the end of the opening tag.
*/
static PyObject *
build_attribute(Builder *self, const Token *start, const Token **stop)
{
    PyObject *name = build_code(self, stop), *value = Py_NewRef(Py_None);
    PyObject *quotes = Py_NewRef(Py_None);

    if (is_kind(*stop, TagAttrEquals)) {
        const Token *first = next_token(self);

        if (is_kind(first, TagAttrQuote)) {
            Py_SETREF(quotes, PyUnicode_FromOrdinal(first->number));
        } else if (first) {
            self->head--;
        }
        Py_SETREF(value, quotes ? build_code(self, stop) : NULL);
        if (value && quotes == Py_None && has_whitespace(self, first, self->head)) {
            /* This may need quotes, which the class checks. */
            PyObject *attribute = PyObject_CallFunction((PyObject *) AttributeType,
                                                        "OOOOOO",
                                                        name,
                                                        value,
                                                        quotes,
                                                        start->as.pad.first,
                                                        start->as.pad.before_eq,
                                                        start->as.pad.after_eq);

            Py_DECREF(name);
            Py_DECREF(value);
            Py_DECREF(quotes);
            return attribute;
        }
    }
    Field fields[] = {
        {str__name, name},
        {str__quotes, quotes},
        {str__value, value},
        {str__pad_first, Py_NewRef(start->as.pad.first)},
        {str__pad_before_eq, Py_NewRef(start->as.pad.before_eq)},
        {str__pad_after_eq, Py_NewRef(start->as.pad.after_eq)},
    };
    return NEW_OBJECT(AttributeType, fields);
}

static PyObject *
build_tag(Builder *self, const Token *open)
{
    const Token *stop, *open_end;
    PyObject *tag = build_code(self, &stop), *attributes = tag ? PyList_New(0) : NULL;
    PyObject *contents = NULL, *closing_tag = NULL;
    PyObject *closing_markup = open->as.tag.wiki_markup;
    int self_closing;

    if (!attributes) {
        goto error;
    }
    while (is_kind(stop, TagAttrStart)) {
        if (append_new(attributes, build_attribute(self, stop, &stop))) {
            goto error;
        }
    }
    open_end = stop;
    self_closing = is_kind(stop, TagCloseSelfclose);
    if (self_closing) {
        contents = new_code(new_nodes());
        closing_tag = Py_XNewRef(tag);
    } else {
        if (!expect(stop, TagCloseOpen)) {
            goto error;
        }
        contents = build_code(self, &stop);
        if (!expect(stop, TagOpenClose)) {
            goto error;
        }
        if (stop->as.tag.wiki_markup) {
            closing_markup = stop->as.tag.wiki_markup;
        }
        closing_tag = build_code(self, &stop);
        if (!expect(stop, TagCloseClose)) {
            goto error;
        }
    }
    Field fields[] = {
        {str__tag, tag},
        {str__closing_tag, closing_tag},
        {str__contents, contents},
        {str__attrs, attributes},
        {str__closing_wiki_markup, text_or(closing_markup, Py_None)},
        {str__wiki_markup, text_or(open->as.tag.wiki_markup, Py_None)},
        {str__self_closing, PyBool_FromLong(self_closing)},
        {str__invalid, PyBool_FromLong(open->number)},
        {str__implicit, PyBool_FromLong(self_closing && open_end->number)},
        {str__padding, text_or(open_end->as.tag.padding, str_empty)},
        {str__wiki_style_separator, text_or(open_end->as.tag.wiki_markup, Py_None)},
    };
    return NEW_OBJECT(TagType, fields);

error:
    Py_XDECREF(tag);
    Py_XDECREF(attributes);
    Py_XDECREF(contents);
    Py_XDECREF(closing_tag);
    return NULL;
}

/*
    Build the node that a token starts. If the token does not start one, return NULL
    without setting an error.
*/
static PyObject *
build_nested(Builder *self, const Token *token)
{
    switch (token->kind) {
    case TemplateOpen:
        return build_template(self);
    case ArgumentOpen:
        return build_pair(self,
                          ArgumentSeparator,
                          ArgumentClose,
                          ArgumentType,
                          str__name,
                          str__default);
    case WikilinkOpen:
        return build_pair(self,
                          WikilinkSeparator,
                          WikilinkClose,
                          WikilinkType,
                          str__title,
                          str__text);
    case ExternalLinkOpen:
        return build_external_link(self, token);
    case HTMLEntityStart:
        return build_entity(self);
    case HeadingStart:
        return build_heading(self, token);
    case CommentStart:
        return build_comment(self);
    case TagOpenOpen:
        return build_tag(self, token);
    default:
        return NULL;
    }
}

static PyObject *
build_node(Builder *self, const Token *token)
{
    PyObject *node;

    if (token->kind == Text) {
        return new_text(get_text(self, token));
    }
    if (Py_EnterRecursiveCall(" while building wikicode")) {
        return NULL;
    }
    node = build_nested(self, token);
    Py_LeaveRecursiveCall();
    return node;
}

/*
    Build a Wikicode object from a list of tokens and return it.
*/
PyObject *
build_wikicode(const Stack *stack, const TokenizerInput *text)
{
    Builder self = {stack->tokens, stack->tokens + stack->size, text};
    const Token *stop;
    PyObject *code = build_code(&self, &stop);

    if (stop) {
        /* Only a token that starts a node may be here. */
        expect(stop, Text);
        Py_CLEAR(code);
    }
    return code;
}

/* Module initialization */

static int
load(const char *module_name, const char *name, PyTypeObject **target)
{
    PyObject *module = PyImport_ImportModule(module_name), *value;

    if (!module) {
        return -1;
    }
    value = PyObject_GetAttrString(module, name);
    Py_DECREF(module);
    if (!value) {
        return -1;
    }
    *target = (PyTypeObject *) value;
    return 0;
}

static int
load_name(const char *name, PyObject **target)
{
    *target = PyUnicode_InternFromString(name);
    return *target ? 0 : -1;
}

/*
    Load the classes and names used here and in render.c.
*/
int
load_builder(void)
{
#define LOAD_NODE(name)                                                                \
    if (load("mwparserfromhell.nodes", #name, &name##Type)) {                          \
        return -1;                                                                     \
    }
    FOR_EACH_NODE(LOAD_NODE)
#undef LOAD_NODE

#define LOAD_NAME(name)                                                                \
    if (load_name(#name, &str_##name)) {                                               \
        return -1;                                                                     \
    }
    FOR_EACH_NAME(LOAD_NAME)
#undef LOAD_NAME

    return load("mwparserfromhell.nodes.extras", "Attribute", &AttributeType) ||
           load("mwparserfromhell.nodes.extras", "Parameter", &ParameterType) ||
           load("mwparserfromhell.smart_list", "SmartList", &SmartListType) ||
           load("mwparserfromhell.wikicode", "Wikicode", &WikicodeType) ||
           load_name("x", &str_x) || load_literals();
}
