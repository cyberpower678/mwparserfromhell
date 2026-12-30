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

#include "additions.h"
#include "tokens.h"

/*
    Add an item to a list and return it to have its values set, or return NULL if there
    was an error.
*/
void *
add_item(Array *array, size_t size)
{
    Py_ssize_t capacity;
    void *items;

    if (array->count == array->capacity) {
        capacity = array->capacity ? array->capacity * 2 : 16;
        items = realloc(array->items, capacity * size);
        if (!items) {
            PyErr_NoMemory();
            return NULL;
        }
        array->items = items;
        array->capacity = capacity;
    }
    return (char *) array->items + array->count++ * size;
}

/*
    Add a place before the token at an index, or after so many characters of its text.
    Return its number, or -1 if there was an error. If it is in front of the last one,
    this is that of the last one. The line end after a heading can be the one before the
    next, for example.
*/
Py_ssize_t
add_place(Additions *self, Py_ssize_t index, Py_ssize_t offset)
{
    Py_ssize_t last = self->places.count - 1;
    Place *place = self->places.items;

    if (last >= 0 && (place[last].index > index ||
                      (place[last].index == index && place[last].offset >= offset))) {
        return last;
    }
    place = add_item(&self->places, sizeof(Place));
    if (!place) {
        return -1;
    }
    memset(place, 0, sizeof(Place));
    place->index = index;
    place->offset = offset;
    return last + 1;
}

/*
    Add a token at the place with a number. Nothing can be added at a place after
    something was added at another one. This steals the reference to the token, which is
    NULL if creating it failed.
*/
int
add_token(Additions *self, Py_ssize_t number, PyObject *token)
{
    Place *place = GET_PLACE(self, number);
    PyObject **item = token ? add_item(&self->added, sizeof(PyObject *)) : NULL;

    if (!item) {
        Py_XDECREF(token);
        return -1;
    }
    *item = token;
    if (place->count == 0) {
        place->first = self->added.count - 1;
    }
    place->count++;
    assert(place->first + place->count == self->added.count);
    return 0;
}

/*
    Add the first or the last three tokens of a tag at a place: one with its wiki markup
    and a flag, the name of the tag, and one without any values. The markup and the flag
    can be NULL.
*/
int
add_tag_part(Additions *self,
             Py_ssize_t number,
             PyObject *first,
             PyObject *markup,
             PyObject *flag,
             PyObject *name,
             PyObject *last)
{
    PyObject *token = create_token(first, str_wiki_markup, markup);

    if (token && flag && PyDict_SetItem(token, flag, Py_True)) {
        Py_CLEAR(token);
    }
    return add_token(self, number, token) ||
           add_token(self, number, create_token(Text, str_text, name)) ||
           add_token(self, number, create_token(last, NULL, NULL));
}

/*
    Join the strings of the text before the gap, if there are several. This is done once
    for all of them, because each time takes as long as the whole text is.
*/
static int
join_texts(Additions *self)
{
    PyObject *text;
    int failed;

    if (!self->texts) {
        return 0;
    }
    text = PyUnicode_Join(str_empty, self->texts);
    Py_CLEAR(self->texts);
    if (!text) {
        return -1;
    }
    failed =
        PyDict_SetItem(PyList_GET_ITEM(self->tokens, self->gap - 1), str_text, text);
    Py_DECREF(text);
    return failed;
}

/*
    Write a token to the start of the gap. Text becomes one token with any text before
    it. This steals the reference to the token, which is NULL if creating it failed.
*/
static int
write_token(Additions *self, PyObject *token)
{
    PyObject *before;
    int failed = 0;

    if (!token) {
        return -1;
    }
    if (!self->is_text || !IS_TOKEN(token, Text)) {
        if (join_texts(self)) {
            Py_DECREF(token);
            return -1;
        }
        self->is_text = IS_TOKEN(token, Text);
        return PyList_SetItem(self->tokens, self->gap++, token);
    }
    if (!self->texts) {
        before = get_text(PyList_GET_ITEM(self->tokens, self->gap - 1));
        self->texts = PyList_New(0);
        failed = !self->texts || PyList_Append(self->texts, before);
    }
    failed = failed || PyList_Append(self->texts, get_text(token));
    Py_DECREF(token);
    return failed;
}

/*
    Go on with the tokens before an index, which get to the other side of the gap.
*/
static int
move_gap(Additions *self, Py_ssize_t index)
{
    PyObject **tokens = PySequence_Fast_ITEMS(self->tokens), *token;
    Py_ssize_t gap, next;

    if (self->next < index && self->is_text && IS_TOKEN(tokens[self->next], Text)) {
        // Only the first one can have other text before it
        if (write_token(self, Py_NewRef(tokens[self->next++]))) {
            return -1;
        }
    }
    if (self->next == index) {
        return 0;
    }
    if (join_texts(self)) {
        return -1;
    }
    for (gap = self->gap, next = self->next; next < index; gap++, next++) {
        token = tokens[gap];
        tokens[gap] = tokens[next];
        tokens[next] = token;
    }
    self->gap = gap;
    self->next = next;
    self->is_text = IS_TOKEN(tokens[gap - 1], Text);
    return 0;
}

/*
    Make a gap of some size before an index in the list of tokens. This takes less time
    than a new list, because tokens keep their references when they are moved. The gap
    is always filled with something, so the list can be freed at any time.
*/
static int
make_gap(Additions *self, Py_ssize_t index, Py_ssize_t size)
{
    PyObject *none = PyTuple_Pack(1, Py_None);
    PyObject *gap = none ? PySequence_Repeat(none, size) : NULL;
    int failed = !gap || PyList_SetSlice(self->tokens, index, index, gap);

    Py_XDECREF(none);
    Py_XDECREF(gap);
    self->gap = index;
    self->next = index + size;
    self->is_text =
        index > 0 && IS_TOKEN(PyList_GET_ITEM(self->tokens, index - 1), Text);
    return failed;
}

/*
    Write so many characters of the text after the gap, and leave the rest of it there.
*/
static int
split_text(Additions *self, Py_ssize_t length)
{
    PyObject *token = PyList_GET_ITEM(self->tokens, self->next);
    PyObject *text = get_text(token);
    PyObject *start = PyUnicode_Substring(text, 0, length);
    PyObject *rest =
        start ? PyUnicode_Substring(text, length, PyUnicode_GET_LENGTH(text)) : NULL;
    int failed = !rest || PyDict_SetItem(token, str_text, rest) ||
                 write_token(self, create_token(Text, str_text, start));

    Py_XDECREF(start);
    Py_XDECREF(rest);
    return failed;
}

/*
    Write what was added at a place, and go on after it.
*/
static int
write_place(Additions *self, const Place *place)
{
    PyObject **added = self->added.items, *token;
    Py_ssize_t i;

    for (i = place->first; i < place->first + place->count; i++) {
        token = added[i];
        added[i] = NULL;
        if (write_token(self, token)) {
            return -1;
        }
    }
    self->next += place->is_mark;
    return 0;
}

/*
    Write all of them to the list of tokens, and take the marks at their places out of
    it. If there is an error, the list is of no use after it.
*/
int
write_additions(Additions *self)
{
    const Place *place = self->places.items, *end = place + self->places.count;
    Py_ssize_t size = self->added.count, index = -1, offset = 0;

    for (; place < end; place++) {
        size += place->offset > 0; // This splits a text in two
    }
    place = self->places.items;
    if (make_gap(self, place->index, size)) {
        return -1;
    }
    for (; place < end; place++) {
        if (place->count == 0 && !place->is_mark) {
            continue;
        }
        if (place->index > index) {
            index = place->index;
            offset = 0; // How much of the text there is written
        }
        if (move_gap(self, index + size) ||
            (place->offset > offset && split_text(self, place->offset - offset)) ||
            write_place(self, place)) {
            return -1;
        }
        offset = place->offset;
    }
    if (move_gap(self, PyList_GET_SIZE(self->tokens)) || join_texts(self)) {
        return -1;
    }
    return PyList_SetSlice(self->tokens, self->gap, self->next, NULL);
}

/*
    Free everything but the list of tokens.
*/
void
free_additions(Additions *self)
{
    PyObject **added = self->added.items;
    Py_ssize_t i;

    for (i = 0; i < self->added.count; i++) {
        Py_XDECREF(added[i]);
    }
    Py_XDECREF(self->texts);
    free(self->places.items);
    free(self->added.items);
}
