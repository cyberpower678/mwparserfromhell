"""Download the pages of pages.json from Wikipedia, by revision, and check that the texts are the same as in the report.

Usage: python fetch_pages.py articles|wikis|longest OUTPUT.jsonl [CONTACT]

50 pages per request, one request after another. The 3,000 articles take 60 requests and about 7 minutes, most of it in pauses that the server asks for. "longest" are the 30 longest of them.
CONTACT is an address of yours, of a page or a mailbox. Wikimedia asks for one in the User-Agent. A page that was deleted since gets an empty text, so that the others keep their places.
"""

import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

AGENT = f"wikitext-parser-benchmark/1.0 ({sys.argv[3] if len(sys.argv) > 3 else 'reads a fixed list of public revisions, one request at a time'})"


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
    lists = json.loads(Path(__file__).parents[1].joinpath("pages.json").read_text(encoding="utf-8"))
    lists["longest"] = sorted(lists["articles"], key=lambda page: -page["characters"])[:30]
    pages = lists[sys.argv[1]]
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
                missing, text = missing + 1, ""
            else:
                different += hashlib.sha256(text.encode()).hexdigest() != page["sha256"]
            output.write(json.dumps({"wiki": page["wiki"], "id": page["id"], "text": text}, ensure_ascii=False) + "\n")
    print(f"{len(pages)} pages written, {missing} of them empty because they were deleted, {different} with another text than in the report")
    sys.exit(different > 0)


if __name__ == "__main__":
    main()
