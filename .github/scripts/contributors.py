"""Render NG pull request authors and manually credited community members."""

import json
from pathlib import Path
import re
import sys

START = "<!-- ng-contributors:start -->"
END = "<!-- ng-contributors:end -->"


def render(readme, pulls, extras):
    """Replace only the marked table with validated, deduplicated GitHub logins."""
    names = {}

    def add(login):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", login):
            raise ValueError("Invalid GitHub username")
        names.setdefault(login.lower(), login)

    for pull in pulls:
        user = pull.get("user") or {}
        if pull.get("merged_at") and user.get("type") == "User":
            login = user.get("login", "")
            if not login.lower().endswith("[bot]") and login != "ghost":
                add(login)
    for login in extras:
        add(login)
    if not names or readme.count(START) != 1 or readme.count(END) != 1:
        raise ValueError("Expected contributors and exactly one marker pair")
    before, after = readme.split(START)
    _, tail = after.split(END)
    cards = []
    for key in sorted(names):
        login = names[key]
        cards.append(
            f'<a href="https://github.com/{login}">'
            f'<img src="https://github.com/{login}.png?size=128" '
            f'width="60" height="60" alt="{login}"><br>{login}</a>'
        )
    rows = []
    for index in range(0, len(cards), 5):
        row = "".join(
            f'<td align="center">{card}</td>' for card in cards[index : index + 5]
        )
        rows.append(f"<tr>{row}</tr>")
    return (
        before + START + "\n<table>\n" + "\n".join(rows) + "\n</table>\n" + END + tail
    )


if __name__ == "__main__":
    path = Path("README.md")
    members = json.loads(Path(".github/contributors.json").read_text(encoding="utf-8"))
    pages = json.load(sys.stdin)
    path.write_text(
        render(
            path.read_text(encoding="utf-8"),
            (pr for page in pages for pr in page),
            members,
        ),
        encoding="utf-8",
    )
