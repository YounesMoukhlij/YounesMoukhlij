#!/usr/bin/env python3
"""Refresh the generated parts of README.md.

  * the summary table, built from the `##` headings and the groups inside them
  * the "Back to summary" button at the end of every section
  * the "Updated" column of every table that links to a repository
  * the "Latest on GitHub" block (between the github:start / github:end markers)

Everything else in README.md is written by hand and left as it is.
To describe a section in the summary, put `<!-- summary: text -->` under its heading.

Only public data is used. Standard library only. Running it twice changes nothing.
"""
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

USER = "YounesMoukhlij"
README = Path(__file__).resolve().parent.parent / "README.md"
LATEST_COUNT = 5

BACK = (
    '<p align="right"><a href="#summary"><img '
    'src="https://img.shields.io/badge/%E2%AC%86%20Back%20to%20summary-2C5364?style=flat-square" '
    'alt="Back to summary"/></a></p>'
)
REPO_LINK = re.compile(rf"https://github\.com/{USER}/([\w.-]+)", re.I)
SECTION = re.compile(r'^<a id="([^"]+)"></a>\n## (.+)$', re.M)
GROUP = re.compile(
    r'(?:^<a id="[^"]+"></a>\n)?(^<details[^>]*>\n<summary><b>(.+?)</b></summary>)(.*?^</details>)',
    re.M | re.S,
)
CARD = re.compile(r'(?:^<a id="[^"]+"></a>\n)?^### (.+)$', re.M)


# ── GitHub ──────────────────────────────────────────────────────────────

def api(path):
    """Return the JSON at `path`, or None if it is not publicly visible."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "profile-readme"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"https://api.github.com/{path}", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def public_repos():
    repos, page = [], 1
    while batch := api(f"users/{USER}/repos?per_page=100&sort=pushed&page={page}"):
        repos += batch
        if len(batch) < 100:
            break
        page += 1
    if not repos:
        raise RuntimeError("GitHub returned no repositories")
    return [r for r in repos if not r["private"]]


def resolve(names, repos):
    """Map each linked name to its public repo, or None. Follows renames."""
    known = {r["name"].lower(): r for r in repos}

    def find(name):
        repo = known.get(name) or api(f"repos/{USER}/{name}")
        return None if repo is None or repo["private"] else repo

    names = sorted({n.lower() for n in names})
    with ThreadPoolExecutor(8) as pool:
        return dict(zip(names, pool.map(find, names)))


def month(repo):
    return datetime.fromisoformat(repo["pushed_at"].replace("Z", "+00:00")).strftime("%b %Y")


# ── README parts ────────────────────────────────────────────────────────

def plain(title):
    """Heading text without a markdown link around it."""
    return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", title).strip()


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", plain(title).lower()).strip("-")


def split_sections(text):
    """Return (header, [section, ...]). A section starts at its banner comment."""
    starts = []
    for match in SECTION.finditer(text):
        before = text[: match.start()]
        banner = re.search(r"<!-- ═+.*?═+ -->\n\Z", before)
        starts.append(banner.start() if banner else match.start())
    footer = re.search(r"^<!-- ═+ FOOTER ═+ -->", text, re.M)
    if not starts or not footer:
        raise RuntimeError("README.md has no sections or no FOOTER banner")
    bounds = starts + [footer.start()]
    sections = [text[a:b] for a, b in zip(bounds, bounds[1:])]
    return text[: starts[0]], sections, text[footer.start():]


def update_tables(section, repos):
    """Fill the last column of every table that links to a repository."""
    def fill(match):
        lines = match.group(0).rstrip("\n").split("\n")
        if not any(REPO_LINK.search(line) for line in lines[2:]):
            return match.group(0)
        if not lines[0].endswith("| Updated |"):
            lines[0] += " Updated |"
            lines[1] += ":---:|"
            lines[2:] = [line + " |" for line in lines[2:]]
        for i, line in enumerate(lines[2:], 2):
            link = REPO_LINK.search(line)
            repo = repos[link.group(1).lower()] if link else None
            value = month(repo).replace(" ", "&nbsp;") if repo else "🔒&nbsp;private" if link else ""
            lines[i] = f"{line.rstrip(' |').rsplit(' | ', 1)[0] if has_value(line) else line.rstrip(' |')} | {value} |"
        return "\n".join(lines) + "\n"

    def has_value(line):
        return bool(re.search(r"\| (?:\w{3}&nbsp;\d{4}|🔒&nbsp;private) \|$", line))

    return re.sub(r"(?:^\|.*\|\n){3,}", fill, section, flags=re.M)


def add_anchors(section):
    """Give every group (or card) an anchor. Return the section and its links."""
    links = []

    def group(match):
        opening, title, body = match.groups()
        if not REPO_LINK.search(body):
            return match.group(0)
        anchor = f"{section_id}-{slug(html.unescape(title))}"
        links.append((anchor, title))
        return f'<a id="{anchor}"></a>\n{opening}{body}'

    def card(match):
        anchor = f"{section_id}-{slug(match.group(1))}"
        links.append((anchor, plain(match.group(1))))
        return f'<a id="{anchor}"></a>\n### {match.group(1)}'

    section_id = SECTION.search(section).group(1)
    section = GROUP.sub(group, section)
    if not links:
        section = CARD.sub(card, section)
    return section, links


def add_back_button(section):
    return section.replace(BACK, "").rstrip() + f"\n\n{BACK}\n\n"


def summary(entries):
    rows = ["| Section | What is inside |", "|:---|:---|"]
    for anchor, title, note, links, count in entries:
        inside = " · ".join(f'<a href="#{a}">{t}</a>' for a, t in links) or note
        total = f"<br/><sub>{count} projects</sub>" if count > 1 else ""
        rows.append(f'| <a href="#{anchor}"><b>{title}</b></a>{total} | {inside} |')
    return "\n".join(rows)


def cell(text, limit=110):
    text = " ".join((text or "").split())
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(".,;:") + "…"
    return html.escape(text, quote=False).replace("|", "\\|")


def latest(repos, followers):
    own = [r for r in repos if not r["fork"] and r["name"].lower() != USER.lower()]
    own.sort(key=lambda r: r["pushed_at"], reverse=True)
    stars = sum(r["stargazers_count"] for r in own)
    languages = Counter(r["language"] for r in own if r["language"]).most_common(5)
    rows = [
        f"**{len(own)}** public repositories · **{stars}** stars · **{followers}** followers",
        "",
        "**Main languages (repositories):** " + " · ".join(f"{n} ({c})" for n, c in languages),
        "",
        "| Recently updated | Language | Description | Updated |",
        "|:---|:---:|:---|:---:|",
    ]
    for r in own[:LATEST_COUNT]:
        language = f"`{r['language']}`" if r["language"] else ""
        rows.append(
            f"| [{r['name']}]({r['html_url']}) | {language} | {cell(r['description'])} "
            f"| {month(r).replace(' ', '&nbsp;')} |"
        )
    return "\n".join(rows)


def replace_block(text, name, content):
    start, end = f"<!-- {name}:start -->", f"<!-- {name}:end -->"
    if text.count(start) != 1 or text.count(end) != 1:
        raise RuntimeError(f"README.md needs exactly one {start} and one {end}")
    head, rest = text.split(start)
    return f"{head}{start}\n{content}\n{end}{rest.split(end)[1]}"


def render(text, repos, linked, followers):
    text = replace_block(text, "github", latest(repos, followers))
    header, sections, footer = split_sections(text)
    done, entries = [], []
    for section in sections:
        anchor, title = SECTION.search(section).groups()
        if anchor == "summary":
            done.append(section)
            continue
        if "<!-- github:start -->" not in section:
            section = update_tables(section, linked)
        section, links = add_anchors(section)
        note = re.search(r"<!-- summary: (.+?) -->", section)
        rows = [l for l in section.split("\n") if l.startswith("|") and REPO_LINK.search(l)]
        count = 0 if "<!-- github:start -->" in section else len(rows)
        entries.append((anchor, title.strip(), note.group(1) if note else "", links, count))
        done.append(add_back_button(section))
    text = header + "".join(done) + footer
    return replace_block(text, "summary", summary(entries))


def main():
    text = README.read_text(encoding="utf-8")
    repos = public_repos()
    linked = resolve(REPO_LINK.findall(text), repos)
    updated = render(text, repos, linked, api(f"users/{USER}")["followers"])
    if updated == text:
        print("README.md is already up to date")
        return
    README.write_text(updated, encoding="utf-8")
    print("README.md updated")


if __name__ == "__main__":
    sys.exit(main())
