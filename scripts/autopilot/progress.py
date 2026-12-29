"""The Progress page: what merged per repo of yours, and how many of its features are done (docs/autopilot.md →
Progress page).

`build` reads the merged PRs of your own repos from GitHub, writes one file per day in projects/progress/ and one
Markdown overview at projects/progress/progress.md, readable on GitHub. It names only a repo with a `Lokale map:` line
in RS.AI's projects/: any other repo, a work repo too, stays out. `autopilot.py progress` runs it; it prints nothing
and keeps no state of its own.
"""
import collections
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

UPKEEP_ROW, OTHER_ROW = "Bugs, maintenance and updates", "Small changes without a feature"
UPKEEP = re.compile(r"(Maintenance|Seen nearby|Bug list|Bug:|Bugs |Dependabot|Bump |Fix [0-9a-f]{7}\b|Check .+ after )")
PART = re.compile(r"PR \w+ of ([^:]+)")  # `PR 2 of Offline use: drafts` is a part of the feature `Offline use`
NOT_ON_PAGE = re.compile(r"^Progress page: no\b", re.I | re.M)  # a line in a project's README
FEATURE_LINE = re.compile(r"- (?:(?:Must|Should|Could) · )?(Done|Partly|In progress|Designed|Not started) · .+", re.I)
DAY_FILE = re.compile(r"(\d{8})-progress\.md")
QUERY = ("query($q:String!,$after:String){search(query:$q,type:ISSUE,first:100,after:$after){issueCount "
         "pageInfo{hasNextPage endCursor} nodes{... on PullRequest{number title url mergedAt author{login} "
         "repository{name} mergeCommit{oid}}}}}")


def midnight_utc(day):
    """The start of the day `day` on this PC's clock, in UTC."""
    return datetime(day.year, day.month, day.day).astimezone(timezone.utc)


def merged_prs(run, owner, since, until):
    """Every merged PR of `owner` from the day `since` through the day `until`. Raises when GitHub does not give all of
    them, so nothing is ever written from a part."""
    found, start = [], since
    while start <= until:
        end = min(start + timedelta(days=6), until)
        first, last = midnight_utc(start), midnight_utc(end + timedelta(days=1)) - timedelta(seconds=1)
        q = f"user:{owner} is:pr is:merged merged:{first:%Y-%m-%dT%H:%M:%SZ}..{last:%Y-%m-%dT%H:%M:%SZ}"
        nodes, after = [], None
        while True:
            args = ["gh", "api", "graphql", "-f", "query=" + QUERY, "-f", "q=" + q]
            code, out, err = run(args + (["-f", "after=" + after] if after else []), 60)
            if code != 0:
                raise RuntimeError(f"gh api graphql failed: {(err or out)[:200]}")
            answer = json.loads(out)
            if answer.get("errors"):
                raise RuntimeError(f"gh api graphql failed: {str(answer['errors'])[:200]}")
            search = answer["data"]["search"]
            if search["issueCount"] > 1000:
                raise RuntimeError(f"{search['issueCount']} merged PRs from {start} to {end}: GitHub's search gives 1000")
            nodes += search["nodes"]
            if not search["pageInfo"]["hasNextPage"]:
                break
            after = search["pageInfo"]["endCursor"]
        if len(nodes) < search["issueCount"]:
            raise RuntimeError(f"GitHub gave {len(nodes)} of {search['issueCount']} merged PRs from {start} to {end}")
        found += nodes
        start = end + timedelta(days=1)
    return found


def feature(title):
    part = PART.match(title)
    return part.group(1).strip() if part else title


def with_rows(prs, links, titles):
    """The PRs of your own repos, each with its `project` folder, `repo` name, local `day` and `row`: the feature it
    counts for. `titles` maps a merge commit to the title of the autopilot's item. A PR in `{repo}-private` counts for
    `{repo}`."""
    named = {feature(t) for t in titles.values() if PART.match(t)}
    kept = []
    for pr in prs:
        repo = pr["repository"]["name"].removesuffix("-private")
        if repo.lower() not in links:
            continue
        at = datetime.fromisoformat(pr["mergedAt"].replace("Z", "+00:00"))
        title = titles.get((pr.get("mergeCommit") or {}).get("oid"))
        name = title or pr["title"]
        if UPKEEP.match(name) or UPKEEP.match(feature(name)) or (pr.get("author") or {}).get("login") == "dependabot":
            row = UPKEEP_ROW
        elif not title:
            row = OTHER_ROW
        else:
            row = next((n for n in named if title.startswith(n + ":")), feature(title))
        kept.append({"project": links[repo.lower()][0].name, "repo": repo, "number": pr["number"], "title": pr["title"],
                     "url": pr["url"], "at": pr["mergedAt"], "day": at.astimezone().date(), "row": row})
    return sorted(kept, key=lambda p: p["at"], reverse=True)


def left_out(folder):
    """True when the project's README says `Progress page: no`."""
    readme = Path(folder, "README.md")
    return readme.is_file() and bool(NOT_ON_PAGE.search(readme.read_text(encoding="utf-8-sig", errors="replace")))


def read_features(folder):
    """(file name, [status per feature], [lines it cannot read]) of the newest `-features.md`, or None."""
    files = sorted(p for p in Path(folder).glob("*-features.md") if re.fullmatch(r"\d{8}-features\.md", p.name))
    if not files:
        return None
    rows, unread = [], []
    for line in files[-1].read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "Checked:")):
            continue
        if m := FEATURE_LINE.fullmatch(line):
            rows.append(m[1].capitalize())
        else:
            unread.append(line)
    return files[-1].name, rows, unread


# --- The day files: projects/progress/{yyyyMMdd}-progress.md --------------------------------------------------------

def last_day_written(notes):
    days = [m[1] for p in Path(notes, "progress").glob("*.md") if (m := DAY_FILE.fullmatch(p.name))]
    return datetime.strptime(max(days), "%Y%m%d").date() if days else None


def day_text(day, prs, repos):
    """The file of one day. `repos`: [(project, name)] in the page's order."""
    out = [f"# Progress {day:%Y-%m-%d}", ""]
    for project, name in repos:
        mine = [p for p in prs if p["project"] == project and p["day"] == day]
        if not mine:
            continue
        out += [f"## {name}: {len(mine)} merged", ""]
        for row in ordered_rows(mine):
            theirs = [p for p in mine if p["row"] == row]
            out.append(f"- {row} ({len(theirs)})")
            out += [f"  - [#{p['number']} {p['title']}]({p['url']})" for p in reversed(theirs)]
        out.append("")
    if len(out) == 2:
        out += ["Nothing merged.", ""]
    return "\n".join(out)


def write_if_changed(path, text, replace):
    path = Path(path)
    if path.exists() and path.read_bytes() == text.encode("utf-8"):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(text.encode("utf-8"))
    replace(temp, path)


# --- The page --------------------------------------------------------------------------------------------------------

def ordered_rows(prs):
    """The row names of `prs`: features with the most PRs first, then the two collecting rows."""
    counts = collections.Counter(p["row"] for p in prs)
    names = sorted((n for n in counts if n not in (UPKEEP_ROW, OTHER_ROW)), key=lambda n: (-counts[n], n.lower()))
    return names + [n for n in (UPKEEP_ROW, OTHER_ROW) if n in counts]


def day_name(day, today):
    return "Today" if day == today else f"{day:%a} {day.day}"


def standing(name, features):
    """A repo's heading with the features done. `features`: from `read_features`."""
    if not features:
        return f"\n## {name}\n\nNo feature list yet."
    file, rows, unread = features
    done = rows.count("Done")
    out = f"\n## {name}: {done} of {len(rows)} features done"
    if unread:
        shown = "; ".join(x[:80] for x in unread[:3]) + (f"; {len(unread) - 3} more" if len(unread) > 3 else "")
        out += f"\n\nLines not read in {file} ({len(unread)}): {shown}"
    return out


def day_block(day, prs, repos, rs, today):
    """The count of one day, then per repo its count and features. RS.AI shows its count only."""
    of_day = [p for p in prs if p["day"] == day]
    out = ""
    for project, name in repos:
        mine = [p for p in of_day if p["project"] == project]
        if not mine:
            continue
        line = f"- **{name}: {len(mine)}**"
        if project != rs:
            counts = collections.Counter(p["row"] for p in mine)
            line += ". " + "; ".join(r + (f" ({counts[r]})" if counts[r] > 1 else "") for r in ordered_rows(mine))
        out += line + "\n"
    return f"\n## {day_name(day, today)}: {len(of_day)} merged\n" + out


def page(prs, repos, rs, features, now):
    """The Markdown page. `prs`: newest first. `now`: the local time the page is made at. `features`: {project:
    `read_features`}."""
    today = now.date()
    monday = today - timedelta(days=today.weekday())
    out = f"# Progress\n\nUpdated {today:%a} {today.day} {today:%b}, {now:%H:%M}\n"
    out += "".join(standing(name, features.get(project)) for project, name in repos if project != rs)
    out += "".join(day_block(today - timedelta(days=n), prs, repos, rs, today) for n in range(3))
    week = [p for p in prs if p["project"] == rs and p["day"] >= monday]
    out += f"\n## RS.AI this week: {len(week)} merged\n"
    if week:
        out += "".join(f"- {p['title']}\n" for p in week)
    return out


# --- The whole run ---------------------------------------------------------------------------------------------------

def build(run, owner, notes, page_path, links, order, state, now, since=None, write_days=True, write_page=True,
          replace=os.replace):
    """Writes the day files and the page. `run(args, timeout)` returns (code, stdout, stderr). `links`: {folder name in
    lower case: [project folders]}; `order`: repo names, most important first; `replace`: puts a written file in place;
    `now`: the time in UTC; `since`: the first day whose file is written, else the newest file's day, so a day the loop
    did not run is filled. `write_days` and `write_page` False: no day files, no page, for a checkout of RS.AI that is
    not on `main` (the sync of projects/ takes no other branch). Returns {"merged": the PRs read, "unread": lines of a
    feature list it cannot read}. Writes nothing when GitHub does not give every PR."""
    local = now.astimezone()
    today = local.date()
    monday = today - timedelta(days=today.weekday())
    recent = {today - timedelta(days=n) for n in range(3)}
    first = since or last_day_written(notes) or monday - timedelta(days=7)
    found = merged_prs(run, owner, min(first, monday, *recent), today)

    titles = {i["mergeCommit"]: i["title"] for i in state.get("items", {}).values() if i.get("mergeCommit")}
    prs = with_rows(found, links, titles)
    rs = links["rs.ai"][0].name
    projects = {folders[0].name: folders[0] for folders in links.values()}

    names = {}  # project -> the name the page shows: the build order's spelling, else GitHub's or the folder on this PC
    for name in order:
        if found_links := links.get(name.lower()):
            names.setdefault(found_links[0].name, name)
    for p in prs:
        names.setdefault(p["project"], p["repo"])
    for entry in list(state.get("items", {}).values()) + state.get("pending", []):
        base = os.path.basename(os.path.normpath(entry["repo"]))
        if base.lower() in links:
            names.setdefault(links[base.lower()][0].name, base)
    rank = [n.lower() for n in order]

    def place(item):
        low = item[1].lower()
        return rank.index(low) if low in rank else len(rank), low

    def repos(shown):
        return sorted(((p, names.get(p, p)) for p in shown), key=place)

    if write_days:
        all_days = repos({p["project"] for p in prs})
        day = first
        while day <= today:
            write_if_changed(Path(notes, "progress", f"{day:%Y%m%d}-progress.md"), day_text(day, prs, all_days), replace)
            day += timedelta(days=1)

    hidden = {p for p, folder in projects.items() if left_out(folder)}
    features = {p: f for p in projects if p not in hidden and (f := read_features(Path(notes, p)))}
    if write_page:
        on_page = [p for p in prs if p["project"] not in hidden
                   and (p["day"] in recent or (p["project"] == rs and p["day"] >= monday))]
        shown = {p["project"] for p in on_page if p["day"] in recent} | set(features)
        write_if_changed(page_path, page(on_page, repos(shown), rs, features, local), replace)
    return {"merged": len(prs),
            "unread": [f"{p}/{f[0]}: {x}" for p, f in features.items() for x in f[2]]}
