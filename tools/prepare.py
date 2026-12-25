"""Get the versions, build them, and write the setup file for run.py.

Usage: python prepare.py FOLDER ARTICLES.jsonl WIKIS.jsonl NAME=PYTHON ...

NAME is a key of SERIES in run.py, for example 3.14=python3.14 3.14t=/path/to/python3.14t. Each Python needs setuptools, and the computer git and a C
compiler. FOLDER gets one checkout per version and setup.json.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

REPOSITORY = "https://github.com/cyberpower678/mwparserfromhell"
VERSIONS = {
    "main": "83758238bd392847816d269652e60eddc1561949", "crash-fixes": "9e7418221b73a6d919ceee1c5dfbe93c37516160",
    "faster-python": "a2de3e1d95d34616a1003bcf9cde0fe6c4921113", "tokens-in-c": "5711a9cddc57e3333eccbd0d039241e3ed283bd2",
    "tree-in-c": "691de6c9fe3952ee03db8b82496f03fe336e2bda", "c-tree": "538935f6f466fe8f03e7fd11a58602e3d940e5d4",
}


def main():
    folder, articles, wikis = (Path(argument).resolve() for argument in sys.argv[1:4])
    pythons = dict(argument.split("=", 1) for argument in sys.argv[4:])
    folder.mkdir(parents=True)
    subprocess.run(["git", "clone", "-q", "--no-checkout", REPOSITORY, folder / "repository"], check=True)
    versions = {}
    for name, commit in VERSIONS.items():
        subprocess.run(["git", "-c", "advice.detachedHead=false", "worktree", "add", "-f", "--detach", folder / name, commit], cwd=folder / "repository", check=True)
        for python in pythons.values():
            subprocess.run([python, "setup.py", "-q", "build_ext", "--inplace"], cwd=folder / name, env={**os.environ, "WITH_EXTENSION": "1"}, check=True)
        versions[name] = [str(folder / name / "src"), commit[:7]]
    setup = {"versions": versions, "pythons": pythons, "pages": {"articles": str(articles), "wikis": str(wikis)}}
    (folder / "setup.json").write_text(json.dumps(setup, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
