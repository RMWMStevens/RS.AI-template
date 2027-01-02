"""The Vibe check runs of each feature (`autopilot.py vibe-check`, RS.AI docs/autopilot.md → Vibe checks): what ran and
which names still have no good run. autopilot_body.py writes it, hooks/guard.py reads it.

`{home}/vibe-checks/{key}.json`, beside the items: a chat may write in its item's own folder, never here.
    runs  in order: {"name", "folder", "tools"} of a run; {"name", "refused"} of one that never started;
          {"name", "skip": true} of one you leave out
How a run went is read from its folder: `exit.json`, which scripts/vibe_run.py writes when the run ends.
"""
import json
import os
import re

DEFAULT_TOOLS = ("read_file",)  # without `--tools`: a check gets the shell or a write tool only when it names it
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,59}")  # a check's name
TOOL = re.compile(r"[a-z][a-z0-9_]*")  # a tool's name: never a pattern, which `--enabled-tools` would also take


def path(home, key):
    return os.path.join(home, "vibe-checks", f"{key}.json")


def folder(home, key):
    """Where the run folders of a feature are."""
    return os.path.join(home, "vibe-checks", key)


def load(home, key):
    """The records of a feature. A file that is there and cannot be read raises: it may hold a failed check."""
    try:
        with open(path(home, key), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {}
    data.setdefault("runs", [])
    return data


def ended(run):
    """The `exit.json` of a run, or None while there is none."""
    try:
        with open(os.path.join(run["folder"], "run", "exit.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, KeyError):
        return None


def why_not_good(run):
    """Why this record is no good run, as a few words, or "" for a good one or one you leave out."""
    if run.get("skip"):
        return ""
    if run.get("refused"):
        return "it was refused"
    done = ended(run)
    if done is None:
        return "it has not ended"
    if done.get("kind") != "ok":
        return f"it ended with `{done.get('kind')}`"
    return "it did not do what it says" if done.get("problems") else ""


def failing(data):
    """[(name, why)] for each check whose last record is no good run."""
    last = {run["name"]: run for run in data["runs"]}
    return [(name, why) for name, run in last.items() if (why := why_not_good(run))]


def how_to_leave_out(key, name):
    return ("When it cannot run, ask me in questions.json (`needsUser`) whether to leave it out; on my yes the /rs:autopilot "
            f"chat runs `autopilot.py skip-vibe {key} {name}`. Never report the proof as done")


def refusal(home, key):
    """Why the PR of the feature stays a draft and is not merged, as the end of a sentence, or "" when each named check
    has a good run."""
    try:
        bad = failing(load(home, key))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        return f"the records of its Vibe checks cannot be read ({path(home, key)}: {e})"
    if not bad:
        return ""
    names = "; ".join(f"`{name}` ({why})" for name, why in bad)
    return (f"no good run of the Vibe check {names}. Run it again with `autopilot.py vibe-check --name {{name}} "
            f"--prompt-file {{file}}`. {how_to_leave_out(key, '{name}')}")
