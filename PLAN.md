# Test plan

Written on 25 December 2026, before any run in [results](results).

## Question

How much faster are the three branches than the library's main branch, at what, and what do they cost?

| Version | Commit | What it is |
|---|---|---|
| `main` | `8375823` | The library's main branch on 22 December 2026 (0.7.4, not released) |
| `crash-fixes` | `9e74182` | main and 4 commits |
| `faster-python` | `a2de3e1` | main and 7 commits |
| `tokens-in-c`, `tree-in-c` | `5711a9c`, `691de6c` | The first and second commit of `c-tree` that are not in the other two branches |
| `c-tree` | `538935f` | All three branches together |
| `0.7.3` | PyPI | The released wheel. It shows whether a build made here is a fair "before" |

Earlier timings of these branches on the same Mac, from 23 and 24 December and without garbage collection, are known: about 5.1 seconds for main, 3.1 for
`faster-python` and 0.5 for `c-tree`.

## Pages

[pages.json](pages.json) lists every page with its revision and SHA-256.

- **3,000 articles**: random articles of the English Wikipedia without redirects, drawn on 22 December with `generator=random`. 30.0 million characters; the
  middle one has 4,908, the longest 334,459.
- **240 articles**: 20 random ones with at least one `<ref>` from each of 12 Wikipedias.

## Runs

An Apple M5 Pro with 18 cores, on mains power, with no other heavy program running. Every process runs alone. The versions take turns, and the order changes from
one turn to the next. Unless it says otherwise: Python 3.14.8, garbage collection on as in any program, three processes per version.

| Series | What is timed |
|---|---|
| `parse` | `parse()` for all articles, one after another, each tree thrown away at once; two rounds per process; all versions |
| `parse-without-gc` | The same with garbage collection off, to compare with the earlier timings |
| `parse-pythons` | The same as `parse` on 3.12.14, 3.14.8t, 3.15.0rc3 and 3.15.0rc3t (t: free-threaded) for `main`, `faster-python` and `c-tree` |
| `wikis` | `parse()` for the 240 articles, five rounds, `main` and `c-tree` |
| `split`, `tokenize` | The C tokenizer and the Python builder apart; `CTokenizer.tokenize()` alone |
| `search` | `str()`, the `filter` functions, `get_sections()`, `strip_code()` and reading arguments, each on its own, for all articles |
| `edit` | `add()`, `replace()`, `insert_after()` and `remove()`, for every tenth article, because they take long on main |
| `bot` | One whole job: parse, add an archive link to every citation without one, turn the page back into text |
| `threads`, `threads-3.15` | All articles shared by 1, 2, 4, 6, 8, 12 and 18 threads on 3.14.8t, by 1 and 8 on 3.15.0rc3t |
| `traced` | Memory at the peak of `parse()` and of the finished tree, for every article, counted by `tracemalloc`; one run, because it does not vary |
| `peak`, `keep` | Memory of the whole process: while it parses each of the 30 longest articles, and with all 3,000 trees in it |
| `import` | A new Python that imports the library, 20 times each |

`search`, `edit` and `bot` also make a checksum of everything the steps return. It has to be the same for every version.

**Other computers**: `parse`, `search`, `bot` and threads for `main`, `faster-python` and `c-tree` on GitHub's machines (Linux on x86-64 and ARM, Windows, Macs with Intel chips).
Others use those machines too, so only the ratio within one job counts.

## Reading the result

- The time of a version is the median of its three processes, and the time of a process the median of its rounds.
- A difference counts when every run of one version is below every run of the other, and the medians differ by at least 3%. Otherwise it is "no difference".
- Every process times a fixed piece of work before and after, which has nothing to do with the library. If that is more than 5% slower than usual, the
  process is run again. Both runs are kept and mentioned.
- Everything that got slower or larger is reported.

## Changed later

**The check for a slow computer, with threads.** Many threads slow the processor down for a moment, so the fixed work after such a run is nearly always more than 5% slower. For the two series
with threads only the work before the run counts. This was changed while they ran, before anybody had looked at their results.

**The series `peak` and `keep`, after their first runs.** They compared with the most memory the process had used before, and that was while it read the file with all articles, which hid a
part of what the parsing needs. Now the process reads the file line by line, and `peak` keeps only one article. The first runs are in `peak-first.jsonl` and `keep-first.jsonl`. Both series
were added on Linux, because the memory of a process depends on the system.

**The commits of two branches, before the runs on the Mac.** Trying the project's open issues turned up two small faults in `faster-python` and `c-tree`, which were repaired the same morning. So their commits are
`a2de3e1` and `538935f` instead of `7fe520d` and `5bade2a`. GitHub's machines had started with the old commits. They measured the new ones again, and both
results are kept.
