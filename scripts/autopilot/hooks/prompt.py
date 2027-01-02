"""SessionStart hook of the autopilot (RS.AI docs/autopilot.md): `prompt.py {feature key} {stage} {autopilot home}`
for the stage rules, with `stage` at the end for this stage's part of them, with `mine` for my own rules, and with
`helper` as the SubagentStart hook. `--sizes {feature key} {autopilot home}` prints every common/stage prompt size against
LIMIT, without reading hook input or making a temp folder.

autopilot.py wires it only into the background chats it starts (`claude --bg --settings`), so no other chat runs it.
While items/{key}/autopilot.on exists, such a chat gets the rules as context when it starts, resumes or compacts:
../rules/unattended.md with the feature's facts filled in (items/{key}/item.json), its "The stages" cut down to this
stage's part, and my-rules.md from the autopilot home when it exists. They come from three hook calls, because Claude
Code cuts each hook's context above 10,000 characters to a short preview. Once the autopilot lets go of the feature, it
adds nothing. A subagent gets `helper` when it starts (`SubagentStart`): the bans, how to wait and my words, not the
rules, as it has its own brief; its own compaction adds nothing. On any error it writes a line to autopilot.log and exits 0 without output.

At each start on Linux it also makes the chat's temp folder again, also for a chat the autopilot let go of.
"""
import importlib.util
import json
import os
import re
import sys
from datetime import datetime

RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rules", "unattended.md")
LIMIT = 10000  # Claude Code replaces a hook's additionalContext above this with a file path and a preview (docs: hooks)
STAGE_PARTS = {"design": ("design",), "build": ("build",), "change": ("build", "change"), "ask": ("ask",)}
PART = re.compile(r"(?ms)^\*\*(\w+):\*\*.*?(?=^\*\*\w+:\*\*|^## |\Z)")
STAGES = re.compile(r"(?ms)^## The stages\n.*?(?=^## |\Z)")
BANS = re.compile(r"(?ms)^## Never\n.*")  # to the end of the rules: the bans, then how to wait and what another chat holds


def read(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:  # one bad byte in my-rules.md must not drop my rules
            return f.read()
    except OSError:
        return ""


def active(key, home):
    """False once the autopilot let go of the feature: the chat is mine again."""
    return os.path.exists(os.path.join(home, "items", key, "autopilot.on"))


def split_rules(text, stage):
    """Returns the rules without "The stages", and this stage's part of "The stages". A change chat also gets the
    build's part, which it follows."""
    m = STAGES.search(text)
    keep = STAGE_PARTS[stage]
    part = "".join(p.group(0) for p in PART.finditer(m.group(0)) if p.group(1) in keep)
    common = (text[:m.start()] + f"## The stages\nThe part for your stage comes as context of its own: \"RS Autopilot: "
              f"the {stage} stage\".\n\n" + text[m.end():])
    return common, "## The stages\n" + part


def context(key, stage, home, part="common"):
    """The stage rules without "The stages" (part "common"), or this stage's part of them (part "stage")."""
    if not active(key, home):
        return None
    item_dir = os.path.join(home, "items", key)
    item = json.loads(read(os.path.join(item_dir, "item.json")) or "{}")
    title = (item.get("title") or key)[:120]  # a long one would push the rules over LIMIT
    facts = {"{title}": title, "{stage}": stage, "{dir}": item_dir.replace("\\", "/"),
             "{repo}": (item.get("repo") or "").replace("\\", "/"), "{note}": (item.get("note") or "not written yet").replace("\\", "/"),
             "{pr}": item.get("pr") or "none yet"}
    with open(RULES, encoding="utf-8") as f:  # a missing rules file is an error, not empty rules
        common, staged = split_rules(f.read(), stage)
    text = staged if part == "stage" else common
    for k, v in facts.items():
        text = text.replace(k, v)
    if part == "stage":
        return (f"RS Autopilot: the {stage} stage of the feature \"{facts['{title}']}\". Part of the RS Autopilot's rules for "
                f"this chat; where they differ from the command and RS.AI's rules, these win.\n\n{text}")
    return (f"RS Autopilot: this chat works the feature \"{facts['{title}']}\" unattended, stage {stage}. Follow these rules "
            f"on top of the command and RS.AI's rules; where they differ, these win.\n\n{text}")


def prompt_sizes(key, home):
    """(stage, part, characters) for every common and stage prompt of this checkout."""
    rows = []
    for stage in STAGE_PARTS:
        for part in ("common", "stage"):
            text = context(key, stage, home, part)
            if text is None:
                raise ValueError("no stage rules: the autopilot has let go of this feature")
            rows.append((stage, part, len(text)))
    return rows


def mine(key, home):
    if not active(key, home):
        return None
    path = os.path.join(home, "my-rules.md").replace("\\", "/")
    text = read(path).strip()
    if not text:
        return None
    text = ("## My own rules for the RS Autopilot\nFollow these on top of the stage rules, the command and RS.AI's rules; "
            "where they differ, these win.\n\n" + text)
    if len(text) > LIMIT:
        return f"My own rules for the RS Autopilot are in `{path}`, too long to add here: read the whole file now and follow it."
    return text


def helper(key, home):
    """What a helper (subagent) of a stage chat gets as it starts, so its limits do not hang on the brief the chat writes:
    the stage's bans and how to wait, my answers, the change I asked for and the feature's brief, each word for word."""
    if not active(key, home):
        return None
    item_dir = os.path.join(home, "items", key).replace("\\", "/")
    item = json.loads(read(os.path.join(item_dir, "item.json")) or "{}")
    with open(RULES, encoding="utf-8") as f:  # a missing rules file is an error, not a helper without bans
        bans = BANS.search(f.read()).group(0).strip()
    intro = (f"RS Autopilot: you help the chat that works the feature \"{item.get('title') or key}\" unattended. What follows "
             "holds for you too, on top of your brief, and wins where they differ. Never call `AskUserQuestion`: put a question "
             "in your report.")
    words = (("My answers", read(os.path.join(item_dir, "words.md"))), ("The change I asked for", item.get("request")),
             ("What I asked for", item.get("brief")))
    text = "\n\n".join([intro, bans, *(f"## {head}\n{body.strip()}" for head, body in words if body and body.strip())])
    if len(text) > LIMIT:
        rest = f"\n\n[Cut here: read `{item_dir}/words.md` and `{item_dir}/item.json` in full before you start.]"
        text = text[:LIMIT - len(rest)] + rest
    return text


def make_temp(key, home, session):
    """Makes the chat's `TMPDIR` folder again: the loop removes it once the stage has ended, and a chat I open later still
    names it. Notes the chat in the folder, so the loop keeps it while that chat runs. Linux only."""
    if not sys.platform.startswith("linux"):
        return
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "item_temp.py")
    spec = importlib.util.spec_from_file_location("item_temp", path)
    temps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(temps)
    top = temps.root(home)
    with temps.locked(top):  # waits while the loop removes folders
        temps.record(temps.make(top, key), session, os.environ.get("RS_CHAT_ACCOUNT", ""))


def main():
    if sys.argv[1:2] == ["--sizes"]:
        if len(sys.argv) != 4:
            raise SystemExit("usage: prompt.py --sizes {feature key} {autopilot home}")
        for stage, part, size in prompt_sizes(sys.argv[2], sys.argv[3]):
            print(f"{stage} {part}: {size}/{LIMIT} characters")
        return
    key, stage, home = sys.argv[1], sys.argv[2], sys.argv[3]
    data = json.loads(sys.stdin.buffer.read())
    event = data.get("hook_event_name") or "SessionStart"
    if data.get("agent_id") and event != "SubagentStart":
        return  # a subagent's own compaction: the stage rules are its parent's
    if not sys.argv[4:]:  # once per start: the other calls of the same event add their own part
        try:  # before the rules: a fault in them must not leave the chat without its folder
            make_temp(key, home, data.get("session_id"))
        except OSError as e:
            log_failure(e, "the temp folder was not made")
    if sys.argv[4:] == ["helper"]:
        text = helper(key, home)
    elif sys.argv[4:] == ["mine"]:
        text = mine(key, home)
    elif sys.argv[4:] == ["stage"]:
        text = context(key, stage, home, "stage")
    else:
        text = context(key, stage, home)
    if text:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}, ensure_ascii=False))


def log_failure(error, what="no rules added"):
    """The chat then runs without it, so the failure must show in autopilot.log."""
    try:
        args = " ".join(sys.argv[1:3] + sys.argv[4:])
        with open(os.path.join(sys.argv[3], "autopilot.log"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} prompt.py {args}: {what}: {error!r}\n")
    except Exception:  # noqa: BLE001  nothing left to report to
        pass


if __name__ == "__main__":
    if sys.argv[1:2] == ["--sizes"]:
        main()  # a measuring option fails loudly, unlike a hook that must not stop the chat
    else:
        try:
            main()
        except Exception as e:  # noqa: BLE001  the chat goes on; the log shows the failure
            log_failure(e)
        sys.exit(0)
