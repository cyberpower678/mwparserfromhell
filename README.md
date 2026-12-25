# mwparserfromhell, before and after

With the branch [`c-tree`](https://github.com/cyberpower678/mwparserfromhell/tree/c-tree), parsing 3,000 random articles of the English Wikipedia takes **0.74 seconds instead of 5.26**. The trees are the same as before, for
3,240 real pages and 240,352 made-up or damaged strings.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="charts/steps-dark.svg">
  <img src="charts/steps-light.svg" width="760" alt="Seconds to parse 3,000 articles. The numbers are in the table under Parsing.">
</picture>

- That is **7 times** as fast on my Mac (Apple M5 Pro), and **9 to 11 times** on GitHub's Linux, Windows and Intel Mac machines.
- A whole bot job (parse an article, add the missing archive links, turn it back into text) is **4 times** as fast on my Mac and about 5 times on GitHub's machines.
- Searching and changing a tree is mostly **2 times** as fast, with the Python-only branch [`faster-python`](https://github.com/cyberpower678/mwparserfromhell/tree/faster-python) already.
- On free-threaded Python, 12 threads parse 22,900 articles a second. Main does best with four threads: 585.
- The price: 2,685 new lines of C for 1,629 old ones, and [a few changes in behavior](#what-it-costs). Memory stays about the same.
- It does what [#41](https://github.com/earwig/mwparserfromhell/issues/41) suggested in 2013. See also [the other open issues and pull requests](#open-issues-and-pull-requests).

"Main" is the library's main branch of 22 December 2026 ([`8375823`](https://github.com/earwig/mwparserfromhell/commit/83758238bd392847816d269652e60eddc1561949)). The released 0.7.3 is just as fast as that.

## The branches

| Branch | What it does | Based on | Build |
|---|---|---|---|
| [`crash-fixes`](https://github.com/cyberpower678/mwparserfromhell/tree/crash-fixes) | Fixes crashes and wrong results in the C tokenizer | main | [run](https://github.com/cyberpower678/mwparserfromhell/actions/runs/51691595724) |
| [`faster-python`](https://github.com/cyberpower678/mwparserfromhell/tree/faster-python) | Lets the builder, `filter()`, `replace()` and similar code do less work. Python only | main | [run](https://github.com/cyberpower678/mwparserfromhell/actions/runs/51796530727) |
| [`c-tree`](https://github.com/cyberpower678/mwparserfromhell/tree/c-tree) | Keeps text and tokens in C, builds the tree in C, and turns it back into text in C | main, with the other two in it | [run](https://github.com/cyberpower678/mwparserfromhell/actions/runs/51796533337) |

They return the same as main, except for the [bugs they fix](#bugs-fixed-on-the-way) and a new limit for headings, which is in the same list.

The builds show as failed only because GitHub had no Mac with an Apple chip for the last job. All other jobs pass, with Python 3.11 to 3.15. On my Mac, which has such a chip, the tests pass with 3.12, 3.14 and 3.15.

## Parsing

On main, the C tokenizer makes a Python object for every token, and the builder, which is Python code, turns them into nodes. The builder takes 85% of the time. `faster-python` makes it cheaper.
`c-tree` goes from the text to the tree in C, without a Python object for any token.

<!-- table steps -->
| Version | 3,000 articles, seconds | One article, on average | Times as fast as main | Lines of C |
| --- | ---: | ---: | ---: | ---: |
| 0.7.3 from PyPI | 5.28 | 1.76 ms | no difference | 6,288 |
| **main** (`8375823`) | 5.26 | 1.75 ms |  | 6,289 |
| `crash-fixes` | 5.25 | 1.75 ms | no difference | 6,325 |
| `faster-python` | 3.35 | 1.12 ms | 1.6 | 6,289 |
| `c-tree`, first step: text and tokens in C | 2.89 | 0.96 ms | 1.8 | 6,065 |
| `c-tree`, second step: the tree in C too | 0.73 | 0.24 ms | 7.2 | 6,848 |
| **`c-tree`**, with the last step: tree to text in C | 0.74 | 0.25 ms | 7.1 | 7,345 |
<!-- end -->

The last step is only for turning a tree into text: `str()`, `strip_code()` and `replace()` by text. It can be left out.

A third of what is left is Python's garbage collector. Without it (`gc.disable()`), main takes 4.92 seconds and `c-tree` 0.48.

The gain is similar with other Python versions, lengths, languages and computers:

<details>
<summary>By Python version: 7 to 11 times as fast</summary>

Seconds for the 3,000 articles.

<!-- table pythons -->
| Python | main | `faster-python` | `c-tree` | `c-tree`: times as fast |
| --- | ---: | ---: | ---: | ---: |
| 3.12.14 | 5.29 | 3.49 | 0.76 | 7.0 |
| 3.14.8 | 5.26 | 3.35 | 0.74 | 7.1 |
| 3.14.8 free-threaded | 5.39 | 3.19 | 0.51 | 11 |
| 3.15.0rc3 | 5.34 | 3.39 | 0.73 | 7.3 |
| 3.15.0rc3 free-threaded | 5.70 | 3.45 | 0.67 | 8.4 |
<!-- end -->
</details>

<details>
<summary>By length of the article: 6.5 to 9 times as fast</summary>

<!-- table lengths -->
| Characters | Articles | main, ms per article | `c-tree`, ms per article | Times as fast |
| --- | ---: | ---: | ---: | ---: |
| under 2,000 | 586 | 0.16 | 0.019 | 8.7 |
| 2,000 to 5,000 | 949 | 0.47 | 0.052 | 9.0 |
| 5,000 to 10,000 | 690 | 1.05 | 0.139 | 7.6 |
| 10,000 to 20,000 | 444 | 2.16 | 0.307 | 7.0 |
| 20,000 to 50,000 | 238 | 5.35 | 0.731 | 7.3 |
| 50,000 and more | 93 | 18.85 | 2.881 | 6.5 |
<!-- end -->
</details>

<details>
<summary>By language: 7 to 9 times as fast</summary>

20 random articles with at least one `<ref>` from each of 12 Wikipedias.

<!-- table wikis -->
| Wikipedia | Characters in 20 articles | main, ms | `c-tree`, ms | Times as fast |
| --- | ---: | ---: | ---: | ---: |
| de | 136,511 | 19.0 | 2.3 | 8.2 |
| en | 266,305 | 45.5 | 6.9 | 6.6 |
| fr | 131,394 | 16.9 | 2.1 | 8.2 |
| it | 271,945 | 28.0 | 3.6 | 7.7 |
| af | 125,678 | 18.3 | 2.4 | 7.6 |
| sco | 78,560 | 12.3 | 1.4 | 8.7 |
| tr | 80,617 | 15.1 | 1.8 | 8.3 |
| ar | 58,433 | 7.8 | 0.9 | 8.8 |
| fa | 55,648 | 8.6 | 1.0 | 8.6 |
| ja | 128,693 | 27.3 | 3.4 | 8.0 |
| zh | 89,768 | 13.5 | 1.7 | 8.0 |
| ru | 477,829 | 55.0 | 7.8 | 7.0 |
<!-- end -->
</details>

<details>
<summary>On Linux, Windows and an Intel Mac: 9 to 11 times as fast</summary>

Seconds for 2,999 of the articles (one is gone from Wikipedia) on GitHub's machines, with Python 3.14.11. Others use these machines at the same time, so compare only within a row. Searching gains about as much there as on
my Mac.

<!-- table github -->
| GitHub's machine | main, s | `faster-python`, s | `c-tree`, s | Times as fast: `parse()` | Times as fast: whole bot job | Times as fast: `parse()` in four threads, free-threaded |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux, x86-64 | 20.26 | 12.19 | 2.02 | 10 | 4.9 | 18 |
| Linux, ARM | 16.31 | 9.74 | 1.81 | 9.0 | 4.7 | 23 |
| Windows | 11.54 | 6.76 | 1.05 | 11 | 5.3 | 16 |
| Mac, Intel | 28.42 | 17.31 | 2.89 | 9.8 | 4.6 | 17 |
<!-- end -->
</details>

## Working with a page

Searching and changing a tree is still Python code. It gains from `faster-python`, and from `c-tree` wherever the library has to parse or make text on the way.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="charts/operations-dark.svg">
  <img src="charts/operations-light.svg" width="760" alt="How many times as fast as main each step is with c-tree. The numbers are in the table below.">
</picture>

<details>
<summary>All steps in seconds, for both branches</summary>

The first row and the searches are for all 3,000 articles, the changes from `add()` on for 300 of them. Parsing counts only in the first row.

<!-- table operations -->
| What | main | `faster-python` | `c-tree` | `faster-python`: times as fast | `c-tree`: times as fast |
| --- | ---: | ---: | ---: | ---: | ---: |
| One whole job: parse, add missing archive links, back to text | 7.47 | 4.92 | 1.79 | 1.5 | 4.2 |
| `str(code)` | 0.35 | 0.35 | 0.12 | no difference | 2.9 |
| `filter_templates()` | 0.52 | 0.26 | 0.25 | 2.0 | 2.1 |
| `filter_wikilinks()` | 0.51 | 0.25 | 0.25 | 2.0 | 2.1 |
| `filter_external_links()` | 0.50 | 0.24 | 0.24 | 2.1 | 2.1 |
| `filter_tags()` | 0.51 | 0.25 | 0.25 | 2.0 | 2.0 |
| `filter_text()` | 0.59 | 0.41 | 0.40 | 1.5 | 1.5 |
| find every `{{cite web}}` with `name.matches()` | 0.84 | 0.50 | 0.43 | 1.7 | 2.0 |
| read the `url` of every template | 0.58 | 0.32 | 0.29 | 1.8 | 2.0 |
| `get_sections()` | 0.037 | 0.037 | 0.035 | no difference | 1.1 |
| `strip_code()` | 0.70 | 0.69 | 0.48 | no difference | 1.4 |
| `add()` two arguments to every citation without them | 0.20 | 0.13 | 0.11 | 1.5 | 1.9 |
| `replace()` every outer template | 3.05 | 1.32 | 1.29 | 2.3 | 2.4 |
| `replace()` up to 20 templates by their text | 8.09 | 1.53 | 0.77 | 5.3 | 10 |
| `insert_after()` every outer template | 4.84 | 2.07 | 2.05 | 2.3 | 2.4 |
| `remove()` every `<ref>` | 0.80 | 0.34 | 0.34 | 2.4 | 2.4 |
<!-- end -->
</details>

## Threads

Articles parsed per second on free-threaded Python 3.14. The Mac has 6 fast and 12 slower cores.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="charts/threads-dark.svg">
  <img src="charts/threads-light.svg" width="760" alt="Articles parsed per second with 1 to 18 threads. The numbers are in the table below.">
</picture>

With `c-tree`, 12 threads do 4 times the work of one. On main the threads hold each other up. On ordinary Python, where only one thread runs at a time, more threads don't help any version.

<details>
<summary>The numbers, also for Python 3.15 and for ordinary Python</summary>

Articles parsed per second.

<!-- table threads -->
| Python | Threads | main | `faster-python` | `c-tree` | `c-tree`: times as fast |
| --- | ---: | ---: | ---: | ---: | ---: |
| 3.14.8 free-threaded | 1 | 496 | 899 | 5,682 | 11 |
| 3.14.8 free-threaded | 2 | 534 | 1,046 | 10,261 | 19 |
| 3.14.8 free-threaded | 4 | 585 | 1,197 | 16,986 | 29 |
| 3.14.8 free-threaded | 6 | 421 | 1,100 | 19,800 | 47 |
| 3.14.8 free-threaded | 8 | 352 | 964 | 19,528 | 55 |
| 3.14.8 free-threaded | 12 | 294 | 1,006 | 22,935 | 78 |
| 3.14.8 free-threaded | 18 | 283 | 1,145 | 22,699 | 80 |
| 3.15.0rc3 free-threaded | 1 | 488 |  | 4,473 | 9.2 |
| 3.15.0rc3 free-threaded | 8 | 404 |  | 14,437 | 36 |
| 3.14.8 | 1 | 551 | 875 | 3,979 | 7.2 |
| 3.14.8 | 4 | 526 | 810 | 3,498 | 6.7 |
<!-- end -->
</details>

## What it costs

**Memory: about the same, and less for long articles.** The code asks for 8.5% more while it parses. But on main the process needs much more than that: for the 30 longest articles the code asks for 168 MB on main and 184 with
`c-tree`, and the process needs 274 and 188. A finished tree is as large as before.

<!-- table memory -->
| Memory | main | `c-tree` | Difference |
| --- | ---: | ---: | ---: |
| Parsing, what the code asks for: every article, added up | 1,046 MB | 1,134 MB | +8.5% |
| Parsing, what the code asks for: the 30 longest, added up | 168 MB | 184 MB | +10.0% |
| Parsing, what the process needs: the 30 longest, added up, on the Mac | 274 MB | 188 MB | -31.4% |
| Parsing, what the process needs: the 30 longest, added up, on Linux | 275 MB | 181 MB | -34.2% |
| All finished trees, what the process needs, on the Mac | 1,041 MB | 1,062 MB | +2.0% |
| All finished trees, what the process needs, on Linux (2,999 articles) | 1,039 MB | 1,042 MB | +0.3% |
<!-- end -->

**Code to maintain:** the C code grows from 6,289 lines to 7,345. A new attribute of a node has to be added in `builder.c` too, and a change to a `__str__()` in `render.c`. `test_cbuilder.py` fails if the two sides
disagree. The Python tokenizer and builder stay.

**Behavior:** `parse()` no longer uses the `Builder` class or the `__init__()` of a node, and `str()` ignores a method like `Template.__str__` that is replaced at run time, even with `use_c = False`. Subclasses still work.

**Size:** the package for Python 3.14 grows from 256 to 357 kB on Linux (x86-64), from 157 to 180 kB on Windows (64-bit) and from 155 to 184 kB on macOS (Intel). Importing the library takes as long as before.

## What stays slow

- `get_sections()` takes about as long as before, and `strip_code()` is only 1.4 times as fast.
- Pages with very many unclosed templates or tags. Their time still grows with the square of the length ([#364](https://github.com/earwig/mwparserfromhell/issues/364)).

## Bugs fixed on the way

In `crash-fixes`:

- `parse("= a " * 300_000)` crashes the process, with the released 0.7.3 too: every run of equals signs starts another parse inside the one before. Now a heading ends at its 100th run at the latest. None of the real pages has
  that many.
- Running out of memory could crash, hang, or give wrong tokens. Now it is always a `MemoryError`. After an error or Ctrl-C, the same tokenizer also refused to work again.
- `&thetasym;` was read as an entity or as text at random.

In `faster-python`:

- `replace()`, `remove()` and the like could match a text across the end and the start of a list of nodes: replacing `[[b]][[z]]` by `x` in `[[z]] [[b]][[z]] [[b]]` gave `[[z]] xx`, without the last link. `replace()` could
  also raise an `IndexError`.
- The same methods raised a `ValueError` for a text that had been emptied, such as the `b` of `{{a|b}}`.

In `c-tree`:

- On free-threaded Python, the C tokenizer kept its buffers in memory that is only for Python objects. 0.7.3 does too.
- After a second import of the library in one process, every `parse()` failed. Now the Python tokenizer takes over.

## Open issues and pull requests

On 25 December 2026 there were 84 open issues and 15 open pull requests. Each one about code was tried on main and on every branch, with its own example where it has one.

**Done**

- [#41](https://github.com/earwig/mwparserfromhell/issues/41), simpler tokens in the C tokenizer: `c-tree` does it in the third way of the issue. Tokens are C structs, and the tree is built from them in C. The test cases
  still run as before, because `CTokenizer.tokenize()` returns the same Python tokens.

**Better, but not solved**

- [#364](https://github.com/earwig/mwparserfromhell/issues/364), quadratic time for unclosed templates: 32 KB of `{{a|` take 0.8 seconds with `c-tree` instead of 7.8. Twice the text still takes about four times as long.
  The issue gives no example, so this one is a guess.
- [#195](https://github.com/earwig/mwparserfromhell/issues/195), replacing many nodes: the code of the issue takes 12 ms for its page instead of 30, with `faster-python` already. Each `replace()` still
  searches from the start.
- [#128](https://github.com/earwig/mwparserfromhell/issues/128), a linked list for the nodes: 200 times `insert_after()` near the end of 8,000 nodes takes 130 ms instead of 343, with `faster-python` already. Nearly all
  of that is still the search for the node.
- [#38](https://github.com/earwig/mwparserfromhell/issues/38), `goto` for error handling: hardly needed with `c-tree`. The tokenizer releases Python objects by hand in 13 lines instead of 156.

**Can probably be closed**, with or without the branches

- [#286](https://github.com/earwig/mwparserfromhell/issues/286), a revision that needed up to 30 GB: fixed since 0.6.5 by [#303](https://github.com/earwig/mwparserfromhell/pull/303). Version 0.6.4 goes past 12 GB, main needs
  27 MB for the whole process. The page still takes 7 seconds to parse, and 2 with `c-tree`.
- [#229](https://github.com/earwig/mwparserfromhell/issues/229), an error in one test run: most likely [#224](https://github.com/earwig/mwparserfromhell/issues/224), which was already fixed then. `setup.py test` loaded the old extension before it built the
  new one, and an extension from before that fix gives the same error.

The branches solve none of the other 77 issues.

**No pull request is superseded.** This is what `c-tree` means for them:

| Pull requests | Merging them into `c-tree` |
|---|---|
| [#385](https://github.com/earwig/mwparserfromhell/pull/385), [#366](https://github.com/earwig/mwparserfromhell/pull/366) | Works as it is |
| [#383](https://github.com/earwig/mwparserfromhell/pull/383), [#382](https://github.com/earwig/mwparserfromhell/pull/382), [#375](https://github.com/earwig/mwparserfromhell/pull/375) | Only the changelog conflicts (#375: with main as well) |
| [#384](https://github.com/earwig/mwparserfromhell/pull/384), [#377](https://github.com/earwig/mwparserfromhell/pull/377) | A few lines of Python conflict, with `faster-python` too |
| [#373](https://github.com/earwig/mwparserfromhell/pull/373), [#367](https://github.com/earwig/mwparserfromhell/pull/367) | The C part has to be written again: two conditions for #373, a handful of places for #367 (one with `crash-fixes` too) |
| [#335](https://github.com/earwig/mwparserfromhell/pull/335), [#301](https://github.com/earwig/mwparserfromhell/pull/301), [#235](https://github.com/earwig/mwparserfromhell/pull/235), [#227](https://github.com/earwig/mwparserfromhell/pull/227), [#222](https://github.com/earwig/mwparserfromhell/pull/222), [#194](https://github.com/earwig/mwparserfromhell/pull/194) | From 2018 to 2025. They conflict with main as well, and #301 and #235 also need a change in the C code |

With the conflicts settled by hand, all nine newer ones together on `c-tree` pass 2,120 tests. One fails: it provokes an error with a NUL character, which #367 turns into ordinary text.

## How it was measured

- An Apple M5 Pro with Python 3.14.8 unless it says otherwise, garbage collection on, one process at a time, every version three times in turn (memory one to three times). The numbers are medians. A difference counts only if
  every run of one version beats every run of the other, by at least 3%.
- With threads, 20 runs were repeated because the Mac had been slow just before, and 12 of those 62 are left out. On GitHub's machines every run counts.
- The pages are 3,000 random articles of the English Wikipedia and 240 from 12 Wikipedias, listed in [pages.json](pages.json). [PLAN.md](PLAN.md) was written before the runs, and says what was changed later.
  [results](results) has the raw output, including a first round on GitHub with slightly older commits, and [tools](tools) the scripts. Tables and charts are made from the raw output.
- **Same results:** `compare.py` gives the same checksum of all tokens, trees and texts for main and every branch. `random_edits.py` does the same for 900,069 random searches and changes on 300,000 small pages, once the two bugs
  that `faster-python` fixes are repaired in main too. The searches, edits and bot jobs in the results also have the same checksum for every version.
- AddressSanitizer and UndefinedBehaviorSanitizer find nothing in the tests of `c-tree`.
- **Not measured:** real programs other than the small bot job, and the speed of Python 3.11 and 3.13.

To repeat it, with git, a C compiler, and Python 3.14 with setuptools (about 20 minutes):

```
git clone --single-branch -b performance https://github.com/cyberpower678/mwparserfromhell performance && cd performance
python3.14 tools/fetch_pages.py articles articles.jsonl
python3.14 tools/fetch_pages.py wikis wikis.jsonl
python3.14 tools/prepare.py versions articles.jsonl wikis.jsonl 3.14=python3.14
python3.14 tools/run.py versions/setup.json mine parse wikis search edit bot
python3.14 tools/tables.py mine
```
