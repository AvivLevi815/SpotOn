"""
Prints "number<TAB>branch<TAB>title" for the pull request `spoton try` should run.

SpotOn is public, so anyone can open a pull request from their own copy of
it, and running one means running its code. Only pull requests whose branch
lives in this repository are ever considered.
"""

import json
import os
import re
import sys
import urllib.request

REPOSITORY = "AvivLevi815/SpotOn"
PULLS_URL = f"https://api.github.com/repos/{REPOSITORY}/pulls?state=open&sort=created&direction=desc&per_page=100"
SAFE_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")


def is_ours(pull: dict) -> bool:
    head_repo = pull["head"].get("repo") or {}
    return (
        (head_repo.get("full_name") or "").lower() == REPOSITORY.lower()
        and SAFE_BRANCH.fullmatch(pull["head"]["ref"]) is not None
    )


def pick(pulls: list[dict], number: str) -> dict:
    """The requested pull request, or the newest one. Raises ValueError with a message for the user."""

    if number:
        if not number.isdigit():
            raise ValueError("Use a pull request number, like: spoton try 25")
        match = next((p for p in pulls if p["number"] == int(number)), None)
        if match is None:
            raise ValueError(f"There is no open pull request #{number}.")
        if not is_ours(match):
            raise ValueError(f"#{number} comes from outside your repository, so it won't be run.")
        return match

    ours = [p for p in pulls if is_ours(p)]
    if not ours:
        raise ValueError("There is nothing to try: no open pull requests.")
    return max(ours, key=lambda p: p["number"])


def main() -> int:
    number = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        with urllib.request.urlopen(os.environ.get("SPOTON_PULLS_URL", PULLS_URL), timeout=20) as response:
            pulls = json.load(response)
    except (OSError, ValueError):
        print("Couldn't get the list of changes from GitHub. Check your internet connection.", file=sys.stderr)
        return 1

    try:
        chosen = pick(pulls, number)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1

    title = "".join(c for c in chosen["title"] if c.isprintable())
    print(chosen["number"], chosen["head"]["ref"], title, sep="\t")
    return 0


if __name__ == "__main__":
    sys.exit(main())
