"""Draws a stats card of one person's work in this organization, private repos included.

Runs in the public `.github` repo, so it must never reveal private details. It
asks GitHub only for totals, writes only totals into the SVG, and prints only
totals or an HTTP status code: never a repo name, URL, or error body (Actions
logs of a public repo are public).

    STATS_TOKEN  fine-grained token for this org, read-only (Contents, Pull requests, Metadata)
    ORG          organization (default: owner of the repo running this)
    USERS        logins, comma-separated; one card each: stats/<login>.svg, and the
                 same totals as stats/<login>.json for the profile's combined card
"""

from __future__ import annotations

import html
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.github.com"
OUT = Path(__file__).parent

# Colours follow the "dark" theme of the other cards on the profile.
BG, BORDER, TITLE, TEXT, ICON = "#151515", "#e4e2e2", "#ffffff", "#9f9f9f", "#79ff97"


class Failed(Exception):
    pass


def get(path: str, token: str):
    req = urllib.request.Request(
        API + path,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "org-stats-card",
        },
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            if err.code in (403, 429) and attempt < 2:  # search rate limit: wait and retry
                time.sleep(30)
                continue
            raise Failed(f"HTTP {err.code}") from None
        except (urllib.error.URLError, TimeoutError):
            if attempt < 2:
                time.sleep(5)
                continue
            raise Failed("network error") from None
    raise Failed("gave up")


def count(query: str, token: str, kind: str = "issues") -> int:
    time.sleep(2.5)  # search allows 30 requests a minute
    return int(get(f"/search/{kind}?q={urllib.parse.quote(query)}&per_page=1", token)["total_count"])


def repos_with_commits(user: str, org: str, token: str) -> int:
    """Repos whose default branch has a commit by the user: one plain request per repo, so exact."""
    found = 0
    for page in range(1, 11):
        repos = get(f"/orgs/{org}/repos?type=all&per_page=100&page={page}", token)
        for repo in repos:
            try:
                if get(f"/repos/{org}/{repo['name']}/commits?author={user}&per_page=1", token):
                    found += 1
            except Failed as err:
                if str(err) != "HTTP 409":  # 409: empty repository
                    raise
        if len(repos) < 100:
            break
    return found


def stats(user: str, org: str, token: str) -> list[tuple[str, int]]:
    scope = f"org:{org}"
    return [
        ("Commits", count(f"author:{user} {scope}", token, "commits")),
        ("Pull requests opened", count(f"author:{user} type:pr {scope}", token)),
        ("Pull requests merged", count(f"author:{user} type:pr is:merged {scope}", token)),
        ("Pull requests reviewed", count(f"reviewed-by:{user} -author:{user} type:pr {scope}", token)),
        ("Issues opened", count(f"author:{user} type:issue {scope}", token)),
        ("Repositories contributed to", repos_with_commits(user, org, token)),
    ]


def short(n: int) -> str:
    return f"{n / 1000:.1f}k".replace(".0k", "k") if n >= 1000 else str(n)


def svg(title: str, rows: list[tuple[str, int]]) -> str:
    rows = [r for r in rows if r[1] > 0]  # a zero says nothing about the work
    width, top, step = 467, 82, 25
    height = top + step * len(rows) + 12
    lines = []
    for i, (label, value) in enumerate(rows):
        y = top + i * step
        lines.append(
            f'<g transform="translate(25,{y})"><circle cx="6" cy="-5" r="4" fill="{ICON}"/>'
            f'<text x="22" y="0" class="stat">{html.escape(label)}:</text>'
            f'<text x="300" y="0" class="stat value">{short(value)}</text></g>'
        )
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">
<style>
.title {{ font: 600 18px 'Segoe UI', Ubuntu, Sans-Serif; fill: {TITLE}; }}
.note {{ font: 400 12px 'Segoe UI', Ubuntu, Sans-Serif; fill: {TEXT}; }}
.stat {{ font: 600 14px 'Segoe UI', Ubuntu, 'Helvetica Neue', Sans-Serif; fill: {TEXT}; }}
.value {{ fill: {TITLE}; }}
</style>
<rect x="0.5" y="0.5" rx="4.5" width="{width - 1}" height="{height - 1}" fill="{BG}" stroke="{BORDER}"/>
<text x="25" y="35" class="title">{html.escape(title)}</text>
<text x="25" y="55" class="note">Private repositories included · totals only</text>
{chr(10).join(lines)}
</svg>
"""


def main() -> int:
    token = os.environ.get("STATS_TOKEN", "")
    org = os.environ.get("ORG") or os.environ.get("GITHUB_REPOSITORY_OWNER", "")
    users = [u.strip() for u in os.environ.get("USERS", "").split(",") if u.strip()]
    if not (token and org and users):
        print("stats: STATS_TOKEN, ORG and USERS are needed; nothing written")
        return 1
    for user in users:
        try:
            name = get(f"/users/{user}", token).get("name") or user
            rows = stats(user, org, token)
        except Failed as err:
            print(f"stats: {user}: {err}; card left as it was")
            return 1
        (OUT / f"{user}.svg").write_text(svg(f"{name} in {org}", rows), encoding="utf-8")
        keys = ("commits", "prs", "prs_merged", "reviews", "issues", "repos")
        totals = {"org": org, "user": user, **{k: v for k, (_, v) in zip(keys, rows)}}
        (OUT / f"{user}.json").write_text(json.dumps(totals, indent=2) + "\n", encoding="utf-8")
        print(f"stats: {user}: " + ", ".join(f"{label.lower()} {value}" for label, value in rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
