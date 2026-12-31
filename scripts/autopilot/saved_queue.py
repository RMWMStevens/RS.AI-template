"""The queue saved outside this computer, so a rebuilt one goes on with it: `projects/progress/queue-{pc}.md`, which
the projects/ sync pushes. autopilot.py passes its own names in as `ap`.

A record of the file that the state does not hold, and never wrote, is from before a rebuild. It stays in the file until
`take_up` put it back in line or left it out.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

# The keys of an item or an entry in line that a new start needs
FIELDS = ("brief", "pr", "request", "question", "after", "designOnly", "builder", "builderWhy", "selfQueued", "wentOnFor",
          "prTitle", "titled", "waitsFix")
WORDS = ("brief", "request", "question", "reason")  # free text: it may name a folder of this computer
STAGES = ("design", "build", "change", "ask", "ready", "stopped", "designed")
AGAIN = "The computer was rebuilt and the review result is gone: review the whole PR again, then publish it."
WAIT = 15  # seconds a command waits for a sync run before it writes
FAILS = (RuntimeError, ValueError, OSError, subprocess.SubprocessError)


def file_of(ap, pc):
    return os.path.join(ap.NOTES, "progress", f"queue-{pc}.md")


def me_sync(ap):
    return ap.load_module("rs_me_sync", os.path.join(ap.RS, "hooks", "me-sync.py"))


def relative(path, folder):
    """`path` seen from `folder`, with forward slashes; None when it is not inside it."""
    try:
        rel = os.path.relpath(path, folder)
    except ValueError:  # another drive
        return None
    return None if rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel) else rel.replace("\\", "/")


def blocked(ap, sync_needed=True):
    """Why this computer's queue cannot be saved (or, without `sync_needed`, read), as a few words; "" when it can."""
    if not ap.pc_name():
        return "~/.rs-ai/inbox.md has no `PC: {name}` line: add one"
    if not relative(ap.NOTES, ap.RS):
        return "projects/ is not inside RS.AI"
    sync = me_sync(ap)
    if sync_needed and sync.OFF_SWITCH.is_file():
        return f"the sync of projects/ is off (delete {sync.OFF_SWITCH.as_posix()} to turn it on)"
    code, branch, _ = ap.git(ap.RS, "branch", "--show-current")
    return "" if code == 0 and branch == "main" else f"RS.AI is on {branch or 'no branch'}, not on main"


def settle(ap, seconds=WAIT):
    """Waits for a sync run to end: a write during its rebase makes it give up."""
    end = time.monotonic() + seconds
    while ap.pc_name() and me_sync(ap).run_in_progress() and time.monotonic() < end:
        time.sleep(0.5)


def pull(ap):
    """Gets the newest main of RS.AI, so the newest queue counts. It pulls as the sync does, with the same refusals.
    Raises RuntimeError."""
    sync = me_sync(ap)
    handle = sync.wait_for_lock()
    if handle is None:
        raise RuntimeError("a sync run of RS.AI holds its lock")
    try:
        git_dir = Path(sync.out("rev-parse", "--path-format=absolute", "--git-dir"))
        sync.stop_for_operation(git_dir)
        sync.fetch_origin()
        sync.rebase_on_origin(git_dir, {})
    except sync.Stop as e:
        # The problem and its fix, without the time in front: a reason is logged once. Callers add their own period.
        why = str(e).partition("): ")[2] or str(e)
        raise RuntimeError(f"pulling RS.AI failed: {why.removesuffix(' Tell the user.').rstrip('.')}") from e
    finally:
        sync.release(handle)


# --- The file -------------------------------------------------------------------------------------------------------

def words(record):
    stage = {"ready": "open PR", "designed": "designed only"}.get(record["stage"], record["stage"])
    return stage + (f" {record['pr']}" if record.get("pr") else "")


def render(pc, records):
    lines = [f"# Queue of {pc}", "",
             "The RS Autopilot writes this file, so it goes on with its queue after a rebuild of the computer. Do not edit",
             "it: `autopilot.py drop {key}` takes a feature out.", ""]
    lines += [f"{n}. {r['repo']} · {r['title']}: {words(r)}" for n, r in enumerate(records, 1)] or ["Nothing in line."]
    return "\n".join([*lines, "", "```json", json.dumps(records, indent=1, ensure_ascii=False), "```", ""])


def parse(text, path):
    """The records of a queue file's text, "" being no file. Raises ValueError on a damaged one."""
    if not text:
        return []
    block = re.search(r"\n```json\n(.*)\n```", text, re.DOTALL)
    try:
        records = json.loads(block.group(1)) if block else None
    except ValueError:
        records = None
    if not isinstance(records, list) or not all(isinstance(r, dict) and r.get("key") and r.get("repo") and r.get("title")
                                                and r.get("stage") in STAGES for r in records):
        raise ValueError(f"{path} cannot be read: fix or delete it")
    return records


def known(state):
    return {*state["items"], *(e["key"] for e in state["pending"])}


def left(state, records):
    """The records that are still to be taken up: the state does not hold them and never wrote them."""
    seen = known(state) | set(state.get("savedKeys", []))
    return [r for r in records if r["key"] not in seen]


def folders(ap):
    return (("{RS}", ap.RS), ("{REPOS}", ap.REPOS), ("{HOME}", os.path.expanduser("~")))


def portable(ap, text):
    for mark, folder in folders(ap):
        text = text.replace(folder, mark).replace(Path(folder).as_posix(), mark)
    return text


def local(ap, value):
    if isinstance(value, str):
        for mark, folder in folders(ap):
            value = value.replace(mark, folder)
    return value


def note_ref(ap, repo, note):
    for mark, folder in (("rs:", ap.RS), ("repo:", repo), ("repos:", ap.REPOS)):
        if rel := relative(note, folder):
            return mark + rel
    return None


def note_path(ap, repo, ref):
    mark, _, rel = (ref or "").partition(":")
    root = {"rs": ap.RS, "repo": repo, "repos": ap.REPOS}.get(mark)
    return os.path.normpath(os.path.join(root, rel)) if root and rel else None


def feature_of(state, key):
    """The item of `key`, else its entry in line (which may have a PR too), else None."""
    return state["items"].get(key) or next((e for e in state["pending"] if e["key"] == key), None)


def wait_target(ap, state, item):
    """What a wait for `item` waits for after a rebuild: its PR; after a revert the PR of its fix, or the fix's key
    while the fix has none. None when there is nothing to name."""
    first = item
    while (item.get("revert") or {}).get("sha") and not ap.landed(state, item):
        key = item["revert"].get("fix") or ap.fix_key_of(item)
        fix = feature_of(state, key)
        if not fix:
            return key
        item = fix
    return item.get("pr") or (None if item is first else item["key"])


def waits(ap, state, src):
    """What each `Waits for:` line of `src`'s note waits for after a rebuild, by its name: a rebuilt computer knows no
    feature that is over, only its PR. A line that names a PR is here only when that PR was reverted."""
    found = {}
    others = [i for i in [*state["items"].values(), *state["pending"]] if i["key"] != src["key"]]
    for name in ap.waits_named(src.get("note")):
        kept = state.get("savedWaits", {}).get(src["key"], {}).get(name)
        if ap.PR_URL.fullmatch(name):
            same = [i for i in others if ap.same_pr(i.get("pr"), name) and (i.get("revert") or {}).get("sha")]
        else:
            same = [i for i in others if i["key"] == name or i["title"].casefold() == name.casefold()]
        if kept and not ap.PR_URL.fullmatch(kept):  # the key of a fix: its PR, once it has one
            same = [i for i in others if i["key"] == kept] or same
        if target := next((t for i in same if (t := wait_target(ap, state, i))), None) or kept:
            found[name] = target
    return found


def branch_of(ap, src):
    """The branch of a feature's work, "" when none is known. Without a PR, a rebuilt computer finds it by this."""
    branch = src.get("branch") or (src.get("vibe") or {}).get("branch") or (src.get("failover") or {}).get("branch")
    # A Claude chat works through `git -C`: only its push names the branch (git-hooks/check_push.py)
    return branch or ap.read(ap.item_file(src["key"], "branch"), errors="replace").strip()


def records(ap, state, before=()):
    """(The records of the features and asks in line, at work, stopped, designed only or with an open PR, in that order;
    how many of work repos are left out). `before`: the records of the file, whose `since` and `branch` stay."""
    queued = {e["key"] for e in state["pending"]}
    items = [i for i in state["items"].values() if i["key"] not in queued]
    at_work = [i for i in items if i["stage"] in ap.ACTIVE and not ap.waits_for_build(i)]
    rest = [*[i for i in items if ap.waits_for_build(i)], *state["pending"],
            *[i for stage in (*ap.OPEN_PR, "stopped", "designed") for i in items if i["stage"] == stage]]
    old = {r["key"]: r for r in before}
    found, work = [], 0
    for src in [*at_work, *rest]:
        if not ap.own_repo(src["repo"]):
            work += 1
            continue
        stage = "build" if "stage" in src and ap.waits_for_build(src) else src.get("stage") or ap.stage_of(src)
        was = old.get(src["key"], {})
        # an entry in line has its own `at`: a feature that was handed over again counts from then
        first = src.get("at") or was.get("since") or (src.get("history") or [""])[0].split(" ")[0] or ap.now_iso()
        record = {"key": src["key"], "repo": os.path.basename(os.path.normpath(src["repo"])), "title": src["title"],
                  "stage": stage, "since": first, **{k: src[k] for k in (*FIELDS, *ap.CARRIED) if src.get(k)}}
        if branch := branch_of(ap, src) or was.get("branch"):
            record["branch"] = branch
        if src.get("note") and (ref := note_ref(ap, src["repo"], src["note"])):
            record["note"] = ref
        if stage == "stopped":
            record.update(reason=src.get("reason", ""), stoppedStage=src.get("stoppedStage") or "design")
        if stage == "ready" or stage == "stopped" and record["stoppedStage"] != "change":
            record.pop("request", None)  # that change is done: the new review must not repeat it
        if stage == "designed" and (at := ap.designed_only_at(src)):
            record["designedAt"] = at
        if names := waits(ap, state, src):
            record["waits"] = names
        if fix := src.get("waitsFix"):
            if url := (feature_of(state, fix) or {}).get("pr") or was.get("waitsFixPr"):
                record["waitsFixPr"] = url
        for k in WORDS:
            if record.get(k):
                record[k] = portable(ap, record[k])
        found.append(record)
    return found, work


def save(ap, state, gone=(), anyway=False):
    """Writes the file when the queue changed, and starts a sync. Returns why it is not saved, or "". `gone`: keys of
    records to take out. `anyway`: write also while a sync runs; without it the next tick writes. Call it with the state
    lock held, and save the state after it: it keeps the reason for `status`."""
    if not anyway and me_sync(ap).run_in_progress():
        return "a sync of RS.AI runs"
    why = blocked(ap) or write_file(ap, state, gone, anyway)
    if why and why != state.get("queueWhy"):
        ap.log(f"the queue is not saved: {why}")
    state["queueWhy"] = why
    return why


def write_file(ap, state, gone, anyway):
    """The write of `save`. Returns why it failed, or ""."""
    pc = ap.pc_name()
    path = file_of(ap, pc)
    try:
        if "savedKeys" not in state:  # this state never saw the file: a newer one may be on GitHub
            # a failed pull is tried again by a tick only after PR_CHECK: it holds the state lock while it fetches
            failed = state.get("pullFailed")
            if failed and not anyway and ap.utcnow() - ap.parse_utc(failed["at"]) < timedelta(seconds=ap.PR_CHECK):
                return failed["why"]
            try:
                pull(ap)
            except FAILS as e:
                state["pullFailed"] = {"at": ap.now_iso(), "why": str(e)}
                raise
            state.pop("pullFailed", None)
        text = ap.read(path)
        before = parse(text, path)
        own, _ = records(ap, state, before)
        keep = [r for r in left(state, before) if r["key"] not in gone]
        new = render(pc, [*keep, *own])
        changed = new != text and bool(text or keep or own)
        if changed:
            ap.write(path + ".tmp", new)
            ap.replace_file(path + ".tmp", path)
    except FAILS as e:
        return str(e)
    state["savedKeys"] = [r["key"] for r in own]  # after the write: else a failed one brings a dropped feature back
    if changed:
        me_sync(ap).start_run()
    return ""


def forget(ap, state, key):
    """Takes a record that is still to be taken up out of the file. Returns "" when it did, why it could not, or None
    when the file holds no such record."""
    try:
        path = file_of(ap, ap.pc_name())
        found = any(r["key"] == key for r in left(state, parse(ap.read(path), path)))
    except FAILS as e:
        return str(e)
    return save(ap, state, gone=(key,), anyway=True) if found else None


def status(ap, state):
    """The lines `status` adds about the saved queue."""
    own, work = records(ap, state)
    lines = [f"Saved queue: {work} of work repos not saved, they are only on this computer."] if work else []
    pc = ap.pc_name()
    try:
        waiting = left(state, parse(ap.read(file_of(ap, pc)), file_of(ap, pc))) if pc else []
    except FAILS as e:
        return [*lines, f"Saved queue: {e}"]
    if waiting:
        lines.append(f"Saved queue: {len(waiting)} not taken up yet: `take-up`.")
    if (own or waiting) and (why := blocked(ap) or state.get("queueWhy")):
        lines.append(f"Queue not saved: {why}.")
    return lines


# --- Taking up after a rebuild --------------------------------------------------------------------------------------

def others(ap, pc):
    """(repo, title) of each record of another computer's file, with that computer's name. Raises ValueError on a damaged
    file."""
    found = {}
    for path in glob.glob(os.path.join(glob.escape(os.path.join(ap.NOTES, "progress")), "queue-*.md")):
        name = os.path.basename(path)[len("queue-"):-len(".md")]
        if name.casefold() == pc.casefold():
            continue
        for r in parse(ap.read(path, errors="replace"), path):
            found[(r["repo"].casefold(), r["title"].casefold())] = name
    return found


def repo_of(ap, record):
    return ap.RS if record["repo"] == os.path.basename(ap.RS) else os.path.join(ap.REPOS, record["repo"])


def clone_first(ap, record):
    slug = ap.repo_slug(record["pr"]) if record.get("pr") else f"{ap.github_owner() or '{owner}'}/{record['repo']}"
    return f"its repo is not on this computer: gh repo clone {slug} \"{repo_of(ap, record)}\""


def find_pr(ap, record):
    """The URL of the PR of a record that names none, found by its branch or title, or None. An open one counts first.
    Raises RuntimeError when GitHub cannot be read."""
    code, out, err = ap.run(["gh", "pr", "list", "--state", "all", "--limit", "200", "--json",
                             "url,state,title,headRefName,createdAt"], 60, cwd=repo_of(ap, record))
    if code != 0:
        raise RuntimeError((err or out)[:200])
    titles = {t.casefold() for t in (record["title"], record.get("prTitle")) if t}
    since = ap.parse_utc(record["since"]) if record.get("since") else None
    mine = [p for p in json.loads(out or "[]")
            if (p["title"].casefold() in titles or p["headRefName"] == record.get("branch"))
            and (p["state"] == "OPEN" or not since or ap.parse_utc(p["createdAt"]) >= since)]  # an open one may be older
    return next((p["url"] for p in sorted(mine, key=lambda p: p["state"] != "OPEN")), None)


def check(ap, record, elsewhere):
    """The latest state of a saved record decides: ("go", the record, with a PR found for it), ("keep", why it stays in
    the file) or ("gone", why it leaves it)."""
    if pc := elsewhere.get((record["repo"].casefold(), record["title"].casefold())):
        return "gone", f"{pc} has it in line"
    if record["stage"] == "ask":
        return ("go", record) if os.path.exists(os.path.join(repo_of(ap, record), ".git")) else ("keep", clone_first(ap, record))
    repo = repo_of(ap, record)
    here = os.path.exists(os.path.join(repo, ".git"))
    note = note_path(ap, repo, record.get("note"))
    pr = record.get("pr")
    try:
        if not pr:
            if note and ap.note_done_since(note, record.get("since") or ap.now_iso()):
                return "gone", "its note says it is built and merged"
            if not here:
                return "keep", clone_first(ap, record)
            pr = find_pr(ap, record)
        info = ap.gh_pr(pr, "url,state,isDraft,author,isCrossRepository") if pr else None
    except FAILS as e:
        return "keep", f"GitHub could not be read: {str(e)[:150]}"
    if info and info.get("state") != "OPEN":
        return "gone", f"its PR {pr} is {str(info.get('state')).lower()}"
    if not here:
        return "keep", clone_first(ap, record)
    if not info:
        if record.get("note") and not (note and os.path.isfile(note)):
            return "keep", f"its note is not here: {record['note']}"
        return "go", record
    if ap.pr_origin(info) == "outside":
        return "keep", f"its PR {pr} is from outside"
    # A PR built on a reverted one does not merge alone until the fix merged, also when that was before the rebuild. A
    # stopped feature follows the fix's PR once it is back (`restore`).
    if record.get("waitsFixPr") and record["stage"] != "stopped":
        try:
            if ap.gh_pr(record["waitsFixPr"], "state").get("state") == "MERGED":
                record = {k: v for k, v in record.items() if k != "waitsFix"}
        except FAILS as e:
            return "keep", f"GitHub could not be read: {str(e)[:150]}"
    stays_stopped = record["stage"] == "stopped" and record.get("pr")
    if not stays_stopped and not info.get("isDraft"):  # the PR is not ready until its new review is done
        try:
            code, out, err = ap.run(["gh", "pr", "ready", pr, "--undo"], 60)
        except FAILS as e:
            code, out, err = 1, "", str(e)
        if code != 0:
            return "keep", f"its PR {pr} could not be set to draft: {(err or out)[:150]}"
    found = {**record, "pr": pr}
    if record["stage"] in ("stopped", "designed") and not record.get("pr"):
        found["stage"] = "ready"  # it got a PR the file does not know
        found.pop("designOnly", None)
    return "go", found


def restore(ap, state, record):
    """Puts a record back: in line at its stage, or as the stopped or designed-only item it was."""
    repo, stage = repo_of(ap, record), record["stage"]
    item = {"key": record["key"], "title": record["title"], "repo": repo, "note": note_path(ap, repo, record.get("note")),
            **{k: local(ap, record[k]) for k in (*FIELDS, *ap.CARRIED) if record.get(k)}}
    reason, stopped_stage = local(ap, record.get("reason", "")), record.get("stoppedStage") or "design"
    fix = item.get("waitsFix")
    if fix and not item.get("pr") and stage in ("design", "build"):  # no PR to hold: it waits, as when it was reverted
        reason = (f"it was built on a PR that was reverted; it waits for the fix {fix}, and goes on by itself once the "
                  f"fix's PR merges, while the RS Autopilot runs")
        stage, stopped_stage = "stopped", stage
    if stage == "stopped":
        if record.get("waitsFixPr") and ap.stopped_for_fix({**item, "stage": stage, "reason": reason}):
            reason = f"Waits for {record['waitsFixPr']}: the fix of {item.get('after')}, which was reverted"
            item.pop("waitsFix")
        at = ap.now_iso()
        state["items"][item["key"]] = {**item, "stage": stage, "reason": reason, "stoppedAt": at,
                                       "stoppedStage": stopped_stage, "history": [f"{at} stopped: {reason}"]}
    elif stage == "designed":
        state["items"][item["key"]] = {**item, "stage": stage, "history": [
            f"{record.get('designedAt') or ap.now_iso()} designed only, note {item['note']}"]}
    else:
        start = "change" if item.get("pr") else "build" if stage == "build" else None
        if start == "change":
            item["request"] = f"{item['request']}\n{AGAIN}" if item.get("request") else AGAIN
        entry = ap.entry_of(item, start)
        if item.get("waitsFix"):  # `entry_of` drops it, and with it the hold on a merge alone
            entry["waitsFix"] = item["waitsFix"]
        state["pending"].append(entry)
    if record.get("waits"):
        state.setdefault("savedWaits", {})[item["key"]] = record["waits"]


def take_up(ap):
    """Puts the saved queue back after a rebuild, after a check of each record's latest state. Returns the lines to
    print: none when there is nothing to take up. Twice adds nothing twice, and a stop halfway loses nothing: a record
    leaves the file only after the state holds it."""
    pc = ap.pc_name()
    if not pc or not relative(ap.NOTES, ap.RS):
        return []
    path = file_of(ap, pc)
    with ap.Locked():
        state = ap.load()
    try:
        waiting = left(state, parse(ap.read(path), path))
        if not waiting and ("savedKeys" in state or me_sync(ap).OFF_SWITCH.is_file()):
            return []  # with the sync off, RS.AI is not pulled for a queue that is not there
        if why := blocked(ap, sync_needed=False):
            return [f"Saved queue not taken up: {why}."] if waiting else []
        pull(ap)
        waiting = left(state, parse(ap.read(path), path))
        elsewhere = others(ap, pc)
    except FAILS as e:
        return [f"Saved queue not read: {e}. Nothing started; it is checked again at the next start."]
    checked = [(r, *check(ap, r, elsewhere)) for r in waiting]  # outside the lock: each may read GitHub
    went, stayed = 0, []
    settle(ap)
    with ap.Locked():
        state = ap.load()
        keys = state.setdefault("savedKeys", [])  # main is pulled: the file here is the newest
        for record, verdict, value in checked:
            if record["key"] not in known(state):
                if verdict != "go":
                    stayed.append(f"- {record['repo']} · {record['title']}: {value}")
                    continue
                restore(ap, state, value)
                went += 1
            keys.append(record["key"])  # also when the write below fails: a drop must not bring it back
        ap.save(state)  # first: a record leaves the file only once the state holds it
        save(ap, state, gone=[r["key"] for r, verdict, _ in checked if verdict == "gone"], anyway=True)
        loop = ""
        if went and ap.has_work(state):
            loop = ap.spawn_loop(state)  # it saves the state
        else:
            ap.save(state)
    if not (went or stayed):
        return []
    return [f"Saved queue: {went} went back in line, {len(stayed)} did not." + (f" {loop}." if loop else ""), *stayed]


# --- Before a Reset --------------------------------------------------------------------------------------------------

def save_now(ap):
    """For `Reset`: saves and syncs the queue now. Returns the lines that say whether GitHub has it."""
    pc = ap.pc_name()
    settle(ap)
    with ap.Locked():
        state = ap.load()
        own, work = records(ap, state)
        path = file_of(ap, pc) if pc else ""
        if not own and not (path and os.path.isfile(path)):
            why = f" {work} of work repos are not saved." if work else ""
            return [f"No queue: nothing to save.{why}"]
        why = save(ap, state, anyway=True)
        ap.save(state)
    again = [f"{i['title']} ({i['stage']})" for i in state["items"].values()
             if i["stage"] in ap.ACTIVE and not ap.waits_for_build(i) and ap.own_repo(i["repo"])]
    if not why:
        try:
            code, out, err = ap.run([sys.executable, "-I", os.path.join(ap.RS, "hooks", "me-sync.py"), "run"], 180,
                                    cwd=ap.RS)
        except FAILS as e:
            code, out, err = 1, "", str(e)
        text = ap.read(path)
        rel = relative(path, ap.RS)
        if ap.git(ap.RS, "show", f"origin/main:{rel}")[1] != text.strip():
            why = f"the sync did not push it: {(err or out)[:300] or 'no output'}"
    if why:
        return [f"Queue NOT saved: {why}."]
    lines = [f"Queue saved: {len(parse(ap.read(path), path))} features."]
    if work:
        lines.append(f"Not in it: {work} of work repos.")
    if again:
        lines.append(f"Starts again after the Reset: {', '.join(again)}.")
    return lines
