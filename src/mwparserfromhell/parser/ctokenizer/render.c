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

/*
    Turning a tree back into text.

    Every node class has a __str__() in Python, which stays the reference for what is
    written here. It joins the text of its children, whose __str__() has already joined
    the text of theirs, so text deep in a page is copied once per level. Here, the
    pieces of the whole tree go into one list, which is joined once.
*/

static PyObject *open_tag, *open_closing_tag, *close_tag, *close_single_tag, *equals,
    *pipe_char, *space, *open_template, *close_template, *open_argument,
    *close_argument, *open_wikilink, *close_wikilink, *open_link, *close_link,
    *open_comment, *close_comment, *headings[7];

typedef struct {
    PyObject *pieces; /* a list of strings */
    int depth;        /* how many objects are being rendered, one inside the other */
} Output;

static int render_any(Output *, PyObject *);

static int
add_piece(Output *out, PyObject *piece)
{
    return PyList_Append(out->pieces, piece);
}

/*
    Render one attribute of an object, leaving out None.
*/
static int
render_field(Output *out, PyObject *obj, PyObject *name)
{
    PyObject *value = PyObject_GetAttr(obj, name);
    int result;

    if (!value) {
        return -1;
    }
    if (value == Py_None || value == str_empty) {
        result = 0;
    } else if (PyUnicode_Check(value)) {
        /* As it is, even if a subclass of str has a __str__() that changes it. */
        result = add_piece(out, value);
    } else {
        result = render_any(out, value);
    }
    Py_DECREF(value);
    return result;
}

/*
    Render one attribute after a separator, or nothing at all if it is None.
*/
static int
render_optional(Output *out, PyObject *obj, PyObject *name, PyObject *separator)
{
    PyObject *value = PyObject_GetAttr(obj, name);
    int result = 0;

    if (!value) {
        return -1;
    }
    if (value != Py_None) {
        result = add_piece(out, separator) || render_any(out, value) ? -1 : 0;
    }
    Py_DECREF(value);
    return result;
}

/*
    Render each item of a list, which may change while other code runs.

    Free-threaded builds use a copy, because other threads can change the list at any
    time. Reading it without its lock, as PyList_GetItemRef() does, can crash
    Python 3.14 while another thread inserts an item (CPython issue 129069).
*/
static int
render_items(Output *out, PyObject *items, PyObject *separator)
{
    PyObject *list, *item;
    Py_ssize_t i;
    int result = 0;

    if (PyList_CheckExact(items) || Py_IS_TYPE(items, SmartListType)) {
#ifdef Py_GIL_DISABLED
        list = PyList_GetSlice(items, 0, PY_SSIZE_T_MAX);
#else
        list = Py_NewRef(items);
#endif
    } else {
        /* A ListProxy keeps its items elsewhere. */
        list = PySequence_List(items);
    }
    if (!list) {
        return -1;
    }
    for (i = 0; !result && i < PyList_GET_SIZE(list); i++) {
        item = Py_NewRef(PyList_GET_ITEM(list, i));
        if ((separator && add_piece(out, separator)) || render_any(out, item)) {
            result = -1;
        }
        Py_DECREF(item);
    }
    Py_DECREF(list);
    return result;
}

static int
render_list(Output *out, PyObject *obj, PyObject *name, PyObject *separator)
{
    PyObject *items = PyObject_GetAttr(obj, name);
    int result;

    if (!items) {
        return -1;
    }
    result = render_items(out, items, separator);
    Py_DECREF(items);
    return result;
}

/*
    Return whether an attribute is true, or -1 on error.
*/
static int
is_true(PyObject *obj, PyObject *name)
{
    PyObject *value = PyObject_GetAttr(obj, name);
    int result;

    if (!value) {
        return -1;
    }
    result = PyObject_IsTrue(value);
    Py_DECREF(value);
    return result;
}

static int
render_argument(Output *out, PyObject *obj)
{
    return add_piece(out, open_argument) || render_field(out, obj, str__name) ||
           render_optional(out, obj, str__default, pipe_char) ||
           add_piece(out, close_argument);
}

static int
render_attribute(Output *out, PyObject *obj)
{
    PyObject *value;
    int result = 0;

    if (render_field(out, obj, str__pad_first) || render_field(out, obj, str__name) ||
        render_field(out, obj, str__pad_before_eq)) {
        return -1;
    }
    value = PyObject_GetAttr(obj, str__value);
    if (!value) {
        return -1;
    }
    if (value != Py_None) {
        result = add_piece(out, equals) || render_field(out, obj, str__pad_after_eq) ||
                 render_field(out, obj, str__quotes) || render_any(out, value) ||
                 render_field(out, obj, str__quotes);
    }
    Py_DECREF(value);
    return result;
}

static int
render_comment(Output *out, PyObject *obj)
{
    return add_piece(out, open_comment) || render_field(out, obj, str__contents) ||
           add_piece(out, close_comment);
}

static int
render_external_link(Output *out, PyObject *obj)
{
    PyObject *suppress;
    int brackets = is_true(obj, str__brackets), result;

    if (brackets < 0) {
        return -1;
    }
    if (!brackets) {
        return render_field(out, obj, str__url);
    }
    if (add_piece(out, open_link) || render_field(out, obj, str__url)) {
        return -1;
    }
    suppress = PyObject_GetAttr(obj, str_suppress_space);
    if (!suppress) {
        return -1;
    }
    result =
        render_optional(out, obj, str__title, suppress == Py_True ? str_empty : space);
    Py_DECREF(suppress);
    return result || add_piece(out, close_link);
}

static int
render_heading(Output *out, PyObject *obj)
{
    PyObject *level = PyObject_GetAttr(obj, str__level);
    long count;

    if (!level) {
        return -1;
    }
    count = PyLong_AsLong(level);
    Py_DECREF(level);
    if (count < 0 || count > 6) {
        if (!PyErr_Occurred()) {
            PyErr_SetString(PyExc_ValueError, "invalid heading level");
        }
        return -1;
    }
    return add_piece(out, headings[count]) || render_field(out, obj, str__title) ||
           add_piece(out, headings[count]);
}

static int
render_parameter(Output *out, PyObject *obj)
{
    int showkey = is_true(obj, str__showkey);

    if (showkey < 0) {
        return -1;
    }
    if (showkey && (render_field(out, obj, str__name) || add_piece(out, equals))) {
        return -1;
    }
    return render_field(out, obj, str__value);
}

static int
render_wiki_tag(Output *out, PyObject *obj, int self_closing)
{
    if (render_field(out, obj, str__wiki_markup) ||
        render_list(out, obj, str__attrs, NULL) ||
        render_field(out, obj, str__padding) ||
        render_field(out, obj, str__wiki_style_separator)) {
        return -1;
    }
    if (self_closing) {
        return 0;
    }
    return render_field(out, obj, str__contents) ||
           render_field(out, obj, str__closing_wiki_markup);
}

static int
render_tag(Output *out, PyObject *obj)
{
    int wiki_markup, self_closing, invalid, implicit;

    if ((wiki_markup = is_true(obj, str__wiki_markup)) < 0 ||
        (self_closing = is_true(obj, str__self_closing)) < 0 ||
        (invalid = is_true(obj, str__invalid)) < 0 ||
        (implicit = is_true(obj, str__implicit)) < 0) {
        return -1;
    }
    if (wiki_markup) {
        return render_wiki_tag(out, obj, self_closing);
    }
    if (add_piece(out, invalid ? open_closing_tag : open_tag) ||
        render_field(out, obj, str__tag) || render_list(out, obj, str__attrs, NULL) ||
        render_field(out, obj, str__padding)) {
        return -1;
    }
    if (self_closing) {
        return add_piece(out, implicit ? close_tag : close_single_tag);
    }
    return add_piece(out, close_tag) || render_field(out, obj, str__contents) ||
           add_piece(out, open_closing_tag) ||
           render_field(out, obj, str__closing_tag) || add_piece(out, close_tag);
}

static int
render_template(Output *out, PyObject *obj)
{
    return add_piece(out, open_template) || render_field(out, obj, str__name) ||
           render_list(out, obj, str__params, pipe_char) ||
           add_piece(out, close_template);
}

static int
render_wikilink(Output *out, PyObject *obj)
{
    return add_piece(out, open_wikilink) || render_field(out, obj, str__title) ||
           render_optional(out, obj, str__text, pipe_char) ||
           add_piece(out, close_wikilink);
}

/*
    Render one object of an exact library type; anything else, such as a subclass that
    may have its own __str__(), renders itself.
*/
static int
render_object(Output *out, PyObject *obj)
{
    PyTypeObject *type = Py_TYPE(obj);
    PyObject *text;
    int result;

    if (type == WikicodeType) {
        return render_list(out, obj, str__nodes, NULL);
    }
    if (type == ParameterType) {
        return render_parameter(out, obj);
    }
    if (type == TemplateType) {
        return render_template(out, obj);
    }
    if (type == TagType) {
        return render_tag(out, obj);
    }
    if (type == AttributeType) {
        return render_attribute(out, obj);
    }
    if (type == WikilinkType) {
        return render_wikilink(out, obj);
    }
    if (type == ExternalLinkType) {
        return render_external_link(out, obj);
    }
    if (type == HeadingType) {
        return render_heading(out, obj);
    }
    if (type == CommentType) {
        return render_comment(out, obj);
    }
    if (type == ArgumentType) {
        return render_argument(out, obj);
    }
    text = PyObject_Str(obj);
    if (!text) {
        return -1;
    }
    result = add_piece(out, text);
    Py_DECREF(text);
    return result;
}

static int
render_any(Output *out, PyObject *obj)
{
    int result;

    if (PyUnicode_CheckExact(obj)) {
        return add_piece(out, obj);
    }
    if (Py_IS_TYPE(obj, TextType)) {
        return render_field(out, obj, str__value);
    }
    /* Python's limit for its own calls. Without it, a tree that contains itself would
       fill the memory with pieces, because the limit for calls in C is much higher. */
    if (out->depth >= Py_GetRecursionLimit()) {
        PyErr_SetString(PyExc_RecursionError,
                        "maximum recursion depth exceeded while rendering wikicode");
        return -1;
    }
    if (Py_EnterRecursiveCall(" while rendering wikicode")) {
        return -1;
    }
    out->depth++;
    result = render_object(out, obj);
    out->depth--;
    Py_LeaveRecursiveCall();
    return result ? -1 : 0;
}

/*
    Return the only node's text if the nodes are one Text, which is the case for most
    names and values. Otherwise return NULL without setting an exception.
*/
static PyObject *
get_only_text(PyObject *nodes)
{
    PyObject *node, *text = NULL;

    if (!Py_IS_TYPE(nodes, SmartListType)) {
        return NULL;
    }
    Py_BEGIN_CRITICAL_SECTION(nodes);
    node = PyList_GET_SIZE(nodes) == 1 ? Py_NewRef(PyList_GET_ITEM(nodes, 0)) : NULL;
    Py_END_CRITICAL_SECTION();
    if (node && Py_IS_TYPE(node, TextType)) {
        text = PyObject_GetAttr(node, str__value);
    }
    Py_XDECREF(node);
    if (!text) {
        PyErr_Clear();
    } else if (!PyUnicode_CheckExact(text)) {
        Py_CLEAR(text);
    }
    return text;
}

/*
    Return the text of a Wikicode object.
*/
PyObject *
render(PyObject *self, PyObject *code)
{
    PyObject *nodes, *text;
    Output out = {NULL, 0};

    /* A subclass may have its own idea of what its nodes are. This can also be a new
       Wikicode class, if its module was loaded again. */
    nodes =
        PyObject_GetAttr(code, Py_IS_TYPE(code, WikicodeType) ? str__nodes : str_nodes);
    if (!nodes) {
        return NULL;
    }
    text = get_only_text(nodes);
    if (!text) {
        out.pieces = PyList_New(0);
        if (out.pieces && !render_items(&out, nodes, NULL)) {
            text = PyUnicode_Join(str_empty, out.pieces);
        }
        Py_XDECREF(out.pieces);
    }
    Py_DECREF(nodes);
    return text;
}

/*
    Create the strings between the parts of a node.
*/
int
load_literals(void)
{
    static const struct {
        PyObject **target;
        const char *text;
    } literals[] = {
        {&open_tag, "<"},
        {&open_closing_tag, "</"},
        {&close_tag, ">"},
        {&close_single_tag, "/>"},
        {&equals, "="},
        {&pipe_char, "|"},
        {&space, " "},
        {&open_template, "{{"},
        {&close_template, "}}"},
        {&open_argument, "{{{"},
        {&close_argument, "}}}"},
        {&open_wikilink, "[["},
        {&close_wikilink, "]]"},
        {&open_link, "["},
        {&close_link, "]"},
        {&open_comment, "<!--"},
        {&close_comment, "-->"},
        {&headings[0], ""},
        {&headings[1], "="},
        {&headings[2], "=="},
        {&headings[3], "==="},
        {&headings[4], "===="},
        {&headings[5], "====="},
        {&headings[6], "======"},
    };
    size_t i;

    for (i = 0; i < sizeof(literals) / sizeof(literals[0]); i++) {
        *literals[i].target = PyUnicode_InternFromString(literals[i].text);
        if (!*literals[i].target) {
            return -1;
        }
    }
    return 0;
}
