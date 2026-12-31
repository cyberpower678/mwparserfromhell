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

#include "tags.h"
#include "additions.h"
#include "definitions.h"
#include "tok_support.h"
#include "tokens.h"

/*
    A C version of tags.py, which stays the reference for what is done here.

    The tags of each scope are collected in a list. When the scope ends, it is found out
    what belongs together, and noted which starts and ends are missing. When all tokens
    are read, these are put into the list of tokens.
*/

/* So many tags can go on at one place, and at all places together. A page with a lot of
   headings could get very long otherwise. */
#define MAX_SPLIT 5
#define MAX_PARTS 10000

/* So many open tags are looked at to find the start of another one. A page with a lot
   of tags without an end tag could take very long otherwise. */
#define MAX_LOOKUPS 100

/* Sets of names, with a bit for the number of each */

#define SET(name)        ((uint64_t) 1 << (name))
#define IS_IN(name, set) ((int) ((set) >> (name) & 1))

#define FORMATTING       (SET(HTML_FIRST_INLINE) - SET(HTML_FIRST_FORMATTING))
#define INLINE_TAGS      (SET(HTML_FIRST_BLOCK) - SET(HTML_FIRST_INLINE))
#define BLOCKS           (SET(HTML_FIRST_OPTIONAL) - SET(HTML_FIRST_BLOCK))
#define OPTIONAL_TAGS    (SET(HTML_END) - SET(HTML_FIRST_OPTIONAL))
#define ALL_BLOCKS       (BLOCKS | OPTIONAL_TAGS)
#define NOT_FORMATTING   (INLINE_TAGS | ALL_BLOCKS)
#define ALL_TAGS         (FORMATTING | NOT_FORMATTING)

/* Tags in the text of a link or heading can belong to others outside of it. So these
   are handled like tags here, and have names like them. */
#define LINK    HTML_END
#define HEADING (HTML_END + 1)
#define TEXTS   (SET(LINK) | SET(HEADING))

/* What ends in one of these ends with it, and an end tag has no effect outside of it */
#define BORDERS (SET(HTML_CAPTION) | SET(HTML_TABLE) | SET(HTML_TD) | SET(HTML_TH))

/* If an item is in one of these, it does not end the item around that */
#define AROUND_ITEMS ((ALL_BLOCKS | SET(HEADING)) & ~SET(HTML_DIV))

/* Nothing in a table can be around these */
#define TABLE_PARTS (SET(HTML_CAPTION) | SET(HTML_TD) | SET(HTML_TH) | SET(HTML_TR))

/* These end with their paragraph */
#define IN_PARAGRAPH (INLINE_TAGS | SET(HTML_P))

/* These end in front of a heading. Others go on after it. */
#define BEFORE_HEADING                                                                 \
    (IN_PARAGRAPH | SET(HTML_H1) | SET(HTML_H2) | SET(HTML_H3) | SET(HTML_H4) |        \
     SET(HTML_H5) | SET(HTML_H6))

/* Structs */

typedef enum {
    START_TAG,
    END_TAG,
    STOP, /* where tags end that have no end tag, like the end of a paragraph */
} TagKind;

/*
    A start tag, and where what it starts ends, or an end tag, or a stop. The start and
    the end of a link or heading are handled like tags.

    The number of a tag is its index in the list of its scope. What ends a start tag
    comes after it, so it never has the number 0. This stands for none.
*/
typedef struct Tag {
    TagKind kind;
    int name;          /* what is_paired_html() returned, or LINK or HEADING */
    Py_ssize_t before; /* the number of the place before it */
    Py_ssize_t after;  /* the number of the place after it */

    /* Start tags */
    PyObject *text;   /* its name as it is in the text, which belongs to its token */
    Py_ssize_t since; /* if it is formatting, the number of its last start */
    Py_ssize_t end;   /* the number of its end tag, if there is one */
    Py_ssize_t until; /* the number of the tag that ends it if there is none */

    /* End tags */
    struct Tag *start; /* the start tag that it belongs to, if there is one */

    /* Stops */
    uint64_t ended; /* the names of the tags that end there */

    /* The index of another one in the list for all scopes: for a stop, the first tag
       that can end there, and for the end of a link or heading, its start */
    Py_ssize_t other;
} Tag;

/* Where a paragraph and a list item like "* foo" end */
typedef enum { NO_END, PARAGRAPH_END, ITEM_END } ParagraphEnd;

/*
    The tags in a parameter, a cell, or whatever else ends where it ends.

    There are also stops among them, if they are after a tag that could end there, and
    links and headings, if a tag could go on in them or after them.
*/
typedef struct {
    Py_ssize_t start; /* the index of its first tag in the list for all scopes */
    int deepest;      /* how deep other things are nested in here */
    Py_ssize_t item;  /* in a list item, the index of the first tag that is in it, or
                         -1 */
    ParagraphEnd paragraph_end; /* that of the paragraph or item, if a tag ends there */
} Scope;

/* A start tag that is being read */
typedef struct {
    Py_ssize_t index;
    int name;         /* what is_paired_html() returned */
    Py_ssize_t place; /* the number of the place before it, if it is an HTML tag */
} Start;

/* Finds the tags in a list of tokens */
typedef struct {
    PyObject *source; /* all tokens */
    Additions additions;
    Array scopes; /* what the current token is in */
    Array tags;   /* those of all these scopes, one after the other */
    Array starts; /* the start tags that are being read */
    int parts;    /* how often a tag goes on after it was split */

    /* What an end tag can belong to, for the TagWriter of the scope that ends */
    Array opened;     /* all that is open, but no formatting */
    Array formatting; /* formatting, and the borders that it is in */
} TagReader;

/*
    Pairs the tags in a scope, and writes the ends and starts that are missing. No more
    tags than there is room for get nested in each other by this. Others have no
    contents.
*/
typedef struct {
    TagReader *reader;
    Tag *tags;
    Py_ssize_t count;
    int room;
    int deepest;     /* how deep the tags are nested in each other */
    Py_ssize_t head; /* the number of the place after the last tag */

    /* What the current token is in, and what was split and goes on where something
       follows. Links and headings are among the first. Only write_start() adds a tag,
       and only if there is room for it besides these. Others are moved from one list to
       the other, or removed. There is less room than MAX_DEPTH, and one less for each
       link or heading that they can be in, so neither list can get longer than that. */
    int node_count;
    int waiting_count;
    Tag *nodes[MAX_DEPTH];
    Tag *waiting[MAX_DEPTH];
} TagWriter;

/* Names */

/*
    Return the length of the name of a tag. An end tag can have spaces after it. The
    first of them is a plain one, and any other can follow after that.
*/
Py_ssize_t
get_name_length(PyObject *text)
{
    Py_ssize_t length = 0, end = PyUnicode_GET_LENGTH(text);

    while (length < end && !is_space(PyUnicode_READ_CHAR(text, length))) {
        length++;
    }
    return length;
}

/*
    Return the number of the HTML tag that starts or ends at an index, or 0 if it is
    another one.
*/
int
get_html_name(PyObject *tokens, Py_ssize_t index)
{
    PyObject *text;

    if (PyDict_GetItemWithError(PyList_GET_ITEM(tokens, index), str_wiki_markup)) {
        return 0;
    }
    text = get_text(PyList_GET_ITEM(tokens, index + 1));
    return is_paired_html(text, 0, get_name_length(text));
}

/* The rules */

/*
    Return which tags a start tag ends, and store those that protect what they are in.
*/
static uint64_t
get_ended(int name, uint64_t *protected)
{
    switch (name) {
    case HTML_TABLE:
        *protected = BORDERS & ~SET(HTML_TABLE);
        return SET(HTML_P) | SET(HTML_TABLE);
    case HTML_LI:
        *protected = AROUND_ITEMS;
        return SET(HTML_LI) | SET(HTML_P);
    case HTML_DD:
    case HTML_DT:
        *protected = AROUND_ITEMS;
        return SET(HTML_DD) | SET(HTML_DT) | SET(HTML_P);
    case HTML_TD:
    case HTML_TH:
        *protected = SET(HTML_TABLE) | SET(HTML_TR);
        return SET(HTML_CAPTION) | SET(HTML_TD) | SET(HTML_TH);
    case HTML_CAPTION:
    case HTML_TR:
        *protected = SET(HTML_TABLE);
        return SET(HTML_CAPTION) | SET(HTML_TD) | SET(HTML_TH) | SET(HTML_TR);
    default:
        *protected = BORDERS;
        return IS_IN(name, BLOCKS) ? SET(HTML_P) : 0;
    }
}

/*
    Return which tags protect a start tag outside of them from an end tag.
*/
static uint64_t
get_protecting(int name)
{
    switch (name) {
    case HTML_LI:
        return BORDERS | SET(HTML_OL) | SET(HTML_UL);
    case HTML_TR:
        return SET(HTML_TABLE);
    case HTML_TABLE:
        return 0;
    default:
        return IS_IN(name, INLINE_TAGS) ? ALL_BLOCKS | SET(HEADING) : BORDERS;
    }
}

/* What belongs together */

/*
    Add a start tag to a list of those that an end tag can belong to.
*/
static int
add_opened(Array *opened, Tag *tag)
{
    Tag **item = add_item(opened, sizeof(Tag *));

    if (!item) {
        return -1;
    }
    *item = tag;
    return 0;
}

/*
    Return the index of the last tag in such a list that is looked at.
*/
static Py_ssize_t
get_lowest(const Array *opened)
{
    return Py_MAX(opened->count - MAX_LOOKUPS, 0);
}

/*
    End all from this level on at the tag with a number.
*/
static void
close_tags(TagWriter *self, Py_ssize_t level, Py_ssize_t number)
{
    Array *formatting = &self->reader->formatting, *opened = &self->reader->opened;
    Tag **closed = (Tag **) opened->items + level, **items = formatting->items;
    Tag *border = NULL, *tag;
    Py_ssize_t count = opened->count - level, i;

    if (count == 0) {
        return;
    }
    opened->count = level;
    for (i = 0; i < count; i++) {
        closed[i]->until = number;
        if (!border && IS_IN(closed[i]->name, BORDERS)) {
            border = closed[i];
        }
    }
    while (border) {
        tag = items[--formatting->count];
        tag->until = tag->until ? tag->until : number;
        if (tag == border) {
            break;
        }
    }
    for (i = formatting->count - 1; i >= get_lowest(formatting); i--) {
        if (items[i]->since < closed[0] - self->tags) {
            break;
        }
        items[i]->since = number; // It goes on after what it started in
    }
}

/*
    End inline tags like <span> in formatting that ends. If there is a block among them,
    they go on, and the formatting gets split.
*/
static void
close_inline(TagWriter *self, const Tag *start, Py_ssize_t number)
{
    const Array *opened = &self->reader->opened;
    Py_ssize_t first = opened->count, level;
    const Tag *other;

    for (level = first - 1; level >= get_lowest(opened); level--) {
        other = ((Tag **) opened->items)[level];
        if (other - self->tags <= start->since) {
            break;
        }
        if (!IS_IN(other->name, INLINE_TAGS) && other->name != LINK) {
            return;
        }
        first = level;
    }
    close_tags(self, first, number);
}

/*
    End formatting that started after a tag at another one, if it has no end tag.
*/
static void
end_formatting(TagWriter *self, const Tag *since, const Tag *until)
{
    const Array *formatting = &self->reader->formatting;
    Py_ssize_t i;
    Tag *tag;

    for (i = formatting->count - 1; i >= get_lowest(formatting); i--) {
        tag = ((Tag **) formatting->items)[i];
        if (tag <= since) {
            break;
        }
        tag->until = tag->until ? tag->until : until - self->tags;
    }
}

/*
    Read a start tag. What ends there without an end tag gets its number.
*/
static int
match_start(TagWriter *self, Tag *tag)
{
    Array *formatting = &self->reader->formatting, *opened = &self->reader->opened;
    uint64_t ended, protected;
    Py_ssize_t first = -1, level;
    int name;

    tag->since = tag - self->tags;
    if (IS_IN(tag->name, FORMATTING)) {
        return add_opened(formatting, tag);
    }
    ended = get_ended(tag->name, &protected);
    if (ended) {
        for (level = opened->count - 1; level >= get_lowest(opened); level--) {
            name = ((Tag **) opened->items)[level]->name;
            if (IS_IN(name, ended)) {
                first = level;
            } else if (IS_IN(name, protected)) {
                if (IS_IN(tag->name, TABLE_PARTS)) {
                    first = level + 1;
                    end_formatting(self, ((Tag **) opened->items)[level], tag);
                }
                break;
            }
        }
    }
    if (first >= 0) {
        close_tags(self, first, tag - self->tags);
    }
    if (tag->name == HEADING) {
        for (level = formatting->count - 1; level >= get_lowest(formatting); level--) {
            ((Tag **) formatting->items)[level]->since = tag->since; // It starts again
        }
    }
    return add_opened(opened, tag) ||
           (IS_IN(tag->name, BORDERS) && add_opened(formatting, tag));
}

/*
    Read the end of a link or heading, and end all that started in it.
*/
static void
match_text_end(TagWriter *self, Tag *tag)
{
    const Array *opened = &self->reader->opened;
    Py_ssize_t level = opened->count;

    tag->start = (Tag *) self->reader->tags.items + tag->other;
    tag->start->end = tag - self->tags;
    while (level > 0 && ((Tag **) opened->items)[level - 1] >= tag->start) {
        level--;
    }
    close_tags(self, level, tag->start->end);
}

/*
    Read an end tag, and find the start tag that it belongs to.
*/
static void
match_end(TagWriter *self, Tag *tag)
{
    int is_formatting = IS_IN(tag->name, FORMATTING);
    Array *opened = is_formatting ? &self->reader->formatting : &self->reader->opened;
    uint64_t protecting = get_protecting(tag->name);
    Py_ssize_t number = tag - self->tags, level;
    Tag **items = opened->items, *other;

    for (level = opened->count - 1; level >= get_lowest(opened); level--) {
        other = items[level];
        if (other->name == tag->name) {
            tag->start = other;
            other->end = number;
            if (is_formatting) {
                opened->count--;
                memmove(&items[level],
                        &items[level + 1],
                        (opened->count - level) * sizeof(Tag *));
                close_inline(self, other, number);
            } else {
                close_tags(self, level, number);
            }
            return;
        }
        if (IS_IN(other->name, protecting)) {
            return;
        }
    }
}

/* What is missing */

/*
    Return the index of the token that comes after a place.
*/
static Py_ssize_t
get_index(const TagWriter *self, Py_ssize_t place)
{
    return GET_PLACE(&self->reader->additions, place)->index;
}

/*
    Add the start or the end of a tag at a place. It is not in the text, so its name is
    that of the start tag.
*/
static int
add_part(TagWriter *self,
         Py_ssize_t place,
         const Tag *tag,
         PyObject *first,
         PyObject *flag,
         PyObject *last)
{
    Additions *additions = &self->reader->additions;

    return add_tag_part(additions, place, first, NULL, flag, tag->text, last);
}

/*
    Replace a token. This steals the reference to the new one, which is NULL if creating
    it failed.
*/
static int
replace_token(TagWriter *self, Py_ssize_t index, PyObject *token)
{
    return token ? PyList_SetItem(self->reader->source, index, token) : -1;
}

/*
    Replace the last token of a tag, which has no contents.
*/
static int
write_selfclose(TagWriter *self, Py_ssize_t index, PyObject *padding)
{
    PyObject *token = create_token(TagCloseSelfclose, str_padding, padding);

    if (token && PyDict_SetItem(token, str_implicit, Py_True)) {
        Py_CLEAR(token);
    }
    return replace_token(self, index, token);
}

/*
    Return whether a tag ends in front of the one with a number.
*/
static int
ends_before(const Tag *tag, Py_ssize_t number)
{
    Py_ssize_t end = tag->end ? tag->end : tag->until;

    return end && end < number;
}

/*
    Return whether a tag has no end tag and ends at another one, or at a stop.
*/
static int
ends_at(const TagWriter *self, const Tag *tag, const Tag *place)
{
    if (tag->end) {
        return 0;
    }
    if (place->kind == STOP) {
        return IS_IN(tag->name, place->ended) &&
               tag - (Tag *) self->reader->tags.items >= place->other;
    }
    return tag->until == place - self->tags;
}

/*
    Go on inside of a tag.
*/
static void
open_tag(TagWriter *self, Tag *tag)
{
    assert(self->node_count < MAX_DEPTH);
    self->nodes[self->node_count++] = tag;
    self->deepest = Py_MAX(self->deepest, self->node_count);
}

/*
    Write the start of a tag that goes on after it was split.
*/
static int
write_split(TagWriter *self, Tag *tag, Py_ssize_t place)
{
    self->reader->parts++;
    if (add_part(self, place, tag, TagOpenOpen, str_continued, TagCloseOpen)) {
        return -1;
    }
    open_tag(self, tag);
    return 0;
}

/*
    Start what waits again, unless it ends before the tag with a number.
*/
static int
start_again(TagWriter *self, Py_ssize_t place, Py_ssize_t until)
{
    int count = 0, kept = 0, i;
    Tag *tag;

    if (self->reader->parts >= MAX_PARTS) {
        self->waiting_count = 0;
    }
    for (i = 0; i < self->waiting_count; i++) {
        count += !ends_before(self->waiting[i], until);
    }
    for (i = 0; i < self->waiting_count; i++) {
        tag = self->waiting[i];
        if (ends_before(tag, until)) {
            self->waiting[kept++] = tag;
        } else if (count-- <= MAX_SPLIT && write_split(self, tag, place)) {
            return -1;
        }
    }
    self->waiting_count = kept;
    return 0;
}

/*
    Go on with what is before a place, if there is something.
*/
static int
go_on(TagWriter *self, Py_ssize_t place)
{
    if (self->head < place) {
        if (start_again(self, self->head, 0)) {
            return -1;
        }
        self->head = place;
    }
    return 0;
}

/*
    End all from this level on at a place where they have no end tag.
*/
static int
split(TagWriter *self, int level, Py_ssize_t place)
{
    int count = self->node_count - level;
    const Tag *tag;

    assert(count + self->waiting_count <= MAX_DEPTH);
    memmove(self->waiting + count, self->waiting, self->waiting_count * sizeof(Tag *));
    memcpy(self->waiting, self->nodes + level, count * sizeof(Tag *));
    self->waiting_count += count;
    while (self->node_count > level) {
        tag = self->nodes[--self->node_count];
        if (add_part(self, place, tag, TagOpenClose, str_implicit, TagCloseClose)) {
            return -1;
        }
    }
    return 0;
}

/*
    End what has no end tag, and ends in front of this one, which can also be a stop.
*/
static int
end_others(TagWriter *self, const Tag *tag)
{
    int ended = self->node_count, kept = 0, i;

    for (i = self->node_count - 1; i >= 0; i--) {
        if (ends_at(self, self->nodes[i], tag)) {
            ended = i;
        } else if (tag->kind == STOP && !IS_IN(self->nodes[i]->name, FORMATTING)) {
            break; // It is in this one
        }
    }
    if (split(self, ended, tag->before)) {
        return -1;
    }
    for (i = 0; i < self->waiting_count; i++) {
        if (!ends_at(self, self->waiting[i], tag)) {
            self->waiting[kept++] = self->waiting[i];
        }
    }
    self->waiting_count = kept;
    return 0;
}

/*
    Return how many tags have a heading in them. Others are split there. These have an
    end tag after it, or are around a block that has one.
*/
static int
get_heading_level(const TagWriter *self, const Tag *heading)
{
    int level = self->node_count, i;
    const Tag *tag;

    for (i = level - 1; i >= 0; i--) {
        tag = self->nodes[i];
        if (!tag->end || tag->end < heading->end) {
            level = i;
        } else if (!IS_IN(tag->name, FORMATTING)) {
            break; // It is in this one
        }
    }
    return level;
}

/*
    Write a start tag.
*/
static int
write_start(TagWriter *self, Tag *tag)
{
    int level = 0, failed;
    Py_ssize_t until, index;
    PyObject *token;

    self->head = tag->after;
    if (!IS_IN(tag->name, TEXTS) &&
        (self->node_count + self->waiting_count >= self->room ||
         (!tag->end && IS_IN(tag->name, OPTIONAL_TAGS)))) {
        index = get_index(self, tag->after) - 1;
        token = PyList_GET_ITEM(self->reader->source, index);
        return write_selfclose(
            self, index, PyDict_GetItemWithError(token, str_padding));
    }
    if (IS_IN(tag->name, FORMATTING)) {
        failed = start_again(self, tag->before, 0);
    } else if (tag->name == HEADING) {
        failed = split(self, get_heading_level(self, tag), tag->before);
    } else {
        until = tag->end ? tag->end : tag->until ? tag->until : self->count;
        // What ends in this tag cannot be around it
        while (level < self->node_count && !ends_before(self->nodes[level], until)) {
            level++;
        }
        failed =
            split(self, level, tag->before) || start_again(self, tag->before, until);
    }
    if (failed) {
        return -1;
    }
    open_tag(self, tag);
    return 0;
}

/*
    Write an end tag that ends nothing. It becomes a tag without contents.
*/
static int
write_invalid(TagWriter *self, const Tag *tag)
{
    Py_ssize_t index = get_index(self, tag->before), length;
    PyObject *text = get_text(PyList_GET_ITEM(self->reader->source, index + 1));
    PyObject *name, *padding;
    int failed;

    length = get_name_length(text);
    name = PyUnicode_Substring(text, 0, length);
    padding =
        name ? PyUnicode_Substring(text, length, PyUnicode_GET_LENGTH(text)) : NULL;
    failed =
        !padding ||
        replace_token(self, index, create_token(TagOpenOpen, str_invalid, Py_True)) ||
        replace_token(self, index + 1, create_token(Text, str_text, name)) ||
        write_selfclose(self, index + 2, padding);
    Py_XDECREF(name);
    Py_XDECREF(padding);
    return failed;
}

/*
    Write an end tag.
*/
static int
write_end(TagWriter *self, const Tag *tag)
{
    Tag *start = tag->start, **waiting = self->waiting;
    int i;

    self->head = tag->after;
    for (i = 0; i < self->waiting_count; i++) {
        if (waiting[i] == start) {
            // Nothing is left of it, but the end tag has to be in an empty tag
            self->waiting_count--;
            memmove(&waiting[i],
                    &waiting[i + 1],
                    (self->waiting_count - i) * sizeof(Tag *));
            if (write_split(self, start, tag->before)) {
                return -1;
            }
            break;
        }
    }
    for (i = self->node_count - 1; i >= 0; i--) {
        if (self->nodes[i] == start) {
            if (split(self, i + 1, tag->before)) {
                return -1;
            }
            self->node_count--;
            return 0;
        }
    }
    return write_invalid(self, tag);
}

/*
    Pair the tags of the current scope, which ends at a place, and write what is
    missing. Return how deep they are nested in each other, or -1 if there was an error.
*/
static int
write_tags(TagReader *reader, Py_ssize_t start, Py_ssize_t place, int room)
{
    Tag *tags = (Tag *) reader->tags.items + start, *tag;
    Tag *end = (Tag *) reader->tags.items + reader->tags.count;
    TagWriter self;

    self.reader = reader;
    self.tags = tags;
    self.count = end - tags;
    self.room = room;
    self.head = tags->before;
    self.deepest = self.node_count = self.waiting_count = 0;
    reader->opened.count = reader->formatting.count = 0;
    for (tag = tags; tag < end; tag++) {
        if (tag->kind == START_TAG && match_start(&self, tag)) {
            return -1;
        }
        if (tag->kind == END_TAG) {
            if (IS_IN(tag->name, TEXTS)) {
                match_text_end(&self, tag);
            } else {
                match_end(&self, tag);
            }
        }
    }
    for (tag = tags; tag < end; tag++) {
        if (go_on(&self, tag->before) || end_others(&self, tag)) {
            return -1;
        }
        if (tag->kind == START_TAG && write_start(&self, tag)) {
            return -1;
        }
        if (tag->kind == END_TAG && write_end(&self, tag)) {
            return -1;
        }
    }
    if (go_on(&self, place) || split(&self, 0, place)) {
        return -1;
    }
    return self.deepest;
}

/* Reading */

/*
    Return the current scope.
*/
static Scope *
get_scope(const TagReader *self)
{
    return (Scope *) self->scopes.items + self->scopes.count - 1;
}

/*
    Go on with what is nested in the current scope.
*/
static inline int
enter_scope(TagReader *self)
{
    Scope *scope = add_item(&self->scopes, sizeof(Scope));

    if (!scope) {
        return -1;
    }
    scope->start = self->tags.count;
    scope->deepest = 0;
    scope->item = -1;
    scope->paragraph_end = NO_END;
    return 0;
}

/*
    Add the place before the line ends in front of an index, if there are any, and
    return its number, or -1 if there was an error.

    An end tag there does not get in the way of a cell or heading that follows, which
    can have spaces and comments before it on its line.
*/
static Py_ssize_t
add_line_end(TagReader *self, Py_ssize_t index)
{
    Py_ssize_t last, offset, length;
    PyObject *token, *text;
    Py_UCS4 this;

    for (last = index - 1; last >= 0; last--) {
        token = PyList_GET_ITEM(self->source, last);
        if (IS_TOKEN(token, CommentEnd)) {
            while (!IS_TOKEN(PyList_GET_ITEM(self->source, last), CommentStart)) {
                last--;
            }
            continue;
        }
        if (!IS_TOKEN(token, Text)) {
            break;
        }
        text = get_text(token);
        offset = -1;
        for (length = PyUnicode_GET_LENGTH(text); length > 0; length--) {
            this = PyUnicode_READ_CHAR(text, length - 1);
            if (this == '\n') {
                offset = length - 1;
            } else if (this != ' ' && this != '\t') {
                break;
            }
        }
        if (offset >= 0) {
            return add_place(&self->additions, last, offset);
        }
        if (length > 0) {
            break;
        }
    }
    return add_place(&self->additions, index, 0);
}

/*
    Add the place after the line end that follows an index, if there is one, and return
    its number, or -1 if there was an error.

    A start tag there does not get in the way of the heading before it, which can have
    spaces and comments after it on its line.
*/
static Py_ssize_t
add_line_start(TagReader *self, Py_ssize_t index)
{
    Py_ssize_t size = PyList_GET_SIZE(self->source), next, offset, length;
    PyObject *token, *text;
    Py_UCS4 this = 0;

    for (next = index; next < size; next++) {
        token = PyList_GET_ITEM(self->source, next);
        if (IS_TOKEN(token, CommentStart)) {
            while (!IS_TOKEN(PyList_GET_ITEM(self->source, next), CommentEnd)) {
                next++;
            }
            continue;
        }
        if (!IS_TOKEN(token, Text)) {
            break;
        }
        text = get_text(token);
        length = PyUnicode_GET_LENGTH(text);
        for (offset = 0; offset < length; offset++) {
            this = PyUnicode_READ_CHAR(text, offset);
            if (this != ' ' && this != '\t') {
                break;
            }
        }
        if (offset == length) {
            continue;
        }
        if (this != '\n') {
            break;
        }
        return offset + 1 < length ? add_place(&self->additions, next, offset + 1)
                                   : add_place(&self->additions, next + 1, 0);
    }
    return add_place(&self->additions, index, 0);
}

/*
    Write the tags of the current scope, which ends at an index.
*/
static int
write_scope(TagReader *self, Py_ssize_t index)
{
    Scope *scope = get_scope(self);
    int room = MAX_DEPTH - (int) self->scopes.count - scope->deepest, deepest;
    Py_ssize_t place = add_line_end(self, index);

    deepest = place < 0 ? -1 : write_tags(self, scope->start, place, room);
    if (deepest < 0) {
        return -1;
    }
    scope->deepest += deepest;
    self->tags.count = scope->start;
    return 0;
}

/*
    Go back to what the current scope is nested in. It ends at an index.
*/
static inline int
leave_scope(TagReader *self, Py_ssize_t index)
{
    Scope *scope = get_scope(self);

    if (self->tags.count > scope->start && write_scope(self, index)) {
        return -1;
    }
    self->scopes.count--;
    if (self->scopes.count > 0) {
        scope[-1].deepest = Py_MAX(scope[-1].deepest, scope->deepest + 1);
    }
    return 0;
}

/*
    Add a tag to the current scope and return it to have its other values set, or return
    NULL if there was an error. This takes the number of the place before it, or -1 if
    there was an error when that was added.
*/
static Tag *
add_tag(TagReader *self, TagKind kind, int name, Py_ssize_t place)
{
    Tag *tag = place < 0 ? NULL : add_item(&self->tags, sizeof(Tag));

    if (!tag) {
        return NULL;
    }
    memset(tag, 0, sizeof(Tag));
    tag->kind = kind;
    tag->name = name;
    tag->before = place;
    return tag;
}

/*
    Handle what separates two scopes, like the parameters of a template.
*/
static int
handle_separator(TagReader *self, Py_ssize_t index)
{
    return leave_scope(self, index) || enter_scope(self);
}

/*
    Go on with a link or heading, whose text starts after an index. This takes the
    number of the place before it.
*/
static int
enter_text(TagReader *self, int name, Py_ssize_t place, Py_ssize_t index)
{
    Tag *tag = add_tag(self, START_TAG, name, place);

    if (!tag) {
        return -1;
    }
    tag->after = add_place(&self->additions, index + 1, 0);
    return tag->after < 0 ? -1 : enter_scope(self);
}

/*
    Handle the start of a link.
*/
static inline int
handle_link_open(TagReader *self, Py_ssize_t index)
{
    return enter_text(self, LINK, add_place(&self->additions, index, 0), index);
}

/*
    Handle the start of the text of a link.
*/
static int
handle_link_separator(TagReader *self, Py_ssize_t index)
{
    Tag *link;

    if (leave_scope(self, index)) {
        return -1;
    }
    if (self->scopes.count > 0) { // Parsing can also start in the title of the link
        link = (Tag *) self->tags.items + self->tags.count - 1;
        link->after = add_place(&self->additions, index + 1, 0);
        if (link->after < 0) {
            return -1;
        }
    }
    return enter_scope(self);
}

/*
    Handle the end of a link or heading. What it is in has its tags too, so they stay in
    the list, if there is any that could go on.
*/
static int
handle_text_end(TagReader *self, Py_ssize_t index)
{
    const Scope *text = get_scope(self);
    Py_ssize_t start = text->start - 1;
    int name = ((Tag *) self->tags.items)[start].name;
    Scope *scope;
    Tag *tag;

    self->scopes.count--;
    scope = get_scope(self);
    scope->deepest = Py_MAX(scope->deepest, text->deepest + 1);
    if (self->tags.count == start + 1 && (name == LINK || start == scope->start)) {
        self->tags.count--;
        return 0;
    }
    tag = add_tag(self, END_TAG, name, add_line_end(self, index));
    if (!tag) {
        return -1;
    }
    tag->other = start;
    tag->after = name == LINK ? add_place(&self->additions, index + 1, 0)
                              : add_line_start(self, index + 1);
    return tag->after < 0 ? -1 : 0;
}

/*
    Note that tags end at a place if they have no end tag. This takes their names, and
    the index of the first one that can.
*/
static int
add_stop(TagReader *self, Py_ssize_t place, uint64_t ended, Py_ssize_t first)
{
    Tag *tag = add_tag(self, STOP, 0, place);

    if (!tag) {
        return -1;
    }
    tag->ended = ended;
    tag->other = first;
    return 0;
}

/*
    Note that a paragraph or list item with an open tag ends at a place.
*/
static int
end_paragraph(TagReader *self, Py_ssize_t place)
{
    Scope *scope = get_scope(self);
    int is_item = scope->paragraph_end == ITEM_END;

    scope->paragraph_end = NO_END;
    return is_item ? add_stop(self, place, NOT_FORMATTING, scope->item)
                   : add_stop(self, place, IN_PARAGRAPH, 0);
}

/*
    Note that all tags end in front of an index, if they have no end tag.
*/
static int
end_all(TagReader *self, Py_ssize_t index)
{
    if (self->tags.count == get_scope(self)->start) {
        return 0;
    }
    return add_stop(self, add_line_end(self, index), ALL_TAGS, 0);
}

/*
    Return the index of the first line end in a text after another index, or a negative
    number if there is none.
*/
static Py_ssize_t
find_line_end(PyObject *text, Py_ssize_t start)
{
    return PyUnicode_FindChar(text, '\n', start, PyUnicode_GET_LENGTH(text), 1);
}

/*
    Handle text, which can have the end of a paragraph or list item in it.
*/
static int
handle_text(TagReader *self, PyObject *token, Py_ssize_t index)
{
    PyObject *text = get_text(token);
    Py_ssize_t length = PyUnicode_GET_LENGTH(text), line_end, offset, next;
    Scope *scope = get_scope(self);
    Py_UCS4 this = 0;
    int failed;

    if (scope->paragraph_end == NO_END && scope->item < 0) {
        return 0;
    }
    line_end = offset = find_line_end(text, 0);
    while (scope->paragraph_end == PARAGRAPH_END && offset >= 0) {
        // This is only the end if there is nothing but spaces on the next line
        for (next = offset + 1; next < length; next++) {
            this = PyUnicode_READ_CHAR(text, next);
            if (this != ' ' && this != '\t') {
                break;
            }
        }
        if (next < length && this == '\n') {
            break;
        }
        offset = find_line_end(text, next);
    }
    failed = scope->paragraph_end != NO_END && offset >= 0 &&
             end_paragraph(self, add_place(&self->additions, index, offset));
    if (line_end >= 0) {
        scope->item = -1;
    }
    return failed;
}

/*
    Handle the start of a heading.
*/
static int
handle_heading_start(TagReader *self, Py_ssize_t index)
{
    Py_ssize_t place = add_line_end(self, index);
    Scope *scope = get_scope(self);

    if (self->tags.count > scope->start) {
        if (add_stop(self, place, BEFORE_HEADING, 0)) {
            return -1;
        }
        scope->paragraph_end = NO_END;
    }
    return enter_text(self, HEADING, place, index);
}

/*
    Handle the start of a tag, which can be a list marker or a part of a table.
*/
static int
handle_tag_open_open(TagReader *self, PyObject *token, Py_ssize_t index)
{
    PyObject *markup = PyDict_GetItemWithError(token, str_wiki_markup);
    Scope *scope = get_scope(self);
    Start *start;
    Py_UCS4 first;
    int failed;

    if (markup) {
        first = PyUnicode_READ_CHAR(markup, 0);
        if (first == '|' || first == '!') {
            failed = end_all(self, index);
        } else {
            failed = scope->paragraph_end != NO_END &&
                     end_paragraph(self, add_line_end(self, index));
        }
        if (failed) {
            return -1;
        }
        if (first == '*' || first == '#' || first == ';' || first == ':') {
            scope->item = self->tags.count;
        }
    }
    start = add_item(&self->starts, sizeof(Start));
    if (!start) {
        return -1;
    }
    start->index = index;
    start->name = markup ? 0 : get_html_name(self->source, index);
    start->place = start->name ? add_place(&self->additions, index, 0) : 0;
    return start->place < 0 ? -1 : enter_scope(self);
}

/*
    Handle the end of a start tag.
*/
static int
handle_tag_close_open(TagReader *self, Py_ssize_t index)
{
    const Start *start = (Start *) self->starts.items + --self->starts.count;
    Scope *scope;
    Tag *tag;

    if (leave_scope(self, index)) {
        return -1;
    }
    if (!start->name) {
        return enter_scope(self);
    }
    tag = add_tag(self, START_TAG, start->name, start->place);
    if (!tag) {
        return -1;
    }
    scope = get_scope(self);
    tag->text = get_text(PyList_GET_ITEM(self->source, start->index + 1));
    tag->after = add_place(&self->additions, index + 1, 0);
    if (tag->after < 0) {
        return -1;
    }
    if (scope->item >= 0) {
        scope->paragraph_end = ITEM_END;
    } else if (IS_IN(tag->name, IN_PARAGRAPH)) {
        scope->paragraph_end = PARAGRAPH_END;
    }
    return 0;
}

/*
    Handle the end of a tag without contents.
*/
static int
handle_tag_close_selfclose(TagReader *self, Py_ssize_t index)
{
    self->starts.count--;
    return leave_scope(self, index);
}

/*
    Handle an end tag. Its name and one more token follow.
*/
static int
handle_tag_open_close(TagReader *self, Py_ssize_t index)
{
    int name = get_html_name(self->source, index);
    Tag *tag;

    if (!name) {
        return leave_scope(self, index);
    }
    tag = add_tag(self, END_TAG, name, add_place(&self->additions, index, 0));
    if (!tag) {
        return -1;
    }
    tag->after = add_place(&self->additions, index + 3, 0);
    return tag->after < 0 ? -1 : 0;
}

/*
    Handle a token.
*/
static int
handle_token(TagReader *self, PyObject *token, Py_ssize_t index)
{
    PyObject *type = (PyObject *) Py_TYPE(token);

    // The first ones are the most frequent
    if (type == Text) {
        return handle_text(self, token, index);
    }
    if (type == TemplateParamSeparator || type == TemplateParamEquals ||
        type == TagAttrStart || type == TagAttrEquals || type == ArgumentSeparator) {
        return handle_separator(self, index);
    }
    if (type == WikilinkOpen || type == ExternalLinkOpen) {
        return handle_link_open(self, index);
    }
    if (type == WikilinkSeparator || type == ExternalLinkSeparator) {
        return handle_link_separator(self, index);
    }
    if (type == WikilinkClose || type == ExternalLinkClose || type == HeadingEnd) {
        return handle_text_end(self, index);
    }
    if (type == TagOpenOpen) {
        return handle_tag_open_open(self, token, index);
    }
    if (type == TagCloseOpen) {
        return handle_tag_close_open(self, index);
    }
    if (type == TagOpenClose) {
        return handle_tag_open_close(self, index);
    }
    if (type == TagCloseSelfclose) {
        return handle_tag_close_selfclose(self, index);
    }
    if (type == TemplateOpen || type == ArgumentOpen || type == CommentStart) {
        return enter_scope(self);
    }
    if (type == TemplateClose || type == ArgumentClose || type == CommentEnd) {
        return leave_scope(self, index);
    }
    if (type == HeadingStart) {
        return handle_heading_start(self, index);
    }
    return 0;
}

/*
    Give each HTML tag in a list of tokens an end, or no contents. Nothing gets nested
    too deep by this. If there is an error, the list is of no use after it.
*/
int
pair_tags(PyObject *tokens)
{
    TagReader self = {.source = tokens, .additions = {.tokens = tokens}};
    Py_ssize_t size = PyList_GET_SIZE(tokens), index = 0;
    int failed = enter_scope(&self);
    PyObject *token;

    while (!failed && index < size) {
        token = PyList_GET_ITEM(tokens, index);
        failed = handle_token(&self, token, index);
        // The name of an end tag and one more token belong to it
        index += IS_TOKEN(token, TagOpenClose) ? 3 : 1;
    }
    failed = failed || leave_scope(&self, index);
    if (!failed && self.additions.added.count > 0) {
        failed = write_additions(&self.additions);
    }
    free_additions(&self.additions);
    free(self.scopes.items);
    free(self.tags.items);
    free(self.starts.items);
    free(self.opened.items);
    free(self.formatting.items);
    return failed ? -1 : 0;
}
