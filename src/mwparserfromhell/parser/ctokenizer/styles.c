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
#include "additions.h"
#include "definitions.h"
#include "tags.h"
#include "tok_support.h"
#include "tokens.h"

/*
    A C version of styles.py, which stays the reference for what is done here.

    What happens on a line is noted as a list of events. When the line ends, they decide
    which tags are added, and at which places. When all lines are read, the tags are put
    into the list of tokens, and the marks are taken out of it.
*/

/* A mark is a number, which no other token is. It says of what kind it is, how many
   ticks there are or how many terms can end after a ";", and whether it is in the text
   of a wikilink, which is read as one line even if there are line ends in it. */
#define GET_KIND(mark)     ((EventKind) (PyLong_AsLongLong(mark) >> 1 & 3))
#define GET_COUNT(mark)    ((Py_ssize_t) (PyLong_AsLongLong(mark) >> 3))
#define GET_IS_WHOLE(mark) ((int) (PyLong_AsLongLong(mark) & 1))

/* Structs */

typedef enum { ITALICS, BOLD } StyleName;

/* The number of the end of something that does not end on its line. All events have a
   smaller one. */
#define NO_END PY_SSIZE_T_MAX

/*
    Something that happens on a line. Its number is its index in the list of events.
*/
typedef struct {
    EventKind kind;
    int depth;
    Py_ssize_t before; /* the number of the place before it */
    Py_ssize_t after;  /* that of the place after it, or -1 if nothing can be added. For
                          a mark, it is the same, because the mark is left out */

    /* Marks */
    Py_ssize_t count; /* how many ticks there are, or terms that can end after a ";" */

    /* Ticks */
    Py_ssize_t text;      /* how many of them are text */
    int size;             /* how many are markup: two for italics, three for bold, five
                             for both, or none */
    int style_count;      /* how much the others start or end */
    Py_ssize_t styles[2]; /* the indexes of this in the list of styles */

    /* The start of a tag or link */
    Py_ssize_t end;   /* the number of its end */
    Py_ssize_t outer; /* the number of the one that it is nested in, or -1 */

    /* The end of a cell */
    Py_ssize_t start; /* the number of its start, or -1 if that is on another line */

    /* An end tag */
    StyleName name; /* what it can end */
} Event;

/*
    Italics or bold, from the ticks that start it to those that end it.
*/
typedef struct {
    StyleName name;
    Py_ssize_t start; /* the number of the event that starts it */
    Py_ssize_t end;   /* the number of its end */
    int is_open;      /* whether the current place is in it */
    int is_split;     /* whether the current part has no start in the text */
} Style;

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
    Py_ssize_t opened;  /* that of the last tag or link whose end is not read yet, or -1
                         */
} Line;

/* Replaces the marks in a list of tokens */
typedef struct {
    PyObject *source; /* all tokens, with the marks */
    Additions additions;
    int depth;
    Array lines;  /* the current one, after those that it is nested in */
    Array events; /* of these lines, in the same order */
    Array starts; /* the numbers of the places before tags whose attributes are read */
    Array styles; /* all italics and bold on the line that ends */
    Array nodes;  /* what is open on it: styles, and NULL for each tag or link */
} StyleReader;

/*
    Writes the tags on a line at the places of its events.

    The tags and links that are there already stay whole. If italics or bold end in one
    of them, or in each other, they are split.
*/
typedef struct {
    StyleReader *reader;
    Style *styles[2]; /* those that have not reached their end. These are no more than
                         one italics and one bold */
    int style_count;
    Py_ssize_t terms; /* how many terms can still end at a colon */
    int term_depth;
    Py_ssize_t place; /* the number of the place where to go on after the last event, or
                         -1 */
} LineWriter;

/* Helpers */

/*
    Return a new mark. The count is that of the ticks, or that of the terms that can end
    after a ";".
*/
PyObject *
create_mark(EventKind kind, Py_ssize_t count, int is_whole)
{
    return PyLong_FromLongLong((long long) count << 3 | kind << 1 | is_whole);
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
    Note that something happens on the current line between two places, and return this
    to have its other values set, or return NULL if there was an error.
*/
static Event *
note(StyleReader *self, EventKind kind, Py_ssize_t before, Py_ssize_t after)
{
    Event *event = add_item(&self->events, sizeof(Event));

    if (!event) {
        return NULL;
    }
    memset(event, 0, sizeof(Event));
    event->kind = kind;
    event->depth = self->depth;
    event->before = before;
    event->after = after;
    return event;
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

/*
    Note that a tag or link starts on the current line.
*/
static int
note_open(StyleReader *self, Py_ssize_t before, Py_ssize_t after)
{
    Event *event = note(self, OPEN, before, after);
    Line *line = get_line(self);

    if (!event) {
        return -1;
    }
    event->end = NO_END;
    event->outer = line->opened;
    line->opened = self->events.count - 1;
    go_deeper(self);
    return 0;
}

/*
    Note that a tag or link ends. What follows it is at another index.
*/
static int
note_close(StyleReader *self, EventKind kind, Py_ssize_t index, Py_ssize_t following)
{
    Py_ssize_t before = add_place(&self->additions, index, 0), after;
    Line *line = get_line(self);
    Event *close, *open;

    after = before < 0 ? -1 : add_place(&self->additions, following, 0);
    close = after < 0 ? NULL : note(self, kind, before, after);
    if (!close) {
        return -1;
    }
    close->start = line->opened;
    if (line->opened >= 0) { // Otherwise, it started on another line
        open = (Event *) self->events.items + line->opened;
        open->end = self->events.count - 1;
        line->opened = open->outer;
    }
    self->depth--;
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
    line->opened = -1;
    return 0;
}

/* What the ticks on a line are */

/*
    Return how likely it is that the first of three ticks is an apostrophe. It is most
    likely after a word with a single letter, like "l'''amour''", and least likely after
    a space. There can be another tick in front of it.
*/
static int
rank_apostrophe(const StyleReader *self, const Event *event)
{
    Py_ssize_t index = GET_PLACE(&self->additions, event->before)->index, i;
    Py_UCS4 before[2]; // The character before the three ticks, and the one before that
    PyObject *token, *text;
    int count = 0;

    if (event->count > 3) {
        before[count++] = '\'';
    }
    while (count < 2 && index > 0) {
        token = PyList_GET_ITEM(self->source, --index);
        if (IS_TOKEN(token, Text)) {
            text = get_text(token);
            for (i = PyUnicode_GET_LENGTH(text) - 1; i >= 0 && count < 2; i--) {
                before[count++] = PyUnicode_READ_CHAR(text, i);
            }
        } else if (IS_TOKEN(token, CommentEnd)) {
            while (!IS_TOKEN(PyList_GET_ITEM(self->source, index), CommentStart)) {
                index--;
            }
        } else {
            if (IS_TOKEN(token, ExternalLinkSeparator) &&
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
    Find out how many of the ticks at each event of the current line are markup. The
    others are text.
*/
static void
get_sizes(StyleReader *self)
{
    Event *events = self->events.items, *first = &events[get_line(self)->start];
    Event *end = &events[self->events.count], *event, *chosen = NULL;
    int has_odd_italics = 0, has_odd_bold = 0, best = 0, rank;

    for (event = first; event < end; event++) {
        if (event->kind == TICKS) {
            event->size = event->count == 4 ? 3 : (int) Py_MIN(event->count, 5);
            has_odd_italics ^= event->size != 3;
            has_odd_bold ^= event->size != 2;
        }
    }
    if (has_odd_italics && has_odd_bold) {
        // One of those for bold is meant to be an apostrophe and italics
        for (event = first; event < end; event++) {
            rank = event->size == 3 ? rank_apostrophe(self, event) : 0;
            if (rank > best) {
                best = rank;
                chosen = event;
            }
        }
    }
    if (chosen) {
        chosen->size = 2;
    }
    for (event = first; event < end; event++) {
        event->text -= event->size;
    }
}

/*
    Return the size of the next ticks after an event, or 0 if there are none.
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
    Find out what the ticks on the current line start and end. Return how much of this
    is open at the same time, or -1 if there was an error.
*/
static int
find_styles(StyleReader *self)
{
    Event *events = self->events.items, *event = &events[get_line(self)->start];
    const Event *end = &events[self->events.count];
    Py_ssize_t opened[2], number; // The styles that are open, the last one at the end
    int count = 0, most = 0, i, k;
    StyleName names[2];
    Style *style;

    self->styles.count = 0;
    if (get_line(self)->deepest + 2 >= MAX_DEPTH) {
        return 0; // Anything else than text would be too deep
    }
    get_sizes(self);
    for (; event < end; event++) {
        if (event->size == 0) {
            continue;
        }
        names[0] = event->size == 2 ? ITALICS : BOLD;
        if (event->size == 5 && count > 0) {
            names[0] = ((Style *) self->styles.items)[opened[count - 1]].name;
        } else if (event->size == 5 && get_next_size(event, end) >= 3) {
            names[0] = ITALICS; // What ends first is inside of the other one
        }
        names[1] = names[0] == ITALICS ? BOLD : ITALICS;
        event->style_count = event->size == 5 ? 2 : 1;
        for (i = 0; i < event->style_count; i++) {
            for (k = 0; k < count; k++) {
                style = (Style *) self->styles.items + opened[k];
                if (style->name == names[i]) {
                    break;
                }
            }
            if (k < count) {
                // The ticks end this one
                number = opened[k];
                opened[k] = opened[--count];
                style->end = event - events;
            } else {
                style = add_item(&self->styles, sizeof(Style));
                if (!style) {
                    return -1;
                }
                memset(style, 0, sizeof(Style));
                style->name = names[i];
                style->start = event - events;
                style->end = NO_END;
                number = self->styles.count - 1;
                opened[count++] = number;
                most = Py_MAX(most, count);
            }
            event->styles[i] = number;
        }
    }
    return most;
}

/* The tags on a line */

/*
    Write the start of italics or bold. It has ticks only the first time.
*/
static int
write_start(LineWriter *self, Py_ssize_t place, Style *style)
{
    int is_bold = style->name == BOLD;
    PyObject *markup = is_bold ? str_markup_bold : str_markup_italics;
    PyObject *name = is_bold ? str_tag_b : str_tag_i;
    PyObject *flag = style->is_split ? str_continued : NULL;
    Style **node = add_item(&self->reader->nodes, sizeof(Style *));

    if (!node) {
        return -1;
    }
    *node = style;
    style->is_open = 1;
    return add_tag_part(
        &self->reader->additions, place, TagOpenOpen, markup, flag, name, TagCloseOpen);
}

/*
    Write the end of the last style that is open. The markup is NULL if it has ticks.
*/
static int
write_end(LineWriter *self, Py_ssize_t place, PyObject *markup)
{
    Array *nodes = &self->reader->nodes;
    Style *style = ((Style **) nodes->items)[--nodes->count];
    PyObject *name = style->name == BOLD ? str_tag_b : str_tag_i;

    style->is_open = 0;
    return add_tag_part(&self->reader->additions,
                        place,
                        TagOpenClose,
                        markup,
                        NULL,
                        name,
                        TagCloseClose);
}

/*
    Start what was split again, if it ends after the event with this number.
*/
static int
start_again(LineWriter *self, Py_ssize_t place, Py_ssize_t end)
{
    Style *style;
    int i;

    for (i = 0; i < self->style_count; i++) {
        style = self->styles[i];
        if (style->end > end && !style->is_open) {
            style->is_split = 1;
            if (write_start(self, place, style)) {
                return -1;
            }
        }
    }
    return 0;
}

/*
    Go on with what is between the last event and a place, if anything.
*/
static int
go_on(LineWriter *self, Py_ssize_t place)
{
    const Place *places = self->reader->additions.places.items, *last;

    if (self->place < 0) {
        return 0;
    }
    last = &places[self->place];
    if (last->index + last->is_mark < places[place].index || places[place].offset > 0) {
        return start_again(self, self->place, 0);
    }
    return 0;
}

/*
    End all styles from this level on. They go on later, or end with the line.
*/
static int
split(LineWriter *self, Py_ssize_t place, Py_ssize_t level)
{
    while (self->reader->nodes.count > level) {
        if (write_end(self, place, str_empty)) {
            return -1;
        }
    }
    return 0;
}

/*
    Return how much is open up to the last tag or link.
*/
static Py_ssize_t
get_level(const LineWriter *self)
{
    const Array *nodes = &self->reader->nodes;
    Py_ssize_t level = nodes->count;

    while (level > 0 && ((Style **) nodes->items)[level - 1]) {
        level--;
    }
    return level;
}

/*
    Write text, which is in italics or bold if they are open. This steals the reference
    to it, which is NULL if creating it failed.
*/
static int
write_text(LineWriter *self, Py_ssize_t place, PyObject *text)
{
    PyObject *token = text ? create_token(Text, str_text, text) : NULL;

    Py_XDECREF(text);
    if (!token || start_again(self, place, 0)) {
        Py_XDECREF(token);
        return -1;
    }
    return add_token(&self->reader->additions, place, token);
}

/*
    Return a text of so many ticks.
*/
static PyObject *
create_ticks(Py_ssize_t count)
{
    PyObject *text = PyUnicode_New(count, 127);

    if (text) {
        memset(PyUnicode_DATA(text), '\'', count);
    }
    return text;
}

/*
    Write the start of what some ticks start.
*/
static int
start_style(LineWriter *self, Py_ssize_t place, Style *style)
{
    if (start_again(self, place, 0) || write_start(self, place, style)) {
        return -1;
    }
    self->styles[self->style_count++] = style;
    return 0;
}

/*
    Take a style out of those that go on, if it is one of them.
*/
static void
forget_style(LineWriter *self, const Style *style)
{
    int kept = 0, i;

    for (i = 0; i < self->style_count; i++) {
        if (self->styles[i] != style) {
            self->styles[kept++] = self->styles[i];
        }
    }
    self->style_count = kept;
}

/*
    Write the end of what some ticks end.
*/
static int
end_style(LineWriter *self, Py_ssize_t place, Style *style)
{
    const Array *nodes = &self->reader->nodes;

    if (!style->is_open) {
        // Nothing is left of it, but the ticks have to be in an empty tag
        style->is_split = 1;
        if (write_start(self, place, style)) {
            return -1;
        }
    }
    while (((Style **) nodes->items)[nodes->count - 1] != style) {
        if (write_end(self, place, str_empty)) {
            return -1;
        }
    }
    forget_style(self, style);
    return write_end(self, place, NULL);
}

/*
    Handle ticks. The first ones can be text.
*/
static int
write_ticks(LineWriter *self, const Event *event)
{
    Py_ssize_t number = event - (Event *) self->reader->events.items;
    Style *style;
    int i;

    if (event->text > 0 && write_text(self, event->before, create_ticks(event->text))) {
        return -1;
    }
    for (i = 0; i < event->style_count; i++) {
        style = (Style *) self->reader->styles.items + event->styles[i];
        if (style->end == number ? end_style(self, event->before, style)
                                 : start_style(self, event->before, style)) {
            return -1;
        }
    }
    return 0;
}

/*
    Handle a colon, which can end a term.
*/
static int
write_colon(LineWriter *self, const Event *event)
{
    if (self->style_count > 0 || !self->terms || event->depth != self->term_depth) {
        return write_text(self, event->before, Py_NewRef(str_markup_colon));
    }
    self->terms--;
    return add_tag_part(&self->reader->additions,
                        event->before,
                        TagOpenOpen,
                        str_markup_colon,
                        NULL,
                        str_tag_dd,
                        TagCloseSelfclose);
}

/*
    Handle the start of a tag or link. What ends in it cannot be around it.
*/
static int
write_open(LineWriter *self, const Event *event)
{
    Array *nodes = &self->reader->nodes;
    Py_ssize_t level = get_level(self); // All before that ends after the last tag
    Style **node;

    while (level < nodes->count && ((Style **) nodes->items)[level]->end > event->end) {
        level++;
    }
    if (split(self, event->before, level) ||
        start_again(self, event->before, event->end)) {
        return -1;
    }
    node = add_item(nodes, sizeof(Style *));
    if (!node) {
        return -1;
    }
    *node = NULL;
    return 0;
}

/*
    Handle the end of a tag or link, which can be one from another line.
*/
static int
write_close(LineWriter *self, const Event *event)
{
    Array *nodes = &self->reader->nodes;

    if (split(self, event->before, get_level(self))) {
        return -1;
    }
    nodes->count = Py_MAX(nodes->count - 1, 0);
    return 0;
}

/*
    Handle the end of a cell. What started in it does not go on after that.
*/
static int
write_close_cell(LineWriter *self, const Event *event)
{
    int i;

    for (i = self->style_count - 1; i >= 0; i--) {
        if (self->styles[i]->start > event->start) {
            forget_style(self, self->styles[i]);
        }
    }
    return write_close(self, event);
}

/*
    Handle an end tag without a start tag. It can end what ticks started.
*/
static int
write_end_tag(LineWriter *self, const Event *event)
{
    const Array *nodes = &self->reader->nodes;
    Py_ssize_t level = get_level(self);
    Style *style = NULL;
    int i;

    for (i = 0; i < self->style_count; i++) {
        if (self->styles[i]->name == event->name) {
            style = self->styles[i];
        }
    }
    if (!style) {
        return 0;
    }
    if (style->is_open) {
        while (level < nodes->count && ((Style **) nodes->items)[level] != style) {
            level++;
        }
        if (level == nodes->count) {
            return 0; // It is around a tag that goes on
        }
    }
    forget_style(self, style);
    return style->is_open ? split(self, event->before, level) : 0;
}

/*
    Handle an event.
*/
static int
write_event(LineWriter *self, const Event *event)
{
    switch (event->kind) {
    case TICKS:
        return write_ticks(self, event);
    case COLON:
        return write_colon(self, event);
    case TERM:
        self->terms = event->count;
        self->term_depth = event->depth;
        return 0;
    case OPEN:
        return write_open(self, event);
    case CLOSE:
        return write_close(self, event);
    case CLOSE_CELL:
        return write_close_cell(self, event);
    case END_TAG:
        return write_end_tag(self, event);
    }
    return 0;
}

/*
    Write all tags on the current line, which ends at a place.
*/
static int
write_line(StyleReader *reader, Py_ssize_t place)
{
    const Event *events = reader->events.items;
    LineWriter self = {.reader = reader, .place = -1};
    Py_ssize_t i;

    reader->nodes.count = 0;
    for (i = get_line(reader)->start; i < reader->events.count; i++) {
        if (go_on(&self, events[i].before)) {
            return -1;
        }
        self.place = events[i].after;
        if (write_event(&self, &events[i])) {
            return -1;
        }
    }
    return go_on(&self, place) || split(&self, place, get_level(&self)) ? -1 : 0;
}

/* The end of a line */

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
        most = find_styles(self);
        place = most < 0 ? -1 : add_place(&self->additions, index, offset);
        if (place < 0 || write_line(self, place)) {
            return -1;
        }
        line->deepest += most;
        line->opened = -1;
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

    if (get_line(self)->is_whole) {
        return 0;
    }
    text = get_text(PyList_GET_ITEM(self->source, index));
    offset = PyUnicode_FindChar(text, '\n', 0, PyUnicode_GET_LENGTH(text), 1);
    if (offset < 0) {
        return 0;
    }
    return self->lines.count == 1 ? leave_lines(self, index, offset)
                                  : end_line(self, index, offset);
}

/*
    Handle a mark. Until its line is read, all of its ticks are text.
*/
static int
handle_mark(StyleReader *self, Py_ssize_t index)
{
    PyObject *mark = PyList_GET_ITEM(self->source, index);
    Py_ssize_t place = add_place(&self->additions, index, 0);
    Event *event = place < 0 ? NULL : note(self, GET_KIND(mark), place, place);

    if (!event) {
        return -1;
    }
    event->count = event->text = GET_COUNT(mark);
    GET_PLACE(&self->additions, place)->is_mark = 1;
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
    Handle what separates two parts of a template, argument, wikilink, or tag.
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
        IS_TOKEN(PyList_GET_ITEM(self->source, index), WikilinkSeparator);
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
    Handle the start of an external link. Nothing can be added to its URL.
*/
static int
handle_link_open(StyleReader *self, Py_ssize_t index)
{
    Py_ssize_t place = add_place(&self->additions, index, 0);

    return place < 0 ? -1 : note_open(self, place, -1);
}

/*
    Handle the start of the title of an external link.
*/
static int
handle_link_separator(StyleReader *self, Py_ssize_t index)
{
    Py_ssize_t place = add_place(&self->additions, index + 1, 0);
    Py_ssize_t opened = get_line(self)->opened;

    if (place < 0) {
        return -1;
    }
    assert(opened >= 0); // No line starts or ends in a URL
    ((Event *) self->events.items)[opened].after = place;
    return 0;
}

/*
    Return whether a tag has lines of its own, or -1 if there was an error. This takes
    the index of its start or end. The name comes right after that.
*/
static int
has_lines(const StyleReader *self, Py_ssize_t index)
{
    PyObject *token = PyList_GET_ITEM(self->source, index), *name;
    int separate, parsable;

    if (PyDict_GetItemWithError(token, str_wiki_markup)) {
        return 1; // Only tables, rows, and cells have contents and wiki markup
    }
    if (get_html_name(self->source, index)) {
        return 0;
    }
    // An end tag can have spaces after its name
    name = get_text(PyList_GET_ITEM(self->source, index + 1));
    name = PyUnicode_Substring(name, 0, get_name_length(name));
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
    Py_ssize_t place = add_place(&self->additions, index, 0), *start;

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
    Py_ssize_t before, after;
    int result;

    if (handle_close(self, index)) {
        return -1;
    }
    if (self->lines.count == 0) {
        // The first mark was in a tag in one of its attributes
        self->depth++;
        return 0;
    }
    before = ((Py_ssize_t *) self->starts.items)[--self->starts.count];
    result = has_lines(self, GET_PLACE(&self->additions, before)->index);
    if (result) {
        return result < 0 ? -1 : handle_open(self);
    }
    after = add_place(&self->additions, index + 1, 0);
    return after < 0 ? -1 : note_open(self, before, after);
}

/*
    Handle the end of a tag without contents.
*/
static int
handle_tag_close_selfclose(StyleReader *self, Py_ssize_t index)
{
    PyObject *token = PyList_GET_ITEM(self->source, index);
    Py_ssize_t before, after, start;
    int name, is_invalid;
    Event *event;

    if (handle_close(self, index)) {
        return -1;
    }
    if (self->lines.count == 0) {
        return 0;
    }
    before = ((Py_ssize_t *) self->starts.items)[--self->starts.count];
    if (!PyDict_GetItemWithError(token, str_implicit)) {
        return 0;
    }
    start = GET_PLACE(&self->additions, before)->index;
    name = get_html_name(self->source, start);
    token = PyList_GET_ITEM(self->source, start);
    is_invalid = PyDict_GetItemWithError(token, str_invalid) != NULL;
    if (!name || (is_invalid && name != HTML_B && name != HTML_I)) {
        return 0;
    }
    // If it is no end tag, MediaWiki thinks that it goes on, so no term ends after it
    after = add_place(&self->additions, index + 1, 0);
    event = after < 0 ? NULL : note(self, is_invalid ? END_TAG : TERM, before, after);
    if (!event) {
        return -1;
    }
    event->name = name == HTML_B ? BOLD : ITALICS;
    return 0;
}

/*
    Handle an end tag. Its name and one more token follow.
*/
static int
handle_tag_open_close(StyleReader *self, Py_ssize_t index)
{
    int result = has_lines(self, index), name, is_cell;

    if (result) {
        return result < 0 ? -1 : handle_close(self, index);
    }
    name = get_html_name(self->source, index);
    is_cell = name == HTML_CAPTION || name == HTML_TD || name == HTML_TH;
    return note_close(self, is_cell ? CLOSE_CELL : CLOSE, index, index + 3);
}

/*
    Handle a token on the current line.
*/
static int
handle_token(StyleReader *self, Py_ssize_t index)
{
    PyObject *token = PyList_GET_ITEM(self->source, index);
    PyObject *type = (PyObject *) Py_TYPE(token);

    // The first ones are the most frequent
    if (type == Text) {
        return handle_text(self, index);
    }
    if (PyLong_CheckExact(token)) {
        return handle_mark(self, index);
    }
    if (type == TemplateParamSeparator || type == TemplateParamEquals ||
        type == WikilinkSeparator || type == ArgumentSeparator ||
        type == TagAttrStart || type == TagAttrEquals) {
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
        return handle_link_open(self, index);
    }
    if (type == ExternalLinkSeparator) {
        return handle_link_separator(self, index);
    }
    if (type == ExternalLinkClose) {
        return note_close(self, CLOSE, index, index + 1);
    }
    return 0;
}

/* All lines */

/*
    Read a line from the first mark on it, and return the index of the token after it,
    or -1 if there was an error.
*/
static Py_ssize_t
read_from(StyleReader *self, Py_ssize_t index)
{
    PyObject *token = PyList_GET_ITEM(self->source, index);

    if (start_line(self, GET_IS_WHOLE(token))) {
        return -1;
    }
    while (index < PyList_GET_SIZE(self->source)) {
        if (handle_token(self, index)) {
            return -1;
        }
        token = PyList_GET_ITEM(self->source, index);
        index += IS_TOKEN(token, TagOpenClose) ? 3 : 1;
        if (self->lines.count == 0) {
            return index;
        }
    }
    return leave_lines(self, index, 0) ? -1 : index;
}

/*
    Return how the depth changes at a token. While tokenizing, it is not known how deep
    a mark is nested, because where an HTML tag ends is only known after that.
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

/*
    Replace the marks in a list of tokens by tags for italics and bold, or by text. If
    there is an error, the list is of no use after it.
*/
int
read_styles(PyObject *tokens)
{
    StyleReader self = {.source = tokens, .additions = {.tokens = tokens}};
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
    if (index >= 0 && self.additions.places.count > 0 &&
        write_additions(&self.additions)) {
        index = -1;
    }
    free_additions(&self.additions);
    free(self.lines.items);
    free(self.events.items);
    free(self.starts.items);
    free(self.styles.items);
    free(self.nodes.items);
    return index < 0 ? -1 : 0;
}
