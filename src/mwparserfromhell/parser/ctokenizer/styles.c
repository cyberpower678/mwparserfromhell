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

#include "styles.h"
#include "definitions.h"
#include "tok_support.h"
#include "tokens.h"

/*
    A C version of styles.py, which stays the reference for what is done here.

    What happens on a line is noted as a list of events. When the line ends, they decide
    which tags are added, and at which places. When all lines are read, the tags are put
    into the list of tokens, and the marks are taken out of it.
*/

/* How many starts and ends can be added at one place. No more than one italics and one
   bold are open at each depth, so the most are those of two empty tags, for five ticks
   that end both in another tag. */
#define MAX_ADDED 4

/* A mark is a number, which no other token is. It says how many ticks there are, or 1
   for a colon, and whether they are in the text of a wikilink, which is read as one
   line even if there are line ends in it. */
#define GET_COUNT(mark)    ((Py_ssize_t) (PyLong_AsLongLong(mark) >> 1))
#define GET_IS_WHOLE(mark) ((int) (PyLong_AsLongLong(mark) & 1))

/* Structs */

/* A list that grows */
typedef struct {
    void *items;
    Py_ssize_t count;
    Py_ssize_t capacity;
} Array;

typedef enum { ITALICS, BOLD } StyleName;

/* What can be added: the start or the end of italics or bold, an end without ticks, or
   all of the tag for a colon that ends a term */
typedef enum { START, END, HIDDEN_END, DESCRIPTION } TagKind;

/* Where tags can be added */
typedef struct {
    Py_ssize_t index;  /* that of the token which they are added before */
    Py_ssize_t offset; /* how much of the text of this token comes before them. The rest
                          of a mark is markup, and does not become text */
    int is_mark;       /* whether the token is a mark */
    int count;
    struct {
        unsigned char kind; /* a TagKind */
        unsigned char name; /* a StyleName */
    } tags[MAX_ADDED];
} Place;

/* What can happen on a line */
typedef enum {
    TICKS,
    COLON,  /* one that is a mark */
    TERM,   /* the ";" before it */
    OPEN,   /* the start of a tag or link that is a part of the line */
    CLOSE,  /* its end, while the depth is still that of its contents */
    CLOSED, /* what comes after it */
} EventKind;

typedef struct {
    EventKind kind;
    int depth;
    int size; /* how many ticks are markup: two for italics, three for bold, five
                 for both, or none */
    Py_ssize_t place; /* the number of its place, which a TERM does not have */
} Event;

/*
    A line, starting with the first mark on it.

    A template parameter, a table cell, the text of a wikilink, or the contents of a
    <ref> have lines of their own. The contents of other tags and the title of an
    external link do not: they are a part of the line that the tag or link is on.
*/
typedef struct {
    int is_whole;       /* whether it goes on after line ends */
    int deepest;        /* how deep anything on this line is nested */
    int deepest_before; /* the same for the lines before it */
    Py_ssize_t start;   /* the number of its first event */
} Line;

/* Italics or bold whose end is not known yet */
typedef struct {
    StyleName name;
    int depth;
    int is_over;      /* whether the end was in a tag or link inside of it */
    Py_ssize_t place; /* the number of the place before the last tag or link inside */
} Style;

/* What is open in MediaWiki, where italics and bold can overlap */
typedef struct {
    StyleName items[2];
    int count;
} NameList;

typedef struct {
    PyObject *tokens;
    int depth;
    Array places; /* in the order of the tokens */
    Array lines;  /* the current one, after those that it is nested in */
    Array events; /* of these lines, in the same order */
    Array starts; /* the numbers of the places before tags whose attributes are read */
    Array styles; /* the italics and bold that are open in the tree */
    /* While the tags are written, there is a gap in the list of tokens. What is before
       it is done, and what is after it has still to be read. */
    Py_ssize_t gap;
    Py_ssize_t next;
    int is_text;     /* whether the last token before the gap is text */
    PyObject *texts; /* all strings that this text is made of, if there are several */
} StyleReader;

/* Helpers */

/*
    Return a new mark. The count is that of the ticks, or 1 for a colon.
*/
PyObject *
create_mark(Py_ssize_t count, int is_whole)
{
    return PyLong_FromLongLong((long long) count << 1 | is_whole);
}

/*
    Return whether a token is of a class.
*/
static int
is_token(PyObject *token, PyObject *type)
{
    return (PyObject *) Py_TYPE(token) == type;
}

/*
    Return the text of a token, without a new reference to it.
*/
static PyObject *
get_text(PyObject *token)
{
    return PyDict_GetItemWithError(token, str_text);
}

/*
    Add an item to a list and return it to have its values set, or return NULL if there
    was an error.
*/
static void *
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
    Return the current line.
*/
static Line *
get_line(const StyleReader *self)
{
    return (Line *) self->lines.items + self->lines.count - 1;
}

/*
    Return whether anything happened on the current line.
*/
static int
has_events(const StyleReader *self)
{
    return self->events.count > get_line(self)->start;
}

/*
    Add a place before the token at an index, or after so many characters of its text.
    Return the number of the place, or -1 if there was an error.
*/
static Py_ssize_t
add_place(StyleReader *self, Py_ssize_t index, Py_ssize_t offset)
{
    Place *place = add_item(&self->places, sizeof(Place));

    if (!place) {
        return -1;
    }
    place->index = index;
    place->offset = offset;
    place->is_mark = 0;
    place->count = 0;
    return self->places.count - 1;
}

/*
    Note that something happens on the current line. This takes the number of its place,
    or -1 if there was an error when that was added.
*/
static int
note(StyleReader *self, EventKind kind, Py_ssize_t place)
{
    Event *event = place < 0 ? NULL : add_item(&self->events, sizeof(Event));

    if (!event) {
        return -1;
    }
    event->kind = kind;
    event->depth = self->depth;
    event->size = 0;
    event->place = place;
    return 0;
}

/*
    Start a line. It is nested in the current one, if there is any.
*/
static int
start_line(StyleReader *self, int is_whole)
{
    Line *line = add_item(&self->lines, sizeof(Line));

    if (!line) {
        return -1;
    }
    line->is_whole = is_whole;
    line->deepest = line->deepest_before = self->depth;
    line->start = self->events.count;
    return 0;
}

/*
    Go on with something that is nested in the current line.
*/
static void
go_deeper(StyleReader *self)
{
    Line *line = get_line(self);

    self->depth++;
    line->deepest = Py_MAX(line->deepest, self->depth);
}

/* The end of a line */

/*
    Return how likely it is that the first of three ticks is an apostrophe. It is most
    likely after a word with a single letter, like "l'''amour''", and least likely after
    a space. The place is that of the ticks.
*/
static int
rank_apostrophe(const StyleReader *self, const Place *place)
{
    Py_ssize_t index = place->index, i;
    Py_UCS4 before[2]; // The character before the three ticks, and the one before that
    int count = 0;
    PyObject *token, *text;

    if (place->offset > 0) {
        before[count++] = '\''; // One of four ticks is text
    }
    while (count < 2 && index > 0) {
        token = PyList_GET_ITEM(self->tokens, --index);
        if (is_token(token, Text)) {
            text = get_text(token);
            for (i = PyUnicode_GET_LENGTH(text) - 1; i >= 0 && count < 2; i--) {
                before[count++] = PyUnicode_READ_CHAR(text, i);
            }
        } else if (is_token(token, CommentEnd)) {
            while (!is_token(PyList_GET_ITEM(self->tokens, index), CommentStart)) {
                index--;
            }
        } else {
            if (is_token(token, ExternalLinkSeparator) &&
                !PyDict_GetItemWithError(token, str_suppress_space)) {
                before[count++] = ' ';
            }
            break;
        }
    }
    if (count > 0 && before[0] == ' ') {
        return 1;
    }
    if (count > 0 && before[0] == '\n' && !get_line(self)->is_whole) {
        return 2; // The ticks are at the start of the line
    }
    // MediaWiki looks at bytes, so a letter that is not ASCII is no single one
    return count == 2 && before[1] == ' ' && before[0] < 128 ? 3 : 2;
}

/*
    Find out how many of the ticks on the current line are markup. The others are text.
*/
static void
get_ticks(StyleReader *self)
{
    const Line *line = get_line(self);
    Event *events = self->events.items, *first = &events[line->start];
    Event *end = &events[self->events.count], *event, *chosen = NULL;
    Place *places = self->places.items, *place;
    int lowest = MAX_DEPTH, highest = 0;
    int has_odd_italics = 0, has_odd_bold = 0, best = 0, rank;

    for (event = first; event < end; event++) {
        if (event->kind == TICKS) {
            lowest = Py_MIN(lowest, event->depth);
            highest = Py_MAX(highest, event->depth);
        }
    }
    if (line->deepest + 2 * (highest - lowest + 1) >= MAX_DEPTH) {
        // There can be one of each at any of these depths, which would be too deep
        return;
    }
    for (event = first; event < end; event++) {
        if (event->kind == TICKS) {
            place = &places[event->place];
            event->size = place->offset == 4 ? 3 : (int) Py_MIN(place->offset, 5);
            place->offset -= event->size;
            has_odd_italics ^= event->size != 3;
            has_odd_bold ^= event->size != 2;
        }
    }
    if (!has_odd_italics || !has_odd_bold) {
        return;
    }
    // One of those for bold is meant to be an apostrophe and italics
    for (event = first; event < end; event++) {
        rank = event->size == 3 ? rank_apostrophe(self, &places[event->place]) : 0;
        if (rank > best) {
            best = rank;
            chosen = event;
        }
    }
    if (chosen) {
        chosen->size = 2;
        places[chosen->place].offset++;
    }
}

/*
    Return how many of the next ticks after an event are markup, or 0 if there are none.
*/
static int
get_next_size(const Event *event, const Event *end)
{
    while (++event < end) {
        if (event->kind == TICKS) {
            return event->size;
        }
    }
    return 0;
}

/*
    Store what the ticks of an event start or end, in this order, and return how many
    names that are. The other names are those that are open.
*/
static int
get_names(const Event *event,
          const Event *end,
          const NameList *names,
          StyleName *result)
{
    if (event->size < 5) {
        result[0] = event->size == 2 ? ITALICS : BOLD;
        return event->size > 0;
    }
    if (names->count > 0) {
        result[0] = names->items[names->count - 1];
    } else {
        // What ends first is inside of the other one
        result[0] = get_next_size(event, end) >= 3 ? ITALICS : BOLD;
    }
    result[1] = result[0] == ITALICS ? BOLD : ITALICS;
    return 2;
}

/*
    Remove a name if it is open, and return whether it was.
*/
static int
remove_name(NameList *names, StyleName name)
{
    int i;

    for (i = 0; i < names->count; i++) {
        if (names->items[i] == name) {
            names->items[i] = names->items[--names->count];
            return 1;
        }
    }
    return 0;
}

/*
    Add a tag at a place.
*/
static void
add_tag(Place *place, TagKind kind, StyleName name)
{
    assert(place->count < MAX_ADDED);
    place->tags[place->count].kind = kind;
    place->tags[place->count].name = name;
    place->count++;
}

/*
    Return what was opened last, or NULL if nothing is open.
*/
static Style *
get_last_style(const Array *styles)
{
    return styles->count > 0 ? (Style *) styles->items + styles->count - 1 : NULL;
}

/*
    End what was opened last, at a place that has no ticks for it.
*/
static void
hide_end(Place *place, Array *styles)
{
    add_tag(place, HIDDEN_END, get_last_style(styles)->name);
    styles->count--;
}

/*
    Start italics or bold at ticks.
*/
static int
open_style(Place *place, Array *styles, StyleName name, const Event *event)
{
    Style *style = add_item(styles, sizeof(Style));

    if (!style) {
        return -1;
    }
    style->name = name;
    style->depth = event->depth;
    style->is_over = 0;
    style->place = event->place;
    add_tag(place, START, name);
    return 0;
}

/*
    End italics or bold at ticks.
*/
static void
close_style(Place *place, Array *styles, StyleName name, const Event *event)
{
    Style *first = styles->items, *style = get_last_style(styles);

    while (style && style->name != name) {
        style = style > first ? style - 1 : NULL;
    }
    if (style && style->depth == event->depth) {
        while (get_last_style(styles) != style) {
            // This one goes on in HTML, but it cannot do that in a tree
            hide_end(place, styles);
        }
        styles->count--;
        add_tag(place, END, name);
        return;
    }
    // They started outside of the tag or link that the ticks are in, or in one that is
    // over. An empty tag has these ticks, because they are no text
    add_tag(place, START, name);
    add_tag(place, HIDDEN_END, name);
    if (style) {
        style->is_over = 1;
    }
}

/*
    Return whether the end of something that is open at a depth was in a tag or link
    inside of it. Nothing deeper may be open.
*/
static int
is_any_over(const Array *styles, int depth)
{
    const Style *items = styles->items;
    Py_ssize_t i;

    for (i = styles->count - 1; i >= 0 && items[i].depth == depth; i--) {
        if (items[i].is_over) {
            return 1;
        }
    }
    return 0;
}

/*
    Add the tags for the current line, and return how deep these are nested, or -1 if
    there was an error. This takes the number of the place at the end of the line.
*/
static int
read_line(StyleReader *self, Py_ssize_t end_place)
{
    const Event *events = self->events.items, *event = &events[get_line(self)->start];
    const Event *end = &events[self->events.count];
    Place *places = self->places.items, *place;
    Array *styles = &self->styles;
    Style *style;
    NameList names;
    StyleName changed[2];
    int is_term = 1; // Whether a colon can end a term
    int most = 0, count, i;

    styles->count = names.count = 0;
    get_ticks(self);
    for (; event < end; event++) {
        place = &places[event->place];
        switch (event->kind) {
        case TICKS:
            count = get_names(event, end, &names, changed);
            for (i = 0; i < count; i++) {
                if (remove_name(&names, changed[i])) {
                    close_style(place, styles, changed[i], event);
                    continue;
                }
                names.items[names.count++] = changed[i];
                if (open_style(place, styles, changed[i], event)) {
                    return -1;
                }
                most = Py_MAX(most, (int) styles->count);
            }
            break;
        case COLON:
            if (names.count == 0 && is_term) {
                is_term = 0;
                place->offset = 0;
                add_tag(place, DESCRIPTION, 0);
            }
            break;
        case TERM:
            is_term = 1;
            break;
        case OPEN:
            for (i = 1; i <= styles->count; i++) {
                style = (Style *) styles->items + styles->count - i;
                if (style->depth < event->depth) {
                    break;
                }
                style->place = event->place;
            }
            break;
        case CLOSE:
            while ((style = get_last_style(styles)) && style->depth == event->depth) {
                hide_end(place, styles);
            }
            break;
        case CLOSED:
            while (is_any_over(styles, event->depth)) {
                hide_end(place, styles);
            }
            break;
        }
    }
    while ((style = get_last_style(styles))) {
        // If the line ends in a tag, its next line must not be in the italics too
        place = &places[style->depth == self->depth ? end_place : style->place];
        hide_end(place, styles);
    }
    return most;
}

/*
    Decide what the marks on the current line are, and start the next line.
*/
static int
end_line(StyleReader *self, Py_ssize_t index, Py_ssize_t offset)
{
    Line *line = get_line(self);
    Py_ssize_t place;
    int most;

    if (has_events(self)) {
        place = add_place(self, index, offset);
        if (place < 0 || (most = read_line(self, place)) < 0) {
            return -1;
        }
        line->deepest += most;
        self->events.count = line->start;
    }
    line->deepest_before = Py_MAX(line->deepest_before, line->deepest);
    line->deepest = self->depth;
    return 0;
}

/*
    End the current line, and go back to the one that it is nested in. If there is none,
    reading ends here, and goes on at the next mark.
*/
static int
leave_lines(StyleReader *self, Py_ssize_t index, Py_ssize_t offset)
{
    Line *line;
    int deepest;

    if (end_line(self, index, offset)) {
        return -1;
    }
    deepest = get_line(self)->deepest_before;
    self->lines.count--;
    if (self->lines.count > 0) {
        line = get_line(self);
        line->deepest = Py_MAX(line->deepest, deepest);
    }
    return 0;
}

/* The tokens on a line */

/*
    Handle text, which can have the end of the line in it.
*/
static int
handle_text(StyleReader *self, Py_ssize_t index)
{
    PyObject *text;
    Py_ssize_t offset;

    if (!has_events(self) || get_line(self)->is_whole) {
        return 0;
    }
    text = get_text(PyList_GET_ITEM(self->tokens, index));
    offset = PyUnicode_FindChar(text, '\n', 0, PyUnicode_GET_LENGTH(text), 1);
    if (offset < 0) {
        return offset == -1 ? 0 : -1;
    }
    return self->lines.count == 1 ? leave_lines(self, index, offset)
                                  : end_line(self, index, offset);
}

/*
    Handle a mark. Until its line is read, all of it is text.
*/
static int
handle_mark(StyleReader *self, Py_ssize_t index)
{
    Py_ssize_t count = GET_COUNT(PyList_GET_ITEM(self->tokens, index));
    Py_ssize_t place = add_place(self, index, count);

    if (note(self, count == 1 ? COLON : TICKS, place)) {
        return -1;
    }
    ((Place *) self->places.items)[place].is_mark = 1;
    return 0;
}

/*
    Handle the start of something that has lines of its own.
*/
static int
handle_open(StyleReader *self)
{
    go_deeper(self);
    return start_line(self, 0);
}

/*
    Handle what separates two parts of a template, argument, or wikilink.
*/
static int
handle_separator(StyleReader *self, Py_ssize_t index)
{
    if (self->lines.count == 1) {
        return leave_lines(self, index, 0);
    }
    if (end_line(self, index, 0)) {
        return -1;
    }
    get_line(self)->is_whole =
        is_token(PyList_GET_ITEM(self->tokens, index), WikilinkSeparator);
    return 0;
}

/*
    Handle the end of something that has lines of its own.
*/
static int
handle_close(StyleReader *self, Py_ssize_t index)
{
    if (leave_lines(self, index, 0)) {
        return -1;
    }
    self->depth--;
    return 0;
}

/*
    Go into a tag or link on this line. This takes the number of the place before it.
*/
static int
enter(StyleReader *self, Py_ssize_t place)
{
    if (note(self, OPEN, place)) {
        return -1;
    }
    go_deeper(self);
    return 0;
}

/*
    Go on after a tag or link on this line, whose end starts at an index.
*/
static int
leave(StyleReader *self, Py_ssize_t index, Py_ssize_t following)
{
    if (note(self, CLOSE, add_place(self, index, 0))) {
        return -1;
    }
    self->depth--;
    return note(self, CLOSED, add_place(self, following, 0));
}

/*
    Return whether a tag has lines of its own, or -1 if there was an error. This takes
    the index of its start or end. The name comes right after that.
*/
static int
has_lines(const StyleReader *self, Py_ssize_t index)
{
    PyObject *token = PyList_GET_ITEM(self->tokens, index), *name;
    PyObject *markup = PyDict_GetItemWithError(token, str_wiki_markup);
    Py_UCS4 first;
    int separate, parsable;

    if (markup) {
        // Only tables, rows, and cells have. The last two have no markup at the end
        first = PyUnicode_READ_CHAR(markup, 0);
        return PyUnicode_GET_LENGTH(markup) == 0 || first == '{' || first == '|' ||
               first == '!';
    }
    // An end tag can have spaces after its name
    name = get_text(PyList_GET_ITEM(self->tokens, index + 1));
    name = PyObject_CallMethod(name, "rstrip", NULL);
    if (!name) {
        return -1;
    }
    separate = is_separate(name);
    parsable = separate ? 0 : is_parsable(name);
    Py_DECREF(name);
    return separate < 0 || parsable < 0 ? -1 : !parsable;
}

/*
    Handle the start of a tag. Its name and attributes are not on the line.
*/
static int
handle_tag_open_open(StyleReader *self, Py_ssize_t index)
{
    PyObject *token = PyList_GET_ITEM(self->tokens, index);
    PyObject *markup = PyDict_GetItemWithError(token, str_wiki_markup);
    Py_ssize_t place, *start;

    if (markup && PyUnicode_READ_CHAR(markup, 0) == ';' && note(self, TERM, 0)) {
        return -1;
    }
    place = add_place(self, index, 0);
    start = place < 0 ? NULL : add_item(&self->starts, sizeof(Py_ssize_t));
    if (!start) {
        return -1;
    }
    *start = place;
    return handle_open(self);
}

/*
    Handle the end of a start tag.
*/
static int
handle_tag_close_open(StyleReader *self, Py_ssize_t index)
{
    Py_ssize_t place;
    int result;

    if (handle_close(self, index)) {
        return -1;
    }
    if (self->lines.count == 0) {
        // The first mark was in a tag in one of its attributes
        self->depth++;
        return 0;
    }
    self->starts.count--;
    place = ((Py_ssize_t *) self->starts.items)[self->starts.count];
    result = has_lines(self, ((Place *) self->places.items)[place].index);
    if (result < 0) {
        return -1;
    }
    return result ? handle_open(self) : enter(self, place);
}

/*
    Handle the end of a tag without contents.
*/
static int
handle_tag_close_selfclose(StyleReader *self, Py_ssize_t index)
{
    if (handle_close(self, index)) {
        return -1;
    }
    if (self->lines.count > 0) {
        self->starts.count--;
    }
    return 0;
}

/*
    Handle an end tag. Its name and one more token follow.
*/
static int
handle_tag_open_close(StyleReader *self, Py_ssize_t index)
{
    int result = has_lines(self, index);

    if (result < 0) {
        return -1;
    }
    return result ? handle_close(self, index) : leave(self, index, index + 3);
}

/*
    Handle a token on the current line.
*/
static int
handle_token(StyleReader *self, Py_ssize_t index)
{
    PyObject *token = PyList_GET_ITEM(self->tokens, index);
    PyObject *type = (PyObject *) Py_TYPE(token);

    // The first ones are the most frequent
    if (type == Text) {
        return handle_text(self, index);
    }
    if (PyLong_CheckExact(token)) {
        return handle_mark(self, index);
    }
    if (type == TemplateParamSeparator || type == TemplateParamEquals ||
        type == WikilinkSeparator || type == ArgumentSeparator) {
        return handle_separator(self, index);
    }
    if (type == WikilinkOpen || type == TemplateOpen || type == HeadingStart ||
        type == CommentStart || type == ArgumentOpen) {
        return handle_open(self);
    }
    if (type == WikilinkClose || type == TemplateClose || type == HeadingEnd ||
        type == CommentEnd || type == ArgumentClose) {
        return handle_close(self, index);
    }
    if (type == TagOpenOpen) {
        return handle_tag_open_open(self, index);
    }
    if (type == TagCloseOpen) {
        return handle_tag_close_open(self, index);
    }
    if (type == TagCloseSelfclose) {
        return handle_tag_close_selfclose(self, index);
    }
    if (type == TagOpenClose) {
        return handle_tag_open_close(self, index);
    }
    if (type == ExternalLinkOpen) {
        return enter(self, add_place(self, index, 0));
    }
    if (type == ExternalLinkClose) {
        return leave(self, index, index + 1);
    }
    return 0;
}

/*
    Read a line from the first mark on it, and return the index of the token after it,
    or -1 if there was an error.
*/
static Py_ssize_t
read_from(StyleReader *self, Py_ssize_t index)
{
    PyObject *token = PyList_GET_ITEM(self->tokens, index);

    if (start_line(self, GET_IS_WHOLE(token))) {
        return -1;
    }
    while (index < PyList_GET_SIZE(self->tokens)) {
        if (handle_token(self, index)) {
            return -1;
        }
        token = PyList_GET_ITEM(self->tokens, index);
        index += is_token(token, TagOpenClose) ? 3 : 1;
        if (self->lines.count == 0) {
            return index;
        }
    }
    return leave_lines(self, index, 0) ? -1 : index;
}

/*
    Return how the depth changes at a token. While tokenizing, it is not known how deep
    a mark is nested, because a tag like <li> has contents only if there is an end tag
    later.
*/
static int
get_depth_change(PyObject *token)
{
    PyObject *type = (PyObject *) Py_TYPE(token);

    // These are the most frequent
    if (type == Text || type == TemplateParamSeparator || type == TemplateParamEquals) {
        return 0;
    }
    if (type == TagOpenOpen || type == WikilinkOpen || type == TemplateOpen ||
        type == ExternalLinkOpen || type == HeadingStart || type == CommentStart ||
        type == ArgumentOpen) {
        return 1;
    }
    if (type == TagOpenClose || type == TagCloseSelfclose || type == WikilinkClose ||
        type == TemplateClose || type == ExternalLinkClose || type == HeadingEnd ||
        type == CommentEnd || type == ArgumentClose) {
        return -1;
    }
    return 0;
}

/* The result */

/*
    Join the strings of the text before the gap, if there are several. This is done once
    for all of them, because each time takes as long as the whole text is.
*/
static int
join_texts(StyleReader *self)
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
    Write a new token to the start of the gap.
*/
static int
write_token(StyleReader *self, PyObject *type, PyObject *name, PyObject *value)
{
    PyObject *token = join_texts(self) ? NULL : create_token(type, name, value);

    if (!token) {
        return -1;
    }
    self->is_text = type == Text;
    return PyList_SetItem(self->tokens, self->gap++, token);
}

/*
    Write text, which becomes one token with any text before it. Steals the reference to
    it, which is NULL if creating it failed.
*/
static int
write_text(StyleReader *self, PyObject *text)
{
    PyObject *before;
    int failed = !text;

    if (!failed && self->is_text && !self->texts) {
        before = get_text(PyList_GET_ITEM(self->tokens, self->gap - 1));
        self->texts = PyList_New(0);
        failed = !self->texts || PyList_Append(self->texts, before);
    }
    if (!failed) {
        failed = self->is_text ? PyList_Append(self->texts, text)
                               : write_token(self, Text, str_text, text);
    }
    Py_XDECREF(text);
    return failed;
}

/*
    Write the part of a mark that is text.
*/
static int
write_mark(StyleReader *self, const Place *place)
{
    PyObject *mark = PyList_GET_ITEM(self->tokens, self->next), *text;

    self->next++;
    if (place->offset == 0) {
        return 0;
    }
    if (GET_COUNT(mark) == 1) {
        return write_text(self, Py_NewRef(str_markup_colon));
    }
    text = PyUnicode_New(place->offset, 127);
    if (text) {
        memset(PyUnicode_DATA(text), '\'', place->offset);
    }
    return write_text(self, text);
}

/*
    Write the first or the last three tokens of a tag. The markup may be NULL.
*/
static int
write_tag(StyleReader *self,
          PyObject *first,
          PyObject *markup,
          PyObject *name,
          PyObject *last)
{
    return write_token(self, first, str_wiki_markup, markup) ||
           write_token(self, Text, str_text, name) ||
           write_token(self, last, NULL, NULL);
}

/*
    Write the tags that were added at a place.
*/
static int
write_tags(StyleReader *self, const Place *place)
{
    PyObject *name, *markup;
    int i, is_bold, failed = 0;

    for (i = 0; !failed && i < place->count; i++) {
        is_bold = place->tags[i].name == BOLD;
        name = is_bold ? str_tag_b : str_tag_i;
        markup = is_bold ? str_markup_bold : str_markup_italics;
        switch (place->tags[i].kind) {
        case START:
            failed = write_tag(self, TagOpenOpen, markup, name, TagCloseOpen);
            break;
        case END:
            failed = write_tag(self, TagOpenClose, NULL, name, TagCloseClose);
            break;
        case HIDDEN_END:
            failed = write_tag(self, TagOpenClose, str_empty, name, TagCloseClose);
            break;
        case DESCRIPTION:
            failed = write_tag(
                self, TagOpenOpen, str_markup_colon, str_tag_dd, TagCloseSelfclose);
            break;
        }
    }
    return failed;
}

/*
    Write text with the end of a line in it, and the tags that end there.
*/
static int
write_line_end(StyleReader *self, const Place *place)
{
    PyObject *text = get_text(PyList_GET_ITEM(self->tokens, self->next));
    Py_ssize_t length = PyUnicode_GET_LENGTH(text);
    int failed;

    Py_INCREF(text); // Its token is in the gap from now on, and can be overwritten
    self->next++;
    failed = write_text(self, PyUnicode_Substring(text, 0, place->offset)) ||
             write_tags(self, place) ||
             write_text(self, PyUnicode_Substring(text, place->offset, length));
    Py_DECREF(text);
    return failed;
}

/*
    Go on with the tokens before an index, which get to the other side of the gap.
*/
static int
move_gap(StyleReader *self, Py_ssize_t index)
{
    PyObject **tokens = PySequence_Fast_ITEMS(self->tokens), *token;
    Py_ssize_t gap, next;

    if (self->next < index && self->is_text && is_token(tokens[self->next], Text)) {
        // Only the first one can have other text before it
        token = tokens[self->next++];
        if (write_text(self, Py_NewRef(get_text(token)))) {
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
    self->is_text = is_token(tokens[gap - 1], Text);
    return 0;
}

/*
    Make a gap of some size before an index in the list of tokens. This takes less time
    than a new list, because tokens keep their references when they are moved. The gap
    is always filled with something, so the list can be freed at any time.
*/
static int
make_gap(StyleReader *self, Py_ssize_t index, Py_ssize_t size)
{
    PyObject *none = PyTuple_Pack(1, Py_None);
    PyObject *gap = none ? PySequence_Repeat(none, size) : NULL;
    int failed = !gap || PyList_SetSlice(self->tokens, index, index, gap);

    Py_XDECREF(none);
    Py_XDECREF(gap);
    self->gap = index;
    self->next = index + size;
    self->is_text =
        index > 0 && is_token(PyList_GET_ITEM(self->tokens, index - 1), Text);
    return failed;
}

/*
    Put the tags into the list of tokens, and take the marks out of it.
*/
static int
write_tokens(StyleReader *self)
{
    const Place *first = self->places.items, *place;
    const Place *end = first + self->places.count;
    Py_ssize_t size = 0;
    int failed;

    for (place = first; place < end; place++) {
        size += 3 * place->count + (place->offset > 0);
    }
    failed = make_gap(self, first->index, size);
    for (place = first; !failed && place < end; place++) {
        if (place->count == 0 && !place->is_mark) {
            continue;
        }
        if (move_gap(self, place->index + size)) {
            return -1;
        }
        if (place->is_mark) {
            failed = write_mark(self, place) || write_tags(self, place);
        } else if (place->offset == 0) {
            failed = write_tags(self, place);
        } else {
            failed = write_line_end(self, place);
        }
    }
    if (failed || move_gap(self, PyList_GET_SIZE(self->tokens)) || join_texts(self)) {
        return -1;
    }
    return PyList_SetSlice(self->tokens, self->gap, self->next, NULL);
}

/*
    Replace the marks in a list of tokens by tags for italics and bold, or by text. If
    there is an error, the list is of no use after it.
*/
int
read_styles(PyObject *tokens)
{
    StyleReader self = {.tokens = tokens};
    Py_ssize_t size = PyList_GET_SIZE(tokens), index = 0;
    PyObject **items = PySequence_Fast_ITEMS(tokens);

    while (index >= 0 && index < size) {
        if (PyLong_CheckExact(items[index])) {
            index = read_from(&self, index);
        } else {
            self.depth += get_depth_change(items[index]);
            index++;
        }
    }
    if (index >= 0 && self.places.count > 0 && write_tokens(&self)) {
        index = -1;
    }
    free(self.places.items);
    free(self.lines.items);
    free(self.events.items);
    free(self.starts.items);
    free(self.styles.items);
    Py_XDECREF(self.texts);
    return index < 0 ? -1 : 0;
}
