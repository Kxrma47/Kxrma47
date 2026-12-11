#!/usr/bin/env python3
"""Refresh the profile's public activity and statistics from GitHub."""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
USER = os.environ.get("PROFILE_USER", "Kxrma47")
TOKEN = os.environ["GITHUB_TOKEN"]
START = "<!-- RECENT-ACTIVITY:START -->"
END = "<!-- RECENT-ACTIVITY:END -->"
ASSETS = ROOT / "assets"


def request_json(url: str, payload: dict | None = None) -> dict:
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(
        url,
        data=body,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": f"{USER}-profile-activity",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def public_search(filters: str, **params: str | int) -> dict:
    query = urlencode({"q": f"author:{USER} is:public {filters}", **params})
    return request_json(f"https://api.github.com/search/issues?{query}")


def public_count(filters: str) -> int:
    result = public_search(filters, per_page=1)
    if result["incomplete_results"]:
        raise RuntimeError(f"GitHub returned an incomplete search for {filters}")
    return result["total_count"]


def public_stars() -> int:
    stars = 0
    page = 1
    while True:
        repos = request_json(f"https://api.github.com/users/{USER}/repos?type=owner&per_page=100&page={page}")
        stars += sum(repo["stargazers_count"] for repo in repos if repo["visibility"] == "public")
        if len(repos) < 100:
            return stars
        page += 1


def github_user(query: str, **variables: str) -> dict:
    response = request_json("https://api.github.com/graphql", {"query": query, "variables": {"login": USER, **variables}})
    if response.get("errors") or not response.get("data", {}).get("user"):
        raise RuntimeError("GitHub could not return profile contributions")
    return response["data"]["user"]


def profile_activity() -> tuple[int, Counter[str], int]:
    years = github_user("""query($login: String!) {
      user(login: $login) { contributionsCollection { contributionYears } }
    }""")["contributionsCollection"]["contributionYears"]
    now = datetime.now(timezone.utc)
    profile_contributions = 0
    languages: Counter[str] = Counter()
    repositories: set[str] = set()
    for year in years:
        start = datetime(year, 1, 1, tzinfo=timezone.utc)
        end = min(now, datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
        if end <= start:
            continue
        user = github_user("""query($login: String!, $start: DateTime!, $end: DateTime!) {
          user(login: $login) { contributionsCollection(from: $start, to: $end) {
            contributionCalendar { totalContributions }
            commitContributionsByRepository(maxRepositories: 100) {
              repository { id visibility primaryLanguage { name } }
              contributions { totalCount }
            }
          } }
        }""", start=start.isoformat(), end=end.isoformat())
        collection = user["contributionsCollection"]
        profile_contributions += collection["contributionCalendar"]["totalContributions"]
        by_repo = collection["commitContributionsByRepository"]
        if len(by_repo) >= 100:
            raise RuntimeError(f"GitHub's repository limit may truncate commit contributions for {year}")
        for item in by_repo:
            repo = item["repository"]
            if repo["visibility"] != "PUBLIC" or not item["contributions"]["totalCount"]:
                continue
            repositories.add(repo["id"])
            name = (repo["primaryLanguage"] or {}).get("name", "Unclassified")
            languages[name] += item["contributions"]["totalCount"]
    return profile_contributions, languages, len(repositories)


def card(title: str, content: str) -> str:
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="380" height="252" viewBox="0 0 380 252" role="img" aria-labelledby="title">
  <title id="title">{escape(title)}</title>
  <rect x="1" y="1" width="378" height="250" rx="12" fill="#0d1117" stroke="#30363d"/>
  <g font-family="ui-monospace, SFMono-Regular, Consolas, monospace" fill="#e6edf3">
    <text x="20" y="34" font-size="18" font-weight="bold" fill="#56d364">{escape(title)}</text>
{content}
  </g>
</svg>
'''


def stats_card(rows: list[tuple[str, int]]) -> str:
    lines = []
    for i, (label, count) in enumerate(rows):
        y = 64 + 27 * i
        lines.append(f'    <text x="20" y="{y}" font-size="14">{escape(label)}</text>')
        lines.append(f'    <text x="360" y="{y}" font-size="16" text-anchor="end" fill="#7ee787">{count:,}</text>')
    return card("GitHub profile activity", "\n".join(lines))


def languages_card(languages: Counter[str]) -> str:
    ranked = sorted(languages.items(), key=lambda item: (-item[1], item[0]))
    total = sum(languages.values())
    rows = ranked[:5]
    if len(ranked) > 5:
        rows.append(("Other languages", sum(count for _, count in ranked[5:])))
    lines = []
    for i, (label, count) in enumerate(rows):
        y = 62 + 29 * i
        lines.append(f'    <text x="20" y="{y}" font-size="13">{escape(label)}</text>')
        lines.append(f'    <text x="360" y="{y}" font-size="13" text-anchor="end">{count:,}</text>')
        lines.append(f'    <rect x="20" y="{y + 6}" width="340" height="4" rx="2" fill="#30363d"/>')
        lines.append(f'    <rect x="20" y="{y + 6}" width="{max(2, 340 * count / total):.1f}" height="4" rx="2" fill="#56d364"/>')
    if not lines:
        lines.append('    <text x="20" y="66" font-size="14">No public commit contributions</text>')
    return card("Commits by repo language", "\n".join(lines))


def recent_pull_requests() -> list[str]:
    items = public_search("is:pr", sort="updated", order="desc", per_page=15)["items"]
    lines: list[str] = []
    for item in items:
        repo = item["repository_url"].removeprefix("https://api.github.com/repos/")
        if repo.casefold() == f"{USER}/{USER}".casefold():
            continue
        pull = request_json(item["pull_request"]["url"])
        state = "MERGED" if pull.get("merged_at") else item["state"].upper()
        title = " ".join(item["title"].split())
        if len(title) > 58:
            title = title[:55].rstrip() + "..."
        lines.append(f"[{state:<6}] {repo} #{item['number']}  {title}")
        if len(lines) == 5:
            break
    if not lines:
        raise RuntimeError("GitHub returned no pull-request activity")
    return lines


def update_readme(lines: list[str]) -> None:
    text = README.read_text(encoding="utf-8")
    if START not in text or END not in text:
        raise RuntimeError("README activity markers are missing")
    block = START + "\n\n```text\n" + "\n".join(lines) + "\n```\n\n" + END
    before, remainder = text.split(START, 1)
    _, after = remainder.split(END, 1)
    README.write_text(before + block + after, encoding="utf-8")


def main() -> None:
    contributions, languages, repositories = profile_activity()
    rows = [
        ("Profile contributions, all years", contributions),
        ("Stars, including forks", public_stars()),
        ("Public commit contributions", sum(languages.values())),
        ("Public PRs opened", public_count("is:pr")),
        ("Public PRs merged", public_count("is:pr is:merged")),
        ("Public issues opened", public_count("is:issue")),
        ("Public repos with my commits", repositories),
    ]
    update_readme(recent_pull_requests())
    (ASSETS / "public-stats.svg").write_text(stats_card(rows), encoding="utf-8")
    (ASSETS / "public-languages.svg").write_text(languages_card(languages), encoding="utf-8")


if __name__ == "__main__":
    main()
