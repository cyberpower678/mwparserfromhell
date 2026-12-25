"""Download the pages of pages.json from Wikipedia, by revision, and check that the texts are the same as in the report.

Usage: python fetch_pages.py articles|wikis OUTPUT.jsonl

50 pages per request, one request after another. The 3,000 articles take 60 requests and a few minutes. When the server asks for a pause, it gets it.
"""

import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

AGENT = "wikitext-parser-benchmark/1.0 (reads a fixed list of public revisions, one request at a time)"


def ask(wiki, ids):
    query = {"action": "query", "prop": "revisions", "revids": "|".join(map(str, ids)), "rvprop": "ids|content", "rvslots": "main",
             "format": "json", "formatversion": "2", "maxlag": "5"}
    request = urllib.request.Request(f"https://{wiki}/w/api.php", urllib.parse.urlencode(query).encode(), {"User-Agent": AGENT})
    for attempt in range(8):
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                data = json.load(answer)
            if "error" not in data:
                return {revision["revid"]: revision["slots"]["main"].get("content") for page in data["query"].get("pages", []) for revision in page.get("revisions", [])}
            pause = 10
        except urllib.error.HTTPError as error:
            if error.code not in (429, 503):
                raise
            pause = int(error.headers.get("Retry-After") or 30)
        except (urllib.error.URLError, TimeoutError):
            pause = 10
        print(f"{wiki} asks for a pause or did not answer; waiting {pause * (attempt + 1)} s", flush=True)
        time.sleep(pause * (attempt + 1))
    raise SystemExit(f"{wiki} did not answer")


def main():
    pages = json.loads(Path(__file__).parents[1].joinpath("pages.json").read_text(encoding="utf-8"))[sys.argv[1]]
    texts = {}
    for wiki in dict.fromkeys(page["wiki"] for page in pages):
        ids = [page["id"] for page in pages if page["wiki"] == wiki]
        for start in range(0, len(ids), 50):
            texts.update({(wiki, number): text for number, text in ask(wiki, ids[start : start + 50]).items()})
            time.sleep(1)
    missing = different = 0
    with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as output:
        for page in pages:
            text = texts.get((page["wiki"], page["id"]))
            if text is None:
                missing += 1  # Deleted since then.
                continue
            different += hashlib.sha256(text.encode()).hexdigest() != page["sha256"]
            output.write(json.dumps({"wiki": page["wiki"], "id": page["id"], "text": text}, ensure_ascii=False) + "\n")
    print(f"{len(pages) - missing} pages written, {missing} no longer there, {different} with another text")
    sys.exit(different > 0)


if __name__ == "__main__":
    main()
