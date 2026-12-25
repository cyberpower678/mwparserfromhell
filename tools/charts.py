"""Draw the charts of README.md from the results, each for a light and a dark page.

Usage: python charts.py RESULTS_FOLDER OUTPUT_FOLDER
"""

import sys
from html import escape
from pathlib import Path

import tables

THEMES = {
    "light": {"ink": "#191919", "second": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2", "new": "#257de0", "old": "#8a8a8a", "surface": "#ffffff"},
    "dark": {"ink": "#efefef", "second": "#9c9c9c", "grid": "#303030", "axis": "#474747", "new": "#338ced", "old": "#8a8a8a", "surface": "#0d1117"},
}
FONT = "font-family=\"system-ui, -apple-system, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif\""
WIDTH = 760


def write(x, y, text, color, size=13, anchor="start", weight=400):
    return f'<text x="{x:.1f}" y="{y:.1f}" fill="{color}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}">{escape(text)}</text>'


def line(x1, y1, x2, y2, color, width=1, dash=""):
    return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{color}" stroke-width="{width}"{f" stroke-dasharray={chr(34)}{dash}{chr(34)}" if dash else ""}/>'


def bar(x, y, length, height, color):
    """Square where it starts, rounded where it ends."""
    corner = min(4, length)
    return f'<path d="M{x:.1f} {y:.1f}h{length - corner:.1f}a{corner:.1f} {corner:.1f} 0 0 1 {corner:.1f} {corner:.1f}v{height - 2 * corner:.1f}a{corner:.1f} {corner:.1f} 0 0 1 -{corner:.1f} {corner:.1f}h-{length - corner:.1f}z" fill="{color}"/>'


def page(height, parts, label):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" width="{WIDTH}" height="{height}" role="img" aria-label="{escape(label, quote=True)}" {FONT}>' + "".join(parts) + "</svg>\n"


def bars(entries, theme, label, axis, ticks, left, reference=None):
    """entries: (name, value, text at the end of the bar, "old" or "new")"""
    pitch, thick, top, right = 32, 18, 26 if reference else 8, 70
    bottom = top + pitch * len(entries)
    scale = (WIDTH - left - right) / ticks[-1]
    parts = []
    for tick in ticks:
        x = left + tick * scale
        parts += [line(x, top, x, bottom, theme["axis"] if tick == 0 else theme["grid"]), write(x, bottom + 18, f"{tick:g}", theme["second"], 12, "middle")]
    for number, (name, value, text, kind) in enumerate(entries):
        y = top + pitch * number + (pitch - thick) / 2
        parts += [write(left - 10, y + thick - 4.5, name, theme["ink"], 13, "end"), bar(left, y, value * scale, thick, theme[kind]), write(left + value * scale + 7, y + thick - 4.5, text, theme["ink"], 13, "start", 600)]
    if reference:
        x = left + reference[0] * scale
        parts += [line(x, top - 4, x, bottom, theme["second"], 1.5, "6 4"), write(x, top - 10, reference[1], theme["second"], 12, "middle")]
    parts.append(write(left + (WIDTH - left - right) / 2, bottom + 38, axis, theme["second"], 12, "middle"))
    return page(bottom + 48, parts, label)


def steps(theme):
    names = {"main": "main", "crash-fixes": "crash-fixes", "faster-python": "faster-python", "tokens-in-c": "c-tree: text and tokens in C", "tree-in-c": "c-tree: the tree in C too", "c-tree": "c-tree, complete"}
    entries = [(name, value := tables.seconds(tables.pick(tables.rows("parse"), key))[0], f"{value:.2f} s", "old" if key == "main" else "new") for key, name in names.items()]
    top = 6 if max(entry[1] for entry in entries) <= 6 else 8
    return bars(entries, theme, "Seconds to parse 3,000 articles: " + ", ".join(f"{name} {text}" for name, _, text, _ in entries), "Seconds to parse 3,000 articles, one after another (less is better)", range(top + 1), 205)


def operations(theme):
    names = {
        None: "parse, add archive links, back to text", "str(code)": "str(code)", "filter_templates()": "filter_templates()", "find every {{cite web}} with name.matches()": "find {{cite web}} with matches()",
        "get_sections()": "get_sections()", "strip_code()": "strip_code()", "add() two arguments to every citation without them": "add() arguments", "replace() every outer template": "replace() a node",
        "replace() up to 20 templates by their text": "replace() a text", "insert_after() every outer template": "insert_after()", "remove() every <ref>": "remove()",
    }
    old, new = (tables.seconds(tables.pick(tables.rows("parse"), label)) for label in ("main", "c-tree"))
    entries = [("parse()", old[0] / new[0])]
    for step, name in names.items():
        found = tables.rows("bot" if step is None else "search" if step in tables.rows("search")[0]["steps_ns"] else "edit")
        old, new = (tables.seconds(tables.pick(found, label), step) for label in ("main", "c-tree"))
        entries.append((name, old[0] / new[0] if tables.differs(old, new) else 1.0))
    entries.sort(key=lambda entry: -entry[1])
    shown = [(name, value, f"{value:.1f}×" if value < 9.95 else f"{value:.0f}×", "new") for name, value in entries]
    top = int(max(value for _, value in entries)) + 1
    return bars(shown, theme, "How many times as fast as main c-tree is: " + ", ".join(f"{name} {text}" for name, _, text, _ in shown), "Times as fast as main (more is better)", range(0, top + top % 2 + 1, 2), 255, (1, "main"))


def threads(theme):
    counts = (1, 2, 4, 6, 8, 12, 18)
    left, right, top, height = 62, 92, 14, 270
    series = {label: [3000 / tables.seconds(tables.pick(tables.rows("threads"), label, "3.14.8t", count))[0] for count in counts] for label in ("main", "c-tree")}
    most = max(map(max, series.values()))
    step = next(step for power in (100, 1000, 10000, 100000) for step in (power, 2 * power, 5 * power) if most / step <= 6)
    ticks = range(0, int(most / step + 1) * step + 1, step)
    across, up = (WIDTH - left - right) / (counts[-1] - 0), height / ticks[-1]
    parts = []
    for tick in ticks:
        y = top + height - tick * up
        parts += [line(left, y, WIDTH - right, y, theme["axis"] if tick == 0 else theme["grid"]), write(left - 9, y + 4, f"{tick:,}", theme["second"], 12, "end")]
    parts += [write(left + count * across, top + height + 19, str(count), theme["second"], 12, "middle") for count in counts]
    for label, kind in (("main", "old"), ("c-tree", "new")):
        points = [(left + count * across, top + height - value * up) for count, value in zip(counts, series[label], strict=True)]
        parts.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in points)}" fill="none" stroke="{theme[kind]}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
        parts += [f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="{theme[kind]}" stroke="{theme["surface"]}" stroke-width="2"/>' for x, y in points]
        x, y = points[-1][0] + 12, min(points[-1][1], top + height - 16)  # Above the axis, whose numbers it would touch.
        parts += [write(x, y - 1, label, theme["ink"], 13, "start", 600), write(x, y + 14, f"{series[label][-1]:,.0f}", theme["second"], 12)]
    parts.append(write(left + (WIDTH - left - right) / 2, top + height + 40, "Threads", theme["second"], 12, "middle"))
    text = "; ".join(f"{label}: " + ", ".join(f"{value:,.0f} with {count}" for count, value in zip(counts, values, strict=True)) for label, values in series.items())
    return page(top + height + 50, parts, f"Articles parsed per second by threads on free-threaded Python 3.14. {text}")


def main():
    tables.FOLDER, output = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
    output.mkdir(parents=True, exist_ok=True)
    for chart in (steps, operations, threads):
        for name, theme in THEMES.items():
            (output / f"{chart.__name__}-{name}.svg").write_text(chart(theme), encoding="utf-8")


if __name__ == "__main__":
    main()
