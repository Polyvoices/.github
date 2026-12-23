"""Draws a stats card of one person's work in this organization, private repos included.

Runs in the public `.github` repo, so it must never reveal private details. It
asks GitHub only for totals, writes only totals into the SVG, and prints only
totals or an HTTP status code: never a repo name, URL, or error body (Actions
logs of a public repo are public).

    STATS_TOKEN  fine-grained token for this org, read-only (Contents, Pull requests, Metadata)
    ORG          organization (default: owner of the repo running this)
    USERS        logins, comma-separated; one card each: stats/<login>.svg, and the
                 same totals as stats/<login>.json for the profile's combined card
    EXTRA        optional, comma-separated rows to add after the usual ones:
                   lines  lines added and removed (default branches, GitHub's contributor stats)
                   days   active days, longest streak, most commits in a day, first commit month
                 Days are counted in UTC_OFFSET_MINUTES (default 330, India).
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
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

API = "https://api.github.com"
OUT = Path(__file__).parent

# Colours follow the "dark" theme of the other cards on the profile.
BG, BORDER, TITLE, TEXT, ICON = "#151515", "#e4e2e2", "#ffffff", "#9f9f9f", "#79ff97"


class Failed(Exception):
    pass


def get(path: str, token: str):
    return fetch(path, token)[1]


def fetch(path: str, token: str) -> tuple[int, object]:
    """(HTTP status, parsed body). A 202 or 204 comes back with an empty body."""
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
                body = resp.read()
                return resp.status, (json.loads(body) if body.strip() else None)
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


def org_repos(org: str, token: str) -> list[str]:
    names: list[str] = []
    for page in range(1, 11):
        repos = get(f"/orgs/{org}/repos?type=all&per_page=100&page={page}", token)
        names += [repo["name"] for repo in repos]
        if len(repos) < 100:
            break
    return names


def repos_with_commits(user: str, org: str, token: str) -> int:
    """Repos whose default branch has a commit by the user: one plain request per repo, so exact."""
    found = 0
    for name in org_repos(org, token):
        try:
            if get(f"/repos/{org}/{name}/commits?author={user}&per_page=1", token):
                found += 1
        except Failed as err:
            if str(err) != "HTTP 409":  # 409: empty repository
                raise
    return found


def lines_changed(user: str, org: str, token: str) -> tuple[int, int]:
    """Lines added and removed by the user on each repo's default branch."""
    added = removed = 0
    for name in org_repos(org, token):
        for _ in range(10):  # GitHub answers 202 while it computes the numbers
            status, body = fetch(f"/repos/{org}/{name}/stats/contributors", token)
            if status != 202:
                break
            time.sleep(6)
        else:
            raise Failed("contributor stats not ready")
        for person in body or []:
            if (person.get("author") or {}).get("login", "").lower() == user.lower():
                added += sum(week["a"] for week in person["weeks"])
                removed += sum(week["d"] for week in person["weeks"])
    return added, removed


def commit_days(user: str, org: str, token: str) -> list[date]:
    """The local date of every commit by the user on each repo's default branch."""
    zone = timezone(timedelta(minutes=int(os.environ.get("UTC_OFFSET_MINUTES") or 330)))
    days: list[date] = []
    for name in org_repos(org, token):
        for page in range(1, 101):
            try:
                commits = get(f"/repos/{org}/{name}/commits?author={user}&per_page=100&page={page}", token)
            except Failed as err:
                if str(err) == "HTTP 409":  # empty repository
                    break
                raise
            for c in commits:
                stamp = datetime.fromisoformat(c["commit"]["author"]["date"].replace("Z", "+00:00"))
                days.append(stamp.astimezone(zone).date())
            if len(commits) < 100:
                break
    return days


def day_rows(days: list[date]) -> list[tuple[str, int | str]]:
    if not days:
        return []
    active = sorted(set(days))
    longest = run = 1
    for before, after in zip(active, active[1:]):
        run = run + 1 if after - before == timedelta(days=1) else 1
        longest = max(longest, run)
    busiest = max(days.count(d) for d in active)
    first = active[0]
    return [
        ("Active days", len(active)),
        ("Longest streak", f"{longest} day" + ("s" if longest != 1 else "")),
        ("Most commits in a day", busiest),
        ("First commit", first.strftime("%b %Y")),
    ]


def extra(user: str, org: str, token: str, wanted: set[str]) -> list[tuple[str, int | str]]:
    rows: list[tuple[str, int | str]] = []
    if "lines" in wanted:
        added, removed = lines_changed(user, org, token)
        rows += [("Lines added", added), ("Lines removed", removed)]
    if "days" in wanted:
        rows += day_rows(commit_days(user, org, token))
    return rows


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


def short(n: int | str) -> str:
    if isinstance(n, str):
        return n
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    return f"{n / 1000:.1f}k".replace(".0k", "k") if n >= 1000 else str(n)


def svg(title: str, rows: list[tuple[str, int | str]]) -> str:
    rows = [r for r in rows if r[1] not in (0, "")]  # a zero says nothing about the work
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
    wanted = {w.strip() for w in os.environ.get("EXTRA", "").split(",") if w.strip()}
    if not (token and org and users):
        print("stats: STATS_TOKEN, ORG and USERS are needed; nothing written")
        return 1
    for user in users:
        try:
            name = get(f"/users/{user}", token).get("name") or user
            rows = stats(user, org, token)
            more = extra(user, org, token, wanted)
        except Failed as err:
            print(f"stats: {user}: {err}; card left as it was")
            return 1
        (OUT / f"{user}.svg").write_text(svg(f"{name} in {org}", rows + more), encoding="utf-8")
        keys = ("commits", "prs", "prs_merged", "reviews", "issues", "repos")
        totals = {"org": org, "user": user, **{k: v for k, (_, v) in zip(keys, rows)}}
        totals.update({label.lower().replace(" ", "_"): value for label, value in more})
        (OUT / f"{user}.json").write_text(json.dumps(totals, indent=2) + "\n", encoding="utf-8")
        print(f"stats: {user}: " + ", ".join(f"{label.lower()} {value}" for label, value in rows + more))
    return 0


if __name__ == "__main__":
    sys.exit(main())
