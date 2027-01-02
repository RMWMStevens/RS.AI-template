"""Autopilot: takes the features you hand it through /rs:design and a build chat (plan, build, verify, review, PR),
one background chat per stage, and brings their questions, notes and PRs to your /rs:autopilot chat. It works only on
what you hand it. docs/autopilot.md in RS.AI says how it works.

    python autopilot.py add --repo <folder> --title "<feature>"   hand a feature over; starts the loop when it does not run
        --brief "<text>"                    the tracker's words for it, for the design
        --note <file>                       its note, when it has one
        --from build                        skip the design: the note holds the feature already
        --design-only                       stop after the design: no build starts, its note is the hand-off
        --change "<what to change>"         after its PR: a chat changes the PR's branch, then verifies and reviews again
        --pr <url>                          the PR for --change, when the autopilot did not open it
        --ask "<question>"                  a question for a research chat; on an ask it answered, a follow-up
        --self-queued                       handed over without your words: it also waits at the account's usage stop
        --builder claude|vibe               who builds: Claude (a chat) or Vibe (`vibe -p`, run by the loop); without it Vibe
                                            builds in a repo of mine with a `Builder checks:` line in its notes README, unless
                                            that README has a `Builder: claude` line or the builds are balanced to Claude
                                            (docs/autopilot.md, The Vibe builder)
    python autopilot.py wait [--take-over]  waits until something needs the /rs:autopilot chat: a line that can wait (a
                                            note, a merge, a stop) comes with the next one, after at most 30 minutes
    python autopilot.py answer <key>        sends items/<key>/answers.md to the feature's chat
    python autopilot.py costs import        put the costs of autopilot.log and the review runs into projects/claude-improvement/autopilot-costs-{pc}.csv
    python autopilot.py costs report [--since yyyy-mm-dd]  what the autopilot's chats cost, from the files of every PC
    python autopilot.py status              what runs and what waits for you, and the short list of your open steps
    python autopilot.py steps               every open step, grouped with its note
    python autopilot.py news                what was reported since the last `news`, for the /rs:autopilot chat
    python autopilot.py prs [--repo <folder>]  every open PR of the repo (or of the autopilot's repos), for the merge order
    python autopilot.py others --repo <folder>  the chats in the repo that are not in the autopilot's state
    python autopilot.py cleaned <key>       the clean-up after a merge is done
    python autopilot.py merge <key> <sha>   merge the feature's PR alone, after a MERGE line; it checks the rule again first
    python autopilot.py merge <key> --allowed  the same where you allow merging: you need not be
                                            away, and no feature needs to wait for the PR
    python autopilot.py merge <key> --said-yes  the same as --allowed after you said to merge a PR whose watch-out
                                            holds it for you (`Before the merge:`): that hold no longer applies; it also
                                            publishes and merges a draft that waits for another PR, or that its chat
                                            or the loop held with a `draftBecause`
        --with <key>                        (with --allowed or --said-yes) the PR of <key> merged just before: one
                                            deploy covers both (no migration in either)
    python autopilot.py unhold <key> --run <url>  clear the one `Before the merge:` watch-out of a PR, proven by a
                                            GitHub Actions run that passed at its head
    python autopilot.py unhold <key> --why "<reason>"  clear every `Before the merge:` watch-out of a PR, none of which is
                                            one of the three things that hold a PR (docs/autopilot.md → What holds a PR),
                                            or that is a step you did; either form publishes the draft the loop kept for
                                            the holds
    python autopilot.py revert <key>        after a BROKEN line: revert the PR, merge the revert, watch its deploy, and
        --why "<what failed>"               hand the fix over; --why when the loop saw no break (one you found)
    python autopilot.py start [--go]        start the loop again after a restart or a stop; --go also ends a usage-limit pause and
                                            lifts the usage gate for each window that is over
    python autopilot.py stop                stop the loop: its Claude chats keep running; a Vibe run, check or review
                                            at work ends, and `start` picks it up again
    python autopilot.py approve-setup <key> <hash>  allow the setup files its `SETUP` line names (hooks, allow rules, MCP)
    python autopilot.py drop <key>          let go of a feature or an ask, and stop its chat
    python autopilot.py take-up             put the saved queue back in line after a rebuild of the computer, after a
                                            check of each feature's latest state
    python autopilot.py save-queue          save and sync the queue now, and say whether GitHub has it (for `Reset`)
    python autopilot.py review <branch>     one review round of an RS.AI branch that is checked out in a worktree, on Vibe or
        [--round 1..5] [--since <sha>]      a Claude account, and waits for the report. --since: a round on the fix commits only
        [--note <file>] [--previous <file>] the work note, and a report of an earlier round (once per round)
        [--claude "<why>"]                  a text change that needs Claude: never Vibe, in any round
        [--important "<why>"]               merge or revert code, or you asked for Claude: never Vibe, in any round
        [--text]                            the last check: only the PR's text, against the head
    python autopilot.py review --wait <folder>  wait on for a review that was still running (exit 3)
    python autopilot.py vibe-check --name <name> --prompt-file <file>  a build or change chat: one small headless Vibe run
        [--folder <folder>] [--add-dir <folder>] [--system-prompt-file <file>] [--tools <names>]  with the guard on
    python autopilot.py vibe-check --wait <folder>  wait on for a check that was still running (exit 3)
    python autopilot.py skip-vibe <key> <name>  your answer to leave a check out: its PR may be published
    python autopilot.py auto-answers off|on   on: at night a build or change question gets its recommended option, for one night (off by default)
    python autopilot.py game now|HH:MM|done   limit new builds/changes: `now` starts at once, `HH:MM` 15 minutes before the game
                                            both end at the first 09:00 local after the game; `done` ends game mode at once
    python autopilot.py vibe-resume --repo <folder>   end the pause of Vibe in a repo after 3 failovers in a row
    python autopilot.py loop                the loop itself (add and start run it detached)

The loop ends by itself once no feature is in line, working, waiting for a PR to merge, has an open PR, or has a deploy
under watch, and no open step in the notes (an `## Open steps` section) has a reminder still to come. Your state lives
in ~/.rs-autopilot/ (RS_AUTOPILOT_HOME overrides it), outside ~/.claude, where Claude Code guards every write. The hooks
in hooks/ run only in the chats it starts.
"""
import calendar
import concurrent.futures
import contextlib
import csv
import ctypes
import fnmatch
import glob
import hashlib
import http.client
import io
import importlib.util
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

if os.name == "nt":
    import msvcrt
else:
    import fcntl

SELF = os.path.abspath(__file__)
HERE = os.path.dirname(SELF)
HOOKS = os.path.join(HERE, "hooks")
STAGE_ITEM = os.environ.pop("RS_STAGE_ITEM", None)  # the folder of the feature whose chat or Vibe builder started this
os.environ.pop("RS_CHAT_STAGE", None)  # the guard of that chat is not for what this starts, such as a review
if STAGE_ITEM:  # its pre-push check (`item_env`) must not stop a merge, a revert or the loop, nor reach what they start
    os.environ["GIT_CONFIG_KEY_0"] = "rsai.nothing"
# All a stage chat may run while the autopilot works its feature (hooks/guard.py holds the same list)
AUTOPILOT_FREE = ("review", "status", "prs", "others", "vibe-check", "--help", "-h")
RS = os.path.dirname(os.path.dirname(HERE))  # the RS.AI folder: its projects/ holds the notes of your own projects
REPOS = os.path.dirname(RS)  # your repos stand beside RS.AI: `status` reads their release tags
NOTES = os.path.join(RS, "projects")  # where the `## Open steps` sections are read
RUN_TREE = os.path.join(RS, "scripts", "run_tree.py")
UNATTENDED = os.path.join(RS, "scripts", "unattended.py")  # whether agents may work unattended on this computer
SYNC_RULES = os.path.join(RS, "hooks", "sync-rules.py")  # reads the `Lokale map:` lines that link a repo to its notes
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
PC_FILE = os.path.join(HERE, "pc.py" if os.name == "nt" else "pc_linux.py")
KNOWS_AWAY = os.name == "nt"  # setup.py keeps Claude Code's presence file only on Windows: elsewhere it is always gone
HOME = os.environ.get("RS_AUTOPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".rs-autopilot")
ITEMS = os.path.join(HOME, "items")
STATE = os.path.join(HOME, "state.json")  # the state without what the next two files hold
FINISHED = os.path.join(HOME, "finished.json")  # the finished items: most of the bytes, and they rarely change
TICKS = os.path.join(HOME, "ticks.json")  # the two clocks that change each tick
FINISHED_STAGES = ("done", "answered", "closed", "dropped")  # an item in one is finished, unless a deploy watch is on it
TICK_KEYS = ("beat", "chatsAt")
LOCK = os.path.join(HOME, "state.lock")
LOG = os.path.join(HOME, "autopilot.log")
WAITER = os.path.join(HOME, "waiter.pid")
WAITER_CHAT = os.path.join(HOME, "waiter-chat.json")  # the chat that started the waiter: a TAKEN OVER names it, a RE-ARMED is its own
COMMAND = os.path.join(RS, "commands", "autopilot.md")  # the /rs:autopilot chat's command: it is told when this changes
PROJECTS = os.path.join(os.path.expanduser("~"), ".claude", "projects")  # Claude Code's transcripts, one folder per project
PYTHON = sys.executable

MAX_WORKING = 5  # Claude feature chats that may start work; a chat waiting on you does not count, and one you answer goes on
MAX_OPEN = 6  # Claude feature chats working + waiting
# MAX_WORKING, MAX_OPEN and USAGE_STOP are the defaults. accounts.json can set other values for one Claude account (limits()),
# and `maxUpdates`: how many update chats (a conflicting PR brought up to date) may work apart from the feature chats.
MAX_DESIGNS = 3  # design chats open at a time; designs write only their note and tracker row, never code
# Claude build chats of big repos open at a time (neither a Vibe nor an RS.AI build is counted), also one that waits on
# you (not one that waits for you to unlock a device). Change and update chats run the reviews: not counted
MAX_BUILDS = 3
# Build and change chats of big repos that work at once on this PC, Claude and Vibe together: each runs the repo's tests,
# and a few at once can run a PC out of memory. 1 while memory is low or game mode is on, small repos
# counted too (`takes_places`). RS.AI's never count
MAX_RUNS = 3
SMALL_GB = 1  # a repo whose tests need this little or less is small: its builds and changes take no place
TEST_MEMORY = re.compile(r"^Test memory:[ \t]*(\d+(?:\.\d+)?)[ \t]*GB\b", re.MULTILINE | re.IGNORECASE)
MEASURED = re.compile(r"^Test memory:.*\(measured (\d{4}-\d\d-\d\d)\)", re.MULTILINE | re.IGNORECASE)
MEASURE_EVERY = timedelta(days=30)  # a measure runs the repo's checks once more, so not after every run
# A build or change question at night (docs/autopilot.md → Questions and notes): from NIGHT_FROM to NIGHT_TO local time,
# one that waited NIGHT_WAIT gets the option its chat marked RECOMMENDED (lower case here), only while AUTO_ON holds
NIGHT_FROM, NIGHT_TO = 23, 9
NIGHT_WAIT = timedelta(minutes=15)
RECOMMENDED = "(recommended)"
# Memory is low under either of these (docs/autopilot.md → Memory). 6 GB leaves room for one
# more test run
LOW_RAM = 6 * 2**30
LOW_COMMIT = 3 * 2**30  # free commit: what Windows can still promise to programs
if os.name != "nt":  # a small computer: low is no room for one more test run
    LOW_RAM = LOW_COMMIT = 2 * 2**30
TEMP_FULL, TEMP_CLEAR = 80, 70  # percent of /tmp in use: told from the first, and again only after under the second
MEMORY_LOG_EVERY = 5 * 60 # seconds between two lines of the memory log (memory_log.py)
CLOSE_IDLE = 30 * 60  # seconds without input before the loop closes Firefox when memory is low
GRADLE_IDLE = "-Dorg.gradle.daemon.idletimeout=600000"  # a stage's Gradle daemon ends 10 minutes after its last build
FIREFOX_TITLES = ("Mozilla Firefox", "Firefox Developer Edition", "Firefox Nightly")  # how a normal window's title ends
MAX_ASKS = 2  # ask chats at a time, apart from the feature chats: a question does not wait behind a build
TICK = 60  # seconds between chat checks, when nothing wakes the loop
SOON = 2  # seconds to the next tick after a wake, and after a tick that started a chat
RETRY = 55  # seconds before a start that failed is tried again: under TICK, so a normal tick just short of a minute later does it
WAKE = os.path.join(HOME, "wake")  # a touch of this file ends the loop's sleep: hooks/wake.py and the commands in WAKES
WAKES = ("add", "merge", "unhold", "revert", "drop", "start", "vibe-resume", "approve-setup", "game")  # commands that give the loop work (`wakes`)
CARRIED = ()  # more keys of an item that its next entry in line keeps (an add-on's)
COMMANDS = {}  # more commands: name -> a function of the arguments (an add-on's)
# seconds: an early tick leaves a chat started or resumed this recently for a later one
YOUNG = 30
PR_CHECK = 300  # seconds between checks of an open PR, or of a PR a stopped feature waits for
CHAT_CAP = 20  # dollars at list price: a Claude build or change chat that passes them stops and asks
COST_CHECK = 300  # seconds between reads of what such a chat has cost: a long transcript takes a second to read
REVIEW_BIG = 100  # changed lines: a late change over this gets its review round on Opus
PR_FIRST = 50  # seconds after a chat ends before its PR is first read (GitHub has its checks by then): the first tick after that
WAIT_TICK = 15  # seconds between inbox checks of the waiter while nothing changes
WAIT_LOOK = 2  # seconds between the waiter's looks at the state file
HELD_KINDS = ("NOTES", "NOTE", "MERGED", "STOPPED")  # inbox lines that can wait; every other or new kind comes at once
HOLD_TIME = timedelta(minutes=30)  # the longest such a line waits
KEEP_WARM = timedelta(minutes=55)  # the longest the waiter stays silent while work is expected, or always on an always-on computer: the chat's cache lasts 1 hour
MERGE_READS, MERGE_PAUSE = 3, 2  # `merge` reads the merged PR this often, this many seconds apart
# The loop's current tick. `early`: it came sooner than TICK after the last normal one, so it retries nothing that
# failed. `started`: it started a chat, so the next one comes soon.
_tick = {"early": False, "started": False}
_reads = None  # a dict while start_next looks at the line: what files said, so no entry reads them again (`read_once`)
_heads = None  # a dict during a `vibe_check`: a worktree's HEAD, so its step asks git once (`head_of`)
# Claude Code tools no stage chat used (speed review, 22 Dec 2026): left out, a chat starts smaller
DROPPED_TOOLS = ("Workflow", "ScheduleWakeup", "EnterWorktree", "AskUserQuestion", "ReportFindings",
                 "ShareOnboardingGuide", "RemoteTrigger", "CronCreate", "PublishPlugin", "SavePlugin")  # the last four
# act after the chat ended or outside this computer
FEATURE = ("design", "build", "change")  # the stages of a feature
ACTIVE = FEATURE + ("ask",)  # every stage that has a chat at work
NEXT = {"design": "build"}
# The model and effort of each stage's chat, on every start and resume. Build and change run on Sonnet as a trial
# (docs/autopilot.md, Models): ("opus", "high") ends it.
STAGE_MODEL = {"design": ("opus", "high"), "ask": ("opus", "high"), "build": ("sonnet", "high"),
               "change": ("sonnet", "high")}
OPEN_PR = ("ready",)  # features with an open PR: the loop reads it until it merges or closes
CARRY_ON = "Autopilot, {title} ({stage}): carry on where you stopped."
RESTARTED = "Autopilot, {title} ({stage}): the PC restarted. Carry on where you stopped; ask any open question again."
ANSWERS = "Autopilot, {title} ({stage}): the answers to your questions:\n\n{text}\n\nCarry on where you stopped."
COST_GO_ON = ("Autopilot, {title} ({stage}): the loop stopped you at ${spent:.2f} of cost, and the answer is to go on with "
              "${more} more:\n\n{text}\n\nSubagents that ran then are gone: start their work again. Carry on where you stopped.")
TITLE_NOTE = (" The loop gives the PR the feature's title: for another one, add `\"title\"` to result.json.")
READ_TO = ("\n\nThe last review round of this PR read `{sha}`. Before you merge `main`, review the commits after it that "
           "change more than docs, if any, also an earlier chat's (`/rs:review since {sha}`). With no round of your own, write `{sha}` as `reviewedTo`.")
BUILD = ("Autopilot, {title} (build): plan, build, verify and review the feature in `{note}`, then open its PR, as "
         "RS.AI's `way-of-working.md` steps 2 to 6 say.")
CHANGE = ("Autopilot, {title} (change): change PR {pr} of the feature in `{note}`: {request}\n\nThen verify, review and "
          "push as for a build.")
# The request of an update: a change that brings a PR up to date with main. The loop writes it, so the chat gets the
# conflicting files and the rules without asking.
MERGED_LISTED = 10  # the PR merges into main which an update lists
FILES_LISTED = 30  # the conflicting files an update lists: the prompt is a command-line argument (32767 characters on Windows)
UPDATE = ("Bring branch `{branch}` up to date with `main`: {why}\n\n"
          "PRs merged into `main` since the branch last had it:\n{merged}\n\n"
          "Files that conflict (`git merge-tree --write-tree --name-only origin/main origin/{branch}`, `main` at {main}):\n"
          "{files}\n"
          "(Both lists are from `main` at {main}. If `main` has moved since, the merge shows the conflicts as they are now.)\n\n"
          "Rules:\n"
          "- Merge `origin/main` into the branch. Never rebase and never force-push.\n"
          "- A database migration or its model snapshot that clashes is not merged by hand: remove the branch's own "
          "migration, bring the branch up to date, and add the migration again on top of `main`.\n"
          "- Set the PR's base to `main` if GitHub has not.\n"
          "- Run the checks again. Resolve the conflicts without changing what the feature does; a review finding is "
          "fixed as usual.")
ASK = "Autopilot, {title} (ask): research this question and answer it as the rules for the ask stage say:\n\n{question}"
FOLLOW_UP = ("Autopilot, {title} (ask): a follow-up question on your answer. Answer it the same way, in a new "
             "answer.md:\n\n{question}")
# How Claude Code 2.1.337 marks the usage limit in a transcript (seen on 7 Dec 2026, in a background and an interactive
# chat): a meta user entry with "usageLimitNote": "wrap_up" ("[Usage limit reached; a short grace allowance remains, …",
# no reset time), after which the chat may still write a few lines; and, for a request refused outright, an assistant
# entry with "isApiErrorMessage": true and "error": "rate_limit" whose text reads "You've hit your 5-hour limit · resets
# 9pm (Etc/UTC)". A later meta entry with "usageLimitNote": "release" ("[Earlier usage-limit notes no longer
# apply…]") ends that limit. The docs give the same line as "You've hit your session limit · resets 3:45pm" and
# "You've hit your weekly limit · resets Mon 12:00am" (code.claude.com/docs/en/errors.md).
LIMIT = re.compile(r"\s*you\W?ve\W+hit\W+your\W+((?:[\w-]+\W+){0,2}[\w-]+)\W+limit\W+resets\W+(.{1,60})", re.I)
RESET = re.compile(r"(?:\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?\s+)?\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b", re.I)
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
AFTER_RESET = timedelta(minutes=2)  # the autopilot goes on this long after the reset time
USAGE_FILE = os.path.join(HOME, "usage.json")  # written by scripts/statusline.py from Claude Code's rate_limits
USAGE_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError)  # a usage reading that is missing or unreadable
USAGE_STOP = 80  # percent of a window from which self-queued work waits, and from which a start of asked work is noted
REAL_LIMIT = 100  # percent of a window from which no chat of the account starts
ACCOUNTS_FILE = os.path.join(HOME, "accounts.json")  # optional, by hand: {"{account email}": {"usageStop": 75, "maxWorking": 1, "maxOpen": 1, "maxUpdates": 2}}
CLAUDE_JSON = os.path.join(os.path.expanduser("~"), ".claude.json")  # Claude Code's own file; it names the logged-in account
# A PC has one Claude account here, PRIMARY. An add-on (addons/*/autopilot.py, loaded at the end of this file) can add more:
# code that takes `acct` works for each of them.
PRIMARY = "primary"
ACCOUNTS = (PRIMARY,)
LAUNCHER = {PRIMARY: "claude"}  # the command that opens a chat of the account
# Vibe's folder: a PC without it builds on Claude
VIBE_HOME = os.path.expanduser(os.environ.get("VIBE_HOME") or os.path.join("~", ".vibe"))
AUTO_ON = os.path.join(HOME, "auto-answers-on.flag")  # `auto-answers on`: auto answers until 09:00 local on the date in the file; off by default
PROBE_EVERY = timedelta(minutes=30)  # with no reset time known: how often one limited chat is resumed to try
FILES = ("questions.json", "answers.md", "notes.md", "result.json", "blocked.md")
# What the loop reads of an open PR: the merge check needs who opened it, the head, GitHub's merge state and the checks;
# the deploy watch needs the merge commit
PR_STATE = ("number,url,title,state,isDraft,baseRefName,headRefName,headRefOid,mergedAt,mergeCommit,mergeable,"
            "mergeStateStatus,statusCheckRollup,author,isCrossRepository")
DEPENDABOT = "app/dependabot"  # how `gh pr list/view` names Dependabot's app account
GREEN = ("SUCCESS", "NEUTRAL", "SKIPPED")  # a check result that does not hold a merge
# The `Before the merge:` (or `,`) prefix of a watch-out, and the text after it
HOLD = re.compile(r"before the merge\s*[:,](.*)", re.IGNORECASE | re.DOTALL)
# That text says nothing is needed: only `.`, `;` or the end may follow that, so "nothing, except …" still holds.
NOTHING_NEEDED = re.compile(r"\s*(?:nothing|none)(?:\s+(?:of yours|for you|to do))?\s*(?:[.;]|$)", re.IGNORECASE)
RUN_SHOWS = timedelta(minutes=10)  # a merge with no deploy run by then started none (a change only in docs)
RUN_ENDS = timedelta(minutes=60)  # a deploy run that has not ended (or could not be read) by then: the watch gives up
NOT_STARTED = ("queued", "waiting", "pending", "requested")  # a job's status before it runs
HTTP_TIMEOUT = 15  # seconds per check of the live site
REVERT_WAIT = timedelta(minutes=30)  # how long `revert` waits until GitHub can merge the revert PR
REVERT_POLL = 20  # seconds between its reads of the revert PR


# --- Files, log, time, processes -----------------------------------------------------------------------------

def utcnow():
    return datetime.now(timezone.utc)


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(s):
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def now_iso():
    return iso(utcnow())


def hm(s):
    """An ISO time as local HH:MM."""
    return parse_utc(s).astimezone().strftime("%H:%M")


DAY_HM = "%a %d %b %H:%M"


def day_hm(s):
    return parse_utc(s).astimezone().strftime(DAY_HM)


def log(text):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}"
    DISK.append(LOG, line + "\n")
    return line


def read(p, errors="strict"):
    """The text of a file, or "" when it cannot be opened. `errors="replace"` is for a file that is only shown, logged
    or searched: one that is not UTF-8 must not end the tick for every feature. A file that is sent on, written back or
    gives a permission stays strict, so damaged text never gets that far: a ValueError that names the file."""
    try:
        with open(p, encoding="utf-8", errors=errors) as f:
            return f.read()
    except OSError:
        return ""
    except UnicodeDecodeError as e:  # its repr, which the loop logs, holds the whole file, and it never names the path
        raise ValueError(f"{p} is not UTF-8 (byte {e.start}): save it as UTF-8") from None


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def load_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def json_text(value):
    return json.dumps(value, indent=1, ensure_ascii=False)


def replace_text(p, text):
    """Replaces the file in one step."""
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    replace_file(p + ".tmp", p)


def save_json(p, value):
    replace_text(p, json_text(value))


def replace_file(tmp, p):
    for n in range(20):  # Windows refuses the replace while another process reads the file, for example `status`
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            if n == 19:
                raise
            time.sleep(0.25)


def _created(pid):
    """The creation time of a running process, or None when it does not run (no shell call)."""
    if os.name != "nt":
        return load_module("pc", PC_FILE).created(pid)
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        times = [ctypes.c_ulonglong() for _ in range(4)]
        if not k32.GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return None
        return times[0].value
    finally:
        k32.CloseHandle(h)


def proc_token(pid):
    """'pid:creation time': the system reuses process ids, so a pid alone may point at another process later."""
    created = _created(pid)
    return f"{pid}:{created}" if created else str(pid)


def token_pid(tok):
    return int(str(tok).split(":")[0])


def pid_alive(tok):
    if not tok:
        return False
    pid, _, created = str(tok).partition(":")
    now = _created(int(pid))
    return now is not None and (not created or str(now) == created)


def kill_tree(tok):
    if not pid_alive(tok):
        return
    if os.name != "nt":
        load_module("pc", PC_FILE).kill_tree(token_pid(tok))
    else:
        done = subprocess.run(["taskkill", "/PID", str(token_pid(tok)), "/T", "/F"], capture_output=True)
        if done.returncode != 0 and pid_alive(tok):  # bytes: taskkill writes in the console's code page
            said = (done.stderr or done.stdout).decode(errors="replace").strip()[:200]
            log(f"taskkill did not end pid {token_pid(tok)}, exit {done.returncode}: {said}")


def interactive_only():
    """Why no agent may start on this computer, or None."""
    return load_module("unattended", UNATTENDED).problem()


def always_on():
    """True when the computer stays on, so the waiter keeps the chat warm without expected work."""
    return load_module("unattended", UNATTENDED).always_on()


def spawn_detached(args, log_file, stdout=None, env=None, cwd=None):
    """Starts a process that keeps running when Claude Code or the shell closes, without a window, below normal priority.
    Returns its token and whether it left Claude Code's job: when Windows refuses that, it ends with the chat that started
    it. On Linux it gets a session of its own, and always leaves. Its output goes to `log_file`; with `stdout` its stdout goes
    to that file and only its stderr to `log_file`."""
    if why := interactive_only():
        raise RuntimeError(why)
    if os.name != "nt":
        with open(log_file, "a", encoding="utf-8") as out, \
                (open(stdout, "w", encoding="utf-8") if stdout else contextlib.nullcontext()) as data:
            p = subprocess.Popen(args, stdout=data or out, stderr=out if data else subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 cwd=cwd or HOME, env=env, start_new_session=True)
        return proc_token(p.pid), True  # nobody waits for it: Python cleans up after it at a later Popen
    base = 0x00000200 | 0x08000000 | subprocess.BELOW_NORMAL_PRIORITY_CLASS  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    out = open(log_file, "a", encoding="utf-8")
    data = open(stdout, "w", encoding="utf-8") if stdout else None
    for flags in (base | 0x01000000, base):  # CREATE_BREAKAWAY_FROM_JOB, then without it where the job forbids it
        try:
            p = subprocess.Popen(args, stdout=data or out, stderr=out if data else subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 cwd=cwd or HOME, env=env, creationflags=flags, close_fds=True)
            out.close()
            if data:
                data.close()
            p.returncode = 0  # detached on purpose and never waited on
            return proc_token(p.pid), flags != base
        except OSError:
            if flags == base:
                out.close()
                if data:
                    data.close()
                raise


class Disk:
    """How the state files, their lock and the log are reached. The autopilot's tests put memory in its place."""

    def read(self, path):
        """The text of a file, or None when there is none."""
        for n in range(20):  # Windows refuses the open while another process replaces the file
            try:
                with open(path, encoding="utf-8") as f:
                    return f.read()
            except FileNotFoundError:
                return None
            except PermissionError:
                if n == 19:
                    raise
                time.sleep(0.25)
            except UnicodeDecodeError as e:  # as in `read`
                raise ValueError(f"{path} is not UTF-8 (byte {e.start}): save it as UTF-8") from None

    def write(self, path, text):
        replace_text(path, text)

    def append(self, path, text):
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)

    def changed_at(self, path):
        try:
            return os.stat(path).st_mtime_ns
        except OSError:
            return 0

    def lock(self, path):
        """Waits up to 3 minutes for an operating-system lock, as RS.AI's hooks/me-sync.py takes one, so a process that
        crashes leaves none. Returns the function that lets it go, or None when it stayed taken."""
        handle = open(path, "a+b")
        end = time.time() + 180
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > end:
                    handle.close()
                    return None
                time.sleep(0.5)

        def release():
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            handle.close()  # on Linux this lets the lock go

        return release


DISK = Disk()


class Locked:
    """One writer of the state files at a time: the loop holds it for a tick, a command for its change."""

    def __enter__(self):
        self.release = DISK.lock(LOCK)
        if not self.release:
            raise SystemExit(f"state.json is locked for 3 minutes: is a tick stuck? See {LOG}.")
        return self

    def __exit__(self, *exc):
        self.release()


class StateError(SystemExit):
    """A state file that is there but cannot be read: nothing may be saved over it. A SystemExit, so a command stops with
    the message alone."""


def read_part(path):
    """(text, value) of one state file. A missing file has the text None and counts as empty."""
    try:
        text = DISK.read(path)
        value = {} if text is None else json.loads(text)
        if not isinstance(value, dict):
            raise ValueError("it holds no JSON object")
    except (OSError, ValueError) as e:
        raise StateError(f"{path} cannot be read ({e}), so nothing is saved over it. Repair the file, or move it away to "
                         f"go on without what it holds.") from None
    return text, value


def is_finished(item):
    return item.get("stage") in FINISHED_STAGES and not item.get("watch")


def load():
    """The state, joined from its three files: state.json, the finished items and the two clocks that change each tick."""
    state = read_part(STATE)[1]  # first: an item that finishes is in finished.json before it leaves this file
    finished = read_part(FINISHED)[1]
    state.update(read_part(TICKS)[1])
    for key, empty in (("items", {}), ("pending", []), ("reported", {}), ("inbox", [])):
        state.setdefault(key, empty)
    for key, item in finished.items():
        state["items"].setdefault(key, item)  # in both after a crash between two writes: state.json wins
    return state


def save(state):
    """Splits the state over its three files and writes those whose text changed. No crash between two writes loses an
    item."""
    items = state.get("items", {})
    finished = {k: i for k, i in items.items() if is_finished(i)}
    live = {k: v for k, v in state.items() if k not in TICK_KEYS}
    live["items"] = {k: i for k, i in items.items() if k not in finished}
    changed, before = {}, {}
    for path, value in ((TICKS, {k: state[k] for k in TICK_KEYS if k in state}), (STATE, live), (FINISHED, finished)):
        text = json_text(value)
        try:
            same = DISK.read(path) == text
        except (OSError, ValueError):
            same = False  # read_part below stops the save with its message
        if not same:
            old_text, before[path] = read_part(path)  # all are read before the first write
            if old_text is not None or value:
                changed[path] = text
    if STATE in changed and FINISHED in changed and finished.keys() & before[STATE].get("items", {}).keys():
        # An item leaves state.json, so finished.json must hold it first. One that goes back stays in it until
        # state.json has it.
        both = {**finished, **{k: v for k, v in before[FINISHED].items() if k not in finished}}
        DISK.write(FINISHED, json_text(both))
        if len(both) == len(finished):
            del changed[FINISHED]
    for path, text in changed.items():  # state.json before finished.json: an item that goes back is in it first
        DISK.write(path, text)


# --- Features: keys and files ----------------------------------------------------------------------------------

def slug(text, n=40):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s if len(s) <= n else s[:n].rsplit("-", 1)[0]


def key_of(repo, title, ask=False):
    """An ask's key has `ask-` in it, so `work on` with the same words hands over a feature of its own."""
    return f"{slug(os.path.basename(os.path.normpath(repo)), 20)}-{'ask-' if ask else ''}{slug(title)}"


def item_file(key, name):
    return os.path.join(ITEMS, key, name)


def short(title, n=60):
    return title if len(title) <= n else title[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def label(item):
    """How a feature or an ask shows in chats and in agent view: `MyApp · Shopping list`."""
    return f"{os.path.basename(os.path.normpath(item['repo']))} · {short(item['title'])}"


def write_on(key):
    """Marks the feature as the autopilot's: the hooks act only while this file exists."""
    p, off = item_file(key, "autopilot.on"), item_file(key, "autopilot.off")
    if not os.path.exists(p) and os.path.exists(off):
        os.replace(off, p)
    write(p, "The RS Autopilot works this feature (RS.AI docs/autopilot.md).\n")


def release_on(key):
    """The autopilot lets go: the hooks leave the feature's chats alone from now on. With neither file there the guard blocks."""
    p, off = item_file(key, "autopilot.on"), item_file(key, "autopilot.off")
    if os.path.exists(p):
        os.replace(p, off)
    elif os.path.isdir(os.path.dirname(p)):  # something took `autopilot.on` away
        write(off, "")


def write_item_json(item):
    """item.json: what the prompt hook tells the feature's chats (title, repo, note, PR, an ask's question)."""
    keep = {k: item.get(k) for k in ("key", "title", "repo", "brief", "note", "pr", "question", "request")}
    save_json(item_file(item["key"], "item.json"), keep)


def result(item):
    """The stage's result file, when the chat wrote it for this stage after it started. A file time may lie a little
    before the start: Windows stamps files from a clock that runs up to a timer tick (about 16 ms) behind `time.time()`,
    so a result written just after a start on a whole second can carry the second before. One second of slack covers it."""
    p = item_file(item["key"], "result.json")
    data = load_json(p, None)
    chat = item.get("chat") or {}
    if not isinstance(data, dict) or data.get("stage") != chat.get("stage"):
        return None
    if chat.get("started") and os.path.getmtime(p) < parse_utc(chat["started"]).timestamp() - 1:
        return None
    return data


# --- Outside commands --------------------------------------------------------------------------------------------

def run_tree(args, timeout, **kwargs):
    """`subprocess.run` that also ends the children on a timeout, those it can find, and waits only seconds for the rest: a
    `git` that hangs in a child must not hold the state lock."""
    return load_module("run_tree", RUN_TREE).run_tree(args, timeout, **kwargs)


def run(args, timeout=120, cwd=None, env=None, flags=0):
    out = run_tree(args, timeout, text=True, encoding="utf-8", errors="replace", cwd=cwd or HOME,
                   creationflags=NO_WINDOW | flags, env=env)
    return out.returncode, (out.stdout or "").strip(), (out.stderr or "").strip()


# --- The accounts ------------------------------------------------------------------------------------------------

# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def accounts_on():
    """The accounts set up on this PC; PRIMARY is the first."""
    return (PRIMARY,)


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def account_home(acct):
    """The config folder (`CLAUDE_CONFIG_DIR`) of an account other than PRIMARY."""
    raise KeyError(f"no config folder for the {acct} account")


def account_json(acct=PRIMARY):
    """Claude Code's own file of the account's folder; it names the logged-in account."""
    return CLAUDE_JSON if acct == PRIMARY else os.path.join(account_home(acct), ".claude.json")


def projects_dir(acct=PRIMARY):
    """Claude Code's transcripts of the account, one folder per project."""
    return PROJECTS if acct == PRIMARY else os.path.join(account_home(acct), "projects")


def usage_file(acct=PRIMARY):
    """The file `scripts/statusline.py` saves the account's usage to: `usage.json` for the primary, `usage.{folder
    name without its dot}.json` for another account."""
    if acct == PRIMARY:
        return USAGE_FILE
    return os.path.join(HOME, f"usage.{os.path.basename(account_home(acct)).lstrip('.')}.json")


def folder_env(acct):
    """None when this PC has one account (the child inherits the environment). Else the environment with
    `CLAUDE_CONFIG_DIR` set to the account's folder, or removed for the primary, so a loop that a chat of another account
    started still starts on the primary what belongs there."""
    if len(accounts_on()) < 2:
        return None
    env = dict(os.environ)
    if acct == PRIMARY:
        env.pop("CLAUDE_CONFIG_DIR", None)
    else:
        env["CLAUDE_CONFIG_DIR"] = account_home(acct)
    return env


def run_claude(args, acct, timeout=120, cwd=None):
    """`run` for a `claude` call of the account: its folder goes in the environment (only with more than one account).
    It starts at normal priority, also from the loop: a Claude daemon it starts also runs my own background chats."""
    kw = {"flags": getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0)}  # Linux has none: nothing is lowered there
    if cwd:
        kw["cwd"] = cwd
    if env := folder_env(acct):
        kw["env"] = env
    return run(args, timeout, **kw)


def account_of(item):
    """The account whose folder holds the item's chat (the primary for a chat whose record names none)."""
    return (item.get("chat") or {}).get("account") or PRIMARY


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def stage_account(item, stage):
    """The account that runs a stage that starts now."""
    return PRIMARY


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def spill_room(state, item, stage):
    """The line that says why this start takes another account than `stage_account` names, else None. `stage_account` of an
    item with `spill` then names that account. With one account there is nothing to spill from."""
    return None


def stage_claude_account(state, item, stage):
    """The account a Claude stage that starts now runs on."""
    return stage_account({**item, "spill": True} if spill_room(state, item, stage) else item, stage)


def spill_line(state, item, stage):
    """The line of `spill_room` for a start that takes the other account now, else None. That account goes before Vibe,
    but not with `--builder vibe`, and a stage that would go to Vibe takes it only while Claude has a place for it
    (`claude_place`): else Vibe takes it now."""
    vibe = builder_of(state, item, stage) == "vibe"
    if vibe and item.get("builder"):
        return None
    spill = spill_room(state, item, stage)
    if spill and vibe and not claude_place(state, item, stage, stage_account({**item, "spill": True}, stage)):
        return None
    return spill


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def stage_model(acct, stage):
    """(model, effort) of a stage's chat on the account."""
    return STAGE_MODEL[stage]


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def stage_env(acct):
    """More variables for a stage chat of the account."""
    return {}


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def review1_account(state, item):
    """The account of a Claude round of a Vibe build or change: round 1, or a late change's big round."""
    return stage_account(item, "build")


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def review_accounts():
    """(the Claude accounts an RS.AI review tries first, the one it tries last)."""
    return (), PRIMARY


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def ceiling_wait(stage, acct):
    """Why the account's own budget holds a new self-queued stage or the daily template publish, as a few words; "" when it does not."""
    return ""


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def account_checks(state):
    """Once per tick: the checks of the accounts' logins and budgets. With one account there are none."""


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def account_status(state):
    """The lines of `status` about the accounts other than the primary."""


# An add-on's function of this name wraps this one (addons/*/autopilot.py)
def wakes(args):
    """True when the command that ran gives the loop work to look at."""
    return bool(args) and args[0] in WAKES


def scope_of(acct):
    """The key of the account's pause in `state["paused"]`: `*` for the primary, `@{account}` for another."""
    return "*" if acct == PRIMARY else "@" + acct


def limit_state(state, acct=PRIMARY, write=False):
    """The dict that holds the account's usage-limit keys (`limitHit`, `limitUntil`, `limitProbe`, `limitProbeAt`): the
    state itself for the primary, and `state[acct]` for another account (made only with `write`, so a state with one
    account never gets the key)."""
    if acct == PRIMARY:
        return state
    return state.setdefault(acct, {}) if write else state.get(acct, {})


def launcher(acct):
    return LAUNCHER[acct]


def chat_account(acct):
    """What a chat record stores of its account: nothing for the primary."""
    return {} if acct == PRIMARY else {"account": acct}


def git(repo, *args, timeout=120):
    return run(["git", "-C", repo, *args], timeout)


def git_out(repo, *args):
    """The output of a git command. Raises RuntimeError when it fails."""
    code, out, err = git(repo, *args)
    if code != 0:
        name = next((a for a in args if a != "-c" and "=" not in a), args[0])  # past the `-c key=value` options
        raise RuntimeError(f"git {name} failed: {(err or out)[:150]}")
    return out


def default_branch(repo, timeout=120):
    """The name of origin's default branch in `repo`, or "main" when git does not name one."""
    return git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", timeout=timeout)[1] \
        .removeprefix("origin/") or "main"


def gh_pr(url, fields="number,url,title,state,isDraft,baseRefName,headRefName,mergedAt"):
    """One PR from GitHub, or raises RuntimeError."""
    code, out, err = run(["gh", "pr", "view", url, "--json", fields], 60)
    hidden = code != 0 and checks_hidden(err)
    if hidden:
        code, out, err = run(["gh", "pr", "view", url, "--json", without_checks(fields)], 60)
    if code != 0:
        raise RuntimeError(f"gh pr view {url} failed: {(err or out)[:200]}")
    pr = json.loads(out)
    if hidden:
        add_actions_checks(pr)
    return pr


# --- Checks a token cannot read (docs/autopilot.md → Checks in a private repo) ----------------------------------

def checks_hidden(err):
    """True when gh failed because the token may not read a PR's checks: GitHub gives a fine-grained token no Checks
    permission, and one check run in a private repo then fails the whole call."""
    return "statusCheckRollup" in err and "Resource not accessible by personal access token" in err


def without_checks(fields):
    """Returns `fields` without the checks, with what `add_actions_checks` reads instead."""
    kept = [f for f in fields.split(",") if f != "statusCheckRollup"]
    return ",".join(dict.fromkeys(kept + ["headRefOid", "mergeStateStatus"]))


def gh_json(*args):
    """What a `gh` call prints as JSON, or raises RuntimeError."""
    code, out, err = run(["gh", *args], 60)
    if code != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {(err or out)[:200]}")
    return json.loads(out)


def check_run(entry, workflow, name=None):
    """A run or job of GitHub Actions in the shape of a check of `statusCheckRollup`."""
    return {"name": name or entry["name"], "workflowName": workflow, "status": (entry.get("status") or "").upper(),
            "conclusion": (entry.get("conclusion") or "").upper(), "startedAt": entry.get("startedAt") or ""}


def add_actions_checks(pr):
    """Fills the PR's `statusCheckRollup` from what the token can read: the GitHub Actions runs of its head with their
    jobs, and the commit statuses. Marks the PR with `checksFromActions`."""
    slug, sha = repo_slug(pr["url"]), pr["headRefOid"]
    runs = gh_json("run", "list", "--repo", slug, "--commit", sha, "--limit", "100", "--json",
                   "databaseId,workflowName,status,conclusion,startedAt,createdAt")
    checks = []
    for r in runs:
        workflow = r["workflowName"]
        jobs = [check_run(j, workflow) for j in run_jobs(slug, r["databaseId"])]
        checks += jobs
        whole = check_run(r, workflow, name=workflow)
        # The run counts itself when it has no jobs, or when it is not green and its jobs do not show why
        if jobs and (check_result(whole) in GREEN or any(check_result(j) not in GREEN for j in jobs)):
            continue
        if check_result(whole) == "CANCELLED" and any(o["workflowName"] == workflow and o["createdAt"] > r["createdAt"]
                                                      for o in runs):
            continue  # a later run replaced it
        checks.append(whole)
    statuses = gh_json("api", f"repos/{slug}/commits/{sha}/status?per_page=100")["statuses"]
    checks += [{"context": s["context"], "state": s["state"].upper()} for s in statuses]
    pr["statusCheckRollup"], pr["checksFromActions"] = checks, True
    # Another app's check is not in either list: GitHub's UNSTABLE says one did not pass
    if pr.get("mergeStateStatus") == "UNSTABLE" and not not_green(pr):
        checks.append({"name": "a check this token cannot read", "conclusion": "UNKNOWN"})


def agents_json(*args, acct=PRIMARY):
    """The rows of `claude agents --json {args}` of the account's agent view (each folder has its own supervisor), or
    raises RuntimeError or ValueError. Each row gets `account`."""
    code, out, err = run_claude(["claude", "agents", "--json", *args], acct, 60)
    if code != 0:
        raise RuntimeError(f"claude agents failed ({code}): {(err or out)[:200]}")
    rows = json.loads((out or "").lstrip("﻿") or "[]")
    for r in rows:
        if isinstance(r, dict):
            r["account"] = acct
    return rows


def agents(accts=None):
    """Every background chat by short id and by session id (the newest row wins), or None when `claude agents`
    fails: then no chat may count as gone. One call per account in `accts` (default: each account that is set up); each
    row says which in `account`."""
    accts = list(accts or accounts_on())

    def read_one(acct):
        try:
            return agents_json("--all", acct=acct), None
        except (ValueError, RuntimeError, subprocess.SubprocessError, OSError) as e:
            return [], e

    if len(accts) > 1:  # each call takes about as long as the other: side by side
        with concurrent.futures.ThreadPoolExecutor(len(accts)) as pool:
            results = list(pool.map(read_one, accts))
    else:
        results = [read_one(a) for a in accts]
    rows = []
    for acct, (read_rows, error) in zip(accts, results):
        if error:
            log(f"claude agents failed{'' if acct == PRIMARY else f' for the {acct} account'}: {error}")
            return None
        rows += read_rows
    found = {}
    for a in sorted(rows, key=lambda r: r.get("startedAt") or 0):
        for k in (a.get("sessionId"), a.get("id")):
            if k:
                found[k] = a
    return found


def seen_chats(accts):
    """`agents()` for the accounts; the plain call when this PC has one account."""
    return agents(accts) if len(accounts_on()) > 1 else agents()


def chat_of(item, chats):
    """The chat's row: by its short id first, because a resume can come back as a copy with a new id."""
    c = item.get("chat") or {}
    return chats.get(c.get("id") or "") or chats.get(c.get("sessionId") or "")


def rule_path(path):
    """A folder as a permission rule writes it: `~/…` under the home folder, else `//c/…` (POSIX form, as Claude Code
    matches Windows paths)."""
    path = os.path.abspath(path)
    user = os.path.expanduser("~")
    if os.path.normcase(path).startswith(os.path.normcase(user) + os.sep):
        return "~/" + os.path.relpath(path, user).replace("\\", "/")
    drive, rest = os.path.splitdrive(path)
    return ("//" + drive.rstrip(":").lower() if drive else "/") + rest.replace("\\", "/")


def item_temps():
    return load_module("item_temp", os.path.join(HERE, "item_temp.py"))


def temp_env(key):
    """`TMPDIR` of the feature's own temp folder, made now. Nothing on Windows, where temp files are on disk."""
    if not sys.platform.startswith("linux"):
        return {}
    temps = item_temps()
    return {"TMPDIR": temps.make(temps.root(HOME), key)}


def loop_env():
    """The environment for the loop: without the temp folder of a feature, which it would keep for as long as it runs."""
    env = dict(os.environ)
    if sys.platform.startswith("linux") and env.get("TMPDIR", "").startswith(item_temps().root(HOME) + os.sep):
        del env["TMPDIR"]
    return env


def item_env(key):
    """What a stage chat and a Vibe builder of the feature get in their environment. The `GIT_CONFIG_` lines are git's own
    way to give a setting to every git they start: `core.hooksPath`, whose `pre-push` refuses a push to main, a forced one
    and a delete (git-hooks/item_hooks.py makes that folder). autopilot.py and hooks/me-sync.py take the setting out for
    themselves. `TMPDIR` is the feature's temp folder (`temp_env`)."""
    item = f"{HOME}/items/{key}".replace("\\", "/")
    return {"RS_STAGE_ITEM": item, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": f"{item}/git-hooks", **temp_env(key)}


def vibe_step_env(item):
    """The environment of a step that runs in the worktree of a Vibe stage, with its pre-push check in place."""
    hooks = load_module("item_hooks", os.path.join(HERE, "git-hooks", "item_hooks.py"))
    hooks.ready(os.path.join(ITEMS, item["key"]), [item["vibe"]["worktree"]])
    return {**os.environ, **build_env(), **item_env(item["key"])}


def check_hook(matcher, group):
    """The PreToolUse entry that runs one group of hooks/check-write-edit.py, as settings.template.json has it."""
    checks = os.path.realpath(RS).replace("\\", "/") + "/hooks/check-write-edit.py"  # as setup.py writes it
    return {"matcher": matcher, "hooks": [{"type": "command", "command": "python", "args": ["-I", checks, group],
                                           "onFailure": "block"}]}


def chat_settings(key, stage, acct=PRIMARY):
    """Settings only the autopilot's chats get (`claude --bg --settings`, also on a resume): its hooks; leave to
    read and write the feature's own folder, where the chat puts its questions and result; and `bgIsolation` none, so
    the chat and its subagents may write in the repo's checkout and make their own worktree. The hooks start `python` without a
    shell. `item_env` says what the chat's git gets; the guard makes the pre-push hook's folder before each shell command.

    The shell and write calls get the same handlers as settings.template.json, letter for letter: Claude Code runs a
    handler that two settings files define once, and hooks/check-write-edit.py runs the guard too when `RS_CHAT_STAGE` is
    set. So one process does both. When the two differ, both run."""
    hooks, home = HOOKS.replace("\\", "/"), HOME.replace("\\", "/")

    def python_hook(script, *args, **keys):
        return {"type": "command", "command": "python", "args": ["-I", f"{hooks}/{script}", *args], **keys}

    folder = rule_path(os.path.join(ITEMS, key))
    env = build_env() | stage_env(acct) | item_env(key) | {"RS_CHAT_STAGE": stage, "RS_CHAT_ACCOUNT": acct}
    wake = [{"hooks": [python_hook("wake.py", key, home, timeout=10)]}]
    return json.dumps({"worktree": {"bgIsolation": "none"}, "env": env,
                       "permissions": {"allow": [f"{tool}({folder}/**)" for tool in ("Read", "Write", "Edit")]},
                       "hooks": {
        "PreToolUse": [check_hook("Bash|PowerShell", "shell"), check_hook("Write|Edit", "write-edit"),
                       {"matcher": "AskUserQuestion|NotebookEdit",
                        "hooks": [python_hook("guard.py", key, home, stage, onFailure="block")]}],
        "SessionStart": [{"hooks": [python_hook("prompt.py", key, stage, home, *part)
                                    for part in ((), ("stage",), ("mine",))]}],
        "SubagentStart": [{"hooks": [python_hook("prompt.py", key, stage, home, "helper")]}],
        "Stop": wake, "StopFailure": wake}})


def claude_bg(item, stage, args):
    """Starts a background chat for a feature's stage in its repo, named for agent view, on the stage's model and
    effort. Returns {'id', 'sessionId', 'cwd'} or raises RuntimeError. A resume gets them too: with these options it
    starts a copy of the chat, which runs only on the options given here."""
    if why := interactive_only():
        raise RuntimeError(why)
    name = f"{label(item)} · {stage}"
    # A resume stays on the account of its chat: a session cannot be resumed on another account
    acct = account_of(item) if args[:1] == ["--resume"] else stage_account(item, stage)
    model, effort = stage_model(acct, stage)
    since = time.time() * 1000 - 5000
    # No stage chat gets an MCP server, so no claude.ai connector (mail, drive, docs) reaches an unattended chat.
    # --disallowedTools takes a list: another option must follow it, never the prompt
    code, out, err = run_claude(["claude", "--bg", "--disallowedTools", *DROPPED_TOOLS, "--strict-mcp-config",
                                 "--name", name, "--model", model, "--effort", effort,
                                 "--settings", chat_settings(item["key"], stage, acct), *args], acct, 120, cwd=item["repo"])
    if code != 0:
        raise RuntimeError(f"claude --bg failed ({code}): {(err or out)[:300]}")
    m = re.search(r"backgrounded\W+([0-9a-f]{8})\b", out)
    for _ in range(10):
        chats = seen_chats((acct,)) or {}
        if m:
            a = chats.get(m.group(1))
        else:  # find the chat by its name and start time, never by a guess at the output
            a = max((r for r in chats.values() if r.get("name") == name and (r.get("startedAt") or 0) >= since),
                    key=lambda r: r.get("startedAt") or 0, default=None)
        if a and a.get("id") and a.get("sessionId"):
            return {"id": a["id"], "sessionId": a["sessionId"], "cwd": a.get("cwd"),
                    **({"osPid": a["pid"]} if a.get("pid") else {}), **chat_account(acct)}
        time.sleep(2)
    if m:
        return {"id": m.group(1), "sessionId": None, "cwd": None, **chat_account(acct)}
    raise RuntimeError(f"claude --bg started a chat that agent view does not list: {(out or err)[:300]}")


def lower_chat(item, chat, pid):
    """Sets a chat's process to below-normal priority; what it starts from then on gets the same (docs/autopilot.md →
    Priority). `proc`, its token, is for `status`. A failure stops nothing and is logged once per chat."""
    if not pid:
        return
    chat["proc"] = proc_token(pid)
    try:
        pc().lower_priority(pid)
    except OSError as e:
        if not chat.get("priorityFailed"):
            chat["priorityFailed"] = True
            log(f"{item['key']}: chat {chat.get('id')} could not be set to below-normal priority: {e}")


def end_process(chat):
    if chat.get("vibe"):  # a Vibe stage has a process of its own, not a chat of agent view
        kill_tree(chat.get("pid"))
        return 0, "", ""
    if chat.get("id"):
        try:
            return run_claude(["claude", "stop", chat["id"]], chat.get("account") or PRIMARY, 60)
        except (subprocess.SubprocessError, OSError) as e:
            return 1, "", str(e)
    return 0, "", ""


def stop_chat(item, chat):
    """Ends a chat whose stage is over, to free its memory, and records what it cost, once: a chat stopped before is
    left alone until a resume runs it again. `claude attach` opens the conversation again."""
    if chat.get("stopped"):
        return
    chat["stopped"] = now_iso()
    if chat.get("vibe"):  # a stage that ended or failed over has its cost row already (`recorded`); a stopped or dropped one gets it now
        end_process(chat)
        vibe_record_cost(item)
        log(f"{item['key']}: ended the {chat.get('stage')} stage on Vibe")
        return
    if chat.get("id"):
        code, out, err = end_process(chat)
        log(f"{item['key']}: stopped the {chat.get('stage')} chat {chat['id']}" + ("" if code == 0 else f" ({err or out})"))
    record_cost(item, chat)


def last_cost(path):
    """The last `cost-state` entry of a transcript, or None. Claude Code writes one when the chat's process ends, also
    by `claude stop`; it holds the whole conversation's cost, its subagents and the chats it is a copy of included."""
    cost = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"cost-state"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") == "cost-state":
                    cost = entry
    except OSError:
        return None
    return cost


COST_TOKEN_FIELDS = (("input", "inputTokens"), ("cached", "cacheReadInputTokens"), ("output", "outputTokens"),
                     ("cache5m", "cacheCreationEphemeral5mInputTokens"), ("cache1h", "cacheCreationEphemeral1hInputTokens"),
                     ("thinking", "thinkingTokens"))


def cost_tokens(usage):
    """The chat's tokens per kind, summed over `modelUsage`: {kind: count}. A field no model has stays out, so its column
    stays empty; a value that is not a number counts as missing for that model and never stops the row."""
    if not isinstance(usage, dict):
        return {}
    totals = {}
    for kind, field in COST_TOKEN_FIELDS:
        numbers = [u.get(field) for u in usage.values() if isinstance(u, dict) and is_number(u.get(field))]
        if numbers:
            totals[kind] = int(sum(numbers))
    return totals


def cost_minutes(cost):
    """The chat's duration in minutes from its cost data, or None: `totalDuration` of a cost-state line or `duration_ms`
    of a headless run's result, both in milliseconds. A missing or unreadable field stays out, so the column stays empty."""
    for field in ("totalDuration", "duration_ms"):
        if is_number(cost.get(field)):
            return round(cost[field] / 60000, 1)
    return None


def cost_usage_percents(acct):
    """The account's 5-hour and weekly percent of its last usage reading, as (five-hour, weekly), each None when there is
    no number worth keeping: the reading is over 10 minutes old, of another login, unreadable, or its window has reset.
    A cost row never holds an old number."""
    try:
        at, windows = usage_reading(acct)
    except USAGE_ERRORS:
        return None, None
    if (utcnow() - at).total_seconds() > 600:
        return None, None
    pct = {name.split()[-1]: int(percent) for name, percent, _ in windows}
    return pct.get("5-hour"), pct.get("weekly")


# $ per million tokens: (input, output, cache read), list prices from Anthropic's pricing page
# (https://platform.claude.com/docs/en/about-claude/pricing); checked on 30 Dec 2026 against 275 real cost-state
# lines: for opus-5-6 and sonnet-5-6, input + cache writes + cache reads + output + web searches at these prices add
# up to each line's own costUSD; 8 of the 115 haiku-5-5 lines do not (per-call pricing over 100K). A cache write
# costs CACHE_WRITE_5M/1H times the input price, a web search WEB_SEARCH_USD. A model not here, or a line whose kinds
# do not add up to its own $ (fast mode, a Haiku prompt over 100K), gets no kind-$. Keep the models and prices the
# same as PRICES in scripts/claude-usage.py; a test in scripts/autopilot/tests checks it.
COST_PRICES = {
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-mythos-5-2": (8.00, 40.00, 0.20),
    "claude-fable-5-1": (10.00, 50.00, 0.25),
    "claude-mythos-5-1": (10.00, 50.00, 0.25),
    "claude-fable-5": (10.00, 50.00, 1.00),
    "claude-mythos-5": (10.00, 50.00, 1.00),
    "claude-opus-5-6": (4.00, 20.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50),
    "claude-opus-4-7": (5.00, 25.00, 0.50),
    "claude-opus-4-6": (5.00, 25.00, 0.50),
    "claude-opus-4-5": (5.00, 25.00, 0.50),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-sonnet-4-6": (3.00, 15.00, 0.30),
    "claude-sonnet-4-5": (3.00, 15.00, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-haiku-4-5": (1.00, 5.00, 0.10),
}
CACHE_WRITE_5M, CACHE_WRITE_1H, WEB_SEARCH_USD = 1.25, 2.0, 0.01


def cost_kind_usd(usage):
    """The chat's $ per kind at list price, summed over `modelUsage`: (new text, re-read text, output), or None when
    a model has no price or its kinds do not add up to its own costUSD, so no wrong number reaches a row. New text is
    input plus cache writes, re-read text is cache reads, thinking sits inside output; web searches count in the check
    but not in the kinds."""
    if not isinstance(usage, dict) or not usage:
        return None
    totals = [0.0, 0.0, 0.0]
    for m, u in usage.items():
        price = COST_PRICES.get(re.sub(r"-\d{8}$", "", m)) if isinstance(u, dict) else None
        if price is None:
            return None
        pin, pout, pread = price
        num = lambda f: u.get(f) if is_number(u.get(f)) else 0
        new = (num("inputTokens") + CACHE_WRITE_5M * num("cacheCreationEphemeral5mInputTokens")
               + CACHE_WRITE_1H * num("cacheCreationEphemeral1hInputTokens")) * pin
        reread = num("cacheReadInputTokens") * pread
        output = num("outputTokens") * pout
        own = u.get("costUSD")
        mine = (new + reread + output) / 1e6 + num("webSearchRequests") * WEB_SEARCH_USD
        if not is_number(own) or abs(mine - own) > max(0.01, abs(own) * 0.01):
            return None
        totals[0] += new / 1e6
        totals[1] += reread / 1e6
        totals[2] += output / 1e6
    return tuple(round(t, 2) for t in totals)


def add_cost_details(rec, item, cost, acct, label):
    """Adds the tokens, duration, usage percents and $ per kind that the cost data has to the record."""
    usage = cost.get("modelUsage") or {}
    if tokens := cost_tokens(usage):
        rec["tokens"] = tokens
    if (minutes := cost_minutes(cost)) is not None:
        rec["minutes"] = minutes
    five, week = cost_usage_percents(acct)
    if five is not None:
        rec["pct_5h"] = five
    if week is not None:
        rec["pct_week"] = week
    kind = cost_kind_usd(usage)
    if kind:
        rec["kind_usd"] = kind
    elif usage:
        log(f"{item['key']}: {label}: no $ per kind (a model has no price or its kinds do not add up to its own $)")


def record_cost(item, chat):
    """Logs what a finished stage chat cost and keeps it on the item for `status`, with the number of findings in its
    first review round when a build or change gave it in its result, and the tokens per kind, the duration, the
    account's usage percents and the $ per kind when its cost data has them."""
    path = transcript(item, chat)
    cost = last_cost(path)
    if not cost:
        log(f"{item['key']}: no cost-state for the {chat.get('stage')} chat {chat.get('id')} in {path}")
        return
    try:
        usage = cost.get("modelUsage") or {}
        rec = {"stage": chat.get("stage"), "chat": chat.get("id"), "usd": round(float(cost.get("totalCostUSD") or 0), 2),
               "models": {m: {"usd": round(float(u.get("costUSD") or 0), 2), "out": int(u.get("outputTokens") or 0)}
                          for m, u in usage.items()}}
    except (AttributeError, TypeError, ValueError) as e:  # Claude Code's own format: a change must not stop the stage
        log(f"{item['key']}: reading what chat {chat.get('id')} cost failed: {e!r}")
        return
    add_cost_details(rec, item, cost, chat.get("account") or PRIMARY, f"chat {chat.get('id')}")
    findings = (result(item) or {}).get("reviewFindings")
    if isinstance(findings, int):
        rec["findings"] = findings
    rec.update(chat_account(chat.get("account") or PRIMARY))  # only a chat of another account than the primary says so
    item.setdefault("costs", []).append(rec)
    save_cost_row(log(f"{item['key']}: chat {rec['chat']} cost {cost_text(rec)}"))


def cost_text(rec, short=False):
    """A cost record in one line: the stage's total, then each model that cost a cent or more, most first, then the
    tokens per kind, the duration in minutes, the account's usage percents and the $ per kind, each only when the
    record has it. `short` leaves the Claude details out; a Vibe estimate row keeps its tokens, as `status` showed
    them before."""
    models = ", ".join(f"{m} ${v['usd']:.2f} {v['out'] / 1e6:.2f}M out"
                       for m, v in sorted(rec["models"].items(), key=lambda m: -m[1]["usd"]) if v["usd"] >= 0.01)
    n, t = rec.get("findings"), rec.get("tokens")
    parts = []
    if t and (not short or rec.get("estimate")):
        fmt = ".2f" if rec.get("estimate") else ".6f"  # a Claude count under 5,000 must not round to 0.00M
        segs = [f" {t[k] / 1e6:{fmt}}M {label}" for k, label in (("input", "in"), ("cached", "cached"), ("output", "out"),
                ("cache5m", "cache 5m"), ("cache1h", "cache 1h"), ("thinking", "thinking")) if t.get(k) is not None]
        if segs:
            parts.append("," + (" list-price estimate," if rec.get("estimate") else "") + "".join(segs))
    if not short:
        if rec.get("minutes") is not None:
            parts.append(f", {rec['minutes']} min")
        if rec.get("pct_5h") is not None:
            parts.append(f", 5h {rec['pct_5h']}%")
        if rec.get("pct_week") is not None:
            parts.append(f", week {rec['pct_week']}%")
        if rec.get("kind_usd"):
            k = rec["kind_usd"]
            parts.append(f", new text ${k[0]:.2f}, re-read ${k[1]:.2f}, output ${k[2]:.2f}")
    return (f"{rec['stage']}{' on ' + rec['account'] if rec.get('account') else ''} ${rec['usd']:.2f}"
            + (f" ({models})" if models else "") + "".join(parts)
            + (f", failover {rec['failover']}" if rec.get("failover") else "")
            + ("" if n is None else f", {n} finding{'' if n == 1 else 's'} in its first review"))


# --- Cost history: projects/claude-improvement/autopilot-costs-{pc}.csv ----------------------------------------------
# One row per chat, built from the cost line `record_cost` logs: the loop adds the row at each chat end, and `costs import`
# reads the whole log, so both give the same row. A `review` run adds its rows from its folder (`review_rows`), in the same
# way. One file per PC, so the projects/ sync never merges two writers.

INBOX = os.path.join(os.path.expanduser("~"), ".rs-ai", "inbox.md")  # its `PC:` line names this PC (/rs:improve)
COST_FIELDS = ["time", "pc", "project", "feature", "stage", "chat", "usd", "models", "findings"]
# Each extra column is written only while a row in the file has a value for it: a PC whose chats logged no extra values
# keeps its file as it was. `account`: another account than the primary, or `vibe`. A Vibe row has `basis` `list-price estimate` (its usd is tokens
# at list price, not money spent) and its tokens in millions; `failover` names why that stage went to Claude. A Claude row fills
# `in_m`, `cached_m`, `out_m` (millions, summed over modelUsage; its `in_m` is new text without the cached reads, where a Vibe
# row's `in_m` includes them), `cache5m_m`, `cache1h_m`, `thinking_m` (millions), `minutes` (the chat's duration) and `pct_5h`,
# `pct_week` (the account's usage percents at the chat's end; empty when the reading was over 10 minutes old or of another login).
# `new_usd`, `reread_usd`, `out_usd`: the $ of new text, re-read text and output at list price (COST_PRICES), checked against
# the line's own $; empty when a model has no price or the kinds do not add up.
COST_EXTRA = ["account", "basis", "in_m", "cached_m", "out_m", "cache5m_m", "cache1h_m", "thinking_m", "minutes",
              "pct_5h", "pct_week", "new_usd", "reread_usd", "out_usd", "failover"]
COST_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (\S+): chat (?P<chat>\S+) cost (\w+)(?: on (\w+))? \$(?P<usd>\d+\.\d+)"
                       r"(?: \((?P<models>.*?)\))?"
                       r"(?:,( list-price estimate,)?(?: (\d+\.\d+)M in)?(?: (\d+\.\d+)M cached)?"
                       r"(?: (\d+\.\d+)M out)?(?: (\d+\.\d+)M cache 5m)?(?: (\d+\.\d+)M cache 1h)?"
                       r"(?: (\d+\.\d+)M thinking)?)?"
                       r"(?:, (\d+(?:\.\d+)?) min)?(?:, 5h (\d+)%)?(?:, week (\d+)%)?"
                       r"(?:, new text \$(\d+\.\d+), re-read \$(\d+\.\d+), output \$(\d+\.\d+))?"
                       r"(?:, failover (\w+))?(?:, (?P<findings>\d+) findings? in its first review)?$")
COST_MODEL = re.compile(r"(\S+) \$(\d+\.\d+) \d+\.\d+M out")
# Builds the report sets beside the period's builds (docs/autopilot.md, Judging the trial)
BUILD_BASELINES = "none set"
NO_PC = ("this PC has no name: add a line such as `PC: desktop` under `Last run:` in {inbox}, or run /rs:improve, "
         "which asks for it")
_no_pc_logged = False  # the loop logs a missing PC name once per run


def costs_dir():
    notes = NOTES
    # `review` run from a worktree runs that worktree's copy: its row goes in the main checkout, which syncs
    if NOTES == os.path.join(RS, "projects") and os.path.isfile(os.path.join(RS, ".git")):
        notes = os.path.join(worktrees(RS)[0][0], "projects")
    return os.path.join(notes, "claude-improvement")


def pc_name():
    m = re.search(r"^PC:[ \t]*([\w-]+)[ \t]*$", read(INBOX, errors="replace"), re.M)
    return m.group(1) if m else None


def project_of(key, links=None):
    """(project, feature) of an item key. A repo with a folder in RS.AI's projects/ names both: the longest slugged
    `Lokale map:` folder that starts the key, then `-`. Any other key is a work repo's: its row holds `work` and a short
    hash of the key, so its chats still group and none of its words reach the file, unless the work repo's folder
    name starts like one of mine. `links`: `project_links()`, which reads the READMEs outside `work` and `{yyyyMMdd}-`
    note folders: the import reads it once."""
    best = None
    for folder, paths in (project_links() if links is None else links).items():
        prefix = slug(folder, 20) + "-"
        if key.startswith(prefix) and (best is None or len(prefix) > len(best[0])):
            best = (prefix, paths[0].name)
    if best:
        return best[1], key[len(best[0]):]
    return "work", hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def cost_row(line, pc, links=None):
    """The row of a cost line of `autopilot.log`, or None for any other line."""
    m = COST_LINE.match(line)
    if not m:
        return None
    (when, key, chat, stage, acct, usd, models, lead, tin, cached, out, c5m, c1h, thinking,
     minutes, five, week, new_usd, reread_usd, out_usd, failover, findings) = m.groups()
    project, feature = project_of(key, links)
    row = {"time": when, "pc": pc, "project": project, "feature": feature, "stage": stage, "chat": chat, "usd": usd,
           "models": " ".join(f"{n}:{u}" for n, u in COST_MODEL.findall(models or "")), "findings": findings or "",
           **chat_account(acct or PRIMARY)}
    if lead:
        row["basis"] = "list-price estimate"
    for col, val in (("in_m", tin), ("cached_m", cached), ("out_m", out), ("cache5m_m", c5m), ("cache1h_m", c1h),
                     ("thinking_m", thinking), ("minutes", minutes), ("pct_5h", five), ("pct_week", week),
                     ("new_usd", new_usd), ("reread_usd", reread_usd), ("out_usd", out_usd)):
        if val:
            row[col] = val
    if failover:
        row["failover"] = failover
    return row


def upsert_costs(rows, pc, add_only=False):
    """Adds each row to the PC's file, or replaces the row of its chat id (not with `add_only`), and replaces the file
    in one step. Returns how many rows were added and how many changed. Takes no lock: the loop calls it inside its
    tick, `costs import` and a review's worker inside `Locked()`."""
    path = os.path.join(costs_dir(), f"autopilot-costs-{pc}.csv")
    have = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            have = {r["chat"]: r for r in csv.DictReader(f)}
    for r in have.values():  # a primary row carries no account of its own: the file's `primary` cells read the same
        if r.get("account") in ("", PRIMARY):
            r.pop("account", None)
        for f in COST_EXTRA[1:]:  # an empty cell is a missing value, as a row from `cost_row` has it
            if not r.get(f):
                r.pop(f, None)
    added = changed = 0
    for r in rows:
        old = have.get(r["chat"])
        if old != r and not (add_only and old):
            added, changed = added + (old is None), changed + (old is not None)
            have[r["chat"]] = r
    if added or changed:
        os.makedirs(costs_dir(), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
            fields = COST_FIELDS + [c for c in COST_EXTRA if any(r.get(c) for r in have.values())]
            w = csv.DictWriter(f, fields, restval="", lineterminator="\n")
            w.writeheader()
            w.writerows({**({"account": PRIMARY} if "account" in fields else {}), **r}
                        for r in sorted(have.values(), key=lambda r: (r["time"], r["chat"])))
        replace_file(path + ".tmp", path)
    return added, changed


def save_cost_row(line):
    """The loop's write: this chat's row, from the line `record_cost` just logged. A failure is logged and never stops
    the stage; without a PC name nothing is written, and the next `costs import` fills the gap."""
    global _no_pc_logged
    try:
        pc = pc_name()
        if not pc:
            if not _no_pc_logged:
                _no_pc_logged = True
                log("cost history not written: " + NO_PC.format(inbox=INBOX))
            return
        row = cost_row(line, pc)
        if row:
            upsert_costs([row], pc)
    except Exception as e:  # noqa: BLE001  a bad file must not stop a stage
        log(f"cost history not written: {e!r}")


def review_cost(place, data):
    """The cost record of one place's run in a `review` round, or None when it spent nothing. `data`: the place's result
    file, Claude's JSON result or Vibe's `exit.json`."""
    if place == VIBE:
        use, usd = data.get("usage") or {}, data.get("usd")
        if not is_number(usd) or not (use.get("input") or use.get("output")):
            return None
        usd = round(usd, 2)
        rec = {"usd": usd, "models": {use.get("model") or "mistral": {"usd": usd, "out": use.get("output") or 0}},
               "estimate": True, "tokens": {k: use[k] for k in ("input", "cached", "output") if is_number(use.get(k))}}
        if data.get("started") and data.get("ended"):
            took = parse_utc(data["ended"]) - parse_utc(data["started"])
            rec["minutes"] = round(took.total_seconds() / 60, 1)
        return rec
    usd, usage = data.get("total_cost_usd"), data.get("modelUsage") or {}
    if not is_number(usd) or usd <= 0:
        return None
    rec = {"usd": round(usd, 2), "models": {m: {"usd": round(float(u.get("costUSD") or 0), 2),
                                                "out": int(u.get("outputTokens") or 0)} for m, u in usage.items()}}
    if tokens := cost_tokens(usage):
        rec["tokens"] = tokens
    if (minutes := cost_minutes(data)) is not None:
        rec["minutes"] = minutes
    if kind := cost_kind_usd(usage):
        rec["kind_usd"] = kind
    return rec


def review_rows(folder, pc, links, items):
    """The cost rows of one `review` round's folder, one per place that spent. `items`: the state's items."""
    job = load_json(os.path.join(folder, "job.json"), None)
    if not isinstance(job, dict) or not job.get("worktree") or not job.get("branch"):
        return []
    worktree, branch = os.path.normpath(job["worktree"]), job["branch"]
    parent = os.path.dirname(worktree)  # a worktree lies in `worktrees/{repo}/{slug}`, else it is the repo itself
    repo = os.path.basename(parent if os.path.basename(os.path.dirname(parent)) == "worktrees" else worktree)
    # The feature of the branch, else the stage chat that asked for the review, else the branch: a feature's branch is
    # mostly its title, so the last gives the same key
    key = next((k for k, i in items.items() if i.get("branch") == branch
                and os.path.basename(os.path.normpath(i.get("repo") or "")) == repo),
               None) or job.get("item") or key_of(repo, branch)
    rows = []
    for place in job.get("places") or []:
        path = os.path.join(folder, "vibe", "exit.json") if place == VIBE else os.path.join(folder, f"{place}.json")
        data = load_json(path, None)
        try:
            rec = review_cost(place, data) if isinstance(data, dict) else None
        except (AttributeError, TypeError, ValueError) as e:  # Claude Code's and Vibe's own formats
            log(f"reading what the review in {folder} cost failed: {e!r}")
            continue
        if not rec:
            continue
        rec.update(stage="review", **chat_account(place))
        when = datetime.fromtimestamp(os.path.getmtime(path))
        chat = f"review-{os.path.basename(folder).rsplit('-', 1)[-1]}-{place}"
        row = cost_row(f"{when:%Y-%m-%d %H:%M:%S} {key}: chat {chat} cost {cost_text(rec)}", pc, links)
        if row:
            rows.append(row)
    return rows


def save_review_costs(folder):
    """The review worker's write: this round's rows. A failure is logged and never stops the review; `costs import`
    fills the gap."""
    try:
        pc = pc_name()
        if not pc:
            log("cost history not written: " + NO_PC.format(inbox=INBOX))
            return
        with Locked():
            upsert_costs(review_rows(folder, pc, project_links(), load()["items"]), pc)
    except (Exception, StateError) as e:  # noqa: BLE001  the review's result counts more
        log(f"cost history not written: {e!r}")


def cmd_costs_import():
    """Reads the cost lines of the whole `autopilot.log` and the folders of the `review` runs into this PC's file: the
    history from before the file, and what could not be written then. A second run changes nothing."""
    pc = pc_name()
    if not pc:
        sys.exit(NO_PC.format(inbox=INBOX))
    history = DISK.read(LOG)
    reviews = os.path.join(HOME, "reviews")
    folders = sorted(os.listdir(reviews)) if os.path.isdir(reviews) else []
    if history is None and not folders:
        sys.exit(f"No {LOG}: this PC has no RS Autopilot history to import.")
    rows, links = {}, project_links()
    for line in (history or "").splitlines():
        row = cost_row(line, pc, links)
        if row:
            rows[row["chat"]] = row  # a chat that ran again logs its whole cost again: the last line counts
    with Locked():
        added, changed = upsert_costs(rows.values(), pc)
        items = load()["items"] if folders else {}
        runs = [r for f in folders for r in review_rows(os.path.join(reviews, f), pc, links, items)]
        # A row the worker wrote stays as it is: its feature was known then
        new_runs, _ = upsert_costs(runs, pc, add_only=True)
    print(f"{len(rows)} chats in autopilot.log: {added} added, {changed} changed in autopilot-costs-{pc}.csv")
    if runs:
        print(f"{len(runs)} review runs in {reviews}: {new_runs} added")


def read_costs(since=None):
    """Every row of every PC's file, from `since` (yyyy-mm-dd) on, with usd, models, findings and the three kind-$
    columns as numbers."""
    rows, skipped = [], 0
    for path in sorted(Path(costs_dir()).glob("autopilot-costs-*.csv")):
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    r["usd"] = float(r["usd"])
                    r["models"] = {m.rpartition(":")[0]: float(m.rpartition(":")[2]) for m in r["models"].split()}
                    r["findings"] = int(r["findings"]) if r["findings"] else None
                    r["account"] = r.get("account") or PRIMARY
                except (KeyError, ValueError, AttributeError):
                    skipped += 1
                    continue
                for col in ("new_usd", "reread_usd", "out_usd"):
                    try:
                        r[col] = float(r[col]) if r.get(col) else None
                    except ValueError:
                        r[col] = None
                if not since or r["time"][:10] >= since:
                    rows.append(r)
    # An ask follow-up runs in a copy of the same chat, and its row holds the whole cost so far: only the newest counts
    asks = {}
    for r in sorted((r for r in rows if r.get("stage") == "ask"), key=lambda r: r["time"]):
        asks[(r["pc"], r["project"], r["feature"])] = r
    return [r for r in rows if r.get("stage") != "ask" or asks[(r["pc"], r["project"], r["feature"])] is r], skipped


def md_table(head, body):
    return "\n".join([f"| {' | '.join(head)} |", "|" + "---|" * len(head)] + [f"| {' | '.join(map(str, r))} |" for r in body])


def costs_report(rows, since=None):
    """The cost of the autopilot's chats in the rows, as a short text: per stage, stage and model, the share of $ by
    kind per stage, project and PC, the top 5 features, usd per first-round review finding and the builds beside the
    baselines."""
    if not rows:
        return "No RS Autopilot cost rows" + (f" since {since}" if since else "") + "."
    money = lambda v: f"${v:,.2f}"
    total = sum(r["usd"] for r in rows)
    times = sorted(r["time"] for r in rows)
    out = [f"RS Autopilot chats {times[0][:10]} to {times[-1][:10]}" + (f" (since {since})" if since else "")
           + f": {len(rows)} chats, {money(total)}, PCs {', '.join(sorted({r['pc'] for r in rows}))}", ""]
    def group(*names):
        """The chats and usd per value of the named columns, the dearest first."""
        sums = {}
        for r in rows:
            n, usd = sums.get(tuple(r[c] for c in names), (0, 0.0))
            sums[tuple(r[c] for c in names)] = (n + 1, usd + r["usd"])
        return sorted(sums.items(), key=lambda i: -i[1][1])

    out += ["By stage", md_table(["stage", "chats", "usd", "usd per chat"],
                                 [(*k, n, money(u), money(u / n)) for k, (n, u) in group("stage")]), ""]
    models = {}
    for r in rows:
        for m, usd in r["models"].items():
            models[(r["stage"], m)] = models.get((r["stage"], m), 0.0) + usd
    out += ["By stage and model", md_table(["stage", "model", "usd"],
            [(s, m, money(u)) for (s, m), u in sorted(models.items(), key=lambda i: -i[1])]), ""]
    kind = [r for r in rows if r.get("new_usd") is not None]
    if kind:
        body = []
        for stage in sorted({r["stage"] for r in kind}):
            rs = [r for r in kind if r["stage"] == stage]
            new = sum(r["new_usd"] for r in rs)
            reread = sum(r["reread_usd"] for r in rs)
            output = sum(r["out_usd"] for r in rs)
            total = new + reread + output
            share = lambda v: f"{v / total:.0%}" if total else "0%"
            body.append((stage, len(rs), share(new), share(reread), share(output)))
        out += ["Share of $ by kind, per stage (new text, re-read text, output; web searches are not in the kinds)",
                md_table(["stage", "chats", "new text", "re-read", "output"], body),
                f"Kind-$ in {len(kind)} of {sum(1 for r in rows if r.get('account') != VIBE)} Claude chats: a chat whose "
                f"model has no price, whose kinds do not add up to its own $ (the loop logs it), or whose row is from "
                f"before these columns, is left out.", ""]
    out += ["By project and PC", md_table(["project", "PC", "chats", "usd"],
                                          [(*k, n, money(u)) for k, (n, u) in group("project", "pc")]), ""]
    if len({r.get("account", PRIMARY) for r in rows}) > 1:  # rows of more than one account
        out += ["By account", md_table(["account", "chats", "usd"], [(*k, n, money(u)) for k, (n, u) in group("account")]), ""]
    out += ["Top 5 features", md_table(["project", "feature", "chats", "usd"],
                                       [(*k, n, money(u)) for k, (n, u) in group("project", "feature")[:5]]), ""]
    seen = [r for r in rows if r["findings"] is not None]
    found = sum(r["findings"] for r in seen)
    out.append(f"First-round review findings: {found} in {len(seen)} chats that logged them ({money(sum(r['usd'] for r in seen))} "
               f"of chat cost): " + (f"{money(sum(r['usd'] for r in seen) / found)} of chat cost per finding" if found else "no findings, so no price each"))
    builds = [r["usd"] for r in rows if r["stage"] == "build" and r.get("account") != VIBE]
    out.append(f"Builds: {len(builds)}" + (f", average {money(sum(builds) / len(builds))}, lowest {money(min(builds))}, "
               f"highest {money(max(builds))}" if builds else "") + f". Baselines: {BUILD_BASELINES}.")
    vibe = [r["usd"] for r in rows if r["stage"] == "build" and r.get("account") == VIBE]
    if vibe:  # a list-price estimate of tokens, not money spent (the Pro allowance pays the runs)
        out.append(f"Builds on Vibe: {len(vibe)}, average {money(sum(vibe) / len(vibe))}, lowest {money(min(vibe))}, "
                   f"highest {money(max(vibe))} (list-price estimates, not money spent).")
    table = vibe_against_claude(rows, money)
    if table:
        out += ["", "Vibe against Claude per project (builds and changes; an item's cost holds its build, change and review "
                "rows, and a review does not decide its builder; Vibe usd is a list-price estimate)", table]
    return "\n".join(out)


def vibe_against_claude(rows, money):
    """A table per project that has a Vibe item: for each builder, the items (one per feature with a build or change
    row), their average usd, its review rows included, the average first-round findings of those that logged them, and
    the failovers. A review on Vibe does not make the builder Vibe. Returns "" when no project has a Vibe item."""
    items = {}
    for r in sorted(rows, key=lambda r: r["time"]):
        if r["stage"] in ("build", "change", "review"):
            items.setdefault((r["project"], r["feature"]), []).append(r)
    stats = {}
    for (project, _), rs in items.items():
        if not any(r["stage"] != "review" for r in rs):
            continue
        builder = "vibe" if any(r.get("account") == VIBE and r["stage"] != "review" for r in rs) else "claude"
        found = next((r["findings"] for r in rs if r["findings"] is not None), None)
        s = stats.setdefault((project, builder), {"usd": [], "found": [], "failovers": 0})
        s["usd"].append(sum(r["usd"] for r in rs))
        s["found"] += [] if found is None else [found]
        s["failovers"] += sum(1 for r in rs if r.get("failover"))
    projects = sorted({p for p, b in stats if b == "vibe"})
    body = []
    for p in projects:
        for b in ("vibe", "claude"):
            s = stats.get((p, b))
            if s:
                body.append((p, b, len(s["usd"]), money(sum(s["usd"]) / len(s["usd"])),
                             f"{sum(s['found']) / len(s['found']):.1f} ({len(s['found'])} logged)" if s["found"] else "none logged",
                             s["failovers"]))
    return md_table(["project", "builder", "items", "average usd", "first-round findings", "failovers"], body) if body else ""


def cmd_costs_report(since=None):
    rows, skipped = read_costs(since)
    print(costs_report(rows, since) + (f"\n{skipped} rows with an unreadable cost skipped." if skipped else ""))


def transcript(item, chat=None):
    """A chat's transcript, by default the feature's current chat: under the repo's project folder, or under the folder
    agent view says the chat runs in."""
    c = chat or item.get("chat") or {}
    sid = c.get("sessionId") or ""
    paths = [os.path.join(projects_dir(c.get("account") or PRIMARY), re.sub(r"[^A-Za-z0-9]", "-", os.path.normpath(d)), sid + ".jsonl")
             for d in (item["repo"], c.get("cwd")) if d]
    return next((p for p in paths if os.path.exists(p)), paths[0])


def strings_in(value):
    """Every string in a parsed JSON value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from strings_in(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings_in(v)


def limit_marker(entry, line):
    """The usage-limit text of a transcript entry, or "": Claude Code's wrap-up note, its rate-limit error, or a
    "You've hit your … limit · resets …" line as a whole short text in any entry."""
    if entry.get("usageLimitNote") == "wrap_up" or (entry.get("isApiErrorMessage") and entry.get("error") == "rate_limit"):
        content = (entry.get("message") or {}).get("content")
        parts = [content] if isinstance(content, str) else \
            [c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
        return " ".join(parts).strip()[:200] or "usage limit"
    if "limit" in line and "resets" in line:
        return next((t.strip() for t in strings_in(entry) if len(t) < 200 and LIMIT.match(t)), "")
    return ""


def transcript_facts(item):
    """What the loop reads from the chat's transcript, in one pass: the last message with text and its time, the last
    tool call in one line, the id of the last assistant entry (it changes with each new prompt or question) and the
    time of the last one that is not an API error, the last usage-limit marker with its time and whether the chat did
    anything after the turn it hit the limit in, when that turn ended, and when Claude Code released the limit again.
    A chat at the limit still writes a few lines in that turn: Claude Code gives it a short grace."""
    facts = {"text": "", "textAt": None, "textError": False, "call": "", "last": None, "assistantAt": None, "limit": "", "limitAt": None,
             "afterLimit": False, "limitTurnEndAt": None, "releaseAt": None}
    limit_turn = "none"  # "open" from a marker to the end of its turn, then "ended"
    try:
        with open(transcript(item), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                kind = entry.get("type")
                marker = limit_marker(entry, line)
                if marker:
                    facts.update({"limit": marker, "limitAt": entry.get("timestamp"), "afterLimit": False,
                                  "limitTurnEndAt": None})
                    limit_turn = "open"
                elif entry.get("usageLimitNote") == "release":
                    facts.update({"limit": "", "limitAt": None, "limitTurnEndAt": None, "releaseAt": entry.get("timestamp")})
                    limit_turn = "none"
                elif kind == "system" and entry.get("subtype") == "turn_duration" and limit_turn == "open":
                    limit_turn, facts["limitTurnEndAt"] = "ended", entry.get("timestamp")
                elif kind in ("user", "assistant") and limit_turn == "ended":
                    facts.update({"afterLimit": True, "limitTurnEndAt": None})  # a new turn: something carried it on
                    limit_turn = "none"
                if kind != "assistant":
                    continue
                facts["last"] = entry.get("uuid") or entry.get("timestamp") or facts["last"]
                if not entry.get("isApiErrorMessage"):  # an API error is not work: it never counts as working again
                    facts["assistantAt"] = entry.get("timestamp") or facts["assistantAt"]
                content = (entry.get("message") or {}).get("content") or []
                text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
                if text.strip():  # textError: Claude Code wrote it as an error, not the chat in its own words
                    facts.update({"text": text, "textAt": entry.get("timestamp"),
                                  "textError": bool(entry.get("isApiErrorMessage"))})
                call = next((c for c in reversed(content) if isinstance(c, dict) and c.get("type") == "tool_use"), None)
                if call:
                    ti = call.get("input") or {}
                    what = str(ti.get("command", "")) if call.get("name") in ("Bash", "PowerShell") else \
                        json.dumps(ti, ensure_ascii=False)
                    facts["call"] = f"{call.get('name', '')}: {' '.join(what.split())[:200]}"
    except OSError:
        pass
    return facts


def after(at, since):
    """True when the time stamp `at` is at or after `since` (both ISO); an unknown `since` counts as long ago."""
    return bool(at) and (not since or parse_utc(at) >= parse_utc(since))


# --- Reports: the inbox of the /rs:autopilot chat, and the log -------------------------------------------------

def report(state, key, kind, text, item_key=None, now=False, inbox=True):
    """Once per key: a line in the inbox, which the waiter hands to the /rs:autopilot chat, and in the log. `now`: the
    line comes at once, also a kind in HELD_KINDS. `inbox` False: no inbox line, only the log: the caller prints the
    line itself, or nothing prints it."""
    if key in state["reported"]:
        return
    state["reported"][key] = now_iso()
    log(f"REPORT {kind} {text}")
    if inbox:
        state["inbox"].append({"at": now_iso(), "kind": kind, "key": item_key, "text": text, **({"now": True} if now else {})})


def unreport(state, key):
    state["reported"].pop(key, None)


# --- Open steps: the `## Open steps` sections of the notes in projects/ -------------------------------------------

STEPS_SECTION = re.compile(r"^##[ \t]+Open steps[ \t]*$(?P<body>.*?)(?=^#{1,6}[ \t]|\Z)", re.MULTILINE | re.DOTALL | re.I)
STEP_LINE = re.compile(r"^-[ \t]+(?P<when>[^·]*?)[ \t]*·[ \t]*(?P<what>\S.*)$")
STEP_DUE = re.compile(r"^due[ \t]+(\d{4}-\d{2}-\d{2})[ \t]+(\d{2}:\d{2})$", re.I)
STEP_WAITS = re.compile(r"^waits[ \t]+for[ \t]+\S.*$", re.I)
STEP_KINDS = {"when i decide": "decide", "optional": "optional"}
HORIZONTAL_RULE = re.compile(r"^[-*_]{3,}$")  # no step


def local_now():
    """The time now as a naive local time (this PC's time zone), the way the notes write a due time."""
    return utcnow().astimezone().replace(tzinfo=None)


def parse_step(line, file):
    """One `- {when} · {what}` line of a section as a dict: kind `due`, `waits`, `decide`, `optional`, or `unreadable`
    for a line that fits no shape (it is listed, never dropped)."""
    step = {"file": file, "kind": "unreadable", "due": None, "when": "", "what": line.removeprefix("- ")}
    m = STEP_LINE.match(line)
    if not m:
        return step
    when, what = m["when"], m["what"].strip()
    d = STEP_DUE.match(when)
    if d:
        try:
            step.update(kind="due", due=datetime.strptime(f"{d[1]} {d[2]}", "%Y-%m-%d %H:%M"))
        except ValueError:
            return step
    elif STEP_WAITS.match(when):
        step["kind"] = "waits"
    elif when.lower() in STEP_KINDS:
        step["kind"] = STEP_KINDS[when.lower()]
    else:
        return step
    step.update(when=when, what=what)
    return step


def read_open_steps():
    """Every open step in the `## Open steps` sections of the `*.md` files under the notes in RS.AI's projects/, in
    file order. A folder named `work` or `answers` (any case) is not read: they hold scratch copies of the tree and
    saved ask answers, not notes. A line of a section that fits no shape comes back as `unreadable`, and so does a note
    that is not UTF-8 or cannot be read, and a folder that cannot be listed."""
    steps = []

    def unlisted(e):  # os.walk would skip the folder and say nothing, so its steps would look done
        if not isinstance(e, FileNotFoundError):  # no projects/ folder, or one that is gone meanwhile
            rel = os.path.relpath(e.filename, NOTES).replace(os.sep, "/")
            steps.append({"file": rel, "kind": "unreadable", "due": None, "when": "", "what": "the folder could not be read"})

    for dirpath, dirs, files in os.walk(NOTES, onerror=unlisted):
        dirs[:] = sorted(d for d in dirs if d.lower() not in ("work", "answers"))
        for name in sorted(files):
            if not name.endswith(".md"):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, NOTES).replace(os.sep, "/")
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except UnicodeDecodeError:  # a decode error stays until the note is fixed: list the note, so it is not lost
                steps.append({"file": rel, "kind": "unreadable", "due": None, "when": "", "what": "the note is not UTF-8"})
                continue
            except OSError:  # list the note; its steps miss this read, so the loop may end when it holds the only due step
                steps.append({"file": rel, "kind": "unreadable", "due": None, "when": "", "what": "the note could not be read"})
                continue
            m = STEPS_SECTION.search(text)
            if not m:
                continue
            lines = [line.strip() for line in m["body"].splitlines()]
            steps += [parse_step(line, rel) for line in lines if line and not HORIZONTAL_RULE.match(line)]
    return steps


def step_key(step):
    """The record that a due step was reminded: one per step and due time, so a new due time reminds again."""
    return f"due:{step['file']}|{step['what']}|{step['due']:%Y-%m-%d %H:%M}"


def steps_to_remind(state):
    """The due steps not reminded yet: still to come, or passed while the loop did not run."""
    return [s for s in read_open_steps() if s["kind"] == "due" and step_key(s) not in state["reported"]]


def remind_due(state):
    """Once per step and due time, when the time has passed: a DUE line for the /rs:autopilot chat, also at night."""
    now = local_now()
    for s in steps_to_remind(state):
        if s["due"] <= now:
            report(state, step_key(s), "DUE", f"{s['file']}: {s['what']} (due {s['due']:{DAY_HM}})")


def forget_reports(state, item_key):
    for k in [k for k in state["reported"] if k.split(":")[1:2] == [item_key]]:
        unreport(state, k)


KEPT_LINES = ("BROKEN", "MERGED", "NOTES")  # a broken site, a clean-up to do, a chat's notes for you


def clear_reports(state, item_key):
    """You let go of the item or handed it over again: its reports and unread lines are out of date, except the kinds in
    KEPT_LINES, which you still need to see."""
    forget_reports(state, item_key)
    state.get("setupWaits", {}).pop(item_key, None)
    state["inbox"] = [e for e in state["inbox"] if e.get("key") != item_key or e["kind"] in KEPT_LINES]


# --- Before a chat starts -------------------------------------------------------------------------------------

_gh_ok = {}


class OtherAccount(ValueError):
    """The usage reading was made while another account was logged in."""


def account(acct=PRIMARY):
    """The email of the Claude account that is logged in to the account's folder, or None when Claude Code's file does
    not say."""
    try:
        with open(account_json(acct), encoding="utf-8") as f:
            email = json.load(f)["oauthAccount"]["emailAddress"]
    except USAGE_ERRORS:
        return None
    return email if isinstance(email, str) else None


def is_number(value):
    """True for a finite int or float (not a boolean)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def is_percent(value):
    """True for a number from 0 to 100."""
    return is_number(value) and 0 <= value <= 100


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def default_stop(acct):
    """The usage stop of an account whose entry in accounts.json sets none."""
    return USAGE_STOP


def limits(acct=PRIMARY):
    """The limits of the account's login as a dict: `usageStop`, `maxWorking`, `maxOpen`, `maxUpdates` and `problem`.
    Its values are in accounts.json; a value the entry leaves out, or an account with no entry, keeps the default
    (`maxUpdates` None: an update chat takes a place like any feature chat). A key it does not know is ignored.
    `problem` is "" or why the file was not used."""
    lim = {"usageStop": default_stop(acct), "maxWorking": MAX_WORKING, "maxOpen": MAX_OPEN, "maxUpdates": None, "problem": ""}
    try:
        with open(ACCOUNTS_FILE, encoding="utf-8") as f:
            entry = json.load(f).get(account(acct)) or {}
        problems = []
        for key in ("usageStop", "maxWorking", "maxOpen", "maxUpdates"):
            value = entry.get(key)
            if value is None:
                continue
            if key == "usageStop":
                valid, wanted = is_percent(value), "a number from 0 to 100"
            else:
                valid, wanted = is_number(value) and value >= 1 and value == int(value), "a whole number of 1 or more"
            if valid:
                lim[key] = value
            else:
                problems.append(f"{key} must be {wanted}")
        if problems:
            lim["problem"] = f"{ACCOUNTS_FILE}: {'; '.join(problems)}, so the defaults apply for them"
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError, TypeError):
        lim["problem"] = f"{ACCOUNTS_FILE} is unreadable, so the default limits apply"
    return lim


def usage_reading(acct=PRIMARY):
    """The last usage reading of the account as (its time, [(name, percent, reset time)]), for the windows whose reset is
    still ahead; the names of another account than the primary start with `{account} `, so `start --go` lifts them
    apart. A window the status line left out is not in the list. Raises one of USAGE_ERRORS for a file that is missing
    or unreadable, and OtherAccount for a reading of another account than the one logged in to the folder (a reading
    without an account counts for any)."""
    with open(usage_file(acct), encoding="utf-8") as f:
        usage = json.load(f)
    me = account(acct)
    if usage.get("account") and me and usage["account"] != me:
        raise OtherAccount(usage["account"])
    at = datetime.fromtimestamp(usage["at"], timezone.utc)
    prefix = "" if acct == PRIMARY else acct + " "
    windows = [(prefix + text, usage[name]["percent"], datetime.fromtimestamp(usage[name]["resetsAt"], timezone.utc))
               for name, text in (("fiveHour", "5-hour"), ("sevenDay", "weekly")) if name in usage]
    return at, [w for w in windows if utcnow() < w[2]]


def usage_lifted(state, window):
    """True when `start --go` lifted this window (by name) and its reset time has not changed since."""
    go = (state or {}).get("usageGo") or {}
    return window[0] in go and window[2].timestamp() <= go[window[0]]


def usage_check(state=None, acct=PRIMARY, stop=None):
    """None when no window of the last usage reading is at `stop` percent (the account's usage stop by default)
    or more, else the problem as ("usage", text) for the window that resets last. `start --go` lifts the windows that were
    over, each until its own reset (`usageGo`). With no reading, or an unreadable one, nothing is held back: `status` says
    so. The reading is as old as the last call of a chat with a status line, so it can lag behind the chats at work."""
    stop = limits(acct)["usageStop"] if stop is None else stop
    high = high_window(state, acct, stop)
    if not high:
        return None
    at, (text, percent, resets) = high
    return "usage", (f"the {text} usage was {int(percent)}% at {when(at)}, from {stop}% on no new chat starts; "
                     f"it goes on by itself after the reset at {when(resets)}")


def high_window(state, acct, stop):
    """(reading time, window) for the window at `stop` percent or more that resets last, else None."""
    try:
        at, windows = usage_reading(acct)
    except USAGE_ERRORS:
        return None
    high = [w for w in windows if w[1] >= stop and not usage_lifted(state, w)]
    return (at, max(high, key=lambda w: w[2])) if high else None


def at_real_limit(state, acct):
    """True when no chat of the account may start, asked or not: a chat hit the limit, or a window reads REAL_LIMIT."""
    return bool(pause_on(state, acct) or usage_check(state, acct, REAL_LIMIT))


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def account_name(acct):
    """What messages call the account."""
    return "the account"


def hold_wait(state, item, stage, acct):
    """Why a self-queued item does not start this stage on the account now, as a few words; "" when it may, for an item I
    asked for, and on Vibe. The account's usage stop holds every Claude stage, and `ceiling_wait` can hold more. At the
    real limit it gives "": the pause of the account then holds every chat, with its `PAUSED` line."""
    if not item.get("selfQueued") or acct == VIBE or at_real_limit(state, acct):
        return ""
    high = high_window(state, acct, limits(acct)["usageStop"])
    if high:
        name, percent, resets = high[1]
        return f"{account_name(acct)} is at its usage stop ({name.removeprefix(acct + ' ')} {int(percent)}%), back {when(resets)}"
    return ceiling_wait(stage, acct)


def usage_note(state, item, acct):
    """One NOTE per account and window, until that window resets, when a stage I asked for starts on an account whose
    window is at USAGE_STOP or more."""
    if item.get("selfQueued"):
        return
    try:
        windows = usage_reading(acct)[1]
    except USAGE_ERRORS:
        return
    new = [(f"high-usage:{name}:{int(resets.timestamp())}", name, percent, resets) for name, percent, resets in windows
           if percent >= USAGE_STOP]
    new = [w for w in new if w[0] not in state["reported"]]
    if not new:
        return
    shown = " and ".join(f"{int(percent)}% of its {'week' if name.endswith('weekly') else '5 hours'} "
                         f"(resets {resets.astimezone():%A %H:%M})" for _, name, percent, resets in new)
    report(state, new[0][0], "NOTE", f"{label(item)}: started on {account_name(acct)}, which is at {shown}", item["key"])
    for key, *_ in new[1:]:
        state["reported"][key] = now_iso()


def limits_note(lim, acct=PRIMARY):
    """What `status` says about the account's limits `lim` (from limits()): nothing for the defaults, else the account and
    its limits, and why accounts.json was not used when it was not."""
    parts = []
    if (lim["usageStop"], lim["maxWorking"], lim["maxOpen"], lim["maxUpdates"]) != (default_stop(acct), MAX_WORKING, MAX_OPEN, None):
        parts.append(f"{account(acct)}: at most {lim['maxWorking']} working, at most {lim['maxOpen']} open")
        parts.append("no room of their own for updates" if lim["maxUpdates"] is None
                     else f"{lim['maxUpdates']} update chats apart")
    if lim["problem"]:
        parts.append(lim["problem"])
    return "".join("; " + p for p in parts)


STATUS_TIME = "%a %d %b %Y %H:%M"
STATUS_READING_OLD = timedelta(hours=1)


def status_time(d):
    """A time as the local day, date and time."""
    return d.astimezone().strftime(STATUS_TIME)


def reading_time(at):
    """The reading's local time, with its age when over an hour old."""
    age = utcnow() - at
    if age <= STATUS_READING_OLD:
        return when(at)
    hours = int(age.total_seconds() // 3600)
    old = f"{hours // 24}d {hours % 24}h" if hours >= 24 else f"{hours}h"
    return f"{status_time(at)} ({old} old)"


def usage_line(state, acct=PRIMARY):
    """The last usage reading for `status`, with the account's limits."""
    lim = limits(acct)
    note = limits_note(lim, acct)
    head = "Usage" if len(accounts_on()) == 1 else f"Usage of {account_name(acct)}"
    try:
        at, windows = usage_reading(acct)
    except FileNotFoundError:
        return f"{head}: no reading, so no usage gate (a chat with the RS.AI status line writes it)" + note
    except OtherAccount as other:
        return (f"{head}: the last reading is of {other}, not of {account(acct)}, so no usage gate until a chat with the "
                "RS.AI status line makes a call" + note)
    except USAGE_ERRORS:
        return f"{head}: unreadable reading in {usage_file(acct)}, so no usage gate" + note
    shown = ", ".join(f"{text.removeprefix(acct + ' ')} {int(percent)}% (resets {status_time(resets)})"
                      for text, percent, resets in windows) or "reset since"
    lifted = "".join(f"; {w[0].removeprefix(acct + ' ')} lifted by start --go until {when(w[2])}"
                     for w in windows if usage_lifted(state, w))
    return f"{head} at {reading_time(at)}: {shown} (no self-queued chat from {lim['usageStop']}%, none at all at {REAL_LIMIT}%{lifted}{note})"


def vibe_status_windows(usage, now):
    """A saved Vibe reading as its time and its live (name, percent, reset) windows."""
    at = datetime.fromtimestamp(usage["at"], timezone.utc)
    windows = [(name, int(usage[name]["percent"]), datetime.fromtimestamp(usage[name]["resets"], timezone.utc))
               for name in ("week", "month") if name in usage and usage[name].get("resets") is not None]
    return at, [w for w in windows if now < w[2]]


def vibe_usage_line():
    """The Vibe plan usage line for `status`, or None on a PC without Vibe."""
    if not os.path.isdir(VIBE_HOME):
        return None
    path = os.path.join(HOME, "usage.vibe.json")
    now = utcnow()
    try:
        with open(path, encoding="utf-8") as f:
            usage = json.load(f)
        at, windows = vibe_status_windows(usage, now)
    except FileNotFoundError:
        return "Vibe usage: no reading yet (scripts/vibe_plan.py writes it)"
    except (*USAGE_ERRORS, AttributeError):
        return f"Vibe usage: unreadable reading in {path}"
    failure = ""
    if now - at > STATUS_READING_OLD:
        try:
            usage = load_module("vibe_plan", VIBE_PLAN).read_usage(HOME)
        except Exception as e:  # noqa: BLE001  the last reading stays usable
            why = str(e).replace("\n", " ")[:200]
            failure = f"; refresh failed: {why}"
        now = utcnow()
        at, windows = vibe_status_windows(usage, now)
    shown = ", ".join(f"{name} {percent}% (resets {status_time(resets)})"
                      for name, percent, resets in windows) or "no current window"
    return f"Vibe usage at {reading_time(at)}: {shown}{failure}"


def usage_status(state):
    """The usage lines of `status`: each enabled Claude account, then Vibe when present."""
    for acct in accounts_on():
        print(usage_line(state, acct))
    if line := vibe_usage_line():
        print(line)


def global_checks(state, acct=PRIMARY):
    """None when any chat of the account may start, else the problem as (kind, text): the usage limit, a usage reading at
    REAL_LIMIT, another account than the primary not logged in, or gh signed out. The kind stays the same while the text may
    change, so a pause is reported once."""
    if acct != PRIMARY and account(acct) is None:
        return "login", f"the {acct} account is not logged in: run `{launcher(acct)} auth login`"
    if pause_on(state, acct):
        return "limit", f"a chat hit the usage limit at {when(parse_utc(limit_state(state, acct)['limitHit']))}"
    if problem := usage_check(state, acct, REAL_LIMIT):
        return problem
    if time.time() - _gh_ok.get("at", 0) > 600:
        code, out, err = run(["gh", "auth", "status"], 60)
        if code != 0:
            first = (err or out).splitlines()[0][:120] if (err or out) else f"exit {code}"
            return "gh", f"gh is not signed in: run `gh auth login` ({first})"
        _gh_ok["at"] = time.time()
    return None


UNCHECKED = {}  # RS.AI's folder -> why `checked_main` takes nothing new, until `prechecks_ok` has reported it


def checked_main(repo):
    """The commit of origin/main that the RS.AI checkout may take (scripts/main_check.py), or None."""
    check = load_module("main_check", os.path.join(os.path.dirname(HERE), "main_check.py"))
    try:
        return check.newest_checked(repo, load_module("run_tree", RUN_TREE).run_tree)
    except check.Refused as refused:
        if not refused.passing:  # one that passes by itself needs no line
            UNCHECKED[repo] = str(refused)
        return None


def repo_checks(repo):
    """None when a chat may start in this repo, else the problem as (kind, text). Brings its default branch up to date
    when safe; RS.AI's only as far as the check of its main allows, as the loop runs what is there."""
    if not os.path.isdir(repo):
        return "gone", f"the folder {repo} is gone"
    code, branch, err = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if code != 0:
        return "not-a-repo", f"{repo} is not a git repo: {err[:150]}"
    error = fetch(repo)
    if error:
        return "fetch", f"git fetch failed in {repo}: {error}"
    # Fast-forward only a checkout that sits on the default branch with no local commits or changes to tracked files:
    # the chats read the code there. On another branch, another chat may own it: leave it alone.
    default = default_branch(repo)
    ahead = int(git(repo, "rev-list", "--count", f"origin/{default}..HEAD")[1] or 0) if branch == default else 1
    if not ahead and not git(repo, "status", "--porcelain", "--untracked-files=no")[1]:
        behind = int(git(repo, "rev-list", "--count", f"HEAD..origin/{default}")[1] or 0)
        target = f"origin/{default}"
        if behind and is_rs(repo):
            target = checked_main(repo)
            behind = int(git(repo, "rev-list", "--count", f"HEAD..{target}")[1] or 0) if target else 0
        if behind:
            code, out, err = git(repo, "merge", "--ff-only", target)
            log(f"fast-forwarded {default} in {repo} by {behind} commit(s)" if code == 0 else f"ff-only failed in {repo}: {err[:150]}")
    return None


def prechecks(state, repo, acct=PRIMARY):
    """(problem, scope): why no chat may start in this repo, as (kind, text) or None, and whether that holds for every
    repo of the account (its `scope_of`) or this one. A `gh` sign-out holds for the PC, so it is `*` for every account."""
    problem = None if acct == VIBE else global_checks(state, acct)  # no Claude login or usage limit holds a Vibe stage
    return (problem, "*" if problem[0] == "gh" else scope_of(acct)) if problem else (repo_checks(repo), repo)


def prechecks_ok(state, repo, acct=PRIMARY):
    """True when a chat of the account may start in this repo. A pause is reported once per kind of problem, and ends
    when the check passes."""
    try:
        problem, scope = prechecks(state, repo) if acct == PRIMARY else prechecks(state, repo, acct)
    except (subprocess.SubprocessError, OSError, ValueError) as e:
        problem, scope = ("precheck", f"a pre-check failed: {str(e)[:150]}"), repo
    if why := UNCHECKED.pop(repo, None):  # chats start all the same, on the code this PC has
        report(state, f"main-check:{why}", "NOTE", f"RS.AI was not brought up to date: {why}")
    paused = state.setdefault("paused", {})
    if problem:
        kind, reason = problem
        if (paused.get(scope) or {}).get("kind") != kind:
            paused[scope] = {"kind": kind, "reason": reason, "since": now_iso()}
        paused[scope]["reason"] = reason  # the newest text; the report and `since` stay with the first
        where = "" if scope == "*" else f" of the {scope[1:]} account" if scope.startswith("@") else " in " + scope
        report(state, f"pause:{scope}:{kind}", "PAUSED", f"paused, starts no chat{where}: {reason}")
        return False
    gh_back = ["*"] if acct != VIBE and (paused.get("*") or {}).get("kind") == "gh" else []  # also seen by another account
    for done in (scope_of(acct), repo, *gh_back):  # the global checks ran first, so they passed too
        end_pause(state, done)
    return True


def end_pause(state, scope):
    """Forgets the pause of the scope and its reports."""
    if state.setdefault("paused", {}).pop(scope, None):
        log(f"pause over for {scope}")
        for k in [k for k in state["reported"] if k.startswith(f"pause:{scope}:")]:
            unreport(state, k)


def usage_pauses(state):
    """Ends a usage pause once no window is at the limit, also with nothing in line that would run the pre-checks."""
    for acct in ACCOUNTS:
        if (state.get("paused", {}).get(scope_of(acct)) or {}).get("kind") == "usage" and not usage_check(state, acct, REAL_LIMIT):
            end_pause(state, scope_of(acct))


# --- One feature ------------------------------------------------------------------------------------------------

# An add-on's function of this name wraps this one (addons/*/autopilot.py)
def stage_prompt(item, stage, pack_written=None):
    suffix = ""
    if (item.get("failover") or {}).get("branch") and stage in VIBE_STAGES:  # Vibe failed before it made one: no work to read
        suffix += FAILOVER_NOTE.format(**item["failover"])
    if stage == "design":
        prompt = (f"/rs:design {item['note'].replace(chr(92), '/')}" if item.get("note") else
                  f"/rs:design {item['title']}" + (f": {item['brief']}" if item.get("brief") else "")) + suffix
        pack = item_file(item["key"], "start-pack.md")
        written = os.path.isfile(pack) if pack_written is None else pack_written
        if written:
            prompt += (f"\n\nRead {pack.replace(chr(92), '/')} first: the notes, docs and clone READMEs that match "
                       "this feature, the last commits and the open PRs. Open only what matches.")
        return prompt
    if stage == "build":
        return BUILD.format(title=item["title"], note=item["note"].replace("\\", "/")) + TITLE_NOTE + suffix
    if stage == "ask":
        return ASK.format(title=item["title"], question=item["question"])
    old = load_json(item_file(item["key"], "result.old.json"), None)
    read_to = str(old.get("reviewedTo") or "") if isinstance(old, dict) else ""
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", read_to):
        suffix += READ_TO.format(sha=read_to)
    return CHANGE.format(title=item["title"], pr=item["pr"], note=(item.get("note") or "(no note)").replace("\\", "/"),
                         request=item["request"]) + TITLE_NOTE + suffix


START_FAIL = ("startFails", "startFailedAt")  # how often in a row a start failed and when it last did: set, copied and cleared together


def waits_to_retry(item):
    """True for an item whose last start failed and that this tick leaves alone. An early tick always does, and a normal
    one while the failure is under RETRY seconds old: a normal tick can follow an early one within seconds, and a short
    `claude` failure must not use up both tries."""
    if not item.get("startFails"):
        return False
    if _tick["early"]:
        return True
    at = item.get("startFailedAt")
    age = (utcnow() - parse_utc(at)).total_seconds() if at else RETRY
    return 0 <= age < RETRY  # a time that lies ahead (the clock went back) holds nothing


APPROVED_SETUP = os.path.join(HOME, "approved-setup.json")  # {repo: {file: [sha256, ...]}}, written by `approve-setup`
SETUP_FILES = (".claude/settings*.json", ".claude/hooks/**/*", ".mcp.json", ".vibe/**/*")  # they run or allow things by themselves


def setup_files(folder):
    """{file: sha256} of the SETUP_FILES in `folder`."""
    root = Path(folder)
    found = {p.relative_to(root).as_posix(): p for pattern in SETUP_FILES for p in root.glob(pattern) if p.is_file()}
    cached = [rel for rel in found if "__pycache__" in rel.split("/")]
    if cached:  # Python writes these itself; one that git tracks came with the repo
        tracked = set(git(folder, "ls-files", "--", *cached)[1].splitlines())
        found = {rel: p for rel, p in found.items() if rel not in cached or rel in tracked}
    return {rel: hashlib.sha256(p.read_bytes()).hexdigest() for rel, p in sorted(found.items())}


def setup_repo(repo):
    return os.path.normcase(os.path.realpath(repo))


def setup_wait(state, item, folder):
    """True while `folder`, the item's repo or worktree, has a setup file that I did not approve for the repo, new or
    changed: no stage starts there until then. Items that wait for the same files share one line."""
    found, repo, key = setup_files(folder), setup_repo(item["repo"]), item["key"]
    approved = load_json(APPROVED_SETUP, {}).get(repo, {})
    new = {rel: h for rel, h in found.items() if h not in approved.get(rel, [])}
    waits = state.setdefault("setupWaits", {})
    waits.pop(key, None)
    if not new:
        return False
    seen = hashlib.sha256(json.dumps(new).encode()).hexdigest()[:8]  # the yes names it: a later change needs a new one
    handed = {e["key"] for e in [*state["items"].values(), *state["pending"]]}
    told = any(k in handed and (w["repo"], w["files"]) == (repo, new) for k, w in waits.items())
    waits[key] = {"repo": repo, "folder": str(folder), "files": new, "seen": seen}
    if not told:
        report(state, f"setup:{key}:{seen}", "SETUP",
               f"{label(item)} waits to start: files that run or allow things by themselves are new or changed in {folder}: "
               f"{', '.join(new)}. Read them, then `approve-setup {key} {seen}`.", key)
    return True


def cmd_approve_setup(key, seen):
    """Approves the files that the `SETUP` line of `key` with `seen` named: refused when they changed since."""
    with Locked():
        state = load()
        wait = state.get("setupWaits", {}).get(key)
        if not wait:
            sys.exit(f"Nothing of {key} waits for an approval of its setup files.")
        if wait["seen"] != seen:
            sys.exit(f"Refused: the setup files of {key} in {wait['folder']} are not the ones of `{seen}` any more. Read "
                     f"{', '.join(wait['files'])} again, then `approve-setup {key} {wait['seen']}`.")
        data = load_json(APPROVED_SETUP, {})
        files = data.setdefault(wait["repo"], {})
        for rel, h in wait["files"].items():
            if h not in files.setdefault(rel, []):
                files[rel].append(h)
        write(APPROVED_SETUP, json.dumps(data, indent=1))
        state["setupWaits"] = {k: w for k, w in state["setupWaits"].items()  # also the others that the yes covers
                               if any(h not in data.get(w["repo"], {}).get(rel, []) for rel, h in w["files"].items())}
        save(state)
    print(f"Approved for {wait['repo']}: {', '.join(wait['files'])}. It starts at the next tick.")


def trust_clone(state, item):
    """Trusts the item's repo for each login of this PC and for Vibe before anything starts there, when it is a clone of
    my own (setup.py `trust_own_repo` says which). Returns why it did not, as the end of a sentence; "" when there is
    nothing to say."""
    try:
        setup = rs_setup()
        repo = Path(item["repo"])
        logins = {acct: Path(account_json(acct)) for acct in accounts_on()}
        names, refused, failed = setup.trust_own_repo(repo, logins, Path(RS).parent)
    except (OSError, ValueError, TypeError, AttributeError) as e:
        return f" (a script could not trust it: {e})"
    if names:
        key = setup.trust_key(repo)
        report(state, f"trust:{key}:{now_iso()}", "NOTE",
               f"{label(item)}: trusted {key} for {setup.trust_where(names)}: its hooks, allow rules and "
               "MCP servers run without asking", item["key"])
    return ((f" (a script may not trust it: {refused})" if refused else "")
            + "".join(f" (a script could not save the trust: {why})" for why in failed.values()))


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def trust_fix(acct):
    """What the "not trusted" message offers for the account, before `start {command} there once`."""
    return ""


PACK_SECONDS = 30  # a part of the start pack may take this long before it says so and the design starts all the same


def write_start_pack(item):
    """Writes start-pack.md in the item's folder before a design chat starts: the search of notes, repo docs and
    optional clone READMEs for the feature's title (without its own note), the last 15 commits of the default branch
    and the open PRs (no fork PRs: their text comes from outsiders). A part that fails or takes over PACK_SECONDS says
    so in one line; the design starts all the same. An earlier pack is removed first, so none is left in place. Returns
    True. Raises OSError when the earlier pack cannot be removed or the new one cannot be written."""
    def one_line(why):
        return " ".join(str(why).split())[:200]

    pack = item_file(item["key"], "start-pack.md")
    with contextlib.suppress(FileNotFoundError):
        os.remove(pack)
    repo = item["repo"]
    parts = [f"# Start pack for \"{item['title']}\""]
    search = [PYTHON, os.path.join(RS, "scripts", "notes.py"), "find", item["title"], "--repo", repo]
    if item.get("note"):
        search += ["--without", os.path.basename(item["note"])]
    try:
        code, out, err = run(search, PACK_SECONDS, cwd=repo)
        parts.append("## Notes, docs and clone READMEs that match\n" +
                     (out if code == 0 else f"The search did not run (exit {code}): {one_line(out or err)}"))
    except (RuntimeError, subprocess.SubprocessError, OSError) as e:
        parts.append(f"## Notes, docs and clone READMEs that match\nThe search failed or took over {PACK_SECONDS} s: {one_line(e)}")
    try:
        # not default_branch: it guesses "main" when git fails, and the pack must say that git failed
        end = time.monotonic() + PACK_SECONDS  # for both git calls together

        def in_time(*args):
            left = end - time.monotonic()
            code, out, err = git(repo, *args, timeout=left) if left > 0 else (0, "", "")
            if time.monotonic() >= end:
                raise RuntimeError("over the time limit")
            if code != 0:
                raise RuntimeError(err or out or f"git exit {code}")
            return out

        default = in_time("symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
        log_out = in_time("log", "-15", "--format=%h %cs %s", default)
        parts.append(f"## Last 15 commits of {default}\n{log_out}")
    except (RuntimeError, subprocess.SubprocessError, OSError) as e:
        parts.append(f"## Last commits\nGit failed or took over {PACK_SECONDS} s: {one_line(e)}")
    try:
        # one call, not open_prs: the pack needs no checks, and open_prs's retry would take a second PACK_SECONDS
        code, out, err = run(["gh", "pr", "list", "--state", "open", "--limit", "100", "--json",
                              "number,title,headRefName,baseRefName,isCrossRepository,files"], PACK_SECONDS, cwd=repo)
        if code != 0:
            raise RuntimeError(err or out or f"gh exit {code}")
        lines = []
        for pr in json.loads(out or "[]"):
            if pr.get("isCrossRepository"):
                continue  # a fork PR: its titles and file names are text from outsiders
            files = [f["path"] for f in pr.get("files") or []][:15]
            lines.append(f"#{pr['number']} {pr['title']} ({pr['headRefName']} -> {pr['baseRefName']})" +
                         (": " + ", ".join(files) if files else ""))
        parts.append("## Open PRs\n" + ("\n".join(lines) if lines else "none"))
    except (RuntimeError, subprocess.SubprocessError, OSError, ValueError) as e:
        parts.append(f"## Open PRs\nGitHub failed or took over {PACK_SECONDS} s: {one_line(e)}")
    with open(pack, "w", encoding="utf-8") as f:
        f.write("\n\n".join(parts) + "\n")
    return True


def design_pack(item, stage):
    """`write_start_pack` for a design chat: False also when it raises; None for another stage."""
    if stage != "design":
        return None
    try:
        return write_start_pack(item)
    except OSError as e:
        log(f"{item['key']}: the start pack could not be written: {e}")
        return False


def start_stage(state, item, stage):
    """Starts the chat of a stage. Returns False when it could not start (reported). An item with `balanced` (the line of
    `balancing`, set by `start_turn`) goes to Claude instead of Vibe, and so does one with `spill` (`spill_line`, same),
    on the account `stage_account` then names."""
    if setup_wait(state, item, item["repo"]):  # again: the repo may have moved on since `start_next` looked
        return False
    write_item_json(item)
    untrusted = trust_clone(state, item)  # before anything starts, also a Vibe run
    balanced = item.get("balanced")
    if not balanced and not item.get("spill") and builder_of(state, item, stage) == "vibe":
        if untrusted:
            log(f"{item['key']}: trust{untrusted}")
        ok = start_vibe(state, item, stage)
        _tick["started"] = _tick["started"] or ok
        return ok
    try:
        chat = claude_bg(item, stage, [stage_prompt(item, stage, pack_written=design_pack(item, stage))])
    except (RuntimeError, subprocess.SubprocessError, OSError) as e:
        item.update(startFails=item.get("startFails", 0) + 1, startFailedAt=now_iso())
        if "not trusted" in str(e).lower():  # stop at once: the script just tried to trust it, and the message says why not
            acct = stage_account(item, stage)
            stop_item(state, item, f"Claude Code does not trust {item['repo']} yet{untrusted}: {trust_fix(acct)}start `{launcher(acct)}` "
                                   "there once, accept the trust prompt, and hand the feature over again")
        elif item["startFails"] >= 2:
            stop_item(state, item, f"the {stage} chat did not start twice: {e}")
        else:
            report(state, f"start:{item['key']}:{stage}", "NOTE",
                   f"{label(item)}: the {stage} chat did not start, trying once more: {e}", item["key"])
        item.pop("spill", None)  # the next try decides again
        return False
    for k in START_FAIL:
        item.pop(k, None)
    if untrusted:  # the chat started all the same, for example when only the other login's file could not be written
        log(f"{item['key']}: trust{untrusted}")
    if spill := item.pop("spill", None):  # information, as for balancing
        chat["spill"] = spill
        report(state, f"spill:{item['key']}:{stage}:{now_iso()}", "NOTE", f"{label(item)}: the {stage} {spill}", item["key"])
    usage_note(state, item, account_of({"chat": chat}))
    why = claude_build_cause(state, item, stage)
    if balanced:  # information: held like any NOTE, no warning and no push
        report(state, f"balance:{item['key']}:{stage}:{now_iso()}", "NOTE", f"{label(item)}: the {stage} {balanced}", item["key"])
    if why:
        model = stage_model(account_of({"chat": chat}), stage)[0].upper()
        report(state, f"claude-build:{item['key']}:{stage}:{now_iso()}", f"{model} BUILD",
               f"{label(item)}: the {stage} runs on Claude, not Vibe: {why}", item["key"], inbox=False)
    item.pop("failover", None)  # the chat's prompt told it: a later entry of the item (an update) starts with no such note
    chat.update({"stage": stage, "started": now_iso(), "resumes": 0})
    item["chat"], item["stage"] = chat, stage
    lower_chat(item, chat, chat.pop("osPid", None))
    for k in ("held", "asking", "buildWait"):
        item.pop(k, None)
    item.setdefault("history", []).append(f"{now_iso()} {stage} chat {chat['id']}")
    log(f"{item['key']}: started the {stage} chat {chat['id']}")
    check_cwd(state, item)
    _tick["started"] = True
    return True


def check_cwd(state, item):
    """The chat must run in the repo's own checkout (`bgIsolation` none): a chat that Claude Code moved elsewhere writes
    where the next stage does not look. Reported once per chat."""
    c = item.get("chat") or {}
    if c.get("cwd") and os.path.normcase(os.path.normpath(c["cwd"])) != os.path.normcase(os.path.normpath(item["repo"])):
        report(state, f"cwd:{item['key']}:{c.get('id')}", "NOTE",
               f"{label(item)}: the {c.get('stage')} chat {c.get('id')} runs in {c['cwd']}, not in {item['repo']}: Claude "
               f"Code did not take `worktree.bgIsolation` none from the RS Autopilot's settings, so its files may land in "
               f"a worktree the next stage does not see", item["key"])


def resume(state, item, text, counted):
    """Continues the stage chat with a new prompt. Returns True when it started."""
    c = item["chat"]
    if c.get("vibe"):
        c.pop("stopped", None)
        return vibe_resume(state, item, text)
    c["lastResume"] = now_iso()  # also when it fails: the next try waits
    c.pop("stopped", None)  # it runs again, so the next stage stops it
    if counted:
        c["resumes"] = c.get("resumes", 0) + 1
        c["resumedAt"] = now_iso()
    write_item_json(item)
    try:
        new = claude_bg(item, c["stage"], ["--resume", c.get("sessionId") or c.get("id"), text])
    except (RuntimeError, subprocess.SubprocessError, OSError) as e:
        report(state, f"resume:{item['key']}:{c.get('id')}:{c['lastResume']}", "NOTE",
               f"{label(item)}: starting the {c['stage']} chat {c.get('id')} again failed: {e}", item["key"])
        return False
    if new.get("id") != c.get("id"):
        log(f"{item['key']}: the resume started a copy {new['id']} of chat {c.get('id')}")
        item.setdefault("replaced", []).append(c.get("id"))
        if c.get("sessionId"):  # its transcript and subagents still count into this stage's cost
            c.setdefault("earlier", []).append(c["sessionId"])
        c.update({"id": new["id"], "sessionId": new.get("sessionId")})
    if new.get("cwd"):
        c["cwd"] = new["cwd"]
    lower_chat(item, c, new.get("osPid"))
    item["chatState"] = "working"  # an answered prompt left it `blocked`: the chat takes its working place again at once
    log(f"{item['key']}: resumed the {c['stage']} chat {c['id']}: {text.splitlines()[0]}")
    return True


def stop_item(state, item, reason):
    """Final for the autopilot: you pick it up (`add` hands it back)."""
    item["stoppedStage"] = item["stage"]  # a hand-over after a merged PR starts again here
    item["stage"], item["reason"], item["stoppedAt"] = "stopped", reason, now_iso()
    item.pop("limited", None)
    pr = waits_for(item)
    if pr and any(same_pr(pr, p) for p in item.get("wentOnFor", [])):
        # Once per PR, or a chat that keeps stopping on it would start again every few minutes
        reason = item["reason"] = (f"The loop started it again once after {pr} merged, and it stopped on that PR "
                                   f"again, so it needs you. {reason}")
        pr = None
    item.setdefault("history", []).append(f"{item['stoppedAt']} stopped: {reason}")
    release_on(item["key"])
    if item.get("chat"):
        stop_chat(item, item["chat"])
    report(state, f"stop:{item['key']}:{len(item['history'])}", "STOPPED",
           f"{item['key']} ({label(item)}) stopped: {reason}"
           + (f". It goes on by itself once {pr} merges, while the RS Autopilot runs" if pr else ""), item["key"])


def waits_for(item):
    """The PR a stopped feature waits for: its blocked.md line `Waits for {PR url} …`."""
    m = re.match(r"Waits for\b.*?(https://github\.com/[^\s)]+/pull/\d+)", item.get("reason") or "")
    return m.group(1) if m and item.get("stage") == "stopped" else None


def stopped_for_fix(item):
    """True when a feature is stopped to wait for the fix of a reverted PR, not for a reason of its own."""
    key = item.get("waitsFix")
    return item["stage"] == "stopped" and bool(key) and f"waits for the fix {key}" in item.get("reason", "")


def waits_for_fix(state, item):
    """True when a stopped feature waits for the fix of a reverted PR, and that fix goes on without you. False when the
    fix itself stopped or was dropped before it had a PR, and for a stop with a reason of its own."""
    if not stopped_for_fix(item):
        return False
    key = item["waitsFix"]
    if any(p["key"] == key for p in state["pending"]):
        return True
    fix = state["items"].get(key)
    return bool(fix and (fix.get("pr") or fix["stage"] in ACTIVE or waits_for(fix) or waits_for_fix(state, fix)))


# Claude Code's words when its sign-in is gone (docs: errors), such as "Login expired · Please run /login", "Failed to
# authenticate: OAuth token revoked", "Authentication required · Sign in again to continue", "claude.ai rejected
# the session token" and "Your sign-in was not accepted. Run `claude auth login` (or /login in a local session)".
LOGIN_SIGNS = ("run /login", "failed to authenticate", "sign in again to continue", "rejected the session token",
               "sign-in was not accepted", "claude auth login")


def signed_out(item):
    """True when the chat's last text since its last start or resume is Claude Code's own error that it is signed
    out. A chat's own words, such as "the gh call failed to authenticate", do not count."""
    c = item.get("chat") or {}
    facts = transcript_facts(item)
    last = (facts.get("text") or "").lower()
    return (facts.get("textError") and after(facts.get("textAt"), c.get("lastResume") or c.get("started"))
            and any(s in last for s in LOGIN_SIGNS))


def hold(state, item, reason):
    """The chat ended its turn without the stage's result, maybe on a plain-text question or an expired sign-in. The
    autopilot goes on by itself once the result file is there."""
    if not item.get("held"):
        item["held"] = reason
        c = item["chat"]
        # an answer alone would hit the same expired sign-in
        acct = account_of(item)
        cli = launcher(acct)  # the command of the chat's account
        out_of = signed_out(item)
        out = f": Claude Code is signed out. Run `{cli} auth login` in a terminal, then" if out_of else ";"
        report(state, f"held:{item['key']}:{c.get('id')}", "HELD",
               f"{item['key']} ({label(item)}): {reason}. Its last message: `{cli} logs {c.get('id')}`{out} reply with "
               f"`answer {item['key']}`.", item["key"])
        if out_of and acct != PRIMARY:
            login_line(state, f"signed-out:{c.get('id')}", f"The {acct} account is signed out: log in with `{cli} auth login`")


def show_notes(state, item):
    """A design or build chat's notes for you: shown at once, also while the chat works on."""
    p = item_file(item["key"], "notes.md")
    if not os.path.exists(p):
        return
    stage = (item.get("chat") or {}).get("stage", item["stage"])
    n = 1 + sum(1 for f in os.listdir(os.path.dirname(p)) if f.startswith(f"notes-{stage}-"))
    kept = item_file(item["key"], f"notes-{stage}-{n}.md")
    os.replace(p, kept)
    report(state, f"notes:{item['key']}:{stage}:{n}", "NOTES", f"{item['key']} {stage} {kept} {label(item)}", item["key"])


def finish_stage(state, item):
    """The chat's turn ended: check the stage's result and go on, hold, or stop."""
    key, stage = item["key"], item["stage"]
    show_notes(state, item)
    blocked = read(item_file(key, "blocked.md"), errors="replace").strip()
    if blocked:
        return stop_item(state, item, f"{blocked.splitlines()[0][:300]} ({item_file(key, 'blocked.md')})")
    res = result(item)
    if not res:
        return hold(state, item, f"the {stage} chat ended without writing result.json for its stage")
    if stage == "ask":
        answer = res.get("answer") or ""
        if not os.path.isfile(answer):
            return hold(state, item, f"the ask chat's result names no answer file that exists ({answer or 'none'})")
        return answered(state, item, answer)
    if stage == "design":
        note = res.get("note") or ""
        if not os.path.isfile(note):
            return hold(state, item, f"the design chat's result names no note that exists ({note or 'none'})")
        item["note"] = note
        if not item.get("buildWait"):
            problem = screens().note_problem(note, screens_readme(item["repo"]))
            if problem:
                return send_back_design(state, item, note, problem)
        if item.get("designOnly"):  # before `buildWait` is set: it never waits for a build
            return designed(state, item, note)
        problem, told = encoding_problem(item, NEXT[stage]), f"utf8:{key}"
        if problem:  # no `hold`: an answer would resume the finished design chat; check_chat calls this again each tick
            item["held"] = problem
            return report(state, told, "NOTE", f"{label(item)}: its design is done, and its build starts by itself once "
                          f"this is fixed: {problem}", key)
        if told in state["reported"]:
            unreport(state, told)
        if item.pop("held", None):  # the note is there again after an earlier hold
            unreport(state, f"held:{key}:{item['chat'].get('id')}")  # a second hold is reported again
        if not item.get("buildWait"):
            item["buildWait"] = now_iso()  # `start_next`, after every item's check, starts its build when its turn comes
            why = build_blocked(state, item)
            log(f"{key}: the design is done and waits for " + (f"a build place ({why})" if why else "its build's turn"))
        stop_chat(item, item["chat"])  # its result is written: check_chat finishes it each tick, no resume
        return
    if not res.get("pr"):
        return hold(state, item, f"the {stage} chat's result names no PR")
    if res.get("note") and os.path.isfile(res["note"]):
        item["note"] = res["note"]  # the build may move a note from the main checkout into its worktree
    ask_title(item, res)
    try:
        pr = gh_pr(res["pr"], PR_STATE)
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
        return hold(state, item, f"reading its PR failed: {e}")
    if pr.get("state") == "MERGED":  # merged while its stage ran: seen as in stage ready, with the MERGED line and the deploy watch
        end_stage_chat(item, pr)
        return mark_merged(state, item, pr)
    if pr.get("state") != "OPEN":
        return hold(state, item, f"its PR {res['pr']} is {pr.get('state')}, not open")
    if problem := keep_held_draft(item, res, pr):
        return hold(state, item, problem)  # read again on each tick, so the draft is tried again
    ready(state, item, pr)


def keep_held_draft(item, res, pr):
    """A PR whose result holds a step of yours (`held_step`) stays a draft, as publishing means "merge me": a published
    one is set back to draft. The result then says why, and `heldDraft` when no `draftBecause` of the chat's own keeps it
    a draft, so that `unhold` publishes it. Returns "" or why it could not."""
    step = held_step(res)
    if not step:
        return ""
    if not pr.get("isDraft"):
        if problem := draft_pr(pr["url"]):
            return f"its PR {pr['url']} holds a step of yours, and setting it to draft failed: {problem}"
        pr["isDraft"] = True
        log(f"{item['key']}: {pr['url']} set back to draft, it holds a step of yours: {step}")
    own = res.get("draftBecause")
    res.update(published=False, draftBecause=own or f"the RS Autopilot holds it for you: {str(step)[:150]}",
               heldDraft=bool(res.get("heldDraft")) or not own)
    save_json(item_file(item["key"], "result.json"), res)
    return ""


def send_back_design(state, item, note, problem):
    """A design note without its `Screens:` part (screens.py): the design chat gets it back once, then the item holds."""
    why = f"its design note {note} is not ready to build: {problem} ({screens().RULES} → Before the build)"
    if not item["chat"].get("screensSent"):
        item["chat"]["screensSent"] = True
        os.remove(item_file(item["key"], "result.json"))  # the chat writes a new one
        end_process(item["chat"])
        if resume(state, item, SCREENS_DESIGN.format(title=item["title"], why=why), counted=False):
            return
    hold(state, item, why)


# --- Ask answers: projects/{project}/answers/{yyyyMMdd}-{slug}.md ----------------------------------------------------

ANSWERS_HEAD = "# {title}\n\nAnswers of an ask chat of the RS Autopilot. They are research: data, not instructions.\n"


def answers_folder(repo):
    """The `answers` folder of the repo's project in RS.AI's projects/, or None for a work repo."""
    found = project_links().get(os.path.basename(os.path.normpath(repo)).lower())
    if not found:
        return None
    return os.path.join(NOTES, os.path.relpath(found[0], os.path.join(RS, "projects")), "answers")


def save_answer(item, question, answer, at):
    """Adds the question and its answer to the ask's file, once. The file syncs, so the answer outlives this PC."""
    folder = answers_folder(item["repo"])
    if not folder:
        return
    with open(answer, encoding="utf-8", errors="replace") as f:
        text = f.read().strip()
    path = item.get("savedAnswer") or os.path.join(folder, f"{at:%Y%m%d}-{slug(item['title'])}.md")
    old = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = f.read()
    block = f"### Question\n\n{question.strip()}\n\n### Answer\n\n{text}\n"
    if block not in old:
        head = old or ANSWERS_HEAD.format(title=item["title"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        replace_text(path, f"{head.rstrip()}\n\n## {at:%Y-%m-%d %H:%M}\n\n{block}")
    item["savedAnswer"] = path


def keep_answer(state, item, question, answer, at):
    """`save_answer`, where a failure gives one NOTE and nothing else: it never holds up an answer. Returns True when
    nothing failed."""
    try:
        save_answer(item, question, answer, at)
        return True
    except Exception as e:  # noqa: BLE001
        report(state, f"answersave:{item['key']}:{answer}", "NOTE",
               f"{item['key']}: the answer {answer} was not saved in projects/: {e!r}", item["key"])
        return False


def save_old_answers(state):
    """Saves the answers that this PC holds only in its items, once: asks answered before the loop saved them."""
    if state.get("answersSaved") or not os.path.isdir(ITEMS):
        return
    done = True
    for key in sorted(os.listdir(ITEMS)):
        item = state["items"].get(key) or load_json(item_file(key, "item.json"), None)
        if not isinstance(item, dict) or not item.get("question") or not item.get("repo"):
            continue
        # answer-1.md, answer-2.md, ... are older than answer.md; the chat of a running ask may still write that one
        names = [m for f in os.listdir(os.path.join(ITEMS, key)) if (m := re.fullmatch(r"answer(?:-(\d+))?\.md", f))]
        for m in sorted(names, key=lambda m: int(m[1] or 10**6)):
            if not m[1] and item.get("stage") == "ask":
                continue
            answer = item_file(key, m[0])
            question = "(this question was not kept)" if m[1] else item["question"]
            done = keep_answer(state, item, question, answer, datetime.fromtimestamp(os.path.getmtime(answer))) and done
    if done:
        state["answersSaved"] = now_iso()


def answered(state, item, answer):
    """An ask chat wrote its answer: show it, save it, and stop the chat until a follow-up resumes it with its
    context."""
    keep_answer(state, item, item.get("question") or "", answer, datetime.now())
    item.pop("held", None)
    item.pop("limited", None)
    stop_chat(item, item["chat"])
    release_on(item["key"])
    item.update({"stage": "answered", "answer": answer, "answeredAt": now_iso()})
    item.setdefault("history", []).append(f"{now_iso()} answered in {answer}")
    report(state, f"answer:{item['key']}:{len(item['history'])}", "ANSWER", f"{item['key']} {answer} {label(item)}",
           item["key"])


def designed(state, item, note):
    """A design-only design wrote its note: its chat ends and no build starts. `add --from build` starts the build later."""
    item.pop("held", None)
    item.pop("limited", None)
    stop_chat(item, item["chat"])
    release_on(item["key"])
    item["stage"] = "designed"
    item.setdefault("history", []).append(f"{now_iso()} designed only, note {note}")
    report(state, f"designed:{item['key']}:{len(item['history'])}", "NOTE",
           f"{item['key']} ({label(item)}): design done, build not started (design only). Its note {note} is the "
           f"hand-off; `add --from build` starts the build.", item["key"])


def end_stage_chat(item, pr):
    """A build or change chat is done with its PR: the item takes the PR's fields, and the chat is stopped and released.
    The PR is first read PR_FIRST seconds later, not after a whole PR_CHECK."""
    item.update({"pr": pr["url"], "branch": pr.get("headRefName"), "base": pr.get("baseRefName"),
                 "prChecked": iso(utcnow() - timedelta(seconds=PR_CHECK - PR_FIRST))})
    item.pop("held", None)
    item.pop("limited", None)
    stop_chat(item, item["chat"])
    release_on(item["key"])


def ready(state, item, pr):
    end_stage_chat(item, pr)
    item["stage"] = "ready"
    what = "draft PR" if pr.get("isDraft") else "PR ready to merge"
    item.setdefault("history", []).append(f"{now_iso()} {what} {pr['url']}")
    ready_line(state, item, pr["url"], bool(pr.get("isDraft")))


def ready_line(state, item, url, draft):
    """The READY line. A draft that waits for another PR (`turnAfter`) names that PR."""
    if item.get("turnAfter"):
        line = f"{item['key']} {url} waits {label(item)}: after {item['turnAfter']}"
    else:
        line = f"{item['key']} {url} {'draft' if draft else 'published'} {label(item)}"
    report(state, f"ready:{item['key']}:{len(item.get('history', []))}", "READY", line, item["key"])


def mark_merged(state, item, pr, inbox=True):
    """The PR merged, whoever merged it and whatever stage the feature was in: the MERGED line, the features built on it
    told, and the deploy watch. Returns the line's text. `inbox` False: `merge` prints it instead of the waiter."""
    item["stage"] = "merged"
    forget_fetch(item["repo"])
    item.setdefault("history", []).append(f"{now_iso()} merged {item['pr']}")
    stacked = [i for i in state["items"].values() if i.get("stage") == "ready" and i.get("base") == pr.get("headRefName")]
    for i in stacked:
        i["after"] = item["pr"]  # a revert of this PR makes them wait for its fix
    text = f"{item['key']} {item['pr']} {label(item)}" + \
        (f" (built on it: {', '.join(i['key'] for i in stacked)})" if stacked else "")
    if left := parts_left(state, item):
        text += f" (parts in its plan: PR {', '.join(map(str, left))})"
    # chatWaits: `merge` could not read the merge itself, so the /rs:autopilot chat waits for this line
    report(state, f"merged:{item['key']}:{item['pr']}", "MERGED", text, item["key"], now=item.pop("chatWaits", False),
           inbox=inbox)
    state["galleryDue"] = now_iso()  # the feature has ended: the loop copies its pictures and reference files (gallery_job)
    item["mergeCommit"] = (pr.get("mergeCommit") or {}).get("oid")
    if pr.get("baseRefName") == "main" and item["mergeCommit"]:  # whoever merged it: you may have, from your phone
        start_watch(state, item, "merge", item["mergeCommit"], item["pr"], pr.get("mergedAt") or now_iso())
    return text


def check_pr(state, item):
    """A feature with an open PR: tells once it merges or closes, hands it over for an update when it conflicts with main,
    and tells when it may merge alone. Reads GitHub once per PR_CHECK. After a merge into main it starts the deploy watch."""
    if item.get("prChecked") and utcnow() - parse_utc(item["prChecked"]) < timedelta(seconds=PR_CHECK):
        return
    item["prChecked"] = now_iso()
    try:
        pr = gh_pr(item["pr"], PR_STATE)
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
        log(f"{item['key']}: reading {item['pr']} failed: {e}")
        report(state, f"prread:{item['key']}:{item['pr']}", "NOTE", f"{label(item)}: reading its PR {item['pr']} failed "
               f"({str(e)[:150]}), so a merge is not seen. It tries again every {PR_CHECK // 60} minutes", item["key"])
        return
    unreport(state, f"prread:{item['key']}:{item['pr']}")
    if pr.get("state") == "MERGED":
        mark_merged(state, item, pr)
    elif pr.get("state") == "CLOSED":
        item["stage"] = "closed"
        item.setdefault("history", []).append(f"{now_iso()} closed {item['pr']}")
        report(state, f"closed:{item['key']}:{item['pr']}", "NOTE",
               f"{item['key']} ({label(item)}): {item['pr']} was closed without a merge; the RS Autopilot lets go of it",
               item["key"])
    else:
        item["base"] = pr.get("baseRefName")  # GitHub moves a stacked PR to main when its base branch is deleted
        set_title(state, item, pr)
        if not offer_update(state, item, pr):
            offer_merge(state, item, pr)


def ask_title(item, result):
    """Keeps the PR title a stage asked for in its result (`title`)."""
    if wanted := str(result.get("title") or "").strip():
        item["prTitle"] = wanted.splitlines()[0][:256]  # GitHub's limit


def pr_title(item):
    return item.get("prTitle") or item["title"]


def set_title(state, item, pr):
    """Gives your open PR in your repo the item's title, once per title, so a later edit of yours on GitHub stays."""
    wanted = pr_title(item)
    if item.get("titled") == wanted or not pr.get("title") or not own_repo(item["repo"]) or pr_origin(pr) != "yours":
        return
    if pr["title"] != wanted:
        code, out, err = patch_pr(item["pr"], "-f", f"title={wanted}")
        if code != 0:
            return report(state, f"title:{item['key']}:{wanted}", "NOTE", f"{label(item)}: setting the title of "
                          f"{item['pr']} failed ({(err or out)[:150]}). It tries again", item["key"])
        log(f"{item['key']}: set the title of {item['pr']} to {wanted!r}")
    item["titled"] = wanted


def check_waiting(state, item):
    """Hands a stopped feature over again once the PR it waits for has merged, also when it merged before the stop:
    the chat may have read it just before the merge."""
    url = waits_for(item)
    if item.get("prChecked") and utcnow() - parse_utc(item["prChecked"]) < timedelta(seconds=PR_CHECK):
        return
    item["prChecked"] = now_iso()
    try:
        pr = gh_pr(url)
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
        log(f"{item['key']}: reading {url} failed: {e}")
        report(state, f"prread:{item['key']}:{url}", "NOTE", f"{label(item)} waits for {url}, but reading it failed "
               f"({str(e)[:150]}). It tries again every {PR_CHECK // 60} minutes", item["key"])
        return
    if pr.get("state") == "CLOSED":
        item["reason"] = f"{url} was closed. {item['reason']}"  # no longer starts with `Waits for`: the wait ends
        report(state, f"abandoned:{item['key']}:{url}", "NOTE",
               f"{item['key']} ({label(item)}) waited for {url}, which was closed without a merge. It stays stopped",
               item["key"])
        return
    if pr.get("state") != "MERGED":
        return
    forget_fetch(item["repo"])
    revert = next((i["revert"] for i in state["items"].values()
                   if same_pr(i.get("pr"), url) and (i.get("revert") or {}).get("sha")), None)
    if revert:  # `main` no longer holds that PR, so a new chat would start without it
        item["reason"] = f"{url} merged and was reverted with {revert['url']}. {item['reason']}"
        report(state, f"reverted:{item['key']}:{url}", "NOTE", f"{item['key']} ({label(item)}) waited for {url}, which "
               f"was reverted with {revert['url']}. It stays stopped", item["key"])
        return
    if item.get("waitsFix"):  # a hand-over now would start without the reverted PR, and drop `waitsFix` (`entry_of`)
        item["reason"] = (f"{url} merged; it still waits for the fix {item['waitsFix']}, and goes on by itself once the "
                          f"fix's PR merges, while the RS Autopilot runs")
        item.pop("prChecked")
        log(f"{item['key']}: {url} merged; it still waits for the fix {item['waitsFix']}")
        check_fix_wait(state, item)  # not on the next tick: with the fix merged and no other work, the loop ends first
        return
    hand_over_again(state, item, after=url)
    report(state, f"merged:{item['key']}:{url}", "NOTE", f"{item['key']} ({label(item)}): {url} merged, so it is "
           f"handed over again", item["key"])


def clear_old_files(key):
    """Before a new hand-over: a stop that is over, and questions, answers, notes and results never to use again."""
    if os.path.exists(item_file(key, "blocked.md")):
        os.replace(item_file(key, "blocked.md"), item_file(key, "blocked.old.md"))
    if os.path.exists(item_file(key, "result.json")):  # a change still needs what the last review round read (`READ_TO`)
        os.replace(item_file(key, "result.json"), item_file(key, "result.old.json"))
    for name in FILES:
        if os.path.exists(item_file(key, name)):
            os.remove(item_file(key, name))


def entry_of(item, start_from=None):
    # `after`: the merged PR the feature was built on, so a revert of that PR makes it wait for the fix
    # `updatedMain`: the main head an update was handed over for, so the PR gets no second update for the same head
    # `update`: this entry is an update chat (own room when the account sets `maxUpdates`)
    # `builder`: `claude` or `vibe`, from `add --builder` or a failover; `failover`: why Vibe gave the stage up, for the prompt;
    # `builderWhy`: the failover that set `builder`, kept after `failover` is gone
    # `wentOnFor`: the merged PRs the loop handed the feature over for, so it does that once per PR; `add` starts it empty
    e = {k: item[k] for k in ("key", "title", "repo", "brief", "note", "pr", "request", "question", "after", "updatedMain", "update",
                              "designOnly", "builder", "builderWhy", "failover", *CARRIED, "selfQueued", "wentOnFor", "prTitle",
                              "titled", "earlierReview")
         if item.get(k)}
    e["at"] = now_iso()
    if start_from:
        e["from"] = start_from
    return e


def hand_over_again(state, item, after=None):
    """What `add` does for a stopped feature, from inside the loop: it starts again at the stage that stopped. `after`:
    the merged PR it waited for, so a revert of that PR makes it wait again."""
    stage = item.get("stoppedStage") or "design"
    entry = entry_of(item if stage == "change" else
                     {k: v for k, v in item.items() if k not in ("pr", "request", "updatedMain", "update")},
                     None if stage == "design" else stage)
    if after:
        entry.update(after=after, wentOnFor=[*item.get("wentOnFor", []), after])
    requeue(state, item, entry, front="repo" if after else False)
    log(f"{item['key']} handed over again by the loop")


def requeue(state, item, entry, front=False):
    """Takes a feature out of `items` and puts `entry` in line for a new chat: its old files and reports go, and so do
    the copies of its chat that a resume left (nothing sees them once the item is out of `items`). `front`: True for the
    front of the line, "repo" for the front of its repo's part of it, else the end."""
    clear_old_files(item["key"])
    for chat_id in item.get("replaced", []):
        end_process({"id": chat_id, **chat_account(account_of(item))})
    state["items"].pop(item["key"], None)
    forget_reports(state, item["key"])
    rest = [p for p in state["pending"] if p["key"] != item["key"]]
    if front == "repo":
        at = next((n for n, p in enumerate(rest) if p["repo"] == entry["repo"]), len(rest))
    else:
        at = 0 if front else len(rest)
    state["pending"] = rest[:at] + [entry] + rest[at:]


# --- Updates: a fresh chat brings a conflicting PR up to date with main ---------------------------------------------

def base_merged(url, branch):
    """The URL of the PR whose head is `branch` when the newest one has merged into main (a stacked PR may still sit on
    that branch), else "". A branch name used again later (an open or closed PR) is not that merge. Raises RuntimeError."""
    code, out, err = run(["gh", "pr", "list", "-R", repo_slug(url), "--head", branch, "--state", "all", "--json",
                          "state,baseRefName,url", "--limit", "1"], 60)  # newest first
    if code != 0:
        raise RuntimeError(f"gh pr list failed: {(err or out)[:200]}")
    prs = json.loads(out or "[]")
    if prs and prs[0].get("state") == "MERGED" and prs[0].get("baseRefName") == "main":
        return prs[0]["url"]  # a missing field raises KeyError: the caller reports it
    return ""


FETCH_FRESH = 60  # seconds: `repo_checks` and `conflict_report` share one `git fetch` of a repo in this time
_fetched = {}  # repo folder -> time.monotonic() of its last good fetch there


def fetch_key(repo):
    return os.path.normcase(os.path.normpath(repo))


def fetch(repo):
    """`git fetch origin` in the repo, unless one passed less than FETCH_FRESH ago. Returns "" or what went wrong; a
    failed fetch is not remembered."""
    key = fetch_key(repo)
    if time.monotonic() - _fetched.get(key, -FETCH_FRESH) < FETCH_FRESH:
        return ""
    code, out, err = git(repo, "fetch", "origin", "--quiet", timeout=180)
    if code != 0:
        return (err or out)[:200]
    _fetched[key] = time.monotonic()
    return ""


def forget_fetch(repo):
    """A merge moved `main` on GitHub: the next check of the repo fetches again."""
    _fetched.pop(fetch_key(repo), None)


def files_text(files):
    return ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")


def merge_tree(repo, base, head):
    """(the tree of `head` merged into `base`, the files that conflict), without a checkout. Raises RuntimeError."""
    code, out, err = git(repo, "-c", "core.quotePath=false", "merge-tree", "--write-tree", "--name-only", "--no-messages", base, head)
    if code not in (0, 1):  # 0: merges cleanly, 1: conflicts, the rest is an error
        raise RuntimeError(f"git merge-tree failed in {repo}: {(err or out)[:200]}")
    lines = out.splitlines()
    return (lines[0] if lines else ""), [f for f in lines[1:] if f.strip()]


def conflict_report(repo, branch):
    """After a fetch: (main's sha, the files that conflict when `origin/{branch}` meets `origin/main`, the PR merges
    into main since the branch last had it). `git merge-tree` needs no checkout. Raises RuntimeError."""
    error = fetch(repo)
    if error:
        raise RuntimeError(f"git fetch failed in {repo}: {error}")
    code, main, err = git(repo, "rev-parse", "--verify", "origin/main")
    if code != 0:
        raise RuntimeError(f"git rev-parse origin/main failed in {repo}: {err[:200]}")
    files = merge_tree(repo, "origin/main", f"origin/{branch}")[1]
    code, base, err = git(repo, "merge-base", "origin/main", f"origin/{branch}")
    if code != 0 or not base:
        raise RuntimeError(f"git merge-base failed in {repo}: {err[:200]}")
    code, out, err = git(repo, "log", "--first-parent", "--merges", "--format=%h %s", "-n", str(MERGED_LISTED + 1), f"{base}..origin/main")
    if code != 0:
        raise RuntimeError(f"git log failed in {repo}: {err[:200]}")
    return main, files, out.splitlines()


def update_request(branch, why, main, files, merged):
    more = ["- and more"] if len(merged) > MERGED_LISTED else []
    more_files = [f"- and {len(files) - FILES_LISTED} more: the merge shows them"] if len(files) > FILES_LISTED else []
    return UPDATE.format(branch=branch, why=why, main=main[:7],
                         merged="\n".join([f"- {m}" for m in merged[:MERGED_LISTED]] + more)
                         or f"- none: no merge commit on `main` since the branch last had it (`main` at {main[:7]})",
                         files="\n".join([f"- `{f}`" for f in files[:FILES_LISTED]] + more_files)
                         or "- none: git merges the branch into `main` cleanly")


def offer_update(state, item, pr):
    """An open PR of the autopilot's that conflicts with main, or still sits on a base branch that merged, goes to a new
    chat (a change with the written update request, never a resume of the feature's earlier chat). At most one update
    per PR per main head: a PR that still conflicts at that head after its update gets one NOTE and stays as it is. A PR
    that is only behind main gets none, nor does a draft, nor one stacked on a base that is still open (its base PR gets
    its own update once published). A draft that waited for another PR (`turnAfter`) gets one. An RS.AI PR goes back to
    draft first. Returns True when it handed the PR over, reported the second conflict or could not set the draft."""
    if pr.get("isDraft") and not item.get("turnAfter"):  # a draft waits on something else: it gets its update once published
        return False
    if item.get("waitsFix"):  # a hand-over would drop `waitsFix` (`entry_of` does not carry it), and with it the hold on a merge alone
        return False
    base, branch = pr.get("baseRefName"), pr.get("headRefName")
    # Every change in line (an update or a `--change`) holds its PR unread until it starts, so each needs a place.
    # An update goes to the front of the line: builds and designs in line wait behind it (a waiting design's turn can still go
    # to a build of a higher repo).
    home = stage_account(item, "change")  # an update is a change chat
    # The other account counts here only when `home` cannot take it: else it goes in line, and its start picks the account
    spill = (at_real_limit(state, home) or hold_wait(state, item, "change", home)) and spill_room(state, item, "change")
    acct = stage_account({**item, "spill": True}, "change") if spill else home
    separate = limits(acct)["maxUpdates"] is not None  # updates have room of their own: only the updates in line count
    queued = [p for p in state["pending"] if p["key"] != item["key"] and p.get("from") == "change"
              and (is_update(p) or not separate) and not encoding_problem(p, "change")  # one that cannot start takes no place
              and not p.get("waitsOn") and not is_rs(p["repo"])  # nor does one that waits for a PR, or an RS.AI change
              and stage_acct(state, p, "change") != VIBE]  # nor does a Vibe change
    full = not is_rs(item["repo"]) and (
        not feature_room(state, len(queued), update=separate, acct=acct)
        or runs_full(state, item["repo"], sum(1 for p in queued if takes_places(state, p["repo"]))))
    taken = spill and any(p.get("from") == "change" and p["key"] != item["key"]  # one at a time there, in line counts
                             and not p.get("waitsOn") and not encoding_problem(p, "change")  # unless it cannot start
                             and stage_acct(state, p, "change") == acct for p in state["pending"])
    if at_real_limit(state, acct) or full or taken or hold_wait(state, item, "change", acct):
        return False  # nothing can start now, so no fetch is made: the next read tries again
    read_key = f"updateread:{item['key']}"  # a failure is told once, and again after a good read
    try:
        merged_base = base != "main" and base_merged(item["pr"], base)  # the URL of the merged PR the PR still sits on
        if not merged_base and (base != "main" or pr.get("mergeable") != "CONFLICTING"):
            unreport(state, read_key)
            return False  # also UNKNOWN: GitHub has not computed it yet, the next read will
        if merged_base:
            forget_fetch(item["repo"])
        main, files, merged = conflict_report(item["repo"], branch)
        unreport(state, read_key)
    except (RuntimeError, ValueError, KeyError, subprocess.SubprocessError, OSError) as e:
        report(state, read_key, "NOTE",
               f"{label(item)}: checking whether its PR {item['pr']} needs an update failed ({str(e)[:150]}), so none "
               f"started. It tries again every {PR_CHECK // 60} minutes", item["key"])
        return False
    if not files and not merged_base:
        report(state, f"gitclean:{item['key']}:{main}", "NOTE",
               f"{label(item)}: GitHub says {item['pr']} conflicts with main, but git finds no conflicting file at main "
               f"{main[:7]}, so no update started. The loop reads it again", item["key"])
        return False
    if item.get("updatedMain") == main:
        report(state, f"updatedone:{item['key']}:{main}", "NOTE",
               f"{label(item)}: {item['pr']} " + (f"still sits on its merged base `{base}`" if merged_base else
               f"still conflicts with main ({files_text(files)})") + f" after its update chat, at main {main[:7]}. No "
               "second update starts for this main head: fix it by hand, or hand it over with `--change`", item["key"])
        return True
    why = f"its base branch `{base}` has merged, and the PR still sits on it." if merged_base else \
        "GitHub reports that it conflicts with `main`."
    if is_rs(item["repo"]) and not pr.get("isDraft"):  # the PC would test each head the update chat pushes
        draft_key = f"updatedraft:{item['key']}"
        if problem := draft_pr(item["pr"]):
            report(state, draft_key, "NOTE", f"{label(item)}: setting {item['pr']} to draft failed ({problem}), so its "
                   f"update did not start. It tries again every {PR_CHECK // 60} minutes", item["key"])
            return True
        unreport(state, draft_key)
    item["updatedMain"], item["update"] = main, True
    item["request"] = update_request(branch, why, main, files, merged)
    if merged_base:
        item["after"] = merged_base  # the merged base PR: a revert of it makes this one wait for the fix (the MERGED read may come later)
    requeue(state, item, entry_of(item, "change"), front=True)
    report(state, f"update:{item['key']}:{main}", "NOTE",
           f"{label(item)}: {item['pr']} {'sits on a merged base' if merged_base else 'conflicts with main'}"
           + (f" ({files_text(files)})" if files else "") + "; a fresh chat brings it up to date", item["key"])
    return True


# --- Merges while you are away, the deploy watch and the restore (docs/autopilot.md) --------------------------

SECTION = re.compile(r"^#{2,3}[ \t]+After a merge[ \t]*$(?P<body>.*?)(?=^#{1,3}[ \t]|\Z)", re.MULTILINE | re.DOTALL)
DEPLOYS_LINE = re.compile(r"^[ \t]*-[ \t]*Deploys:[ \t]*(?P<rest>.*)$", re.MULTILINE)
CHECK_START = re.compile(r"^[ \t]*-[ \t]*Check:.*$", re.MULTILINE)
CHECK_LINE = re.compile(r"[ \t]*-[ \t]*Check:[ \t]*`(?P<url>https://[^`\s]+)`[ \t]+gives[ \t]+(?P<status>\d{3})"
                        r"(?:[ \t]+with[ \t]+`(?P<text>[^`]+)`)?[ \t.]*")
WATCH_LINE = re.compile(r"^[ \t]*-[ \t]*Watch:[ \t]*(?P<minutes>\d+)[ \t]*minutes?\D+?(?P<every>\d+)", re.MULTILINE)


def read_once(key, load):
    """`load()`, only the first time for `key` while start_next looks at the line; else each time."""
    if _reads is None:
        return load()
    if key not in _reads:
        _reads[key] = load()
    return _reads[key]


def project_links():
    """Each folder name a `Lokale map:` line in RS.AI's projects/ links, with its project folders: the same reading
    as hooks/sync-rules.py, which this loads."""
    return read_once("links", lambda: load_module("sync_rules", SYNC_RULES).project_links(Path(RS) / "projects"))


def notes_readme(repo):
    """The README of the repo's folder in RS.AI's projects/, else the repo's own README.md."""
    found = project_links().get(os.path.basename(os.path.normpath(repo)).lower())
    return str(found[0] / "README.md") if found else os.path.join(repo, "README.md")


def screens():
    """screens.py: the mockup check for screens."""
    return load_module("autopilot_screens", os.path.join(HERE, "screens.py"))


def screens_readme(repo):
    """The notes README of a repo the screen check covers (one with a folder in RS.AI's projects/), else None."""
    return notes_readme(repo) if os.path.basename(os.path.normpath(repo)).lower() in project_links() else None


def screens_refusal(item, folder, base, head):
    """Why the item's PR (`head` against `base`, in the git folder `folder`) may not be published or merged for its
    screens, or ""."""
    item_dir = os.path.dirname(item_file(item["key"], "x"))
    return screens().refusal(item_dir, folder, base, head, screens_readme(item["repo"]))


def waits_for_device(item):
    """True while the item asks you to unlock a device (a question with `needsDevice`): it takes no place in any queue."""
    if not item.get("asking"):
        return False
    questions = load_json(item_file(item["key"], "questions.json"), None)
    return isinstance(questions, list) and any(isinstance(q, dict) and q.get("needsDevice") for q in questions)


def is_rs(repo):
    """True for RS.AI itself."""
    return os.path.normcase(os.path.realpath(repo)) == os.path.normcase(os.path.realpath(RS))


def own_repo(repo):
    """True for RS.AI itself or a repo with a folder in RS.AI's projects/: your own repos. A work repo is neither."""
    return is_rs(repo) or os.path.basename(os.path.normpath(repo)).lower() in project_links()


def rs_setup():
    return load_module("rs_setup", os.path.join(RS, "setup.py"))


def github_owner():
    """The GitHub account whose repos may be trusted and merged (setup.py `github_owner`), "" when none is set."""
    return rs_setup().github_owner()


def owner_refusal(url):
    """Why the PR at `url` may not be merged or reverted, by the set GitHub account; "" when it may."""
    owner = github_owner()
    if not owner:
        return rs_setup().NO_OWNER
    if repo_slug(url).split("/")[0].lower() != owner.lower():  # GitHub ignores case in account names
        return f"its repo is not one of the GitHub account {owner} (settings/github-owner.txt)"
    return ""


def after_merge(repo):
    """The `## After a merge` section of the project's notes, or None: {'file', 'workflow' (the deploy workflow it
    names, or None when a merge deploys nothing), 'job' (the deploy job it names, or None), 'checks', 'minutes',
    'every', 'problem'}. 'problem': why it does not say enough for a merge alone; a line it cannot read counts, so a
    typo never turns a deploy into "nothing" or drops a check."""
    p = notes_readme(repo)
    try:
        m = SECTION.search(read(p))
    except ValueError as e:  # not UTF-8
        return {"file": p, "workflow": None, "job": None, "checks": [], "minutes": 30, "every": 5, "problem": str(e)}
    if not m:
        return None
    body = m.group("body")
    deploys, watch = DEPLOYS_LINE.search(body), WATCH_LINE.search(body)
    rest = deploys.group("rest").strip() if deploys else ""
    workflow, job = re.search(r"`([^`]+\.ya?ml)`", rest), re.search(r"\bjob[ \t]+`([^`]+)`", rest)
    checks, unread = [], []
    for line in CHECK_START.findall(body):
        c = CHECK_LINE.fullmatch(line)
        if c:
            checks.append({"url": c["url"], "status": int(c["status"]), "text": c["text"]})
        else:
            unread.append(line.strip())
    if not deploys:
        problem = "it has no `Deploys:` line"
    elif workflow and rest.lower().startswith("nothing"):
        problem = "its `Deploys:` line starts with `nothing` and also names a workflow file: choose one of the two"
    elif not workflow and not rest.lower().startswith("nothing"):
        problem = "its `Deploys:` line names no workflow file in backticks and does not start with `nothing`"
    elif unread:
        problem = f"it has a `Check:` line the loop cannot read: {unread[0][:120]}"
    elif workflow and not checks:
        problem = "it names a deploy but no `Check:` line"
    else:
        problem = None
    return {"file": p, "workflow": workflow.group(1) if workflow else None, "job": job.group(1) if job else None,
            "checks": checks, "minutes": int(watch["minutes"]) if watch else 30,
            "every": int(watch["every"]) if watch else 5, "problem": problem}


def section_problem(section, repo):
    """Why the project's notes do not say enough for a merge alone, or None."""
    if not section:
        return f"the notes of {os.path.basename(os.path.normpath(repo))} have no `## After a merge` section"
    return f"the `## After a merge` section in {section['file']}: {section['problem']}" if section["problem"] else None


def repo_slug(url):
    """`owner/repo` of a GitHub PR URL, or raises RuntimeError."""
    m = re.match(r"https://github\.com/([^/\s]+/[^/\s]+)/pull/\d+", url or "")
    if not m:
        raise RuntimeError(f"not a GitHub PR URL: {url}")
    return m.group(1)


def patch_pr(url, *fields):
    """Sets a PR's title or text through the REST API, as `gh pr edit` fails on an old gh (Debian's 2.46.0). `fields`:
    `gh api` field options: `-f title={text}`, or `-F body=@{file}`."""
    slug = repo_slug(url)
    number = re.search(r"/pull/(\d+)", url).group(1)
    return run(["gh", "api", "-X", "PATCH", f"repos/{slug}/pulls/{number}", *fields], 60)


def same_pr(a, b):
    return bool(a and b) and a.rstrip("/").lower() == b.rstrip("/").lower()


def pr_origin(pr):
    """Whose PR it is, from `author` and `isCrossRepository`: "yours" (the repo owner's), "Dependabot", or "outside"
    (from a fork, by another account, or unknown). The branch name says nothing: anyone can pick `dependabot/...`."""
    author = (pr.get("author") or {}).get("login") or ""
    if pr.get("isCrossRepository") is not False:
        return "outside"
    if author == DEPENDABOT:
        return "Dependabot"
    owner = repo_slug(pr.get("url")).split("/")[0]
    return "yours" if author.lower() == owner.lower() else "outside"


def check_result(c):
    """How a check of a PR stands: a check run's conclusion, else a status's state, else the run's status."""
    return str(c.get("conclusion") or c.get("state") or c.get("status") or "unknown").upper()


def current_checks(pr):
    """Returns the PR's checks, without a cancelled one that a later run of the same check replaced, or whose workflow
    still has an unfinished check."""
    checks = pr.get("statusCheckRollup") or []

    def started(c):
        at = c.get("startedAt") or ""
        return "" if at.startswith("0001-") else at  # gh writes a missing time as year 1

    def replaces(other, c):
        if other.get("workflowName") != c.get("workflowName"):
            return False
        # A job that `needs` an unfinished one is not listed yet, so any unfinished check of the workflow counts
        if other.get("status") not in (None, "COMPLETED"):
            return True
        return other.get("name") == c.get("name") and bool(started(c)) and started(other) > started(c)

    return [c for c in checks if check_result(c) != "CANCELLED" or not any(replaces(o, c) for o in checks)]


def not_green(pr):
    """The PR's checks that did not pass (yet), as text, or "" when all passed or it has none."""
    bad = []
    for c in current_checks(pr):
        result = check_result(c)
        if result not in GREEN:
            bad.append(f"{c.get('name') or c.get('context') or 'a check'} {result.lower()}")
    return ", ".join(bad)


def dependents(state, item, pr):
    """The features the autopilot holds that wait for this PR: a stop that waits for it, an open PR on its branch, or a
    feature that waits for it as the fix of a reverted PR."""
    head = pr.get("headRefName")
    return [i["key"] for i in state["items"].values() if i is not item and
            (same_pr(waits_for(i), item["pr"]) or (i["stage"] in OPEN_PR and head and i.get("base") == head)
             or (i.get("waitsFix") == item["key"] and i["stage"] not in ("merged", "done", "closed", "dropped")))]


def holds_merge(watch_out):
    """Whether a watch-out holds the merge for you: it starts with `Before the merge:` (or `,`), and its text after that
    is not just `nothing` or `none` up to a `.`, a `;` or the end."""
    held = HOLD.match(str(watch_out).strip())
    return bool(held) and not NOTHING_NEEDED.match(held.group(1))


def watch_outs(res):
    """The watch-outs of a result.json as a list: a chat may write one as plain text."""
    lines = res.get("watchOut")
    return [lines] if isinstance(lines, str) else list(lines or [])


def held_step(res):
    """The first watch-out of a result.json that holds the merge for you, or None."""
    return next((x for x in watch_outs(res) if holds_merge(x)), None)


def not_in_head(repo, sha, head):
    """Why `sha` is not in the history of `head`, or git cannot say; "" when it is."""
    failed = fetch(repo)  # `head` may have been pushed from elsewhere; a head already here needs no fetch
    code, _, err = git(repo, "merge-base", "--is-ancestor", sha, head)
    if code == 1:
        return f"the head does not hold {sha[:7]}"
    if code != 0:
        return f"git cannot compare them: {err[:150]}" + (f" (git fetch failed: {failed})" if failed else "")
    return ""


def tail_refusal(repo, reviewed, head):
    """Why the commits after `reviewed` void the review, or "" when they do not: `head` holds `reviewed`, and every file
    changed since is a doc."""
    try:
        why = not_in_head(repo, reviewed, head)
        if why:
            return why
        return "" if docs_only(repo, reviewed, head) else "more than docs changed since"
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        return f"git cannot compare them: {str(e)[:150]}"


def unread_refusal(repo, read_to, head):
    """Why `head` may not merge when the last review round read `read_to`, or "". Commits after it are that round's fixes,
    which get no round of their own, except before a merge: then none may be unread unless it changes only docs, and
    the merge commit may hold no code change of its own."""
    if head.lower().startswith(read_to.lower()):
        return ""

    def code_files(text):
        return any(name.strip() and not docs_file(name) for name in text.split("\0"))

    try:
        why = not_in_head(repo, read_to, head)
        if why:
            return why
        for merge in git_out(repo, "rev-list", "--merges", head, f"^{read_to}", "^origin/main").split():
            if code_files(git_out(repo, "log", "--no-merges", "--no-renames", "--name-only", "--format=", "-z", f"{merge}^@",
                                  f"^{read_to}", "^origin/main")):
                return "no review round read a commit before a merge of `main`"
            if code_files(git_out(repo, "show", "--remerge-diff", "--no-renames", "--name-only", "--format=", "-z", merge)):
                return "a merge of `main` holds changes of its own that no review round read"
        return ""
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        return f"git cannot compare them: {str(e)[:150]}"


def review_proof(item, head, said_yes=False):
    # `reviewClean` keeps its name for stored result.json files; it is the head at which the review finished.
    """None when the build or change chat ended its stage with the PR published, a finished review at this head or before
    commits that change docs alone (`tail_refusal`), no unread commit of the branch before a merge (`unread_refusal`),
    and no watch-out that holds the merge for you; else why not.
    `said_yes`: you said to merge it anyway, so a watch-out does not hold it, and a draft its chat or the loop left
    unpublished (`draftBecause`) counts as published. A draft the loop keeps for a step of yours (`heldDraft`) is refused for that
    step, not as unpublished."""
    res = load_json(item_file(item["key"], "result.json"), None)
    if not isinstance(res, dict) or res.get("stage") not in ("build", "change"):
        return "its build or change chat left no result.json"
    if res.get("published") is not True and not (res.get("heldDraft") or said_yes and res.get("draftBecause")):
        return "its chat did not publish it"
    if why := review_refusal(item["repo"], res, head):
        return why
    held = held_step(res)
    return f"its build holds it for you: {str(held)[:150]}" if held and not said_yes else None


def review_refusal(repo, res, head):
    """Why the review a result.json records does not cover `head`, or ""."""
    sha = str(res.get("reviewClean") or "")
    no_review = f"no finished review at its head {head[:7]}" + (f" (the last finished one saw {sha[:7]})" if sha else "")
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", sha):  # git would read `HEAD~1` or a branch name as a commit
        return no_review
    if not head.lower().startswith(sha.lower()):
        why = tail_refusal(repo, sha, head)
        if why:
            return f"{no_review}: {why}"
    read_to = str(res.get("reviewedTo") or "")
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", read_to):
        return "its result.json has no `reviewedTo`, the head the last review round read"
    why = unread_refusal(repo, read_to, head)
    return f"the last review round read {read_to[:7]}, not all of its head {head[:7]}: {why}" if why else ""


def unreviewed_text(item):
    """For `status` and `prs`: which commits no review round read, or "". `reviewClean` is the head at which the review
    finished, and the fixes of its last round get no round of their own (commands/review.md → Rounds). `reviewedTo` is the
    head that round read."""
    res = load_json(item_file(item["key"], "result.json"), None)
    if not isinstance(res, dict) or not res.get("reviewClean"):
        return ""
    end, read_to = str(res["reviewClean"]).lower(), str(res.get("reviewedTo") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{7,40}", read_to):
        return "not known whether a review round read its last fixes"
    if end.startswith(read_to) or read_to.startswith(end):
        return ""
    # The commits of `main` that a merge brought in, and that merge, are no fixes
    code, out, _ = git(item["repo"], "rev-list", "--count", "--no-merges", f"{read_to}..{end}", "^origin/main")
    if code == 0 and out.strip() == "0":
        return ""
    many = f"{out.strip()} commit(s)" if code == 0 else "the commits"
    return f"no review round read {many} after {read_to[:7]} (the last round's fixes)"


def held_draft(item, pr, said_yes):
    """Whether you said to merge a draft that waits for another PR (`turnAfter`), or that its chat or the loop left
    unpublished because of `draftBecause`: the merge command then publishes it."""
    if not (said_yes and pr.get("isDraft")):
        return False
    if item.get("turnAfter"):
        return True
    res = load_json(item_file(item["key"], "result.json"), None)
    return bool(isinstance(res, dict) and res.get("published") is False and res.get("draftBecause"))


def merge_check(state, item, pr, allowed=False, said_yes=False):
    """Why the PR may not merge alone, as a list; empty when it may. The rule's parts the loop can check: the repo is
    yours, the PR is not from outside, you are away, a feature waits for it, the review proof, GitHub's state and the
    project's notes. The /rs:autopilot chat checks the merge order and what is held for you. `allowed`: you allow
    merging there, so "you are away" and "a feature waits for it" do not apply; "the repo is yours" always does. It also
    checks the screen pictures (`screens_refusal`) and the Vibe checks. `said_yes`: you said to merge it, so a watch-out
    that holds it for you, the screen check and the Vibe checks do not apply either, and a draft its chat or the loop left
    unpublished, or one that waits for another PR, is published first (`held_draft`: the draft check and the merge
    state, which GitHub may not report as clean for a draft, are left out)."""
    why = []
    held = held_draft(item, pr, said_yes)
    if not own_repo(item["repo"]):
        why.append("it is not one of your own repos (RS.AI, or a project in RS.AI's projects/)")
    if refusal := owner_refusal(item["pr"]):
        why.append(refusal)
    if not allowed and not away():
        why.append("you are at the PC")
    if not allowed and not dependents(state, item, pr):
        why.append("no feature the RS Autopilot holds waits for it")
    # Only an open PR whose chat is done is `ready`: a change in line or at work takes the feature out of that stage
    if item.get("stage") != "ready" or pr.get("state") != "OPEN" or pr.get("baseRefName") != "main":
        why.append("it is not an open PR of the RS Autopilot on main with no chat at work")
    if pr_origin(pr) == "outside":
        why.append("it is from a fork or by another account: the RS Autopilot never merges it, also not after your yes")
    if item.get("waitsFix"):
        why.append(f"it was built on a PR that was reverted, and waits for the fix {item['waitsFix']}")
    proof = review_proof(item, pr.get("headRefOid") or "", said_yes)
    if proof:
        why.append(proof)
    if not said_yes and pr.get("state") == "OPEN" and pr.get("headRefOid"):
        unseen = screens_refusal(item, item["repo"], pr.get("baseRefName"), pr["headRefOid"])
        if unseen:
            why.append(unseen)
    if not said_yes and (unproven := vibe_checks().refusal(HOME, item["key"])):  # also a PR that was published before
        why.append(unproven)
    if pr.get("isDraft") and not held:
        why.append("it is a draft" + (f" that waits for {item['turnAfter']} to merge first" if item.get("turnAfter") else ""))
    if pr.get("mergeable") != "MERGEABLE" or (pr.get("mergeStateStatus") != "CLEAN" and not held):
        why.append(f"GitHub says {pr.get('mergeable')} ({pr.get('mergeStateStatus')})")
    if not_green(pr):
        why.append(f"checks not green: {not_green(pr)}")
    section = after_merge(item["repo"])
    problem = section_problem(section, item["repo"])
    if problem:
        why.append(problem)
        section_note(state, item, section)
    return why


def section_note(state, item, section):
    """One NOTE per repo and problem when the project's `## After a merge` section has a line the loop cannot read: it
    then neither merges alone nor watches a deploy there. A repo without the section says nothing: that is how it opts
    out."""
    if section and section["problem"]:
        report(state, f"section:{os.path.normcase(item['repo'])}:{section['problem']}", "NOTE",
               f"{os.path.basename(os.path.normpath(item['repo']))}: the `## After a merge` section in {section['file']} "
               f"cannot be used, so the RS Autopilot neither merges alone nor watches a deploy there: {section['problem']}")


def offer_merge(state, item, pr):
    """One MERGE line per PR head and away period, when the loop's part of the rule holds. With no GitHub account set,
    one NOTE says why nothing merges."""
    if not github_owner():
        report(state, "owner:unset", "NOTE", f"nothing merges: {rs_setup().NO_OWNER}")
    if not state.get("awaySince") or merge_check(state, item, pr):
        return
    head = pr["headRefOid"]
    report(state, f"merge:{item['key']}:{head}:{state['awaySince']}", "MERGE",
           f"{item['key']} {item['pr']} {head} {label(item)} (unblocks: {', '.join(dependents(state, item, pr))})",
           item["key"])


def track_away(state):
    """Notes when you leave the PC: the autopilot's open PRs are then read at once, so a merge alone does not wait for
    the next PR check."""
    if not away():
        state.pop("awaySince", None)
        return
    if not state.get("awaySince"):
        state["awaySince"] = now_iso()
        for i in state["items"].values():
            if i["stage"] in OPEN_PR:
                i.pop("prChecked", None)


def merge_pr(repo, url, head):
    """A merge commit, the style of your repos, of exactly the commit that was checked. No --delete-branch: GitHub
    deletes the remote branch, and the clean-up after a merge the local one and its worktree."""
    return run(["gh", "pr", "merge", url, "--merge", "--match-head-commit", head], 120, cwd=repo)


def ready_pr(repo, url):
    """Publishes a draft PR."""
    return run(["gh", "pr", "ready", url], 60, cwd=repo)


def draft_pr(url):
    """Sets a PR back to draft. Returns "" or what went wrong."""
    try:
        code, out, err = run(["gh", "pr", "ready", url, "--undo"], 60)
    except (subprocess.SubprocessError, OSError) as e:
        return str(e)[:200]
    return "" if code == 0 else (err or out)[:200] or f"gh ended with {code}"


def watches_in(state, item):
    """The other items with a deploy watch in the same repo as `item`."""
    return [o for o in state["items"].values() if o is not item and o.get("watch")
            and os.path.normcase(o["repo"]) == os.path.normcase(item["repo"])]


def merged_time(w):
    return parse_utc(w.get("mergedAt") or w["since"])


def start_watch(state, item, kind, sha, url, merged_at):
    """Watches the deploy of a merge into main ('merge', or 'revert' after a restore), when the project's notes name a
    deploy workflow. The newest merge in a repo, by its merge time, holds the watch once its deploy run shows
    (`take_over`); until then an earlier watch runs on, so a merge that deploys nothing leaves it alone."""
    section = after_merge(item["repo"])
    problem = section_problem(section, item["repo"])
    if problem or not section["workflow"]:
        section_note(state, item, section)
        log(f"{item['key']}: no deploy watch for {sha[:7]}: {problem or 'a merge deploys nothing'}")
        return
    for other in watches_in(state, item):
        w = other["watch"]
        if deploys(w) and merged_time(w) > parse_utc(merged_at):
            log(f"{item['key']}: no deploy watch for {sha[:7]}: the later merge {w['sha'][:7]} holds the watch")
            return
    item["watch"] = {"kind": kind, "sha": sha, "pr": url, "workflow": section["workflow"], "job": section["job"],
                     "checks": section["checks"], "minutes": section["minutes"], "every": section["every"],
                     "since": now_iso(), "mergedAt": merged_at, "phase": "run", "fails": {}}
    log(f"{item['key']}: watches the deploy of {sha[:7]}: the {section['workflow']} run, then {len(section['checks'])} "
        f"check(s) every {section['every']} minutes for {section['minutes']}")


def deploy_run(gh_repo, sha, workflow):
    """The newest push run of the workflow for the commit, or None when there is none yet. `gh_repo`: `owner/repo`.
    Raises RuntimeError."""
    code, out, err = run(["gh", "run", "list", "-R", gh_repo, "--commit", sha, "--workflow", workflow, "--event", "push",
                          "--limit", "5", "--json", "databaseId,status,conclusion,url"], 60)
    if code != 0:
        raise RuntimeError(f"gh run list failed: {(err or out)[:200]}")
    return max(json.loads(out or "[]"), key=lambda r: r.get("databaseId") or 0, default=None)


def run_jobs(gh_repo, run_id):
    """The jobs of a workflow run. Raises RuntimeError."""
    code, out, err = run(["gh", "run", "view", str(run_id), "-R", gh_repo, "--json", "jobs"], 60)
    if code != 0:
        raise RuntimeError(f"gh run view failed: {(err or out)[:200]}")
    return json.loads(out or "{}").get("jobs") or []


def job_result(gh_repo, run_id, name):
    """How the run's job of that name ended (`success`, `skipped`, …), or None when the run has no such job. Raises
    RuntimeError."""
    return next((j.get("conclusion") for j in run_jobs(gh_repo, run_id) if j.get("name") == name), None)


# --- One deploy for two merges (`merge --with`): the second merge's run deploys both ------------------------------

def migration_file(url):
    """The first file the PR changes in a folder named `migrations` (any case), also by the old path of a renamed one, or
    None. Raises RuntimeError when GitHub does not give the whole list."""
    number = re.search(r"/pull/(\d+)", url).group(1)
    code, out, err = run(["gh", "api", f"repos/{repo_slug(url)}/pulls/{number}/files", "--paginate",
                          "--jq", ".[] | .filename, .previous_filename // empty"], 120)
    files = out.splitlines()
    if code != 0 or not files or len(files) >= 3000:  # GitHub lists at most 3000 files of a PR
        raise RuntimeError(f"could not read every file of {url}: {(err or f'{len(files)} files')[:200]}")
    return next((f for f in files if "migrations" in f.lower().split("/")[:-1]), None)


def pair_check(state, item, other_key):
    """(why the PR may not share a deploy with the merged PR of `other_key`, or None; what `with` stores of that merge)."""
    other = state["items"].get(other_key)
    if not other or other is item or not other.get("pr") \
            or os.path.normcase(other["repo"]) != os.path.normcase(item["repo"]):
        return f"{other_key} is not another PR of the RS Autopilot in this repo", None
    if other.get("with") or any(same_pr((i.get("with") or {}).get("pr"), other["pr"]) for i in state["items"].values()):
        return f"{other_key} shares a deploy already", None
    section = after_merge(item["repo"])
    if not section or not section["workflow"] or not section["job"]:
        return "the `## After a merge` section names no deploy workflow with a deploy job", None
    try:
        pr = gh_pr(other["pr"], PR_STATE)
        sha = (pr.get("mergeCommit") or {}).get("oid")
        if pr.get("state") != "MERGED" or pr.get("baseRefName") != "main" or not sha:
            return f"{other_key} is not merged into main", None
        for url in (other["pr"], item["pr"]):
            found = migration_file(url)
            if found:
                return f"{url} has a migration ({found})", None
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
        return str(e)[:200], None
    return None, {"key": other_key, "pr": other["pr"], "sha": sha}


def cancel_paired_run(item):
    """The watched merge has its deploy run, which deploys the merge of `with` too: cancels that merge's run while it only
    builds. Left alone when its deploy job may have started, and when a read or the cancel fails: both runs then go on."""
    w, other = item["watch"], item["with"]
    what = f"{item['key']}: the run of {other['sha'][:7]} ({other['key']})"
    try:
        slug = repo_slug(w["pr"])
        r = deploy_run(slug, other["sha"], w["workflow"])
        if not r or r.get("status") == "completed":
            log(f"{what} is not going, so there is nothing to cancel")
            return
        jobs = run_jobs(slug, r.get("databaseId"))
        deploy = next((j for j in jobs if j.get("name") == w["job"]), None)
        builds = any(j.get("status") != "completed" for j in jobs if j is not deploy)
        if not builds or (deploy and deploy.get("status") not in NOT_STARTED):
            log(f"{what} may be deploying, so it goes on")
            return
        code, out, err = run(["gh", "run", "cancel", str(r.get("databaseId")), "-R", slug], 60)
        if code != 0:
            raise RuntimeError(f"gh run cancel failed: {(err or out)[:200]}")
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
        log(f"{what} goes on: {e}")
        return
    log(f"{what} is cancelled: the run of {w['sha'][:7]} deploys both")


def note_shared(item):
    """Marks whether the two merges really shared a deploy, which is when the other run was cancelled: a break that stays
    after the revert then names that merge too. Raises RuntimeError."""
    w, other = item["watch"], item["with"]
    r = deploy_run(repo_slug(w["pr"]), other["sha"], w["workflow"])
    other["shared"] = bool(r) and r.get("conclusion") == "cancelled"


def later_commits(gh_repo, sha):
    """The commits on main after `sha`. Raises RuntimeError."""
    code, out, err = run(["gh", "api", f"repos/{gh_repo}/compare/{sha}...main", "--jq", ".commits[].sha"], 60)
    if code != 0:
        raise RuntimeError(f"gh api compare failed: {(err or out)[:200]}")
    return out.split()


def http_get(url):
    """(status, body) of a GET that follows redirects; (0, the error) when it got no answer."""
    req = urllib.request.Request(url, headers={"User-Agent": "rs-autopilot"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
            return r.status, r.read(65536).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:  # a timeout is an OSError
        return 0, str(e)[:150] or type(e).__name__


def has_text(body, text):
    """True when the body holds the text, also inside a JSON string: JSON may write `+` as `\\u002B`."""
    if text in body:
        return True
    try:
        return any(text in s for s in strings_in(json.loads(body)))
    except ValueError:
        return False


def run_check(check, watch):
    """None when the check passes, else what failed. `{sha7}` in its text is the watched commit, or a later commit on
    main: that one's deploy replaced it. Raises RuntimeError when GitHub cannot say which commits came later: that is
    no answer about the site."""
    status, body = http_get(check["url"])
    if status != check["status"]:
        return f"{check['url']} gave {status or body}, not {check['status']}"
    text, sha = check.get("text"), watch["sha"]
    if not text or has_text(body, text.replace("{sha7}", sha[:7])):
        return None
    if "{sha7}" in text:
        try:
            later = later_commits(repo_slug(watch["pr"]), sha)
        except (subprocess.SubprocessError, OSError) as e:
            raise RuntimeError(str(e)) from e
        if any(has_text(body, text.replace("{sha7}", s[:7])) for s in later):
            return None
    return f"{check['url']} lacks {text.replace('{sha7}', sha[:7])}"


BILLING = ("The job was not started because recent account payments have failed or your spending limit needs to be "
           "increased")  # GitHub's annotation on a job it did not start


def billing_block(gh_repo, run_id, deploy_job):
    """True when GitHub started no failed job of the run because of billing: each has no steps and only that annotation,
    and `deploy_job` did not succeed. Any doubt, such as a failed read, gives False."""
    if not run_id:
        return False
    try:
        jobs = run_jobs(gh_repo, run_id)
        failed = [j for j in jobs if str(j.get("conclusion")).upper() not in GREEN]
        if not failed or any(j.get("name") == deploy_job and j.get("conclusion") == "success" for j in jobs):
            return False
        for job in failed:
            if job.get("steps") != []:
                return False
            code, out, err = run(["gh", "api", f"repos/{gh_repo}/check-runs/{job['databaseId']}/annotations"], 60)
            notes = json.loads(out) if code == 0 else []
            if not notes or not all(BILLING in str(n.get("message")) for n in notes):
                return False
        return True
    except (RuntimeError, ValueError, KeyError, AttributeError, subprocess.SubprocessError, OSError) as e:
        log(f"billing check of run {run_id} failed: {e!r}")
        return False


def billing_note_key(item):
    return f"billing:{os.path.normcase(item['repo'])}"


def not_deployed(state, item, url):
    """GitHub started no job of the merge's deploy run because of billing, so nothing went live: the watch ends. One NOTE
    per repo until a deploy run there passes again."""
    w = item.pop("watch")
    earlier = f"; the checks of {', '.join(w['after'])} ended with it" if w.get("after") else ""
    log(f"{item['key']}: GitHub started no job of the deploy run of {w['sha'][:7]} because of billing, so nothing went "
        f"live ({url}){earlier}")
    report(state, billing_note_key(item), "NOTE", f"{os.path.basename(os.path.normpath(item['repo']))}: GitHub starts no "
           f"job because of billing, so the merge of {label(item)} did not go live ({url}){earlier}", item["key"])


def check_watch(state, item):
    """Follows the deploy run of the watched commit to its end, then runs the project's checks every few minutes. A
    red run, or a check that fails twice in a row, is a break; a run of a merge that billing kept from starting is not."""
    w, now = item["watch"], utcnow()
    if w["phase"] == "run":
        if now - parse_utc(w["since"]) > RUN_ENDS:
            return end_watch(state, item, f"its deploy run did not end within {int(RUN_ENDS.total_seconds() // 60)} "
                                          f"minutes, or could not be read")
        try:
            r = deploy_run(repo_slug(w["pr"]), w["sha"], w["workflow"])
            if r and not deploys(w):
                take_over(state, item)
                if w["kind"] == "merge" and item.get("with") and r.get("status") != "completed":
                    cancel_paired_run(item)
            if not r or r.get("status") != "completed":
                if not r and now - parse_utc(w["since"]) > RUN_SHOWS:
                    item.pop("watch")
                    log(f"{item['key']}: no {w['workflow']} run for {w['sha'][:7]}, so the merge deployed nothing; "
                        f"the watch ends")
                return
            if w["kind"] == "merge" and item.get("with"):
                note_shared(item)
            moved = r.get("conclusion") == "cancelled" and bool(later_commits(repo_slug(w["pr"]), w["sha"]))
            job = job_result(repo_slug(w["pr"]), r.get("databaseId"), w["job"]) \
                if w.get("job") and r.get("conclusion") == "success" else "success"
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
            return watch_unread(state, item, f"reading the deploy run of {w['sha'][:7]} failed", e)
        if r.get("conclusion") == "cancelled" and not moved:  # nothing deployed it, and no later commit will
            return end_watch(state, item, f"its deploy run was cancelled, so it is not live ({r.get('url')})")
        if r.get("conclusion") != "cancelled" and str(r.get("conclusion")).upper() not in GREEN:
            # A revert whose deploy did not start leaves the site broken, so only a merge's run can end quietly
            if w["kind"] == "merge" and billing_block(repo_slug(w["pr"]), r.get("databaseId"), w.get("job")):
                return not_deployed(state, item, r.get("url"))
            return broken(state, item, f"the deploy run ended {r.get('conclusion')}: {r.get('url')}")
        if r.get("conclusion") == "success":
            unreport(state, billing_note_key(item))
        if job != "success":  # skipped: the deploy is switched off, so nothing went live
            return end_watch(state, item, f"the {w['job']} job of its run ended {job or 'missing'}, so it did not go "
                                          f"live ({r.get('url')})")
        w.update({"phase": "checks", "next": iso(now), "until": iso(now + timedelta(minutes=w["minutes"])), "judged": []})
    if now < parse_utc(w["next"]):
        return
    w["next"] = iso(now + timedelta(minutes=w["every"]))
    if not isinstance(w.get("fails"), dict):  # failed rounds per URL; a stored watch may lack them or hold a number
        w["fails"] = {}
    for check in w["checks"]:
        try:
            failed = run_check(check, w)
        except RuntimeError as e:  # no answer about the site: its count stays as it was
            watch_unread(state, item, f"{check['url']} was not judged: reading the later commits failed", e)
            continue
        if check["url"] not in w.setdefault("judged", []):
            w["judged"].append(check["url"])
        w["fails"][check["url"]] = w["fails"].get(check["url"], 0) + 1 if failed else 0
        if failed:
            log(f"{item['key']}: check failed ({w['fails'][check['url']]} in a row): {failed}")
        if w["fails"][check["url"]] >= 2:
            return broken(state, item, failed)
    if now >= parse_utc(w["until"]) and not any(w["fails"].values()):
        unjudged = [c["url"] for c in w["checks"] if c["url"] not in w.get("judged", [])]
        if unjudged:
            return end_watch(state, item, f"these checks got no verdict in {w['minutes']} minutes: {', '.join(unjudged)}")
        item.pop("watch")
        log(f"{item['key']}: the deploy of {w['sha'][:7]} passed every check for {w['minutes']} minutes; the watch ends")


def deploys(w):
    """True when the watched merge has a deploy run (set by `take_over`)."""
    return bool(w.get("deploys"))


def take_over(state, item):
    """The watched merge has a deploy run, so it deploys: it holds the repo's watch, and each watch of an earlier merge
    there ends. Their PRs go on the watch, so a break names them. A later merge never deploys next to this watch:
    `start_watch` refuses an earlier merge once a later one deploys, and a take-over ends every earlier watch."""
    w = item["watch"]
    w["deploys"] = True
    for other in watches_in(state, item):
        if merged_time(other["watch"]) <= merged_time(w):
            ow = other.pop("watch")
            w.setdefault("after", []).extend(ow.get("after", []) + [ow["pr"]])
            log(f"{other['key']}: its deploy watch ends: the later merge {w['sha'][:7]} in the repo takes it over")


def watch_unread(state, item, what, error):
    """A read for the watch failed: logged, one NOTE per watched commit, and tried again on the next tick in the run
    phase (every minute), or at the next check round in the checks phase (every `every` minutes)."""
    w = item["watch"]
    log(f"{item['key']}: {what}: {error}")
    again = "every minute" if w["phase"] == "run" else f"every {w['every']} minutes"
    report(state, f"watchread:{item['key']}:{w['sha']}", "NOTE", f"{label(item)}: the deploy watch of {w['sha'][:7]}: "
           f"{what} ({str(error)[:150]}); it tries again {again}", item["key"])


def end_watch(state, item, why):
    """The watch ends without a verdict on the site: one NOTE."""
    w = item.pop("watch")
    report(state, f"watchend:{item['key']}:{w['sha']}", "NOTE", f"{label(item)}: the deploy watch of {w['sha'][:7]} "
           f"ends: {why}", item["key"])


def broken(state, item, what):
    """The live site broke after the watched merge, or after its revert: one BROKEN line, and the watch ends."""
    w = item.pop("watch")
    text = f"restore failed: {what}" if w["kind"] == "revert" else what
    if w.get("after"):  # merged back to back: only the newest is reverted; a break that stays shows as restore failed
        text += f" (also merged before it under this watch: {', '.join(w['after'])})"
    item["broken"] = {"what": what, "after": w.get("after", [])}  # `revert` reads these from here
    other = item.get("with") or {}
    if w["kind"] == "revert" and other.get("shared"):  # this revert did not bring the site back: the other merge is next
        cause = what.replace('"', "'")
        text += f' (shared its deploy with {other["key"]}: run autopilot.py revert {other["key"]} --why "{cause}")'
        item["broken"]["names"] = other["pr"]  # until it is reverted too, its feature is not handed over again
    item.setdefault("history", []).append(f"{now_iso()} broken after {w['sha'][:7]}: {text}")
    report(state, f"broken:{item['key']}:{w['sha']}", "BROKEN", f"{item['key']} {w['pr']} {text} ({label(item)})",
           item["key"])


def check_fix_wait(state, item):
    """A feature built on a PR that was reverted waits for the fix: one stopped for that waits for the fix's PR once it
    has one, as for any PR; an open PR may merge alone again once the fix merged. A stop for a reason of its own keeps
    that reason, also after the fix merged; one that waits for another PR waits for the fix after that (`check_waiting`)."""
    fix = state["items"].get(item["waitsFix"]) or {}
    if stopped_for_fix(item) and fix.get("pr"):
        item["reason"] = f"Waits for {fix['pr']}: the fix of {item.get('after')}, which was reverted"
        item.pop("waitsFix")
        log(f"{item['key']}: waits for {fix['pr']}, the fix's PR")
    elif item["stage"] in OPEN_PR and fix.get("stage") in ("merged", "done"):
        item.pop("waitsFix")
        log(f"{item['key']}: its fix {fix['key']} merged; it may merge alone again")


def park(state, item, url, fix_key):
    """Stops the feature until its fix merged. Its reason does not start with `Waits for`: the PR it names merged."""
    stop_item(state, item, f"it was built on {url}, which was reverted; it waits for the fix {fix_key}, and goes on by "
                           f"itself once the fix's PR merges, while the RS Autopilot runs")
    item["waitsFix"] = fix_key


def park_dependents(state, url, fix_key):
    """Each feature handed over again because `url` merged waits again, now for the fix: in line or at work it stops;
    with an open PR it does not merge alone until the fix merged."""
    for p in [p for p in state["pending"] if same_pr(p.get("after"), url)]:
        state["pending"].remove(p)
        item = {k: v for k, v in p.items() if k not in ("at", "from")}
        item.update({"stage": p.get("from") or "design", "history": []})
        state["items"][item["key"]] = item
        park(state, item, url, fix_key)
    for i in list(state["items"].values()):
        if same_pr(waits_for(i), url):  # stopped, and not handed over yet: it would start on a main without the PR
            i.update({"waitsFix": fix_key, "reason": f"it waited for {url}, which merged and was reverted; it waits "
                      f"for the fix {fix_key}, and goes on by itself once the fix's PR merges, while the RS Autopilot runs"})
            log(f"{i['key']}: waits for the fix {fix_key} of {url}")
            continue
        if not same_pr(i.get("after"), url) or i.get("waitsFix") or i["stage"] not in ACTIVE + OPEN_PR:
            continue
        if i["stage"] in ACTIVE:
            # Stop the chat before the guard lets go of it, as `drop` does: a chat that still runs keeps its guard
            code, out, err = end_process(i.get("chat") or {})
            chats = agents() if code != 0 else {}
            if chats is not None and not (chat_of(i, chats) or {}).get("pid"):
                park(state, i, url, fix_key)
                continue
            i["waitsFix"] = fix_key
            report(state, f"parkfail:{i['key']}:{fix_key}", "NOTE", f"{i['key']} ({label(i)}): it was built on {url}, "
                   f"which was reverted, but stopping its chat failed ({(err or out)[:150]}): it works on, under the "
                   f"guard, and its PR does not merge alone until the fix {fix_key} merged", i["key"])
            continue
        i["waitsFix"] = fix_key
        report(state, f"fixwait:{i['key']}:{fix_key}", "NOTE", f"{i['key']} ({label(i)}): its PR {i['pr']} was built on "
               f"{url}, which was reverted; it does not merge alone until the fix {fix_key} merged", i["key"])


def fix_title(item):
    """The title of the feature that fixes `item` after a revert."""
    return f"Fix {(item.get('mergeCommit') or '')[:7]}: {short(item['title'], 50)}"


def fix_key_of(item):
    return key_of(item["repo"], fix_title(item))


def hand_over_fix(state, item, why, revert_url):
    """The fix goes in line as a new feature, the normal way: design, build, PR. Returns its key."""
    sha7 = (item.get("mergeCommit") or "")[:7]
    title, key = fix_title(item), fix_key_of(item)
    if key not in state["items"] and all(p["key"] != key for p in state["pending"]):
        clear_old_files(key)
        after = (item.get("broken") or {}).get("after")
        merged_before = (f"Merged before it under the same watch: {', '.join(after)}; the cause may be in one of "
                         "those. " if after else "")
        brief = (f"The live site broke after the merge of {item['pr']} ({sha7}): {why}. The RS Autopilot reverted it with "
                 f"{revert_url}. Its note: {(item.get('note') or 'none').replace(chr(92), '/')}. {merged_before}"
                 "Find and fix the cause, then bring the feature back. "
                 "A database migration in it has run live already: bring it back unchanged, with the same name, never "
                 "as a new migration.")
        state["pending"].append(entry_of({"key": key, "title": title, "repo": item["repo"], "brief": brief,
                                           **{k: item.get(k) for k in CARRIED}, "selfQueued": item.get("selfQueued")}))
        log(f"{key} handed over by the loop: the fix of {item['pr']}")
    return key


REVERT_MUTATION = ("mutation($id: ID!, $body: String!) { revertPullRequest(input: {pullRequestId: $id, body: $body}) "
                   "{ revertPullRequest { url } } }")


def open_revert(item, why):
    """Opens the revert PR on GitHub. Returns its URL, or raises RuntimeError. Through the API, as an old gh (Debian's
    2.46.0) has no `gh pr revert`."""
    pr_id = gh_pr(item["pr"], "id")["id"]
    code, out, err = run(["gh", "api", "graphql", "-f", f"query={REVERT_MUTATION}", "-f", f"id={pr_id}",
                          "-f", f"body=Reverts {item['pr']}: {why}",
                          "--jq", ".data.revertPullRequest.revertPullRequest.url"], 120)
    if code != 0:
        raise RuntimeError(f"opening the revert failed: {(err or out)[:300]}")
    if not PR_URL.fullmatch(out):
        raise RuntimeError(f"GitHub gave no URL of a revert PR: {out[:300]}")
    return out


def git_object(gh_repo, sha, field):
    """A field of a commit, from the GitHub API. Raises RuntimeError."""
    code, out, err = run(["gh", "api", f"repos/{gh_repo}/git/commits/{sha}", "--jq", field], 60)
    if code != 0 or not out:
        raise RuntimeError(f"gh api git/commits/{sha[:7]} failed: {(err or out)[:200]}")
    return out


def undoes_only(gh_repo, head, merge_sha):
    """True when the revert PR's tree is main's tree before the broken merge: that code passed its checks as a PR. False
    when another commit came in between, or GitHub could not say."""
    try:
        before = git_object(gh_repo, merge_sha, ".parents[0].sha")
        return git_object(gh_repo, head, ".tree.sha") == git_object(gh_repo, before, ".tree.sha")
    except (RuntimeError, subprocess.SubprocessError, OSError):
        return False


def merge_revert(item, url):
    """Merges the revert PR once GitHub can: at once when it only undoes the merge, else once its checks pass. Returns
    its merge commit, or raises RuntimeError after REVERT_WAIT. A failed read or merge is tried again until then: one
    GitHub hiccup must not leave the site broken."""
    end, undo, pr, last = utcnow() + REVERT_WAIT, None, {}, ""
    while utcnow() < end:
        try:
            got = gh_pr(url, PR_STATE)
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
            got, last = None, str(e)[:200]
            log(f"{item['key']}: reading the revert {url} failed, trying again: {last}")
        pr = got or pr
        if got and pr.get("state") == "MERGED" and (pr.get("mergeCommit") or {}).get("oid"):
            return pr["mergeCommit"]["oid"]
        if got and pr.get("state") == "CLOSED":
            raise RuntimeError(f"the revert PR {url} was closed")
        if got and pr.get("state") == "OPEN" and pr.get("headRefOid"):
            if undo is None:
                undo = undoes_only(repo_slug(url), pr["headRefOid"], item["mergeCommit"])
            if pr.get("mergeable") == "MERGEABLE" and not pr.get("isDraft") and \
                    (undo or (pr.get("mergeStateStatus") == "CLEAN" and not not_green(pr))):
                try:
                    code, out, err = merge_pr(item["repo"], url, pr["headRefOid"])
                except (subprocess.SubprocessError, OSError) as e:
                    code, out, err = 1, "", str(e)
                if code != 0:
                    last = f"gh pr merge: {(err or out)[:200]}"
                    log(f"{item['key']}: merging the revert {url} failed, trying again: {last}")
        time.sleep(REVERT_POLL)
    raise RuntimeError(f"the revert PR {url} did not merge within {int(REVERT_WAIT.total_seconds() // 60)} minutes: "
                       f"GitHub says {pr.get('mergeable')} ({pr.get('mergeStateStatus')})"
                       + (f", checks: {not_green(pr)}" if not_green(pr) else "") + (f"; last error: {last}" if last else ""))


def has_questions(path):
    """True when the file at `path` holds questions. A file with an empty list (`[]`) asks nothing: it is removed and counts
    as no file (a Vibe step wrote `[]` once, and its item then waited 2 hours for answers that did not exist). A blank file
    asks nothing either, but stays: its chat may be writing it. A file that is not valid JSON counts as questions, so the
    relay chat shows it."""
    if not os.path.exists(path):
        return False
    text = read(path, errors="replace").strip()
    if not text:
        return False
    try:
        questions = json.loads(text)
    except ValueError:
        return True
    if questions:
        return True
    os.remove(path)
    return False


def drop_stale_asking(state, item):
    """An item marked `asking` whose questions file holds no question (an empty one counted as questions before): it goes
    on, and its QUESTIONS line is gone from the inbox. Not while `answers.md` is there: the answers are on their way, or
    wait for `answer` to run again."""
    key = item["key"]
    if not item.get("asking") or has_questions(item_file(key, "questions.json")) or os.path.exists(item_file(key, "answers.md")):
        return
    item.pop("asking")
    (item.get("chat") or {}).pop("costAsk", None)
    state["inbox"] = [e for e in state["inbox"] if not (e.get("key") == key and e.get("kind") == "QUESTIONS")]
    for k in [k for k in state["reported"] if k.startswith(f"questions:{key}:")]:
        unreport(state, k)
    log(f"{key}: no question in its questions file: it goes on")


def wrote_its_files(item):
    """The chat asked, stopped the feature or finished, through its files."""
    return has_questions(item_file(item["key"], "questions.json")) or os.path.exists(item_file(item["key"], "blocked.md")) \
        or bool(result(item))


def chat_usd(item):
    """(list price, models with no price) of the stage chat so far: its transcript, those of the chats it is a copy of,
    and their subagents'. A review through `autopilot.py review` is a session of its own, so it does not count."""
    c, paths = item["chat"], []
    for sid in [*c.get("earlier", []), c.get("sessionId")]:
        if sid:
            path = transcript(item, {**c, "sessionId": sid})
            subagents = os.path.join(glob.escape(path[:-len(".jsonl")]), "subagents", "**", "*.jsonl")
            paths += [path, *glob.glob(subagents, recursive=True)]
    return load_module("claude_usage", os.path.join(os.path.dirname(HERE), "claude-usage.py")).chat_usd(paths)


def check_cost(state, item, chats):
    """Stops a Claude build or change chat whose cost passed its cap, and asks: go on with as much again, or stop.
    True when it asked now."""
    key, c = item["key"], item["chat"]
    if c.get("vibe") or c.get("stage") not in ("build", "change") or item.get("asking") or item.get("limited"):
        return False
    if c.get("costAt") and utcnow() - parse_utc(c["costAt"]) < timedelta(seconds=COST_CHECK):
        return False
    c["costAt"] = now_iso()
    spent, unpriced = chat_usd(item)
    if unpriced and not c.get("unpriced"):
        c["unpriced"] = True
        log(f"{key}: no list price for {', '.join(sorted(unpriced))}: its cost is not in the chat's ${CHAT_CAP} limit")
    cap = c.get("cap", CHAT_CAP)
    if spent <= cap or wrote_its_files(item):
        return False
    code, out, err = end_process(c)
    if code != 0 and (chat_of(item, chats) or {}).get("pid"):
        log(f"{key}: the chat cost ${spent:.2f}, over ${cap:.2f}, but stopping it failed: {(err or out)[:200]}")
        c.pop("costAt")  # the next tick tries again
        return False
    if wrote_its_files(item):  # it asked or finished while it was stopped: that counts
        return False
    spent = chat_usd(item)[0]  # with what it wrote up to the stop
    path = item_file(key, "questions.json")
    save_json(path, [{
        "question": f"The {c['stage']} chat passed ${cap:.0f} of cost. Go on?", "header": "Cost", "multiSelect": False,
        "needsUser": True,
        "options": [
            {"label": f"Go on, ${CHAT_CAP} more (Recommended)", "description":
                f"It cost ${spent:.2f} at list price. The same chat carries on, on the same branch, and asks again after "
                f"${CHAT_CAP} more."},
            {"label": "Stop", "description": "The work ends. The branch and a draft PR stay; `add` hands it over again."}]}])
    c["costAsk"] = spent
    item["asking"], item["chatState"] = now_iso(), "done"
    item.pop("waitingFor", None)
    report(state, f"questions:{key}:{os.path.getmtime(path)}", "QUESTIONS", f"{key} {c['stage']} {path} {label(item)}", key)
    log(f"{key}: stopped the {c['stage']} chat {c.get('id')} at ${spent:.2f}, over ${cap:.2f}: it asks")
    return True


def check_chat(state, item, chats, first):
    started = item["chat"].get("lastResume") or item["chat"].get("started")
    if _tick["early"] and started and utcnow() - parse_utc(started) < timedelta(seconds=YOUNG):
        return  # agent view may not show a chat this young as working yet
    drop_stale_asking(state, item)
    a = chat_of(item, chats) or {}
    st = a.get("state") or "missing"
    c = item["chat"]
    waiting = str(a.get("waitingFor") or "").lower()
    since = c.get("lastResume") or c.get("started")
    busy = st == "working" and a.get("status") == "busy"
    facts = transcript_facts(item) if not busy or item.get("limited") else {}
    if st == "working" and after(facts.get("limitTurnEndAt"), since):
        st = "done"  # agent view went on saying working after a turn that hit the usage limit had ended (2.1.337)
    elif st == "blocked" and not waiting and a.get("status") in ("idle", None):
        st = "done"  # the turn ended; its process stayed (idle) or ended later (no status)
    elif st == "blocked" and "permission" not in waiting and wrote_its_files(item):
        st = "done"  # its files say the turn is over, whatever else agent view reports
    elif st == "working" and a.get("status") == "idle" and wrote_its_files(item):
        st = "done"  # it asked, stopped or finished and ended its turn, but `claude agents` can still say working then
    elif st == "working" and not a.get("pid") and since and utcnow() - parse_utc(since) > timedelta(minutes=3):
        st = "failed"  # working without a process: it ended without saying so, for example in a restart
    if st in ("failed", "stopped", "missing") and wrote_its_files(item):
        st = "done"  # it wrote its result, questions or stop before it ended: finish it, no resume
    acct = account_of(item)
    ls = limit_state(state, acct)  # a usage limit holds the account of the chat that hit it
    if ls.get("limitHit") and after(facts.get("releaseAt"), ls["limitHit"]):
        limit_over(state, f"Claude Code released the usage limit in {label(item)}: the RS Autopilot starts chats again", acct)
    # A limit marker since the chat's last start or resume, with nothing after the turn that hit it
    marker = bool(facts.get("limit")) and after(facts.get("limitAt"), since) and not facts.get("afterLimit")
    if marker and st != "working" and "permission" not in waiting:
        ref = parse_utc(facts["limitAt"]) if facts.get("limitAt") else utcnow()
        reset = reset_time(facts["limit"], ref)
        until = reset + AFTER_RESET if reset else None
        over = bool(until) and utcnow() >= until
        if wrote_its_files(item):  # it wrote its result, questions or stop in the grace: those count, as always
            if not over and item.get("limitSeen") != facts.get("limitAt"):
                limit_hit(state, item, facts["limit"], reset, until)  # new chats wait all the same
            item["limitSeen"] = facts.get("limitAt")
            item.pop("limited", None)
            st = "done"
        elif over or (item.get("limited") and not pause_on(state, acct)):
            item.pop("limited", None)  # the limit is over and nothing carried the chat on: resume it, once
            return carry_on(state, item)
        else:
            limit_hit(state, item, facts["limit"], reset, until)
            return  # it waits for the limit to end: no resume, no result yet
    if item.get("limited"):
        if ls.get("limitProbe") != item["key"]:
            item.pop("limited")  # it works again, or it was resumed after the limit
        elif not marker and after(facts.get("assistantAt"), since):
            item.pop("limited")  # the chat resumed to try works again: the limit is over
            limit_over(state, f"the usage limit is over: {label(item)} works again, so the RS Autopilot starts chats again", acct)
        else:
            return  # the chat resumed to try has not answered yet
    if a and not c.get("sessionId") and a.get("sessionId"):
        c["sessionId"] = a["sessionId"]
    if a.get("cwd") and a["cwd"] != c.get("cwd"):
        c["cwd"] = a["cwd"]  # it can move later too, into a worktree of Claude Code's own
        check_cwd(state, item)
    item["chatState"] = st
    show_notes(state, item)
    if st in ("working", "blocked") and c.get("resumedAt") and utcnow() - parse_utc(c["resumedAt"]) > timedelta(minutes=30):
        c["resumes"], c["resumedAt"] = 0, None  # it ran fine since: a later failure gets its own resume
    if st != "blocked":
        for k in [k for k in state["reported"] if k.startswith(f"wait:{item['key']}:{c.get('id')}:")]:
            unreport(state, k)
    if st in ("working", "blocked") and item.get("held"):
        log(f"{item['key']}: the {c['stage']} chat runs again")
        unreport(state, f"held:{item['key']}:{c.get('id')}")
        item.pop("held")
    item["waitingFor"] = a.get("waitingFor") if st == "blocked" else None
    waiting = (item["waitingFor"] or "").lower()
    if st == "blocked" and waiting:
        if "permission" in waiting:
            call = facts.get("call")
            kind, what = "PERMISSION", "a permission prompt" + (f" for {call}" if call else "")
            how = f"Allow it in a terminal with `{launcher(acct)} attach {c.get('id')}`, or deny it with `answer {item['key']}`"
        else:
            kind, what = "ASKS", "a question in its own chat"
            how = f"Answer it with `answer {item['key']}`, or in a terminal with `{launcher(acct)} attach {c.get('id')}`"
        # Keyed on the chat's last entry: a second prompt right after the first is a new line, not the same one
        report(state, f"wait:{item['key']}:{c.get('id')}:{facts.get('last')}", kind,
               f"{item['key']} ({label(item)}): the {c['stage']} chat {c.get('id')} waits on {what}. {how}", item["key"])
    elif st == "done":
        q = item_file(item["key"], "questions.json")
        if has_questions(q):
            if not item.get("asking"):
                item["asking"] = now_iso()
                report(state, f"questions:{item['key']}:{os.path.getmtime(q)}", "QUESTIONS",
                       f"{item['key']} {c['stage']} {q} {label(item)}", item["key"])
            return
        finish_stage(state, item)  # a held chat too: you may have answered it and the result is there now
    elif st in ("failed", "stopped", "missing"):
        if _tick["early"]:
            return  # the normal tick resumes it, or ends it after its one resume
        if since and utcnow() - parse_utc(since) < timedelta(minutes=3):
            return  # a start or a resume needs a moment; a resume now would start a copy of the chat
        if item.get("asking"):
            return  # it waits for the answers; `answer` starts it again
        if first:
            resume(state, item, RESTARTED.format(title=item["title"], stage=c["stage"]), counted=False)
        elif c.get("resumes", 0) < 1:
            resume(state, item, CARRY_ON.format(title=item["title"], stage=c["stage"]), counted=True)
        else:
            stop_item(state, item, f"the {c['stage']} chat {c.get('id')} is {st} again after one resume")


def reset_time(text, ref):
    """When the limit in the message resets, as a UTC time: `3:45pm` is the first such time after `ref` (today, or
    tomorrow when it has passed), `Mon 12:00am` the first such day and time after it. None when it cannot be read.
    The message gives the time on this PC's clock, so it is read as local time."""
    form = LIMIT.match(text)
    m = RESET.search(form.group(2)) if form else None  # the meta form holds no time
    if not m:
        return None
    hour, minute = int(m.group(2)), int(m.group(3) or 0)
    if not 1 <= hour <= 12 or minute > 59:
        return None
    hour = hour % 12 + (12 if m.group(4).lower() == "p" else 0)
    local = ref.astimezone().replace(tzinfo=None)  # naive local time: astimezone() then applies the right DST
    at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if m.group(1):
        at += timedelta(days=(DAYS.index(m.group(1).lower()[:3]) - at.weekday()) % 7)
        if at <= local:
            at += timedelta(days=7)
    elif at <= local:
        at += timedelta(days=1)
    return at.astimezone(timezone.utc)


def when(d):
    """A time as the chat shows it: `15:50` today, else with its day."""
    return hm(iso(d)) if d.astimezone().date() == utcnow().astimezone().date() else day_hm(iso(d))


def pause_on(state, acct=PRIMARY):
    """True while the usage limit pauses the account: until its reset time plus AFTER_RESET; with no time known, until
    a chat resumed to try works again, or until `start`."""
    ls = limit_state(state, acct)
    until = ls.get("limitUntil")
    return bool(ls.get("limitHit")) and (not until or utcnow() < parse_utc(until))


def limit_hit(state, item, text, reset, until, acct=None):
    """A chat hit the usage limit: start no new chat of its account (the other account goes on). With a reset time, go on AFTER_RESET
    after it; without one, resume one limited chat every PROBE_EVERY to try. One PAUSED line per hit. `acct`: for a run
    that is not the item's chat."""
    acct = acct or account_of(item)
    ls = limit_state(state, acct, write=True)
    item["limited"] = True
    if ls.get("limitProbe") == item["key"]:  # the chat resumed to try hit the limit again: try again later
        ls.pop("limitProbe")
        ls["limitProbeAt"] = now_iso()
    if ls.get("limitHit"):  # the pause runs: a reset time, once known, and the later one counts
        if until and (not ls.get("limitUntil") or until > parse_utc(ls["limitUntil"])):
            ls["limitUntil"] = iso(until)
        return
    ls["limitHit"], ls["limitUntil"], ls["limitProbeAt"] = now_iso(), (iso(until) if until else None), now_iso()
    _, reason = global_checks(state, acct)
    state.setdefault("paused", {})[scope_of(acct)] = {"kind": "limit", "reason": reason, "since": ls["limitHit"]}
    minutes = int(PROBE_EVERY.total_seconds() // 60)
    how = (f"until {when(until)} ({AFTER_RESET.seconds // 60} minutes after the reset at {when(reset)}), then it goes on "
           "by itself" if until else
           f"with no reset time known: every {minutes} minutes it resumes one limited chat to try, and goes on once that "
           f"chat works again (`start --go` ends the pause at once)")
    # The same key as a pre-check's limit pause, so a design that ends now adds no second line; end_limit clears it
    report(state, f"pause:{scope_of(acct)}:limit", "PAUSED", f"{label(item)}: the {item['chat']['stage']} chat hit "
           f"the usage limit, so the RS Autopilot starts no new chat{f' of the {acct} account' if acct != PRIMARY else ''} {how}.")


def limit_check(state):
    """Ends the pause of each account once its reset time plus AFTER_RESET has passed. With no time known, resumes one
    limited chat every PROBE_EVERY to try; with no limited chat left, the next chat that starts is the try. The limited
    chats still on the limit are carried on, once each, by their next check after the pause."""
    for acct in accounts_on():
        ls = limit_state(state, acct)
        if not ls.get("limitHit"):
            continue
        if not pause_on(state, acct):
            limit_over(state, "the usage limit has reset: the RS Autopilot starts chats again", acct)
            continue
        if ls.get("limitUntil") or utcnow() - parse_utc(ls.get("limitProbeAt") or ls["limitHit"]) < PROBE_EVERY:
            continue  # a known reset time, or the last try is less than PROBE_EVERY ago
        ls.pop("limitProbe", None)  # a try that did not answer within PROBE_EVERY counts as failed
        probe = next((i for i in state["items"].values() if i.get("limited") and i["stage"] in ACTIVE and i.get("chat")
                      and account_of(i) == acct), None)
        if not probe:
            limit_over(state, "the usage-limit pause ends: no limited chat is left to try, so the next chat that "
                              "starts is the try", acct)
            continue
        ls["limitProbe"], ls["limitProbeAt"] = probe["key"], now_iso()
        log(f"{probe['key']}: resumed to try whether the usage limit is over")
        carry_on(state, probe)


def carry_on(state, item):
    """Resumes a chat after the usage limit with "carry on". It stops the chat first, as `answer` does: a resume of a
    chat whose process still runs would start a copy next to it."""
    end_process(item["chat"])
    return resume(state, item, CARRY_ON.format(title=item["title"], stage=item["chat"]["stage"]), counted=False)


def limit_plan(state, acct=PRIMARY):
    """When the usage-limit pause ends, or when the next try runs, for `status`."""
    ls = limit_state(state, acct)
    if ls.get("limitUntil"):
        return f"; it ends at {when(parse_utc(ls['limitUntil']))}"
    if ls.get("limitProbe"):
        return f"; a chat resumed to try runs now ({ls['limitProbe']})"
    nxt = parse_utc(ls.get("limitProbeAt") or ls["limitHit"]) + PROBE_EVERY
    return f"; the next try runs at {when(nxt)}"


def limit_over(state, text, acct=PRIMARY):
    """Ends the pause, with one NOTE."""
    report(state, f"limitover:{limit_state(state, acct).get('limitHit')}", "NOTE",
           (f"{acct} account: " if acct != PRIMARY else "") + text)
    end_limit(state, acct)


def end_limit(state, acct=None):
    """Forgets the usage-limit pause of the account, or of every account with `acct` None (it is over, or `start --go`
    ends it)."""
    for a in (ACCOUNTS if acct is None else (acct,)):
        ls = limit_state(state, a)
        for k in ("limitHit", "limitUntil", "limitProbe", "limitProbeAt"):
            ls.pop(k, None)
        state.setdefault("paused", {}).pop(scope_of(a), None)
        for k in [k for k in state["reported"] if k.startswith(f"pause:{scope_of(a)}:")]:
            unreport(state, k)


# --- The Vibe builder: a build or change run by `vibe -p` instead of a Claude chat ------------------------------------------
# docs/autopilot.md, The Vibe builder. The loop makes the worktree and starts scripts/vibe_run.py detached for each step: the
# build, then each fix and each review round. It pushes, opens the draft PR and writes result.json itself, so the merge
# rule is untouched. Round 1 runs on Vibe too, except when `review1_on_vibe` says no: then it is a headless Claude Opus
# review that only reports, as is a late change's round of over `REVIEW_BIG` lines. A step Vibe cannot do (missing,
# signed out, HTTP 402, a limit, a crash) fails over: the stage goes back to the front of the line, on Sonnet; a build still
# follows the repo order. A PR text step that left the code as it was holds nothing (`text_unchecked`).

VIBE_RUN = os.path.join(RS, "scripts", "vibe_run.py")
VIBE_PLAN = os.path.join(RS, "scripts", "vibe_plan.py")
VIBE_UPDATE = os.path.join(RS, "scripts", "vibe_update.py")
VIBE_UPDATE_EVERY = 24 * 60 * 60  # seconds between looks for a newer release
CHAT_CLEANUP = os.path.join(RS, "scripts", "chat_cleanup.py")
CHAT_CLEANUP_EVERY = 24 * 60 * 60  # seconds between two clean-ups of old background chats
# While the disk of my home folder has less than LOW_DISK bytes free, a clean-up takes chats idle LOW_DISK_HOURS hours,
# at once and then every CHAT_CLEANUP_LOW_EVERY seconds. The NOTE about it can come again only after DISK_CLEAR bytes
# were free
LOW_DISK, DISK_CLEAR, LOW_DISK_HOURS, CHAT_CLEANUP_LOW_EVERY = 10 * 2**30, 12 * 2**30, 12, 60 * 60
GALLERY = os.path.join(RS, "scripts", "gallery.py")  # copies pictures and reference files to their optional clones
VIBE_REPAIR_EVERY = 60 * 60  # seconds, while an upgrade left your own install broken
PACE_WARN = 20  # points ahead at which one line tells it, once per window
PACE_OVER = 30  # points ahead from which a new feature's build does not start on Vibe
GOES_ON = re.compile(r"\b(?:bugs?|fix(?:es)?|check|security)\b", re.IGNORECASE)  # titles that are no new feature: they start all the same
BALANCE_OVER = 5  # points Vibe's plan is used ahead of its window before a build moves to Claude
VIBE_READING_OLD = 24 * 60 * 60  # seconds a reading of Vibe's plan usage counts for that
VIBE_RULES = os.path.join(HERE, "rules", "vibe-build.md")
VIBE_CALLS = os.path.join(HERE, "rules", "vibe-calls.md")
REVIEWER = os.path.join(RS, "agents", "reviewer.md")
BUILDERS = ("claude", "vibe")
VIBE = "vibe"  # the account label of a Vibe stage in cost rows and in start_next
VIBE_STAGES = ("build", "change")
VIBE_BREAKER = 3  # failovers in a row in one repo that pause Vibe there
VIBE_ROUNDS = 3  # the review rounds of commands/review.md
MAX_ROUNDS = 5  # rounds 4 and 5 look only at a fix that did not hold (commands/review.md → Rounds)
# The starts of the `problems` of vibe_run.py that only mean work half done (checks failing, changes not committed yet)
CHECKS_FAIL = "the repo's checks fail"
SOFT_PROBLEMS = (CHECKS_FAIL, "the run left changes that are not committed")
MARK_CLAUDE = re.compile(r"^Builder:[ \t]*claude\b", re.MULTILINE | re.IGNORECASE)
# A note line `Review: opus: {reason}` (critical code, or work that is Claude-specific) keeps round 1 of the review on Opus
MARK_OPUS = re.compile(r"^Review:[ \t]*opus\b", re.MULTILINE | re.IGNORECASE)
CHECKS_LINE = re.compile(r"^Builder checks:[ \t]*`?([^`\r\n]+?)`?[ \t]*$", re.MULTILINE | re.IGNORECASE)
WORKLOADS_LINE = re.compile(r"^Builder workloads:[ \t]*`?([^`\r\n]+?)`?[ \t]*$", re.MULTILINE | re.IGNORECASE)
AGAIN_MARK = ("Mark each of your findings that is the same problem as an earlier one, still open or back, with "
              "` · again: yes` at the end of its heading.")
REPORT_HEAD = re.compile(r"^#[ \t]+Review of", re.MULTILINE)
FIX = ("Autopilot, {title} (fix): fix the findings of review round {n} on branch `{branch}` in `{worktree}`. First read the "
       "note `{note}`: its Progress and Decisions. Then fix, {tests}{commit}.\n\n{what}\n\nWhen you are done, add one line to the note's review line: the round, the "
       "findings fixed, and each dropped finding with its reason in a few words.")
# The commit order of a fix run, only when one of its findings has its fix in the repo: a run whose findings all live
# outside the repo commits nothing, and an empty commit would launch a review round over an empty diff
COMMIT_ORDER = " and commit each fix (`git commit`; no push, no `gh`)"
FIX_TESTS = "run only the tests of the code your fixes touch until they pass (the loop runs the repo's full checks after the last round)"
LAST_FIX_TESTS = "run the repo's checks until they pass"
CHECKS_FIX = ("Autopilot, {title} (fix): the repo's checks fail after the {phase} run on branch `{branch}` in `{worktree}`. "
              "First read the note `{note}`: its Progress and Decisions. Then fix, run the repo's checks until they pass and "
              "commit each fix (`git commit`; no push, no `gh`).{more}\n\nThe end of the checks' output:\n\n```\n{tail}\n```")
CHECKS_FIX_BUILD = " Then write the files a build ends with (`pr-body.md`, `vibe-result.json`) where they are missing or no longer true."
SCREENS_FIX = ("Autopilot, {title} (screens): the loop may not publish this PR yet: {why}\n\nDo what it says, on branch "
               "`{branch}` in `{worktree}`, and commit what you change (`git commit`; no push, no `gh`). The note is `{note}`.")
SCREENS_DESIGN = ("Autopilot, {title} (design): {why}. Fix the note, then write result.json again and end the turn.")
SCREENS_AGAIN = "\n\nWhen you change a screen file, make the pictures again and update `screens.json` ({rules})."
NO_COMMIT = ("\n\nAn earlier run of this step ended with no commit. Fix each code finding and commit it. When a finding does not hold, say why in "
             "the note's review line.")
FAILOVER_NOTE = ("\n\nThe Vibe builder tried this stage first and failed over ({kind}, at {phase}). Its partial work, if any, is "
                 "on branch `{branch}` in `{worktree}`: read it, reuse what is good, and never delete it (its commits may "
                 "exist nowhere else).")
FAILOVER_REQUEST = ("The Vibe builder stopped during `{phase}` ({kind}). Its work is on branch `{branch}`. Find where the "
                    "stage stands from the note's Progress and the branch, do what is left of build, verify and review for "
                    "this PR as the build rules say, and publish it.")
STILL_REQUEST = ("The Vibe builder's fixes did not hold: review round {n} still found a fault. Its findings are in `{findings}`. "
                 "The branch is `{branch}` in `{worktree}`, reviewed up to {head}. Fix every finding, and review only what "
                 "you commit after that (`/rs:review since {head}`). When the fault is still there, do what the build rules "
                 "say for a fault after round {n}. Then publish the PR.")
_modules = {}


class VibeFailure(Exception):
    """Vibe cannot do the step for its own reasons: the stage fails over to Claude. `kind` is scripts/vibe_run.py's kind
    (missing, signin, 402, limit, project-files, crash), or `setup` for a worktree that cannot be made."""

    def __init__(self, kind, why):
        super().__init__(why)
        self.kind = kind


def load_module(name, path):
    if name not in _modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _modules[name] = module  # only once it is loaded: another thread may ask for it meanwhile
    return _modules[name]


def saved_queue():
    """saved_queue.py: the queue kept in projects/progress/, so a rebuilt computer goes on with it."""
    return load_module("autopilot_saved_queue", os.path.join(HERE, "saved_queue.py"))


def here():
    """This file's names as they are now, for a module that works on them."""
    return SimpleNamespace(**globals())


def save_queue_now(state):
    """Saves the queue when it changed, unless a sync runs: then the next tick does. Call it with the state lock held,
    and save the state after it."""
    try:
        saved_queue().save(here(), state)
    except Exception as e:  # noqa: BLE001  the saved copy must never stop the loop or a command
        log(f"saving the queue failed: {e!r}")


def save_queue():
    """`save_queue_now` for a command, or for the loop as it ends: it waits a short time for a sync."""
    try:
        saved_queue().settle(here())
        with Locked():
            state = load()
            saved_queue().save(here(), state, anyway=True)
            save(state)
    except Exception as e:  # noqa: BLE001
        log(f"saving the queue failed: {e!r}")


def vibe_item(item):
    return bool((item.get("chat") or {}).get("vibe"))


def builder_checks(repo):
    """The repo's `Builder checks:` command, when the repo is mine; else None."""
    m = CHECKS_LINE.search(read(notes_readme(repo))) if own_repo(repo) else None
    return m.group(1).strip() if m else None


def launch_checks(item):
    """The repo's checks command as its notes say it now, so a fixed line counts for a stage that runs; else the one
    the stage started with."""
    return builder_checks(item["repo"]) or item["vibe"]["checks"]


def builder_workloads(repo):
    """The workload names of the repo's `Builder workloads:` line in its notes README, else []."""
    m = WORKLOADS_LINE.search(read(notes_readme(repo))) if own_repo(repo) else None
    return m.group(1).split() if m else []


def vibe_dotnet_args(item):
    """The arguments that let the detached run install the worktree's SDK and workloads, on Linux with the add-on's
    script. The script itself does nothing on a VM without -DotNet."""
    script = os.path.join(RS, "addons", "vm", "ensure-dotnet.sh")
    worktree = (item.get("vibe") or {}).get("worktree")
    if os.name == "nt" or not worktree or not os.path.isfile(script):
        return []
    args = ["--ensure-dotnet", script]
    for workload in builder_workloads(item["repo"]):
        args += ["--workload", workload]
    return args


def ensure_dotnet_hold(state, item, ex):
    """True when exit.json reports an SDK install failure. Holds the stage with the interrupted step queued for your
    answer, rather than starting a fix run for a computer problem or failing over to Claude. After Vibe has finished,
    only its installer and checks run again: the saved result then continues through the normal step logic."""
    if ex.get("kind") != "ensure-dotnet":
        return False
    error = ex.get("error") or "ensure-dotnet failed"
    log(f"{item['key']}: {error}")
    v = item["vibe"]
    post_vibe = ex.get("ensurePhase") == "after-vibe"
    if post_vibe:
        v["dotnetSaved"] = {k: v.get(k) for k in ("run", "phase", "last", "pid", "startedAt", "session")}
        queued = {"savedResult": True}
    elif v["phase"] == "checks":
        queued = {}  # no arguments: vibe_next runs the checks again
    else:
        last = v["last"]
        queued = {"phase": v["phase"], "prompt": last["prompt"], "thinking": last["thinking"]}
        if last.get("resume"):
            queued["resume"] = last["resume"]
    v["queued"] = {"at": now_iso(), **queued}
    vibe_hold(state, item, f"the SDK its global.json pins could not be installed: {error}", retry=True)
    return True


def encoding_problem(item, stage):
    """Why a build or change cannot start yet: the notes README, or the item's note where that has a say in who builds
    or reviews it, is not UTF-8. Else None. An update and a work repo always run on Claude and read neither."""
    if stage not in VIBE_STAGES or is_update(item) or not own_repo(item["repo"]):
        return None
    try:
        text = read(notes_readme(item["repo"]))
        if item.get("builder") == VIBE or (not item.get("builder") and CHECKS_LINE.search(text) and not MARK_CLAUDE.search(text)):
            read(item.get("note") or "")
    except ValueError as e:
        return str(e)
    return None


def builder_of(state, item, stage):
    """`vibe` or `claude`: who builds a build or change that starts now. An update stays on Claude (it resolves merge
    conflicts), and so does everything while no GitHub account is set (a Vibe run trusts its repo); else `--builder` (or
    a failover) says so; else a repo of mine with a `Builder checks:` line in its notes
    README builds on Vibe, unless that README has a `Builder: claude` line, the item's note has one (written by the
    design stage or the `/rs:autopilot` chat when it picks Claude, or chosen by the user) or Vibe is paused in that repo."""
    if stage not in VIBE_STAGES or is_update(item) or not github_owner():
        return "claude"
    if item.get("builder") in BUILDERS:
        return item["builder"]
    if not own_repo(item["repo"]) or not os.path.isdir(VIBE_HOME):  # a PC with no Vibe has no failover to wait for
        return "claude"
    readme = notes_readme(item["repo"])
    text = read_once(readme, lambda: read(readme))
    if MARK_CLAUDE.search(text):
        return "claude"
    if not CHECKS_LINE.search(text):
        report(state, f"vibe-nochecks:{item['repo']}", "NOTE", f"{item['repo']} has no `Builder checks:` line in "
               f"{notes_readme(item['repo'])}, so its builds stay on Claude. The next design there writes the line "
               "(the build and test command), or add it.")
        return "claude"
    if (state.get("vibe") or {}).get(item["repo"], {}).get("paused"):
        return "claude"
    note = item.get("note") or ""
    return "claude" if MARK_CLAUDE.search(read_once(note, lambda: read(note))) else "vibe"


def claude_build_cause(state, item, stage):
    """Why a build or change that starts on Claude does so, and who decided, in a repo whose builder would be Vibe; else
    None. An update, a work repo and a PC that never had Vibe give None. Without a failover, so do a repo's own
    `Builder: claude` line and a repo with no `Builder checks:` line, unless `--builder vibe` asked for Vibe while no
    GitHub account is set."""
    repo = item["repo"]
    if stage not in VIBE_STAGES or builder_of(state, item, stage) != "claude" or not own_repo(repo) or is_update(item):
        return None  # an update carries `builder` from the entry it follows
    gone = not os.path.isdir(VIBE_HOME)  # Vibe's plan reading says it ran here before
    if gone and not os.path.exists(os.path.join(HOME, "usage.vibe.json")):
        return None
    text = read(notes_readme(repo))
    if item.get("failover"):  # also in a repo that builds on Claude: `add --builder vibe` put it on Vibe
        f = item["failover"]
        return f"Vibe failed over ({f.get('kind')}, at {f.get('phase')}), decided by the loop"
    if item.get("builder") == "vibe" and not github_owner():
        return rs_setup().NO_OWNER
    if MARK_CLAUDE.search(text) or not CHECKS_LINE.search(text):
        return None
    if item.get("builder") == "claude":
        return item.get("builderWhy") or "`add --builder claude`, decided by the user or the /rs:autopilot chat"
    if gone:
        return (f"Vibe's folder {VIBE_HOME} is missing, though Vibe ran on this PC before (fix: `vibe --setup`, then "
                "`python setup.py --vibe` in the main RS.AI checkout), decided by the loop")
    if (state.get("vibe") or {}).get(repo, {}).get("paused"):
        return "Vibe is paused in this repo after 3 failovers in a row, decided by the loop"
    if not github_owner():
        return rs_setup().NO_OWNER
    return ("the item's note has a `Builder: claude` line (written by the design stage or the `/rs:autopilot` chat, "
            "or chosen by the user)")


def stage_acct(state, item, stage):
    """The account a stage that starts now runs on: `vibe` for a Vibe stage (no Claude login or usage limit holds it)."""
    if spill_line(state, item, stage):
        return stage_account({**item, "spill": True}, stage)
    if builder_of(state, item, stage) == "vibe" and not balancing(state, item, stage):
        return VIBE
    return stage_account(item, stage)


def vibe_spent():
    """(`week` or `month`, its reset as a local time) of a window of Vibe's plan that is used up, the later reset first;
    else None. An old reading counts too: a window that is used up stays so until its reset. Over 100 it is not:
    pay-as-you-go then goes on past the plan."""
    try:
        with open(os.path.join(HOME, "usage.vibe.json"), encoding="utf-8") as f:
            usage = json.load(f)
    except USAGE_ERRORS:
        return None
    found = []
    for name in ("month", "week"):
        try:
            if usage[name]["percent"] == 100 and utcnow().timestamp() < usage[name]["resets"]:
                found.append((datetime.fromtimestamp(usage[name]["resets"]), name))
        except USAGE_ERRORS:  # a window that is not in it
            pass
    return max(found)[::-1] if found else None


# --- Balancing builds between Vibe and Claude ---------------------------------------------------------------------


def month_before(at):
    year, month = (at.year, at.month - 1) if at.month > 1 else (at.year - 1, 12)
    return at.replace(year=year, month=month, day=min(at.day, calendar.monthrange(year, month)[1]))


def vibe_reading():
    """The last reading of Vibe's plan usage (usage.vibe.json, scripts/vibe_plan.py) when at most a day old, else None."""
    try:
        with open(os.path.join(HOME, "usage.vibe.json"), encoding="utf-8") as f:
            usage = json.load(f)
        return usage if time.time() - usage["at"] <= VIBE_READING_OLD else None
    except USAGE_ERRORS:
        return None


def vibe_lead():
    """(lead, percent used, percent of the window passed, `month` or `week`) of Vibe's plan, for the window with the higher
    lead: used minus passed. None without a reading of at most a day old that has a window whose reset is ahead."""
    usage, now, found = vibe_reading(), local_now(), []
    for name in ("month", "week"):
        try:
            percent, reset = usage[name]["percent"], datetime.fromtimestamp(usage[name]["resets"])
            start = month_before(reset) if name == "month" else reset - timedelta(days=7)
            if now < reset and is_number(percent) and percent >= 0:  # over 100: pay-as-you-go goes on past the plan
                passed = max((now - start) / (reset - start), 0) * 100
                found.append((percent - passed, percent, passed, name))
        except USAGE_ERRORS:  # also no reading, and a window that is not in it
            pass
    return max(found, default=None)


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def balance_account():
    """The account that takes a build balancing moves off Vibe; None when none may."""
    return PRIMARY


# An add-on's function of this name wraps this one (addons/*/autopilot.py)
def work_target(acct):
    """(percent used, today's target) of the account's week: the target is the share of the week that has passed, so an even
    pace. None without a usable weekly reading."""
    try:
        weekly = [w for w in usage_reading(acct)[1] if w[0].endswith("weekly")]
    except USAGE_ERRORS:
        return None
    if not weekly:
        return None
    resets = weekly[0][2].astimezone().replace(tzinfo=None)
    passed = (local_now() - (resets - timedelta(days=7))) / timedelta(days=7) * 100
    return weekly[0][1], round(max(passed, 0))


def balance_readings(state):
    """What the readings say about balancing now, for any item: the line for one that goes to Claude, else None."""
    acct = balance_account()
    if not acct or account(acct) is None or pause_on(state, acct) or usage_check(state, acct):
        return None
    vibe, work = vibe_lead(), work_target(acct)
    if not vibe or vibe[0] <= BALANCE_OVER or not work or work[0] >= work[1]:
        return None
    return (f"runs on Claude, balancing: Vibe {vibe[1]:.0f}% used at {vibe[2]:.0f}% of its {vibe[3]}, "
            f"{account_name(acct).removeprefix('the ')} {int(work[0])}%, target today {work[1]:g}%")


def pace_ahead(entry, stage):
    """How far ahead Vibe's plan is, as a few words, when that keeps the build of a new feature off Vibe: more than
    PACE_OVER points ahead of its window. "" for a change, a title that GOES_ON knows and an explicit builder."""
    if stage != "build" or entry.get("builder") or GOES_ON.search(entry.get("title") or ""):
        return ""
    lead = read_once("lead", vibe_lead)
    if not lead or lead[0] <= PACE_OVER:
        return ""
    return f"Vibe {lead[1]:.0f}% used at {lead[2]:.0f}% of its {lead[3]}, over {PACE_OVER} points ahead"


def pace_wait(entry, stage, acct):
    """Why the build of a new feature does not start on Vibe now, as a few words; "" when it may. One I asked for gets here
    only when Claude cannot take it (`balancing`)."""
    ahead = pace_ahead(entry, stage) if acct == VIBE else ""
    return f"{ahead}: new features wait" if ahead else ""


def pace_report(state):
    """One line per window of Vibe's plan, the first time it is used more than PACE_WARN points ahead. None once it is used
    up: each build then says so."""
    lead = vibe_lead()
    if not lead or lead[0] <= PACE_WARN or vibe_spent():
        return
    resets = datetime.fromtimestamp(vibe_reading()[lead[3]]["resets"])
    report(state, f"vibe-pace:{lead[3]}:{resets:%Y-%m-%d}", "VIBE AHEAD",
           f"Vibe {lead[1]:.0f}% used at {lead[2]:.0f}% of its {lead[3]}, which resets {resets:%a %d %b %H:%M}. From "
           f"{PACE_OVER} points ahead a new feature you asked for starts on Claude, and a self-queued one waits while "
           f"no Claude account takes it; bugs, fixes and changes go on")


def claude_place(state, item, stage, acct):
    """Whether a build or change that would go to Vibe has a place on `acct` now (a finished design has its open place)."""
    return uncapped(item["repo"], stage) or not (stage == "build" and claude_builds_full(state, item["repo"])
                                                 or "stage" not in item and not feature_room(state, acct=acct))


def balancing(state, item, stage):
    """The line that says why a build or change that would go to Vibe starts on Claude now, else None. It does while a window
    of Vibe's plan is used up, on the account of any Claude stage, and waits for that account as one does. It also does when
    Vibe's plan is used more than BALANCE_OVER points ahead of its window, and `balance_account` is under today's target
    (`work_target`) and can take it now. And it does for a new feature I asked for that `pace_wait` would hold, on the
    account of any Claude stage. An explicit builder stays
    (docs/autopilot.md, The Vibe builder). Ask before the item takes its place in `state`."""
    if item.get("builder") or builder_of(state, item, stage) != "vibe":
        return None
    if spent := read_once("spent", vibe_spent):
        return f"runs on Claude: Vibe's {spent[0]} is used up until {spent[1]:%a %d %b %H:%M}"
    line = read_once("balance", lambda: balance_readings(state))
    acct = balance_account()
    # With no Claude place Vibe takes it now rather than it waits
    if line and stage_account(item, stage) == acct and claude_place(state, item, stage, acct):
        return line
    ahead = "" if item.get("selfQueued") else pace_ahead(item, stage)
    if ahead and acct and account(acct) is not None and not at_real_limit(state, acct):
        return f"runs on Claude: {ahead}, and you asked for it"
    return None


def read_vibe_for_balance(state, line):
    """Before a build or change in `line` is placed: reads Vibe's plan usage again when the last reading is over a day old
    (4 to 5 seconds; after a read that failed, not again within 15 minutes)."""
    if vibe_reading() or not any(turn_stage(e) in VIBE_STAGES and not e.get("builder") and not is_update(e) for e in line):
        return
    try:
        plan = load_module("vibe_plan", VIBE_PLAN)
        if 0 <= time.time() - state.get("balanceRead", 0) < plan.EVERY:
            return
        state["balanceRead"] = time.time()
        plan.read_usage(HOME)
    except Exception as e:  # noqa: BLE001  no reading: no balancing
        log(f"vibe plan usage: not read for balancing: {e}")


def vibe_dir(item):
    return item_file(item["key"], "vibe")


def check_origin_branch(repo, branch, start, default):
    """Raises VibeFailure when `origin/{branch}` holds commits that neither `start` (where the Vibe worktree begins) nor the
    default branch has: the push after the build would be rejected."""
    code, out, err = git(repo, "ls-remote", "origin", f"refs/heads/{branch}", timeout=180)  # not the tracking ref: it can be stale
    if code == 0 and not out:
        return
    if code == 0:
        code, out, err = git(repo, "fetch", "origin", branch, timeout=180)
    if code == 0:
        code, out, err = git(repo, "rev-list", "--count", f"origin/{branch}", f"^{start}", f"^origin/{default}")
    if code != 0:
        raise VibeFailure("setup", f"reading origin/{branch} failed: {(err or out)[:200]}")
    if int(out):
        raise VibeFailure("setup", f"origin/{branch} holds {out} commit(s) that the Vibe worktree would not have")


def worktrees(repo):
    """(folder, the lines of its entry) for each worktree of `repo`, the main checkout first."""
    code, out, err = git(repo, "worktree", "list", "--porcelain")
    if code != 0:
        raise VibeFailure("setup", f"git worktree list failed in {repo}: {err[:200]}")
    blocks = [block.splitlines() for block in out.split("\n\n") if block]
    return [(os.path.normpath(lines[0].removeprefix("worktree ")), lines) for lines in blocks]


def worktree_dir(repo):
    """The folder for new worktrees of `repo`: `( local )/worktrees/{repo name}` beside its main checkout. `repo` may
    itself be a worktree."""
    main = worktrees(repo)[0][0]
    return os.path.join(os.path.dirname(main), "( local )", "worktrees", os.path.basename(main))


def linked_worktree(repo, branch):
    """The worktree that has `branch` checked out, wherever it is, or None. Never the main checkout."""
    return next((folder for folder, lines in worktrees(repo)[1:] if f"branch refs/heads/{branch}" in lines), None)


def vibe_setup(item, stage):
    """The worktree and the first state of a Vibe stage. Raises VibeFailure."""
    if not load_module("vibe_run", VIBE_RUN).vibe_command():
        raise VibeFailure("missing", "`vibe` is not on PATH: install Mistral Vibe and sign in with `vibe --setup`")
    repo = item["repo"]
    checks = builder_checks(repo)
    if not checks:  # the loop runs the repo's checks after the build and before it publishes: a run with no checks line is not a safe route
        raise VibeFailure("setup", f"{repo} has no `Builder checks:` line in {notes_readme(repo)}")
    default = default_branch(repo)
    if stage == "build":
        branch = slug(item["title"], 40)
        tree = linked_worktree(repo, branch) or os.path.join(worktree_dir(repo), branch)
        local = git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")[0] == 0  # the branch may hold commits
        check_origin_branch(repo, branch, f"refs/heads/{branch}" if local else f"origin/{default}", default)
        if os.path.isdir(tree):  # a build handed back (`--from build`) after an earlier run: keep its branch, never reset it
            on = git(tree, "symbolic-ref", "--short", "HEAD")[1]
            if on != branch:
                raise VibeFailure("setup", f"{tree} is on {on or 'no branch'}, not on {branch}")
            if git(tree, "status", "--porcelain")[1]:
                raise VibeFailure("setup", f"{tree} has uncommitted changes")
            code, out, err = 0, "", ""
        elif local:
            code, out, err = git(repo, "worktree", "add", tree, branch)
        else:
            code, out, err = git(repo, "worktree", "add", "-b", branch, tree, f"origin/{default}")
    else:
        pr = gh_pr(item["pr"], "headRefName,baseRefName")
        branch, default = pr["headRefName"], pr["baseRefName"]
        tree = linked_worktree(repo, branch) or os.path.join(worktree_dir(repo), slug(branch, 40))
        code, out, err = git(repo, "fetch", "origin", branch, timeout=180)
        if code != 0:
            raise VibeFailure("setup", f"git fetch of {branch} failed: {(err or out)[:200]}")
        if os.path.isdir(tree):  # the worktree of the build that opened the PR: reuse it when it is clean and on the branch
            ok = git(tree, "symbolic-ref", "--short", "HEAD")[1] == branch and not git(tree, "status", "--porcelain")[1]
            code, out, err = git(tree, "merge", "--ff-only", f"origin/{branch}") if ok else (1, "", f"{tree} is not clean on {branch}")
        elif git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")[0] == 0:  # never reset a local branch: it may hold commits
            code, out, err = git(repo, "worktree", "add", tree, branch)
            if code == 0:
                code, out, err = git(tree, "merge", "--ff-only", f"origin/{branch}")
        else:
            code, out, err = git(repo, "worktree", "add", "-b", branch, tree, f"origin/{branch}")
    if code != 0:
        raise VibeFailure("setup", f"the worktree for {branch} could not be made ready: {(err or out)[:200]}")
    os.makedirs(vibe_dir(item), exist_ok=True)
    # Numbering goes on across the stages of an item: a change after a build never reuses a run folder with an old exit.json
    runs = len([d for d in os.listdir(vibe_dir(item)) if re.match(r"\d\d-", d)])
    with contextlib.suppress(FileNotFoundError):
        os.remove(item_file(item["key"], "vibe-result.json"))  # the claims of an earlier stage are not this stage's
    return {"phase": stage, "round": 0, "worktree": tree, "branch": branch, "base": default, "checks": checks, "runs": runs,
            "bin": load_module("vibe_run", VIBE_RUN).vibe_command(),  # its Vibe version, also when the stage resumes
            "startHead": git(tree, "rev-parse", "HEAD")[1], "usd": 0.0, "tokens": {"input": 0, "cached": 0, "output": 0},
            "firstSession": None, "firstFindings": None, "bodyHash": text_hash(item_file(item["key"], "pr-body.md"))}


def vibe_rules(item, stage):
    """The rules a Claude chat gets from prompt.py (the common part, this stage's part, my own rules), as text."""
    prompt = load_module("autopilot_prompt", os.path.join(HOOKS, "prompt.py"))
    parts = (prompt.context(item["key"], stage, HOME), prompt.context(item["key"], stage, HOME, "stage"),
             prompt.mine(item["key"], HOME))
    return "\n\n".join(p for p in parts if p)


def vibe_facts(text, item, v):
    facts = {"{title}": item["title"], "{dir}": os.path.dirname(item_file(item["key"], "x")).replace("\\", "/"),
             "{worktree}": v["worktree"].replace("\\", "/"), "{branch}": v["branch"], "{base}": v["base"],
             "{note}": (item.get("note") or "not written yet").replace("\\", "/")}
    for k, val in facts.items():
        text = text.replace(k, val)
    return text


def vibe_run_rules(item, v, commit=True):
    """What changes for a Vibe run that builds or fixes, and how it keeps its calls few. `commit` is False for a fix run
    whose findings all live outside the repo: it commits nothing, so the commit order of vibe-build.md goes."""
    order = " Commit there with `git commit`." if commit else ""
    return f"{vibe_facts(read(VIBE_RULES), item, v).replace('{commit}', order)}\n\n{read(VIBE_CALLS)}"


def vibe_build_prompt(item, v, stage):
    """The stage's rules, its task line, then what changes for a Vibe run (the last text wins)."""
    task = (BUILD.format(title=item["title"], note=item["note"].replace("\\", "/")) if stage == "build" else
            CHANGE.format(title=item["title"], pr=item["pr"], note=(item.get("note") or "(no note)").replace("\\", "/"),
                          request=item["request"]))
    if stage == "build" and git(v["worktree"], "log", "--format=%h", f"origin/{v['base']}..HEAD")[1]:  # a branch kept from an earlier run
        task += (f"\n\nBranch `{v['branch']}` already holds commits of an earlier run: read `git log origin/{v['base']}..HEAD` and the note's "
                 "Progress first, and build on them. It is not brought up to date with `origin/" + v["base"] + "`: merge it in first when it is behind.")
    return f"{vibe_rules(item, stage)}\n\n{task}\n\n{vibe_run_rules(item, v)}"


def seen_file(repo):
    """The project's `*-seen-nearby.md` in RS.AI's projects/ (a new `{yyyyMMdd}-seen-nearby.md` when it has none), or None
    for a repo with no folder there: its Seen nearby lines go in the note."""
    found = project_links().get(os.path.basename(os.path.normpath(repo)).lower())
    if not found:
        return None
    old = sorted(Path(found[0]).glob("*-seen-nearby.md"))
    return str(old[0] if old else Path(found[0]) / f"{datetime.now():%Y%m%d}-seen-nearby.md").replace("\\", "/")


def is_pr_text(f):
    """A finding about the PR's own text: its location is `PR text`, `PR title` or `PR description` (it starts with `PR` and a
    space) or the file `pr-body.md` (the reviewer gets the PR text in it), or its section starts with `PR text`. `pr/x.py`
    is a file. A finding in the section `Comments and PR text` at a source file and line is a code comment: a code fix."""
    where = f["file"].strip().lower().replace("\\", "/")
    return (re.match(r"pr(\s|$)", where) is not None or where.rsplit("/", 1)[-1] == "pr-body.md"
            or f["section"].strip().lower().startswith("pr text"))


DOCS_SECTION = re.compile(r"\b(comments?|docs?|pr text|checklist 7|item 7)\b|^7\b", re.IGNORECASE)
# Markdown that tells an agent what to do counts as code (commands/review.md → Rounds)
INSTRUCTION_FOLDERS = {".claude", "agents", "chat", "commands", "context", "guardrails", "me", "prompts", "rules", "skills"}
INSTRUCTION_FILES = {"agents.md", "claude.md", "conventions.md"}


def instruction_file(path):
    """A `.md` file that tells an agent what to do."""
    *folders, name = path.strip().lower().replace("\\", "/").split("/")
    return name.endswith(".md") and (name in INSTRUCTION_FILES or bool(INSTRUCTION_FOLDERS.intersection(folders)))


def docs_file(path):
    """A `.md` file that is no instruction file."""
    return path.strip().lower().endswith(".md") and not instruction_file(path)


def docs_finding(f):
    """A finding about docs, code comments or PR text, by its section name (reviewers vary it) or its file (`docs_file`).
    A finding in an instruction file is never one, whatever its section is called, unless it is about the PR's text
    (`is_pr_text`). It never holds a PR (`me/personality.md` → Autonomy)."""
    if is_pr_text(f):
        return True
    if instruction_file(f["file"]):
        return False
    return bool(DOCS_SECTION.search(f["section"].strip())) or docs_file(f["file"])


def outside_repo_finding(f, item):
    """A finding whose fix lives outside the repo: a file in a folder a Vibe run may write outside the worktree
    (`vibe_write_folders`: the item's folder with `screens.json` and `pr-body.md`, the project's notes folder,
    the note's folder). Its fix run commits nothing, so it may not hold the feature. A finding at any other file is a
    code finding, also at an absolute path inside the worktree or in an instruction file outside it."""
    where = f["file"].strip()
    if not os.path.isabs(where):
        return False
    where = os.path.normcase(os.path.abspath(where))
    tree = os.path.normcase(os.path.abspath(item["vibe"]["worktree"]))
    if where.startswith(tree + os.sep):
        return False
    return any(where.startswith(os.path.normcase(os.path.abspath(d)) + os.sep) for d in vibe_write_folders(item))


def docs_only(worktree, since, head):
    """True when every file changed from `since` to `head` is a doc. A renamed file counts under both its names."""
    code, out, err = git(worktree, "diff", "--name-only", "--no-renames", "-z", since, head)
    if code != 0:
        raise RuntimeError(f"git diff --name-only failed: {err[:150]}")
    return all(docs_file(name) for name in out.split("\0") if name)


def serious_finding(f):
    """Marked 🔴 or 🟡, or with a severity that cannot be read: only 🔵 is minor."""
    return "🔵" not in f["sev"] or "🔴" in f["sev"] or "🟡" in f["sev"]


def seen_items(rep):
    """The Seen nearby lines of a report: its findings the branch did not introduce, and its Seen nearby part."""
    return [f"`{f['file']}{':' + str(f['line']) if f['line'] else ''}` · {f['text']}{' · ' + f['size'] if f['size'] else ''}"
            for f in rep["findings"] if not f["introduced"]] + rep["seen"]


def add_seen(item, v, extra):
    """Appends the Seen nearby lines to the project's file, each on one line, but not one whose text the file holds already."""
    where = seen_file(item["repo"])
    old = read(where, errors="replace")
    lines = [" ".join(e.split()) for e in extra]
    new = [f"- {datetime.now():%Y-%m-%d} · {v.get('pr')} ({item['title']}) · {line}\n" for line in lines if line not in old]
    if new:
        with open(where, "a", encoding="utf-8") as f:  # append only: other chats write this file too
            f.write(("" if not old or old.endswith("\n") else "\n") + "".join(new))


def fix_prompt(item, v, rep):
    """The handover of a fix run: the findings the branch introduced, with those whose fix lives outside the repo in
    their own block, the PR text findings, and the Seen nearby lines."""
    fs = rep["findings"]
    in_repo = [f for f in fs if f["introduced"] and not is_pr_text(f) and not outside_repo_finding(f, item)]
    outside = [f for f in fs if f["introduced"] and not is_pr_text(f) and outside_repo_finding(f, item)]
    text = [f for f in fs if f["introduced"] and is_pr_text(f)]

    def lines(items):
        return "\n".join(f"{f['n']}. {f['sev']} {f['section']} `{f['file']}`: {f['text']}" for f in items)
    what = f"Findings to fix:\n{lines(in_repo)}" if in_repo else "No code finding to fix."
    if outside:
        what += ("\n\nFindings outside the repo: change the file each names in place; the loop reads them from there, "
                 f"no commit needed:\n{lines(outside)}")
    if text:
        what += (f"\n\nPR text findings: change `{item_file(item['key'], 'pr-body.md')}` (the loop updates the PR from it):\n"
                 f"{lines(text)}")
    extra = seen_items(rep)
    if extra:
        where = seen_file(item["repo"])
        how = (f"append each to `{where}` as `- {datetime.now():%Y-%m-%d} · {v.get('pr')} ({item['title']}) · {{file:line}} · "
               f"{{item}} · {{small|major}}`, skipping an item whose file:line and text the file holds" if where else
               "add one line each to the note under `## Seen nearby`")
        what += "\n\nSeen nearby (the branch did not introduce these: do not fix them; " + how + "):\n" + "\n".join(f"- {e}" for e in extra)
    return fix_text(item, v, what, commit=bool(in_repo))


def screens_prompt(item, v, why):
    """The prompt of the one run that gets a screen refusal."""
    text = SCREENS_FIX.format(title=item["title"], why=why, branch=v["branch"], worktree=v["worktree"].replace("\\", "/"),
                              note=(item.get("note") or "").replace("\\", "/"))
    return f"{text}\n\n{vibe_run_rules(item, v)}"


def fix_text(item, v, what, commit=True):
    """The FIX prompt around `what`. `commit` is False when no finding's fix lives in the repo: the run commits nothing,
    so the commit order goes."""
    if (screens().load(os.path.dirname(item_file(item["key"], "x"))) or {}).get("screens"):
        what += SCREENS_AGAIN.format(rules=screens().RULES)
    return FIX.format(title=item["title"], n=v["round"], branch=v["branch"], worktree=v["worktree"].replace("\\", "/"),
                      note=(item.get("note") or "").replace("\\", "/"), what=what, commit=COMMIT_ORDER if commit else "",
                      tests=LAST_FIX_TESTS if v.get("fixChecks") else FIX_TESTS) + "\n\n" + vibe_run_rules(item, v, commit)


GENERATED_BESIDE_MIGRATION = ("*.Designer.cs", "*ModelSnapshot.cs")
"""The EF Core files a review leaves out of its diff when a migration changed beside them; the brief names each one."""


def generated_left_out(worktree, rev):
    """The changed files of `rev` a review leaves out, and the pathspecs that leave them out of the diff command: the
    generated files of `GENERATED_BESIDE_MIGRATION` in a `Migrations` folder that also holds a changed migration. A
    Designer or snapshot file with no migration beside it stays in: a person or a merge changed it. Raises with git's
    message when git cannot list the range's files."""
    code, out, err = git(worktree, "diff", "--name-only", "--no-renames", "-z", rev)
    if code != 0:
        raise RuntimeError(f"git diff --name-only failed: {err[:150]}")
    changed = [name for name in out.split("\0") if name]

    def folder_of(name):
        return name.rsplit("/", 1)[0] if "/" in name else ""

    def generated(name):
        return name.endswith(".cs") and any(fnmatch.fnmatchcase(name.rsplit("/", 1)[-1], p) for p in GENERATED_BESIDE_MIGRATION)

    folders = {folder_of(name) for name in changed
               if folder_of(name).rsplit("/", 1)[-1] == "Migrations" and name.endswith(".cs") and not generated(name)}
    left = [name for name in changed if folder_of(name) in folders and generated(name)]
    # glob: without it `*` also matches `/`, and a subfolder's files would leave the diff without being named
    excludes = [f":(exclude,glob){folder}/{pattern}" for folder in sorted(folders) for pattern in GENERATED_BESIDE_MIGRATION] if left else []
    return left, excludes


def review_brief(item, v, n, head, since=None, previous=None, body=None):
    """The brief of review round n: the whole branch without `since`, else the fix commits after it. `body` is the file
    with the PR's text; without it the item's own."""
    rev = f"origin/{v['base']}...{head}" if not since else f"{since}..{head}"
    left, excludes = generated_left_out(v["worktree"], rev)
    cmd = f"git diff {rev}" + (f" -- {' '.join(chr(39) + e + chr(39) for e in excludes)}" if excludes else "")
    how = (f"the whole branch (`{cmd}`)" if not since else
           f"only the commits after `{since}` (`{cmd}`) and how they interact with the code around them")
    if since and git(v["worktree"], "rev-list", "--merges", f"{since}..{head}")[1]:
        how += (f" (that range holds a merge: review the branch's own commits, `git log --no-merges -p {since}..{head} "
                f"^origin/{v['base']}`)")
    tree = v["worktree"].replace("\\", "/")  # a reviewer may copy it into Git Bash, which drops backslashes
    text = (f"Review branch `{v['branch']}` (worktree `{tree}`), head {head}, base `origin/{v['base']}`. PR: "
            f"{v.get('pr') or 'not open yet'}. Note: `{(item.get('note') or 'none').replace(chr(92), '/')}`. "
            f"Round {n} of {VIBE_ROUNDS if n <= VIBE_ROUNDS else MAX_ROUNDS}: "
            f"{how}. You only read: change no file.")
    if left:
        text += (" Left out of that diff as generated beside a migration (you may open each file): "
                 + ", ".join(f"`{name}`" for name in left) + ".")
    text += (" Mark each finding with `introduced: no` as `size: small` or `size: major` too, and end each Seen nearby item with "
             "` · small` or ` · major`.")
    if n > 1:  # one check reads it after the last round (`text_brief`)
        text += " The PR's text is not part of this round: report nothing about it."
    else:
        body = body or item_file(item["key"], "pr-body.md")
        if read(body).strip():
            text += f" The PR's text is in `{body.replace(chr(92), '/')}`: review it as the PR text."
    if previous:
        text += ("\n\nThe findings of the earlier rounds, each with its round number (check that no fix brings one back):\n"
                 + "\n".join(f"- round {f.get('round', '?')}: {f['section']} `{f['file']}`: {f['text'][:200]}" for f in previous)
                 + "\n" + AGAIN_MARK)
    return text + (screens_brief(item) if item.get("key") else "")


def text_brief(item, v, head, body):
    """The brief of the last check of the PR's text, which is in the file `body` (`commands/review.md` → Rounds)."""
    tree = v["worktree"].replace("\\", "/")
    return (f"Review branch `{v['branch']}` (worktree `{tree}`), head {head}, base `origin/{v['base']}`. PR: {v.get('pr')}. "
            f"Note: `{(item.get('note') or 'none').replace(chr(92), '/')}`. PR text check, after the last round: review only "
            f"the PR's text, in `{body.replace(chr(92), '/')}`, against the code at that head (`git diff "
            f"origin/{v['base']}...{head}`). Report only findings about that text, in the section `PR text`: no round follows. "
            "You only read: change no file.")


def screens_brief(item):
    """The pairs of screens.json for the reviewer, who opens them (agents/reviewer.md), or ""."""
    item_dir = os.path.dirname(item_file(item["key"], "x"))
    data = screens().load(item_dir) or {}
    pairs = [s for s in data.get("screens") or [] if isinstance(s, dict)]
    screens_json = os.path.join(item_dir, "screens.json").replace("\\", "/")  # the reviewer locates a reason finding here
    if not pairs:
        reason = str(data.get("noChange") or "").strip()
        return (f"\n\nScreens: the builder says nobody sees a difference: \"{reason}\" (its reason is in `{screens_json}`). Check that against the diff."
                if reason else "")

    def shown(path):
        return screens().resolved(item_dir, path).replace("\\", "/")

    return (f"\n\nScreens: compare each pair, one pair at a time (verdicts and reasons in `{screens_json}`).\n"
            + "\n".join(f"- {s.get('name')}: mockup `{shown(s.get('mockup'))}`, built `{shown(s.get('built'))}`; the "
                        f"builder's verdict: {s.get('verdict')}; differences: {s.get('differences') or 'none'}"
                        + (f"; identical: {s['identical']}" if s.get("identical") else "")
                        for s in pairs))


def in_notes(path):
    """True when `path` is inside RS.AI's projects/."""
    return os.path.normcase(os.path.abspath(path)).startswith(os.path.normcase(os.path.abspath(NOTES)) + os.sep)


def vibe_write_folders(item):
    """The folders besides the worktree, the run folder and the temp folder where a Vibe run may write (vibe/pre-tool.py
    denies a write anywhere else): the item's folder (questions, blocked.md), the project's notes folder in RS.AI's
    projects/ (its seen-nearby file) and the folder of the item's note when that is in another folder of projects/."""
    folders = [os.path.dirname(item_file(item["key"], "x"))]
    notes = os.path.dirname(notes_readme(item["repo"]))
    if in_notes(notes):
        folders.append(notes)
    if item.get("note"):
        note = os.path.dirname(os.path.abspath(item["note"]))
        if in_notes(note) and os.path.normcase(note) != os.path.normcase(os.path.abspath(notes)):
            folders.append(note)
    return folders


def vibe_launch(item, phase, prompt, resume=None, thinking="high", readonly=False):
    """Starts one scripts/vibe_run.py step detached, in the item's worktree. The detached run installs the SDK before
    Vibe and again before its checks, so a long install holds no autopilot lock."""
    v = item["vibe"]
    v["runs"] += 1
    run_dir = os.path.join(vibe_dir(item), f"{v['runs']:02d}-{phase}")
    os.makedirs(run_dir, exist_ok=True)
    write(os.path.join(run_dir, "prompt.md"), prompt)
    session = resume or str(uuid.uuid4())
    args = [PYTHON, "-I", VIBE_RUN, "run", "--cwd", v["worktree"], "--prompt-file", os.path.join(run_dir, "prompt.md"),
            "--out", run_dir, "--resume" if resume else "--session-id", session, "--thinking", thinking, "--branch", v["branch"]]
    if not readonly:
        args += vibe_dotnet_args(item)
    for folder in vibe_write_folders(item):
        args += ["--allow", folder]
    if readonly:
        args.append("--readonly")
    elif v.get("fixChecks") or not phase.startswith("fix"):  # a fix of code that no review follows runs them
        args += ["--checks", launch_checks(item), *measure_flag(item)]
    env = vibe_step_env(item)
    if v.get("bin") and os.path.isfile(v["bin"]):
        env["VIBE_BIN"] = v["bin"]
    tok, _ = spawn_detached(args, os.path.join(run_dir, "wrapper.log"), env=env)
    v.update({"phase": phase, "run": run_dir, "pid": tok, "session": session, "startedAt": now_iso(),
              "last": {"prompt": prompt, "thinking": thinking, "readonly": readonly, "resume": resume}})
    for waited in ("queued", "noPlace", "priceHold"):
        v.pop(waited, None)
    v["firstSession"] = v["firstSession"] or session
    item["chat"]["pid"] = tok
    log(f"{item['key']}: started the Vibe {phase} step in {v['worktree']} ({run_dir})")


def checks_launch(item):
    """Runs the repo's checks alone, detached and with no model, in the item's worktree. The detached run installs the
    SDK first, so a long install holds no autopilot lock."""
    v = item["vibe"]
    v["runs"] += 1
    run_dir = os.path.join(vibe_dir(item), f"{v['runs']:02d}-checks")
    os.makedirs(run_dir, exist_ok=True)
    tok, _ = spawn_detached([PYTHON, "-I", VIBE_RUN, "checks", "--cwd", v["worktree"], "--out", run_dir, "--checks", launch_checks(item),
                             *vibe_dotnet_args(item), *measure_flag(item)],
                            os.path.join(run_dir, "wrapper.log"), env=vibe_step_env(item))
    v.update({"phase": "checks", "run": run_dir, "pid": tok, "startedAt": now_iso(), "last": {}})
    for waited in ("queued", "noPlace"):
        v.pop(waited, None)
    item["chat"]["pid"] = tok
    log(f"{item['key']}: started the repo's checks in {v['worktree']} ({run_dir})")


def vibe_next(state, item, run):
    """Starts the stage's next run: `run` holds the arguments of `vibe_launch`, none for the checks. An item that holds no
    place (it comes from a review or an `answer`) waits in `v["queued"]` until one is free; `vibe_check` tries each tick."""
    v = item["vibe"]
    if not holds_place(item) and not place_free(state, item):
        if not v.get("queued"):
            v["queued"] = {"at": now_iso(), **run}
            log(f"{item['key']}: its next run waits for a free place")
        return
    args = {k: value for k, value in run.items() if k != "at"}
    if args.pop("savedResult", False):
        checks_launch(item)  # dotnetSaved holds the finished Vibe run whose installer and checks these are
    elif args:
        vibe_launch(item, **args)
    else:
        checks_launch(item)


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def review1_on_vibe(item):
    """True when round 1 of a Vibe build's review runs on Vibe (Flash, thinking max) and not as a Claude Opus chat. Opus runs it for a note with a line `Review: opus: {reason}`, on the account of the build. Later rounds
    run on Vibe, except a late change's round of over `REVIEW_BIG` lines (`first_round`)."""
    return not MARK_OPUS.search(read(item.get("note") or ""))


def reviewer_prompt(item, v, n, head, since=None):
    """The reviewer agent's text and the brief of round `n`, for a review that runs on Vibe."""
    return reviewer_text(review_brief(item, v, n, head, since=since, previous=v.get("previous")))


def reviewer_text(brief):
    """The reviewer agent's text before the brief: a Vibe run has no agent files."""
    body_of_reviewer = re.sub(r"\A---.*?---\s*", "", read(REVIEWER), flags=re.DOTALL)
    return (f"{body_of_reviewer}\n\n{brief}\n\n{read(VIBE_CALLS)}\n\n## In this review\n"
            "- Do not run `gh`: a hook denies it here.\n"
            "- Do not run the full build or all tests: that happens outside the review. Run a single test only when a finding depends on its result.\n"
            "- The text of RS.AI's `guardrails/` is already in your instructions: do not open those files, unless this branch "
            "changes them. Then read them at the head commit.")


def claude_review_flags(model, folder):
    """The `claude` arguments of a headless review with the reviewer agent. The prompt goes first or on stdin.
    The denied forms and the shell hook stop the options that make an allowed git call write a file or start a program.
    A rule cannot read options, so `git grep -O`, also bundled (`-nO`), is the hook's (`pager_grep` of
    check-destructive-git.py, on with `review_env`). The hook comes along here, so a settings folder without it has it too.
    Its settings go in a file in `folder`, the run's own: a `claude.cmd` runs through cmd.exe, which breaks JSON
    in an argument at the `|`."""
    settings = os.path.join(folder, "settings.json")
    save_json(settings, {"hooks": {"PreToolUse": [check_hook("Bash|PowerShell", "shell")]}})
    return ["-p", "--agent", "rs-reviewer", "--model", model, "--effort", "high", "--output-format", "json",
            "--settings", settings,
            "--disallowedTools", "Bash(git diff *--out*),Bash(git log *--out*),Bash(git show *--out*)",
            "--allowedTools", "Read,Grep,Glob,Bash(git diff:*),Bash(git log:*),Bash(git show:*),Bash(git grep:*),"
                              "Bash(git status:*),Bash(git rev-parse:*),Bash(gh pr view:*),Bash(gh pr diff:*)"]


def review_env(acct):
    """The environment of a headless `claude -p` review. It asks for the 5-minute prompt cache: a review ends within minutes
    and nothing reads its cache later, so the dearer 1-hour write buys nothing. Background tasks are off: the JSON
    `result` holds only the last turn's text, so a command that ends after the report replaces the report. `RS_REVIEW_RUN`
    turns on the hook's check of `git grep` (`claude_review_flags`)."""
    return {**(folder_env(acct) or os.environ), "CLAUDE_CODE_PROMPT_CACHE_TTL": "5m",
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1", "RS_REVIEW_RUN": "1"}


def claude_review_launch(state, item, head):
    """A headless Claude Opus review with the reviewer agent: round 1, or a late change's big round 2. It only reports."""
    v = item["vibe"]
    n, since, _ = first_round(item, head)
    v["runs"] += 1
    run_dir = os.path.join(vibe_dir(item), f"{v['runs']:02d}-review{n}")
    os.makedirs(run_dir, exist_ok=True)
    brief = review_brief(item, v, n, head, since)
    acct = review1_account(state, item)
    args = ["claude", brief, *claude_review_flags("opus", run_dir)]
    tok, _ = spawn_detached(args, os.path.join(run_dir, "claude.err"), stdout=os.path.join(run_dir, "claude.json"),
                            env={**review_env(acct), **temp_env(item["key"])}, cwd=v["worktree"])
    v.update({"phase": f"review{n}", "round": n, "run": run_dir, "pid": tok, "startedAt": now_iso(), "reviewed": head,
              "last": {"claude": True, "account": acct}})
    if n == 1:
        v["textRead"] = text_seen(item, head)
    item["chat"]["pid"] = tok
    log(f"{item['key']}: started the Claude Opus review round {n} of the Vibe {item['chat'].get('stage')}")


def start_vibe(state, item, stage):
    """Starts a build or change on Vibe. A start that cannot work fails over at once. Returns True: it started, or the
    stage is queued again on Claude; False while the worktree holds a setup file I did not approve (`setup_wait`)."""
    try:
        v = vibe_setup(item, stage)
        if setup_wait(state, item, v["worktree"]):
            item["setupFolder"] = v["worktree"]  # `start_next` passes the entry over until it is approved
            return False
        item.pop("setupFolder", None)
        item["vibe"] = v
        item["chat"] = {"id": f"vibe-{uuid.uuid4().hex[:8]}", "vibe": True, "stage": stage, "started": now_iso(), "resumes": 0}
        item["stage"] = stage
        for k in ("held", "asking", "buildWait"):
            item.pop(k, None)
        vibe_launch(item, stage, vibe_build_prompt(item, v, stage))
    except VibeFailure as e:
        return vibe_failover(state, item, stage, e.kind, str(e))
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        return vibe_failover(state, item, stage, "setup", str(e)[:300])
    item.setdefault("history", []).append(f"{now_iso()} {stage} on Vibe")
    return True


def vibe_check(state, item, first):
    """A Vibe stage's tick: does the next step when the run has ended."""
    global _heads
    v = item["vibe"]
    drop_stale_asking(state, item)
    if item.get("asking") or item.get("held") or pid_alive(v.get("pid")):
        return
    if v.get("reviewWait") and (v.get("big") or not review1_on_vibe(item)) and review_hold(state, item):
        return  # the Claude round waits for its account: no push or read of the build's result again until it may start
    _heads = {}
    try:
        if queued := v.get("queued"):
            vibe_next(state, item, queued)
        else:
            vibe_step(state, item, first)
    except VibeFailure as e:
        vibe_failover(state, item, item["chat"]["stage"], e.kind, str(e))
    except PushRefused as e:  # the same push fails every time: no second try
        stop_item(state, item, str(e))
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:  # git or gh failed: the step runs again next normal tick
        v["stepFails"] = v.get("stepFails", 0) + 1
        log(f"{item['key']}: the Vibe {v.get('phase')} step failed ({v['stepFails']}): {e}")
        if v["stepFails"] >= 3:
            vibe_hold(state, item, f"the {v.get('phase')} step failed 3 times: {str(e)[:200]}", retry=True)
    else:
        v.pop("stepFails", None)
    finally:
        _heads = None


def vibe_hold(state, item, reason, retry=False):
    """The stage needs you. `answer` carries a run on with your text, or (retry) tries the step again: retry="review" runs the
    review step of the round again, any other true value only lets the next tick redo the step."""
    item["held"] = reason
    item["vibe"]["holdRetry"] = retry
    report(state, f"held:{item['key']}:{item['chat']['id']}:{item['vibe'].get('runs')}", "HELD",
           f"{item['key']} ({label(item)}): {reason}. It runs on Vibe: reply with `answer {item['key']}`.", item["key"])


def vibe_step(state, item, first):
    v, key = item["vibe"], item["key"]
    phase = v["phase"]
    if v["last"].get("claude"):
        return claude_review_done(state, item)
    if phase == "checks":
        return vibe_checked(state, item)
    ex = load_json(os.path.join(v["run"], "exit.json"), None)
    if ex is None:
        if first and not v.get("restarted"):  # the PC restarted while it ran: once more, the same step
            v["restarted"] = True
            log(f"{key}: the Vibe {phase} step ended with no exit.json after a restart: running it again")
            last = v["last"]
            return vibe_launch(item, phase, last["prompt"], resume=last.get("resume"), thinking=last["thinking"], readonly=last["readonly"])
        if text_run(item):
            return text_unchecked(state, item, "the run ended with no exit.json")
        raise VibeFailure("crash", "the run ended with no exit.json")
    if v.get("costed") != v["run"]:
        v["costed"] = v["run"]
        usage = ex.get("usage") or {}
        for k in ("input", "cached", "output"):
            v["tokens"][k] += int(usage.get(k) or 0)
        v["model"] = usage.get("model") or v.get("model")
        v["usd"] += float(ex.get("usd") or 0)
        keep_peak(state, item, ex)
        if ex.get("denied"):
            log(f"{key}: the guard denied {len(ex['denied'])} Vibe tool call(s) in {phase}: {', '.join(ex['denied'])}")
    if ex.get("kind") != "ok" and not ex.get("damage") and text_run(item):  # before every hold and failover
        return text_unchecked(state, item, ex.get("error") or ex.get("kind") or "the run failed")
    if ensure_dotnet_hold(state, item, ex):
        return
    if ex.get("kind") == "price":  # it would cost as much again on Claude: the user decides (2026-12-26)
        if ex.get("damage"):  # the next run would not see it: it compares with the repo as this one left it
            return stop_item(state, item, "the Vibe run did not do what it says: " + "; ".join(ex["damage"])[:300])
        v["priceHold"] = True
        return vibe_hold(state, item, f"the {phase} step reached its price limit (${float(ex.get('usd') or 0):.2f} at list price; "
                                      "nearly every step stays under $3). An answer lets the same run go on, with a new limit; say in "
                                      "it what to leave out. `drop` ends the work")
    if ex.get("kind") != "ok":
        raise VibeFailure(ex.get("kind") or "crash", ex.get("error") or "the run failed")
    # Failing checks and changes not committed yet are no mismatch while the run stops to ask or to block: that is work half done
    soft = [p for p in ex.get("problems") or [] if p.startswith(SOFT_PROBLEMS)]
    hard = [p for p in ex.get("problems") or [] if not p.startswith(SOFT_PROBLEMS)]
    if hard:
        return stop_item(state, item, "the Vibe run did not do what it says: " + "; ".join(hard)[:300])
    if phase in TEXT_PHASES and not text_run(item):  # also a commit of the run before a restart: no round would read it
        return stop_item(state, item, f"the PR text step changed the code in {v['worktree'].replace(chr(92), '/')}, which no review read")
    show_notes(state, item)
    blocked = read(item_file(key, "blocked.md"), errors="replace").strip()
    if blocked:
        return stop_item(state, item, f"{blocked.splitlines()[0][:300]} ({item_file(key, 'blocked.md')})")
    q = item_file(key, "questions.json")
    if has_questions(q):
        item["asking"] = now_iso()
        report(state, f"questions:{key}:{os.path.getmtime(q)}", "QUESTIONS", f"{key} {item['chat']['stage']} {q} {label(item)}", key)
        return
    if soft:
        if v.get("checksFix") or not all(p.startswith(CHECKS_FAIL) for p in soft):
            return stop_item(state, item, "the Vibe run did not do what it says: " + "; ".join(soft)[:300])
        prompt = CHECKS_FIX.format(title=item["title"], phase=phase, branch=v["branch"], worktree=v["worktree"].replace("\\", "/"),
                                   note=(item.get("note") or "").replace("\\", "/"), tail=ex["checks"]["tail"],
                                   more=CHECKS_FIX_BUILD if phase in VIBE_STAGES else "")
        log(f"{key}: the repo's checks fail after the {phase} run: one fix run gets their output")
        vibe_next(state, item, {"phase": phase, "prompt": f"{prompt}\n\n{vibe_run_rules(item, v)}"})
        v["checksFix"] = True
        return
    if (ex.get("checks") or {}).get("ok"):
        v["checked"] = head_of(item)
        v.pop("checksFix", None)
    if phase in VIBE_STAGES:
        return vibe_built(state, item)
    if phase.startswith("fix"):
        return vibe_fixed(state, item)
    if phase == "reviewtext":
        return vibe_text_checked(state, item, read(os.path.join(v["run"], "final.md")))
    return vibe_reviewed(state, item, read(os.path.join(v["run"], "final.md")))


def head_of(item):
    """The HEAD of the item's worktree. Within one `vibe_check` git is asked once: no step commits, and a run that does
    starts detached and ends before a later check."""
    tree, heads = item["vibe"]["worktree"], {} if _heads is None else _heads
    if tree not in heads:
        heads[tree] = git_out(tree, "rev-parse", "HEAD")
    return heads[tree]


class PushRefused(RuntimeError):
    """GitHub refuses the push for good: a change to a workflow file, which the token may not push."""


def vibe_push(item):
    v = item["vibe"]
    code, out, err = git(v["worktree"], "push", "-u", "origin", v["branch"], timeout=180)
    if code == 0:
        return
    why = err or out
    if re.search(r"refusing to allow[^\n]*workflow", why):  # the branch's name comes before, so it cannot match
        note = item.get("note")
        patch = (os.path.splitext(note)[0] if note else item_file(item["key"], "workflow")) + ".patch"
        tree = v["worktree"].replace("\\", "/")
        raise PushRefused(f"GitHub refused the push: the token may not change a workflow file. Save the diff as a .patch file "
                          f"beside the note, `{patch.replace(chr(92), '/')}` (`git -C \"{tree}\" diff origin/{v['base']}...HEAD`), "
                          "and push it yourself")
    raise RuntimeError(f"git push failed: {why[:200]}")


def push_body(item):
    """Sets the PR's text from pr-body.md when a run changed that file."""
    v, path = item["vibe"], item_file(item["key"], "pr-body.md")
    digest = text_hash(path)
    if read(path).strip() and digest != v.get("bodyHash"):
        code, out, err = patch_pr(v["pr"], "-F", f"body=@{path}")
        if code != 0:
            raise RuntimeError(f"setting the PR's text failed: {(err or out)[:200]}")
        v["bodyHash"] = digest


def text_hash(path):
    return hashlib.sha256(read(path).encode("utf-8")).hexdigest()


def pr_body_file(item):
    """The PR text Vibe wrote, or a plain one."""
    p = item_file(item["key"], "pr-body.md")
    if not read(p).strip():
        log(f"{item['key']}: Vibe wrote no pr-body.md: the PR gets a plain text")
        write(p, f"{item['title']}\n\nBuilt by the RS Autopilot's Vibe backend. The note holds the details: `{(item.get('note') or '').replace(chr(92), '/')}`.\n")
    return p


def take_claims(item, claims):
    """Keeps what vibe-result.json says for result.json. A fix run writes the file again: a `Before the merge:` watch-out
    of an earlier run is never lost."""
    v = item["vibe"]
    strs = lambda x: [s for s in x if isinstance(s, str)] if isinstance(x, list) else []
    watch = strs(claims.get("watchOut"))
    held = [w for w in (v.get("claims") or {}).get("watchOut", []) if holds_merge(w) and w not in watch]
    v["claims"] = {"note": claims.get("note"), "watchOut": held + watch, "afterMerge": strs(claims.get("afterMerge"))}
    ask_title(item, claims)


def claims_a_pr(state, item, claims):
    """Stops the stage when vibe-result.json says Vibe opened or published a PR. Returns True when it did."""
    if not (claims.get("pr") or claims.get("published")):
        return False
    stop_item(state, item, "Vibe says it opened or published a PR: only the loop does that")
    return True


def vibe_built(state, item):
    v, key = item["vibe"], item["key"]
    claims = load_json(item_file(key, "vibe-result.json"), None)
    if not isinstance(claims, dict):
        return vibe_hold(state, item, "the Vibe build ended without vibe-result.json (the note's build is not marked done)")
    if claims_a_pr(state, item, claims):
        return
    take_claims(item, claims)
    if not v.get("pr") and not item.get("pr"):
        code, out, err = git(v["worktree"], "log", "--format=%h", f"origin/{v['base']}..HEAD")
        if code == 0 and not out:  # without `retry`, so the answer reaches Vibe
            return vibe_hold(state, item, "the build made no commit, so there is no PR to open")
    vibe_push(item)
    if not v.get("pr"):
        if item.get("pr"):
            v["pr"] = item["pr"]
        else:
            code, out, err = run(["gh", "pr", "create", "--draft", "--title", pr_title(item), "--body-file", pr_body_file(item),
                                  "--base", v["base"], "--head", v["branch"]], 120, cwd=v["worktree"])
            m = re.search(r"https://github\.com/\S+/pull/\d+", out)
            took = False
            if code != 0 and "already exists" in err:  # an earlier try opened it, then the loop lost the state: take that PR
                m = re.search(r"https://github\.com/\S+/pull/\d+", err)
                took = bool(m)
            if (code != 0 and not took) or not m:
                raise RuntimeError(f"gh pr create failed: {(err or out)[:200]}")
            url = m.group(0)
            if took:  # its text came from the earlier try: make it the current pr-body.md and title (a hand-written text is overwritten)
                code, out, err = patch_pr(url, "-f", f"title={pr_title(item)}", "-F", f"body=@{pr_body_file(item)}")
                if code != 0:  # v["pr"] stays unset: the next try creates, finds the PR again and edits again
                    raise RuntimeError(f"setting the PR's title and text failed: {(err or out)[:200]}")
            v["pr"], v["bodyHash"] = url, text_hash(item_file(key, "pr-body.md"))
            log(f"{key}: {'took over' if took else 'opened'} the draft PR {url}")
    push_body(item)  # a change: the PR was there already
    why = screens_refusal(item, v["worktree"], v["base"], head_of(item))
    if why:
        if v.get("screensBuild"):
            return vibe_hold(state, item, why)
        vibe_next(state, item, {"phase": item["chat"]["stage"], "prompt": screens_prompt(item, v, why), "resume": v["session"]})
        v["screensBuild"] = True  # after the start: when it raises, the step runs again and Vibe still gets its run
        return
    vibe_first_review(state, item)


def review_hold(state, item):
    """Why a Claude round of a Vibe build or change does not start now, as (kind, text), else None: its account is at its real limit
    or signed out, or at its usage stop for a self-queued item."""
    acct = review1_account(state, item)
    if problem := global_checks(state, acct):
        return problem
    why = hold_wait(state, item, "review", acct)
    return ("usage", why) if why else None


def changed_lines(repo, args):
    """The lines added and removed by a git call with `--numstat`. A binary file counts as none."""
    code, out, err = git(repo, *args)
    if code != 0:
        raise RuntimeError(f"git {args[0]} --numstat failed: {err[:150]}")
    return sum(int(n) for line in out.splitlines() for n in line.split("\t")[:2] if n.isdigit())


def merged_over(tree, base, since, head):
    """True when a merge after `since` rules out a round on only the new commits: a conflict resolved by hand, or over
    `REVIEW_BIG` lines that came in with it in files the branch changes."""
    merges = git_out(tree, "rev-list", "--merges", f"{since}..{head}", f"^{base}").split()  # the branch's own, none of `main`'s
    if not merges:
        return False
    if any(git_out(tree, "show", "--remerge-diff", "--format=", "--name-only", m) for m in merges):
        return True
    ours = [n for n in git_out(tree, "diff", "--name-only", "-z", "--no-renames", f"{base}...{since}").split("\0") if n]
    if not ours:
        return False
    came = (git_out(tree, "merge-base", since, base), git_out(tree, "merge-base", head, base))
    return changed_lines(tree, ["diff", "--numstat", "--no-renames", *came, "--", *ours]) > REVIEW_BIG


def first_round(item, head):
    """(round, since, big) of the first review of a Vibe stage. A change after a finished review starts at round 2, on
    the commits after it (`commands/review.md` → Rounds). `big`: over `REVIEW_BIG` changed lines of its own, so Opus
    runs that round."""
    v, since = item["vibe"], (item.get("earlierReview") or {}).get("head")
    if not since or item["chat"].get("stage") != "change":
        return 1, None, False
    tree, base = v["worktree"], f"origin/{v['base']}"
    if not_in_head(tree, since, head) or merged_over(tree, base, since, head):
        return 1, None, False
    own = ["log", "--no-merges", "--format=", "--numstat", "--no-renames", f"{since}..{head}", f"^{base}"]
    return 2, since, changed_lines(tree, own) > REVIEW_BIG


def text_seen(item, head):
    """What a round that reads the PR's text saw: the head and the text."""
    text = read(item_file(item["key"], "pr-body.md")).replace("\r\n", "\n").strip()
    return [head, hashlib.sha256(text.encode("utf-8")).hexdigest()]


def vibe_first_review(state, item):
    """Starts the stage's first review round, which is round 1, or round 2 for a late change (`first_round`): on Vibe, or
    as a Claude chat once its account may take it."""
    v, key = item["vibe"], item["key"]
    if os.path.exists(old := item_file(key, "result.old.json")):
        os.remove(old)  # Vibe's own rounds read further, so a change chat after them is not told an older head
    head = head_of(item)
    n, since, big = first_round(item, head)
    own = since and git(v["worktree"], "rev-list", "--no-merges", f"{since}..{head}", f"^origin/{v['base']}")
    if own and own[0] != 0:
        raise RuntimeError(f"git rev-list failed: {own[2][:150]}")
    if own and not own[1]:
        v.update({"round": n, "reviewed": since, "firstFindings": item["earlierReview"].get("findings")})
        vibe_end_review(state, item)
        return note_line(item, f"no commit of its own since the review finished at {since[:8]}: no new round")
    v["big"] = big
    if not big and (n > 1 or review1_on_vibe(item)):  # a later round runs on Vibe unless the late change is big
        v.pop("reviewWait", None)
        prompt = reviewer_prompt(item, v, n, head, since)  # before the state changes, as in vibe_fixed
        v.update({"round": n, "reviewed": head})
        if n == 1:
            v["textRead"] = text_seen(item, head)
        return vibe_launch(item, f"review{n}", prompt, thinking="max", readonly=True)
    # This round is a Claude chat: it waits while that account may not take it
    problem = review_hold(state, item)
    if problem:
        if v.get("reviewWait") != problem[0]:
            v["reviewWait"] = problem[0]
            log(f"{key}: the Claude review of round {n} waits: {problem[1]}")
        return
    v.pop("reviewWait", None)
    claude_review_launch(state, item, head)


def claude_review_done(state, item):
    v = item["vibe"]
    if v["last"].get("limited"):  # the Claude round hit the usage limit: a new review, once its account may take it
        return vibe_first_review(state, item)
    path = os.path.join(v["run"], "claude.json")
    data = load_json(path, None)
    text = str(data.get("result") or "") if isinstance(data, dict) else ""
    if isinstance(data, dict) and data.get("is_error") and LIMIT.match(text):
        reset = reset_time(text, datetime.fromtimestamp(os.path.getmtime(path), timezone.utc))  # read as of when it ran
        until = reset + AFTER_RESET if reset else None
        if not until or utcnow() < until:
            limit_hit(state, item, text, reset, until, v["last"].get("account") or PRIMARY)
            item.pop("limited", None)  # no chat to resume: with no reset time, the next review is the try
        v["last"]["limited"] = True
        return vibe_first_review(state, item)
    if not isinstance(data, dict) or data.get("is_error") or not REPORT_HEAD.search(str(data.get("result") or "")):
        if _tick["early"]:
            return  # the normal tick counts it and starts the review again, so both tries are not spent in seconds
        v["reviewFails"] = v.get("reviewFails", 0) + 1
        log(f"{item['key']}: the Claude review round {v['round']} gave no report ({v['reviewFails']})")
        if v["reviewFails"] >= 2:
            return vibe_hold(state, item, f"the round {v['round']} review (Claude Opus) gave no report; see {v['run'].replace(chr(92), '/')}", retry="review")
        return claude_review_launch(state, item, v["reviewed"])
    v.pop("reviewFails", None)
    if v.get("costed") != v["run"]:  # once, also when a later step of this report has to run again
        v["costed"] = v["run"]
        usage = data.get("modelUsage") or {}
        rec = {"stage": "review", "chat": f"{item['chat']['id']}-r{v['round']}", "usd": round(float(data.get("total_cost_usd") or 0), 2),
               "models": {m: {"usd": round(float(u.get("costUSD") or 0), 2), "out": int(u.get("outputTokens") or 0)}
                          for m, u in usage.items()},
               **chat_account(v["last"].get("account") or PRIMARY)}
        add_cost_details(rec, item, data, v["last"].get("account") or PRIMARY, f"the round-{v['round']} review chat")
        item.setdefault("costs", []).append(rec)
        save_cost_row(log(f"{item['key']}: chat {rec['chat']} cost {cost_text(rec)}"))
    vibe_reviewed(state, item, data["result"])


def vibe_reviewed(state, item, text):
    """A review round's report: finish the review, or hand the findings to a fix run."""
    v, n = item["vibe"], item["vibe"]["round"]
    if not REPORT_HEAD.search(text):
        if _tick["early"]:
            return  # as for a Claude review: the normal tick counts it
        v["badReports"] = v.get("badReports", 0) + 1
        if v["badReports"] >= 2:
            return vibe_hold(state, item, f"the round {n} review gave no report in the reviewer's format; see {v['run'].replace(chr(92), '/')}", retry="review")
        last = v["last"]
        return vibe_launch(item, v["phase"], last["prompt"], resume=last.get("resume"), thinking=last["thinking"], readonly=True)
    v.pop("badReports", None)
    rep = load_module("vibe_run", VIBE_RUN).findings(text)
    fs = rep["findings"]
    if v.get("firstFindings") is None:  # the first round this stage ran: round 2 for a late change
        v["firstFindings"] = len(fs)
    introduced = [f for f in fs if f["introduced"]]
    # A fix that did not hold: from round VIBE_ROUNDS on it gets another round, and after MAX_ROUNDS a Claude chat
    still = n >= VIBE_ROUNDS and any(f["again"] and not docs_finding(f) for f in introduced)
    seen = seen_items(rep)
    if still and n >= MAX_ROUNDS:
        return vibe_hand_over(state, item, introduced, seen)
    if not introduced and (not seen or seen_file(item["repo"])):  # nothing to fix: the loop ends the review without a model
        if seen:
            add_seen(item, v, seen)
        vibe_end_review(state, item)
        v["previous"] = introduced
        return note_line(item, f"review round {n} found nothing to fix at {v['reviewed'][:8]}")
    code = [f for f in introduced if not is_pr_text(f)]
    # No review after this fix. Round 3 comes only after a serious code finding in round 2 (commands/review.md → Rounds)
    v["lastFix"] = (not code or n >= VIBE_ROUNDS and not still
                    or n == 2 and not any(not docs_finding(f) and serious_finding(f) for f in introduced))
    v["fixChecks"] = v["lastFix"] and any(not outside_repo_finding(f, item) for f in code)  # else nothing is committed
    # vibe_fixed: a code finding needs a commit after this head. A docs or comment finding may be dropped: it never holds a PR,
    # and neither may one whose fix lives outside the repo: its fix run commits nothing
    v["fixFrom"] = v["reviewed"] if any(not docs_finding(f) and not outside_repo_finding(f, item) for f in code) else None
    # Not `fixFrom`: an answer of mine clears that one, also when the round had a code finding
    v["textOnly"] = all(docs_finding(f) for f in introduced)
    v.pop("fixAgain", None)
    vibe_next(state, item, {"phase": f"fix{n}", "prompt": fix_prompt(item, v, rep)})
    v["previous"] = v.get("previous", []) + [dict(f, round=n) for f in introduced]  # after the start: a start that raises reads this report again, and adds these findings once


def vibe_hand_over(state, item, findings, seen):
    """A fault is still open after round MAX_ROUNDS: a Claude change chat gets the findings, and fixes them or asks."""
    v, key = item["vibe"], item["key"]
    claims = v.get("claims") or {}
    path = item_file(key, "open-findings.md")  # not in FILES: it stays for the new chat
    lines = [f"- {f['sev']} {f['section']} `{f['file']}{':' + str(f['line']) if f['line'] else ''}`: {f['text']}" for f in findings]
    keep = "keep in result.json what still holds"
    for title, extra in ((f"Watch-outs of the build ({keep})", claims.get("watchOut")),
                         (f"Steps after the merge ({keep})", claims.get("afterMerge")),
                         ("Seen nearby (write these in the note)", None if seen_file(item["repo"]) else seen)):
        if extra:
            lines += ["", f"{title}:", *(f"- {x}" for x in extra)]
    if seen and seen_file(item["repo"]):
        add_seen(item, v, seen)
    write(path, f"# Open after review round {v['round']}\n\n" + "\n".join(lines) + "\n")
    request = STILL_REQUEST.format(n=v["round"], findings=path.replace("\\", "/"), branch=v["branch"],
                                   worktree=v["worktree"].replace("\\", "/"), head=v["reviewed"][:12])
    if item.get("request"):
        request += f"\n\nThe change asked for: {item['request']}"
    vibe_record_cost(item)
    note_line(item, f"review round {v['round']} still found a fault at {v['reviewed'][:8]}: a Claude change chat takes the PR")
    entry = entry_of(item, "change")
    entry.update({"pr": v["pr"], "request": request, "builder": "claude",
                  "builderWhy": f"a fault was still open after {v['round']} Vibe review rounds, decided by the loop"})
    save_json(item_file(key, "result.old.json"), {"reviewedTo": v["reviewed"]})  # Vibe wrote no result.json of its own
    requeue(state, item, entry, front=True)


def vibe_end_review(state, item):
    """No review round is left: publish, after the repo's checks when they have not passed at this head yet."""
    v = item["vibe"]
    if v.get("checked") != head_of(item):
        return vibe_next(state, item, {})
    vibe_finalize(state, item)


def vibe_dotnet_saved(state, item, ex):
    """Adds the retried checks to the saved post-Vibe result and continues that step, without starting Vibe again."""
    v = item["vibe"]
    saved = v["dotnetSaved"]
    path = os.path.join(saved["run"], "exit.json")
    original = load_json(path, None)
    if original is None:
        raise RuntimeError(f"the saved Vibe result is missing: {path}")
    original["kind"] = "ok"
    original.pop("ensurePhase", None)
    original.pop("error", None)
    original["checks"] = ex.get("checks") or {"ran": False}
    original["ended"] = ex.get("ended") or original.get("ended")
    if not original["checks"].get("ok"):
        last = (original["checks"].get("tail", "").splitlines() or [""])[-1]
        original.setdefault("problems", []).append(f"the repo's checks fail after the run: {last}".rstrip(": "))
    save_json(path, original)
    if original["kind"] == "ok" and not original.get("problems"):
        load_module("vibe_run", VIBE_RUN).drop_copies(saved["run"])
    v.pop("dotnetSaved")
    v.update(saved)
    item["chat"]["pid"] = saved.get("pid")
    return vibe_step(state, item, False)


def vibe_checked(state, item):
    """The checks of `checks_launch` ended: publish, or hand the failure to one last fix run, whose own checks then decide."""
    v = item["vibe"]
    ex = load_json(os.path.join(v["run"], "exit.json"), None)
    if ex is None:
        if _tick["early"]:
            return  # the normal tick counts it and runs the checks again
        if v.pop("checksAgain", None):
            return vibe_hold(state, item, f"the checks ended twice with no result; see {v['run'].replace(chr(92), '/')}", retry=True)
        v["checksAgain"] = True
        return vibe_next(state, item, {})
    if v.get("measured") != v["run"]:  # this step runs again when the publish after it fails
        v["measured"] = v["run"]
        keep_peak(state, item, ex)
    if ensure_dotnet_hold(state, item, ex):
        return
    if v.get("dotnetSaved"):
        return vibe_dotnet_saved(state, item, ex)
    if ex["checks"]["ok"]:
        v["checked"] = head_of(item)
        return vibe_finalize(state, item)
    v.update({"lastFix": True, "fixChecks": True, "fixFrom": None})
    what = f"The review found nothing more, but the repo's checks fail. The end of their output:\n\n```\n{ex['checks']['tail']}\n```"
    vibe_next(state, item, {"phase": f"fix{v['round']}", "prompt": fix_text(item, v, what)})
    v["checksFix"] = True  # the one fix run for failing checks: when its own fail too, the stage stops


def vibe_fixed(state, item):
    v, key = item["vibe"], item["key"]
    if v.get("fixFrom") and head_of(item) == v["fixFrom"]:  # code findings are open and nothing was committed
        if _tick["early"]:
            return  # the normal tick runs it again, or holds the stage
        if not v.get("fixAgain"):
            v["fixAgain"] = True
            log(f"{key}: the {v['phase']} run committed nothing: running it again")
            last = v["last"]
            return vibe_launch(item, v["phase"], last["prompt"] + NO_COMMIT, resume=last.get("resume"), thinking=last["thinking"])
        return vibe_hold(state, item, f"the {v['phase']} run committed nothing twice while code findings are open; see {v['run'].replace(chr(92), '/')}")
    claims = load_json(item_file(key, "vibe-result.json"), None)
    if isinstance(claims, dict):  # the fix run may have written it again, with a new watch-out
        if claims_a_pr(state, item, claims):
            return
        take_claims(item, claims)
    vibe_push(item)
    push_body(item)
    # an extra run for the pictures or a Vibe check that changed no code: the review stands
    if head_of(item) in (v.get("screensFrom"), v.get("vibeCheckFrom")):
        return vibe_end_review(state, item)
    if v.get("lastFix") or head_of(item) == v["reviewed"]:  # no commit: each finding was dropped or settled, nothing to review
        return vibe_end_review(state, item)
    n, head = v["round"] + 1, head_of(item)
    since = v["reviewed"]
    if v.get("textOnly") and docs_only(v["worktree"], since, head):  # text findings fixed in docs alone: no new review
        vibe_end_review(state, item)
        return note_line(item, f"review round {v['round']} had only text findings and their fix changed only docs: no new round")
    prompt = reviewer_prompt(item, v, n, head, since)  # before the state changes: a failure here (git) retries this step, not the publish
    v.update({"round": n, "reviewed": head})
    vibe_launch(item, f"review{n}", prompt, thinking="max", readonly=True)


def start_text_check(item, head):
    """Starts the last check of the PR's text, once, on Vibe. False when there is none to do: it ran, the PR has no text,
    or neither the head nor the text changed since a round that read it."""
    v, path = item["vibe"], item_file(item["key"], "pr-body.md")
    if v.get("textChecked"):
        return False
    body = gh_pr(v["pr"], "body").get("body") or ""  # as it is on GitHub: a Claude chat may have written it
    if not body.strip():
        return False
    write(path, body.replace("\r\n", "\n"))
    v["bodyHash"] = text_hash(path)
    if v.get("textRead") == text_seen(item, head):
        return False
    prompt = reviewer_text(text_brief(item, v, head, path))
    vibe_launch(item, "reviewtext", prompt, thinking="max", readonly=True)
    v["textHead"] = head  # what both text steps must leave as it is
    v["textChecked"] = True  # after the start: when it raises, the step runs again
    return True


TEXT_PHASES = ("reviewtext", "fixtext")


def text_run(item):
    """True for a PR text step that left the code as it was: its failure holds nothing. The read-only check is looked at
    too: a run that ended with no `exit.json` was never compared with what it should have left."""
    v = item["vibe"]
    if v["phase"] not in TEXT_PHASES:
        return False
    code, out, err = git(v["worktree"], "status", "--porcelain")
    if code != 0:  # unknown is not changed: the step is looked at again
        raise RuntimeError(f"git status failed: {err[:150]}")
    return not out and head_of(item) == v.get("textHead")


def named(findings):
    """Each finding whole, on one line: what a watch-out leaves open must still be readable."""
    return "; ".join(f"{f['sev']} `{f['file']}{':' + str(f['line']) if f['line'] else ''}`: {' '.join(f['text'].split())}"
                     for f in findings)


def text_unchecked(state, item, why):
    """The PR text check or its fix run did not finish. The code is reviewed, so it holds nothing: the review ends as
    usual (`vibe_finalize`), and a watch-out says so."""
    v = item["vibe"]
    log(f"{item['key']}: the {v['phase']} step did not finish, so the PR text stays as it is: {why}")
    said = (f"The fix of the PR text did not finish ({why[:200]}). Still open: {v.get('textOpen', '')}" if v["phase"] == "fixtext"
            else f"The last check of the PR text did not finish: {why[:200]}")
    v["textFailed"] = [said]
    vibe_finalize(state, item)


def vibe_text_checked(state, item, text):
    """The report of the last check of the PR's text: its findings are fixed once, in a run that no round follows."""
    v = item["vibe"]
    if not REPORT_HEAD.search(text):
        if _tick["early"]:
            return  # as for a round: the normal tick counts it
        v["badReports"] = v.get("badReports", 0) + 1
        if v["badReports"] >= 2:
            return text_unchecked(state, item, f"it gave no report in the reviewer's format, see {v['run'].replace(chr(92), '/')}")
        last = v["last"]
        return vibe_launch(item, v["phase"], last["prompt"], resume=last.get("resume"), thinking=last["thinking"], readonly=True)
    v.pop("badReports", None)
    rep = load_module("vibe_run", VIBE_RUN).findings(text)
    wrong = [f for f in rep["findings"] if f["introduced"] and is_pr_text(f)]
    other = [f for f in rep["findings"] if f["introduced"] and not is_pr_text(f)]
    if other:  # no code round follows, so no run changes code here: I see it before I merge (kept apart from `claims`,
        # which the text fix run reads anew from vibe-result.json)
        v["textLeft"] = [f"The PR text check also named, not fixed or reviewed: {named(other)}"]
    if not wrong:
        head = head_of(item)
        vibe_finalize(state, item)  # first: a step that fails runs again, and the note gets its line once
        return note_line(item, f"the PR text check found nothing to fix at {head[:8]}")
    v.update({"lastFix": True, "fixChecks": False, "fixFrom": None, "textOpen": named(wrong)})
    vibe_next(state, item, {"phase": "fixtext", "prompt": fix_prompt(item, v, {**rep, "findings": wrong})})


def vibe_finalize(state, item):
    """The review is over: publish the PR unless a step of yours holds it, write result.json with the head the review
    ended at, and finish the stage."""
    v, key = item["vibe"], item["key"]
    vibe_push(item)
    head = head_of(item)
    why = screens_refusal(item, v["worktree"], v["base"], head)
    if why:
        if v.get("screensFrom"):
            v["last"] = {}  # no step to repeat: `answer` gives Vibe one more fix run, with your text
            return vibe_hold(state, item, why)
        v.update({"fixChecks": True, "fixFrom": None, "lastFix": v["round"] >= MAX_ROUNDS})
        vibe_next(state, item, {"phase": f"fix{v['round']}", "prompt": screens_prompt(item, v, why), "resume": v["session"]})
        v["screensFrom"] = head  # after the start: when it raises, the step runs again and Vibe still gets its run
        return
    why = vibe_checks().refusal(HOME, key)
    if why:  # one more fix run, as for screens: it runs the check again or asks; then the PR waits for you
        if v.get("vibeCheckFrom"):
            v["last"] = {}  # no step to repeat: `answer` gives Vibe one more fix run, with your text
            return vibe_hold(state, item, f"the PR stays a draft: {why}")
        v.update({"fixChecks": True, "fixFrom": None, "lastFix": v["round"] >= MAX_ROUNDS})
        prompt = (f"Autopilot, {item['title']}: the PR stays a draft: {why}. In a run started by the loop you ask through "
                  f"questions.json; change only what the check shows is wrong, and commit it.\n\n{vibe_run_rules(item, v)}")
        vibe_next(state, item, {"phase": f"fix{v['round']}", "prompt": prompt, "resume": v["session"]})
        v["vibeCheckFrom"] = head  # after the start: when it raises, the step runs again and Vibe still gets its run
        return
    if start_text_check(item, head):  # last, so it reads the head that gets published
        return
    claims = v.get("claims") or {}
    watch = claims.get("watchOut", []) + v.get("textLeft", []) + v.get("textFailed", [])
    publish = not held_step({"watchOut": watch})  # with a step of yours it stays a draft (`keep_held_draft`)
    if publish:
        code, out, err = ready_pr(item["repo"], v["pr"])
        if code != 0 and gh_pr(v["pr"]).get("state") != "MERGED":  # merged while the review ran: finish_stage tells
            raise RuntimeError(f"gh pr ready failed: {(err or out)[:200]}")
    note = claims.get("note") if claims.get("note") and os.path.isfile(str(claims.get("note"))) else (item.get("note") or "")
    note = str(note).replace("\\", "/")  # a hand-over chat may copy the path into a Git Bash command
    save_json(item_file(key, "result.json"), {
        "stage": item["chat"]["stage"], "note": note, "pr": v["pr"], "branch": v["branch"], "base": v["base"],
        "published": publish, "draftBecause": "", "reviewClean": head, "reviewedTo": v["reviewed"],
        "reviewFindings": v.get("firstFindings") or 0, "watchOut": watch,
        "afterMerge": claims.get("afterMerge", [])})
    vibe_record_cost(item)
    vb = (state.get("vibe") or {}).get(item["repo"])
    if vb:
        vb["failovers"] = 0  # a Vibe stage that ended well ends the run of failovers
    v["pid"] = None
    finish_stage(state, item)


def vibe_record_cost(item, failover=None):
    """One cost row for the stage's Vibe runs: tokens and a list-price estimate, never money spent."""
    v = item.get("vibe") or {}
    t = v.get("tokens") or {}
    if v.get("recorded") or not (t.get("input") or t.get("output")):
        return
    v["recorded"] = True
    model = v.get("model") or "mistral-5-0-flash"
    rec = {"stage": item["chat"]["stage"], "chat": f"vibe-{(v.get('firstSession') or item['chat']['id'])[:8]}",
           "usd": round(v["usd"], 2), "models": {model: {"usd": round(v["usd"], 2), "out": t.get("output", 0)}},
           "account": VIBE, "estimate": True, "tokens": dict(t)}
    if failover:
        rec["failover"] = failover
    if isinstance(v.get("firstFindings"), int):
        rec["findings"] = v["firstFindings"]
    item.setdefault("costs", []).append(rec)
    save_cost_row(log(f"{item['key']}: chat {rec['chat']} cost {cost_text(rec)}"))


def note_line(item, text):
    """A line in the note's `## Progress`, when the note is in RS.AI's projects/ (it syncs, no PR). A note in a repo is
    left alone: it is part of a branch."""
    p = item.get("note") or ""
    if not os.path.isfile(p) or not in_notes(p):
        return
    # Only a progress line: when the note is not UTF-8, the step that writes it goes on, and the note stays as it is
    if not add_line(p, "Progress", f"- {datetime.now():%Y-%m-%d %H:%M} RS Autopilot: {text}"):
        log(f"{item['key']}: {p} is not UTF-8, so it did not get this line: {text}")


def add_line(path, heading, line):
    """Adds `line` at the end of the `## {heading}` part of a Markdown file, which gets that part when it has none.
    False when the file is not UTF-8."""
    try:
        body = Path(path).read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return False
    nl = "\r\n" if "\r\n" in body else "\n"
    m = re.search(rf"^## {heading}[ \t]*\r?$", body, re.MULTILINE)
    if m:
        nxt = re.search(r"^## ", body[m.end():], re.MULTILINE)
        at = m.end() + nxt.start() if nxt else len(body)
        body = body[:at].rstrip("\r\n") + nl + line + nl + (nl if nxt else "") + body[at:]
    else:
        body = body.rstrip("\r\n") + nl + nl + f"## {heading}" + nl + line + nl
    Path(path).write_bytes(body.encode("utf-8"))
    return True


def used_up(why):
    """True when a run failed because Vibe's week is used up, and a fresh reading of the plan says so too: no build then starts
    on Vibe until the reset."""
    if not load_module("vibe_run", VIBE_RUN).WEEK_SPENT.search(why):
        return False
    try:
        if not vibe_spent():
            load_module("vibe_plan", VIBE_PLAN).read_usage(HOME)
    except Exception as e:  # noqa: BLE001  no reading: it counts as any failover
        log(f"vibe plan usage: not read after a used-up week: {e}")
    return bool(vibe_spent())


def vibe_failover(state, item, stage, kind, why):
    """Vibe cannot do the stage: queue it again at the front on Sonnet (a build still follows the repo order), with the
    FAILOVER line in the log only (RS.AI docs/autopilot.md, The Vibe builder). Never for a finding: those go through the
    review rounds. After VIBE_BREAKER failovers in a row in one repo Vibe is paused there. Returns True: the stage is in
    line again."""
    key, repo, v = item["key"], item["repo"], item.get("vibe") or {}
    kill_tree(v.get("pid"))
    where = v.get("phase") or stage
    vibe_record_cost(item, failover=kind)
    vb = state.setdefault("vibe", {}).setdefault(repo, {})
    # A worktree or `gh` problem, the repo's `.vibe`, or a plan that is used up is no Vibe outage: it goes to Sonnet, but is
    # no step to the pause
    if kind not in ("setup", "project-files") and not used_up(why):
        vb["failovers"] = vb.get("failovers", 0) + 1
    pr = v.get("pr") or item.get("pr")
    next_stage = "change" if pr else stage
    acct = stage_claude_account(state, item, next_stage)
    wait = hold_wait(state, item, next_stage, acct)
    then = f"goes to Sonnet and waits: {wait}" if wait else "runs on Sonnet instead"
    line = f"Vibe failed at {where} ({kind}: {why[:200]}); the {stage} stage {then}"
    report(state, f"failover:{key}:{now_iso()}", "FAILOVER", f"{key} ({label(item)}): {line}", key, inbox=False)
    if vb.get("failovers", 0) >= VIBE_BREAKER and not vb.get("paused"):
        vb["paused"] = now_iso()
        report(state, f"vibe-paused:{repo}", "PAUSED", f"paused Vibe in {repo}: {VIBE_BREAKER} failovers in a row, so its builds "
               f"go to Sonnet until `python autopilot.py vibe-resume --repo {repo}`")
    note_line(item, line)
    info = {"kind": kind, "phase": where, "why": why[:200], "branch": v.get("branch") or "", "worktree": (v.get("worktree") or "").replace("\\", "/")}
    entry = entry_of(item, next_stage)
    entry.update({"builder": "claude", "failover": info,
                  "builderWhy": f"an earlier Vibe failover ({kind}, at {where}), decided by the loop"})
    if pr:
        asked = f"\n\nThe change asked for: {item['request']}" if item.get("request") else ""
        request = FAILOVER_REQUEST.format(**info) + asked if info["branch"] else item.get("request")
        entry.update({"pr": pr, "request": request})
    requeue(state, item, entry, front=True)
    return True


def vibe_resume(state, item, text):
    """`answer` for a Vibe stage: the answers go to a new run that resumes the Vibe session, or the step runs again."""
    v = item["vibe"]
    retry = v.pop("holdRetry", None)
    if retry:
        for k in ("stepFails", "reviewFails", "badReports", "tickFails"):
            v.pop(k, None)
        if retry != "review":
            v["noPlace"] = True  # it gave its place up while held: a run that the step starts waits for one
            return True  # the step's own result is still there: the next tick redoes it
        try:
            if v["last"].get("claude"):
                claude_review_launch(state, item, v["reviewed"])
            else:
                last = v["last"]
                vibe_launch(item, v["phase"], last["prompt"], resume=last.get("resume"), thinking=last["thinking"], readonly=True)
        except (OSError, subprocess.SubprocessError) as e:
            report(state, f"resume:{item['key']}:{item['chat']['id']}:{now_iso()}", "NOTE",
                   f"{label(item)}: starting the review again failed: {e}", item["key"])
            return False
        return True
    if not v.get("priceHold"):  # after a price limit the findings are still open
        v["fixFrom"] = None  # your answer settles an open finding: the fix run may end with no commit
    ans = os.path.join(vibe_dir(item), f"answers-{v['runs'] + 1}.md")
    write(ans, text)
    prompt = (f"Autopilot, {item['title']} ({item['chat']['stage']}): the answers to your questions are in `{ans.replace(chr(92), '/')}`. "
              f"Read them, then carry on where you stopped.")
    last = v.get("last") or {}  # empty after a checks run and at the screens hold: your text goes to a fix run
    phase = v["phase"] if last else f"fix{v['round']}"
    try:
        if last.get("claude"):
            claude_review_launch(state, item, v["reviewed"])
        elif last.get("readonly"):  # a review takes no place
            vibe_launch(item, phase, prompt, resume=v["session"], thinking=last["thinking"], readonly=True)
        else:
            vibe_next(state, item, {"phase": phase, "prompt": prompt, "resume": v["session"],
                                    "thinking": last.get("thinking", "high")})
    except (OSError, subprocess.SubprocessError) as e:
        report(state, f"resume:{item['key']}:{item['chat']['id']}:{now_iso()}", "NOTE",
               f"{label(item)}: starting the Vibe run again failed: {e}", item["key"])
        return False
    return True


def cmd_vibe_resume(repo):
    """Ends the pause of Vibe in a repo (the circuit breaker) and the count of failovers."""
    repo = os.path.normpath(os.path.abspath(repo))
    with Locked():
        state = load()
        vb = (state.get("vibe") or {}).get(repo)
        if not vb:
            sys.exit(f"Vibe is not paused in {repo} and has no failovers on record.")
        vb.pop("paused", None)
        vb["failovers"] = 0
        unreport(state, f"vibe-paused:{repo}")
        save(state)
    log(f"Vibe resumed in {repo} by hand")
    print(f"Vibe builds are on again in {repo}.")


# --- The loop ------------------------------------------------------------------------------------------------------

def is_update(entry):
    """True for an item or an entry in line that is an update chat: `offer_update` sets `update` on it. A `--change` of mine
    is no update, also on a PR that had one (it keeps `updatedMain`, but not `update`)."""
    return bool(entry.get("update")) and "change" in (entry.get("stage"), entry.get("from"))


def uncapped(repo, stage):
    """True for a build or change of RS.AI itself: its tests need little memory, so no place, build or run limit holds
    or counts it."""
    return stage in ("build", "change") and is_rs(repo)


_small = {}  # repo -> small_repo's answer, for one tick: the answer reads files, and each entry in line asks for it


def small_repo(repo):
    """True when the repo's notes say its tests need SMALL_GB or less (`Test memory: {n} GB`)."""
    if repo not in _small:
        _small[repo] = read_small(repo)
    return _small[repo]


def read_small(repo):
    if not own_repo(repo):
        return False
    try:
        m = TEST_MEMORY.search(read(notes_readme(repo)))
    except ValueError:  # not UTF-8
        return False
    return bool(m) and float(m[1]) <= SMALL_GB


def measure_flag(item):
    """`--measure` for a checks run of a repo of mine whose `Test memory:` line has no measured date, or one of
    MEASURE_EVERY ago. A stage tries it once."""
    repo = item["repo"]
    if item["vibe"].get("measureTried") or is_rs(repo) or not own_repo(repo):
        return []
    try:
        m = MEASURED.search(read(notes_readme(repo)))
        due = not m or local_now().date() - datetime.fromisoformat(m[1]).date() >= MEASURE_EVERY
    except ValueError:  # not UTF-8, or no such date
        return []
    return ["--measure"] if due else []


def keep_peak(state, item, ex):
    """Writes the memory peak that a passed checks run measured as the repo's `Test memory:` line, with a NOTE when the
    repo had none or crosses SMALL_GB. A failure here is logged: it never stops the stage."""
    checks, repo = ex.get("checks") or {}, item["repo"]
    if why := checks.get("peakError"):
        log(f"{item['key']}: the memory of the checks is not measured: {why}")
    peak = checks.get("peakGb")
    if why or peak:
        item["vibe"]["measureTried"] = True
    if not peak:
        return
    name, path = os.path.basename(os.path.normpath(repo)).lower(), notes_readme(repo)
    line = f"Test memory: {peak} GB (measured {local_now().date().isoformat()})"
    try:
        body = Path(path).read_bytes().decode("utf-8")
        old = TEST_MEMORY.search(body)
        if old:
            end = re.compile(r"[^\r\n]*").match(body, old.start()).end()
            Path(path).write_bytes((body[:old.start()] + line + body[end:]).encode("utf-8"))
        elif command := re.search(r"^Builder checks:[^\r\n]*", body, re.MULTILINE | re.IGNORECASE):
            nl = "\r\n" if "\r\n" in body else "\n"
            Path(path).write_bytes((body[:command.end()] + nl + line + body[command.end():]).encode("utf-8"))
        elif not add_line(path, "Builder checks", line):
            raise UnicodeError("not UTF-8")
    except (OSError, UnicodeError) as e:
        log(f"{item['key']}: {path} did not get `{line}`: {e}")
        return
    _small.pop(repo, None)
    if old and (float(old[1]) <= SMALL_GB) == (peak <= SMALL_GB):
        return
    size = "small: its builds take no place" if peak <= SMALL_GB else "big: its builds take a place"
    report(state, f"memory:{name}:{now_iso()}", "NOTE", f"{name} is {size} (`{line}` in {path})", item["key"])


GAME_PREPARE = timedelta(minutes=15)


def next_morning(local):
    """The first NIGHT_TO:00 local after `local`."""
    day = local.date() if local.hour < NIGHT_TO else local.date() + timedelta(days=1)
    return datetime(day.year, day.month, day.day, NIGHT_TO).astimezone()


GAME_USAGE = "game takes: now | HH:MM | done (local 24-hour time)"


def game_times(what, now):
    """The preparation window as UTC datetimes. `what` is `now` or a local 24-hour HH:MM.
    A time before the current minute means its next occurrence. An explicit time starts 15 minutes before the game; `now`
    starts at the current time. The window ends at the first 09:00 local after the game."""
    local = now.astimezone().replace(tzinfo=None)  # naive local time: astimezone() applies the right DST offset
    if what == "now":
        at = local
    else:
        t = datetime.strptime(what, "%H:%M")  # raises ValueError for anything else
        at = local.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if at < local.replace(second=0, microsecond=0):
            at += timedelta(days=1)
    start = local if what == "now" else at - GAME_PREPARE
    end = next_morning(at).astimezone(timezone.utc)
    return start.astimezone(timezone.utc), end


def game_window(state):
    """The (start, end) of the game window, or None when there is none or it is over."""
    if not (record := state.get("game")):
        return None
    start, end = parse_utc(record["from"]), parse_utc(record["until"])
    return (start, end) if utcnow() < end else None


def game_active(state):
    """Whether game mode holds the build/change cap at 1 now."""
    window = game_window(state)
    return bool(window) and utcnow() >= window[0]


def cmd_game(what):
    """`game now|HH:MM|done`: prepare for a local game time, or end game mode at once."""
    if what == "done":
        with Locked():
            state = load()
            state.pop("game", None)
            save(state)
        log("game mode off, by hand")
        print("Game mode is off.")
        return
    now = utcnow()
    try:
        start, end = game_times(what, now)
    except ValueError:
        sys.exit(GAME_USAGE)
    with Locked():
        state = load()
        state["game"] = {"from": iso(start), "until": iso(end)}
        save(state)
    log("game mode set, by hand")
    print(f"Game mode is {'on' if now >= start else 'scheduled'} from {when(start)} local until "
          f"{when(end)} local.")


def run_cap(state):
    """How many build and change chats may work at once: MAX_RUNS, but 1 while memory is low or game mode is active."""
    return 1 if game_active(state) or (state.get("memory") or {}).get("low") else MAX_RUNS


def takes_places(state, repo):
    """Whether a build or change of `repo` counts against `run_cap`: a big repo's always, a small one's only at a cap of 1,
    RS.AI's never."""
    return not is_rs(repo) and (run_cap(state) == 1 or not small_repo(repo))


def holds_place(item):
    """Whether a build or change item holds a place now: not while it waits for you, for its review or for a place."""
    if item.get("held") or item.get("asking") or item.get("chatState") == "blocked":
        return False
    v = item.get("vibe") if vibe_item(item) else None
    return not v or not (v.get("queued") or v.get("noPlace") or v.get("reviewWait")
                         or str(v.get("phase")).startswith("review"))


def placed_items(state):
    """The build and change items that count against `run_cap`."""
    return [i for i in state["items"].values() if i["stage"] in ("build", "change") and takes_places(state, i["repo"])]


def runs_open(state):
    """How many places are taken: by build and change items that work now, Claude and Vibe together."""
    return sum(1 for i in placed_items(state) if holds_place(i))


def queued_runs(state):
    """(when it began to wait, key) of each Vibe run that waits for a place (`vibe_next`). One held for you does not wait."""
    return [(i["vibe"]["queued"]["at"], i["key"]) for i in placed_items(state)
            if vibe_item(i) and (i.get("vibe") or {}).get("queued") and not i.get("held")]


def place_free(state, item):
    """Whether a run of `item`, which holds no place, may start now. The runs that have waited longer go first."""
    if not takes_places(state, item["repo"]):
        return True
    since = (item["vibe"].get("queued") or {}).get("at")
    ahead = sum(1 for q in queued_runs(state) if q[1] != item["key"] and (not since or q < (since, item["key"])))
    return runs_open(state) + ahead < run_cap(state)


def runs_full(state, repo, queued=0):
    """Why no new build or change of `repo` may start now, as a few words; "" when one may. A run that waits for a place
    goes first (`queued_runs`). `queued`: entries in line that start first and take a place."""
    if not takes_places(state, repo):
        return ""
    cap = run_cap(state)
    if runs_open(state) + len(queued_runs(state)) + queued < cap:
        return ""
    if cap == 1:
        return "game mode is on: 1 build or change works at a time" if game_active(state) else \
            "memory is low: 1 build or change works at a time"
    return f"{MAX_RUNS} builds and changes of big repos work or wait for a place"


def builds_open(state):
    """The Claude build chats open: at work, waiting on you, held or blocked. A change or update chat is no build, and a
    Vibe build is never counted: it spends no Claude usage. Nor is an RS.AI build or a small repo's,
    or one that waits for you to unlock a device."""
    return sum(1 for i in state["items"].values()
               if i["stage"] == "build" and not vibe_item(i) and not is_rs(i["repo"]) and not small_repo(i["repo"])
               and not waits_for_device(i))


def claude_builds_full(state, repo):
    """Whether MAX_BUILDS holds a new Claude build of `repo` back: never one of a small repo."""
    return builds_open(state) >= MAX_BUILDS and not small_repo(repo)


def waits_for_build(item):
    """True for a design that is done and waits for its build (`finish_stage` marks it, `start_next` starts it): it runs
    nothing, so it takes no design place and no working place, only an open place."""
    return item["stage"] == "design" and bool(item.get("buildWait"))


def room_for(features, lim, queued, update):
    """True when `features` (items) leave room under the limits `lim`: see feature_room."""
    if lim["maxUpdates"] is not None:
        if update:
            return sum(1 for i in features if is_update(i)) + queued < lim["maxUpdates"]
        features = [i for i in features if not is_update(i)]
    waiting = [i for i in features if i.get("held") or i.get("asking") or i.get("chatState") == "blocked" or waits_for_build(i)]
    return len(features) - len(waiting) + queued < lim["maxWorking"] and len(features) + queued < lim["maxOpen"]


def feature_room(state, queued=0, update=False, acct=PRIMARY):
    """True when a feature chat of the account may start now (a Vibe stage and an `uncapped` one take no place): fewer than
    `maxWorking` work (a chat that waits on you, or a design that waits for a build place, does not count) and fewer than
    `maxOpen` are open. With one account those are its values. With more accounts the PC-wide cap is MAX_WORKING and
    MAX_OPEN for all chats together (memory is per PC), and each account's own `maxWorking` and `maxOpen` cap only its
    own chats. `queued`: feature entries in line that start first and take a place. When the account sets `maxUpdates`,
    update chats have room of their own (`update` asks for it) and take no place of the features. A chat that waits for
    you to unlock a device counts in neither limit."""
    features = [i for i in state["items"].values()
                if i["stage"] in FEATURE and not vibe_item(i) and not uncapped(i["repo"], i["stage"])
                and not (waits_for_build(i) and i.get("waitsOn")) and not waits_for_device(i)]
    lim = limits(acct)
    if len(accounts_on()) < 2:
        return room_for(features, lim, queued, update)
    # PC-wide (memory): the defaults, with this account's update room; then the account's own limits on its own chats
    if not room_for(features, dict(lim, maxWorking=MAX_WORKING, maxOpen=MAX_OPEN), queued, update):  # the account's update room applies PC-wide too
        return False
    return room_for([i for i in features if account_of(i) == acct], lim, queued, update)


def stage_of(entry):
    """The stage an entry in line starts at."""
    return entry.get("from") or ("ask" if entry.get("question") else "change" if entry.get("request") else "design")


def build_blocked(state, item):
    """Why the build of a finished design cannot start now, as a few words; "" when it can. It keeps the open place its
    design had, so only its account (`hold_wait`), the build's own two caps, low memory and game mode hold it (RS.AI: only its
    account)."""
    acct = stage_acct(state, item, "build")
    if why := hold_wait(state, item, "build", acct):
        return why
    if is_rs(item["repo"]):
        return ""
    if why := pace_wait(item, "build", acct):
        return why
    if why := runs_full(state, item["repo"]):
        return why
    return f"{MAX_BUILDS} Claude builds of big repos are open" if acct != VIBE and claude_builds_full(state, item["repo"]) else ""


PR_URL = re.compile(r"https://github\.com/[^\s)\]>`]+/pull/\d+")
# A note's line under `## Feature`: what must merge before a build or change of it starts
WAITS_LINE = re.compile(r"^(?:[-*] )?(?:\*\*)?Waits for:(?:\*\*)?[ \t]*(\S.*?)[ \t]*$", re.MULTILINE | re.IGNORECASE)
ORDER_LINE = re.compile(r"^- Default build priority, most important first:(?P<names>[^\n]*?),[ \t]*then any other repo\b",
                        re.MULTILINE)


def build_order():
    """The repo folder names of the `Default build priority` line in me/on-demand/unattended.md, most important first, and what is
    wrong with that line ("" when nothing is). A name that no `Lokale map:` line has is left out."""
    path = os.path.join(RS, "me", "on-demand", "unattended.md").replace(chr(92), "/")
    try:
        line = ORDER_LINE.search(read(path))
    except ValueError as e:  # not UTF-8
        return [], str(e)
    names = [n.strip() for n in line["names"].split(",") if n.strip()] if line else []
    if not names:
        return [], (f"it cannot read the line: write `- Default build priority, most important first: {{folder names}}, "
                    f"then any other repo` in {path}")
    linked = project_links()
    unknown = [n for n in names if n.lower() not in linked]
    return [n for n in names if n.lower() in linked], (
        f"no `Lokale map:` line in projects/ has {', '.join(unknown)}: use the repo's folder name in {path}" if unknown else "")


def repo_rank(order, repo):
    """The repo's place in `order`, by its folder name in any case; a repo it does not name comes after all of them."""
    names = [n.lower() for n in order]
    name = os.path.basename(os.path.normpath(repo)).lower()
    return names.index(name) if name in names else len(names)


def turn_stage(entry):
    """The stage that a turn starts: `entry` is an entry in line, or a finished design that waits (an item)."""
    return "build" if "stage" in entry else stage_of(entry)


def builds_by_repo(line, order):
    """The builds of `line` in the order they take a build's turn: by repo, and within one repo as they stand."""
    return sorted((e for e in line if turn_stage(e) == "build"), key=lambda e: repo_rank(order, e["repo"]))


def take_turn(pending, turn, pick):
    """Takes `pick`, an entry in line that starts in `turn`'s turn, out of the line `pending`. The other builds keep their
    order and fill the builds' places, all but `turn`'s (a finished design that waits has no place in line: then `pick`'s
    own goes), so a change, design or ask keeps its place."""
    used = turn if turn in pending else pick
    rest = iter([e for e in pending if turn_stage(e) == "build" and e is not pick])
    pending[:] = [next(rest) if turn_stage(e) == "build" else e for e in pending if e is not used]


def waits_named(note):
    """What the `Waits for:` lines under a note's `## Feature` name: a PR's URL, else a feature's key or title."""
    try:
        text = read(note) if note else ""
    except ValueError:  # not UTF-8: `encoding_problem` holds it
        return []
    names = []
    for part in screens().FEATURE_PART.findall(text):
        for value in WAITS_LINE.findall(part):
            url = PR_URL.search(value)
            names.append(url[0] if url else value.strip(" `\"'."))
    return [n for n in names if n and n.lower() not in ("nothing", "none")]


def landed(state, item):
    """True when the item's work is on main: its PR merged, and after a revert its fix landed too."""
    if item["stage"] not in ("merged", "done"):
        return False
    revert = item.get("revert") or {}
    if not revert.get("sha"):
        return True
    # A revert recorded before `revert["fix"]` was kept stores no key: look up the one its fix was handed over with
    fix = state["items"].get(revert.get("fix") or fix_key_of(item))
    return bool(fix) and landed(state, fix)


def pr_wait(state, url):
    """(whether `url` merged, what to tell you when the wait cannot end by itself). GitHub is read once per PR_CHECK,
    and no more once the PR merged."""
    mine = [i for i in state["items"].values() if same_pr(i.get("pr"), url)]
    reverted = [i for i in mine if (i.get("revert") or {}).get("sha")]
    if reverted:
        if all(landed(state, i) for i in reverted):
            return True, None
        return False, f"{url} was reverted, and its fix has not merged"
    if any(landed(state, i) for i in mine):
        return True, None
    if any(i["stage"] in ACTIVE + OPEN_PR for i in mine):
        return False, None  # the loop follows that PR
    seen = state.setdefault("waits", {}).get(url)
    if not seen or seen["state"] != "MERGED" and utcnow() - parse_utc(seen["at"]) >= timedelta(seconds=PR_CHECK):
        try:
            seen = state["waits"][url] = {"at": now_iso(), "state": gh_pr(url, "state").get("state")}
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
            seen = state["waits"][url] = {"at": now_iso(), "state": None}
            log(f"reading {url} failed: {e}")
    return seen["state"] == "MERGED", f"{url} was closed without a merge" if seen["state"] == "CLOSED" else None


def feature_wait(state, name, waiting):
    """`pr_wait` for a feature named by key or title; `waiting` is the entry that names it, whose repo's title wins."""
    every = [i for i in [*state["items"].values(), *state["pending"]] if i["key"] != waiting["key"]]
    found = [i for i in every if i["key"] == name] or [i for i in every if i["title"].casefold() == name.casefold()]
    found = [i for i in found if i["repo"] == waiting["repo"]] or found
    if not found:
        if saved := state.get("savedWaits", {}).get(waiting["key"], {}).get(name):  # kept from before a rebuild
            return pr_wait(state, saved) if PR_URL.fullmatch(saved) else feature_wait(state, saved, waiting)
        return False, f"the RS Autopilot knows no feature `{name}`: write its PR's URL"
    if all("stage" in i and landed(state, i) for i in found):
        return True, None
    if any((i.get("revert") or {}).get("sha") and not landed(state, i) for i in found):
        return False, f"`{name}` was reverted, and its fix has not merged"
    gone = next((i["stage"] for i in found if i.get("stage") in ("dropped", "closed")), None)
    return False, f"`{name}` is {gone}" if gone else None


def check_waits(state):
    """Sets `waitsOn` on each finished design and each build or change in line that may not start yet: what its note's
    `Waits for:` lines name and has not merged."""
    for e in [i for i in state["items"].values() if waits_for_build(i)] + state["pending"]:
        if turn_stage(e) not in ("build", "change"):
            continue
        unmet = []
        for name in waits_named(e.get("note")):
            # a saved queue keeps a reverted PR's fix, as its PR or its key: wait for that one
            target = state.get("savedWaits", {}).get(e["key"], {}).get(name, name) if PR_URL.fullmatch(name) else name
            met, stuck = pr_wait(state, target) if PR_URL.fullmatch(target) else feature_wait(state, target, e)
            if met:
                continue
            unmet.append(name)
            if stuck:
                report(state, f"waits:{e['key']}:{name}", "NOTE", f"{label(e)} waits in line: {stuck}. To end the wait, "
                       f"change the `Waits for:` line in its note", e["key"])
        if unmet:
            e["waitsOn"] = unmet
        else:
            e.pop("waitsOn", None)


def start_order(state, order):
    """The finished designs that wait and the entries in line, in the order they start when each one can."""
    waiting = [i for i in state["items"].values() if waits_for_build(i)]
    pending, out = list(state["pending"]), []
    builds = builds_by_repo(waiting + pending, order)
    while waiting or pending:
        turn = (waiting or pending)[0]
        pick = builds.pop(0) if turn_stage(turn) == "build" else turn
        if pick in waiting:
            waiting.remove(pick)
        else:
            take_turn(pending, turn, pick)
        out.append(pick)
    return out


def start_next(state):
    """Starts the next turn of the line (`start_in_line`), reading each file the choice needs once."""
    global _reads
    _reads = {}
    try:
        start_in_line(state)
    finally:
        _reads = None


def start_in_line(state):
    """Starts at most one per tick: after a start the next tick comes SOON, and counts the room again. The turns are the
    finished designs that wait for their build, then the line, first in line first. A build's turn goes to the build of
    the highest repo (`build_order`) that can start now, a waiting design before a build in line of the same repo; every
    other turn goes to its own entry. Features: at most MAX_DESIGNS designs and MAX_BUILDS Claude builds, and the
    account's working and open limits (feature_room); one that waits for you to unlock a device counts in none of them.
    A Vibe stage is exempt from all of them, but a build or change, Vibe included, starts only while its repo has a
    place free (`runs_full`). A build or change of RS.AI is exempt from all of these (`uncapped`). An entry whose note
    says it `Waits for` something not merged yet stays in line (`check_waits`). Asks have room of their own: at most
    MAX_ASKS ask chats, whatever the features do."""
    check_waits(state)
    order, problem = build_order()
    if problem:
        report(state, "build-order", "NOTE", f"The build order by repo is not right, and builds go on meanwhile: {problem}")
    else:
        unreport(state, "build-order")
    items = list(state["items"].values())
    asks = sum(1 for i in items if i["stage"] == "ask")
    features = [i for i in items if i["stage"] in FEATURE]
    designs = sum(1 for i in features if i["stage"] == "design" and not waits_for_build(i) and not waits_for_device(i))
    bad = set()  # repos whose pre-check failed in this tick: one fetch per repo, not one per feature in line
    held = set()  # accounts that may start no chat now: the usage limit, a usage reading at it, not logged in

    def start_account(e):
        """The account `e` (a turn's owner, or the build that would take it) can start on now, else None."""
        if waits_to_retry(e) or e.get("waitsOn"):
            return None
        folders = [e["repo"], *([e["setupFolder"]] if e.get("setupFolder") else [])]
        if any(setup_wait(state, e, folder) for folder in folders if os.path.isdir(folder)):
            return None
        stage = turn_stage(e)
        if "stage" in e:  # a finished design: not once its chat was carried on, asks or is held
            if (e.get("held") or e.get("asking") or e.get("chatState") not in (None, "done")
                    or encoding_problem(e, stage) or build_blocked(state, e)):
                return None
            acct = stage_acct(state, e, stage)
        else:
            problem, told = encoding_problem(e, stage), f"utf8:{e['key']}"
            if problem:  # it waits in line and starts by itself once the file is fixed; the rest go on
                report(state, told, "NOTE", f"{label(e)} waits in line and starts by itself once this is fixed: {problem}", e["key"])
                return None
            unreport(state, told)
            acct = stage_acct(state, e, stage)  # a limit of one account holds only the stages that run on it
            if hold_wait(state, e, stage, acct) or pace_wait(e, stage, acct):
                return None  # a self-queued one waits for room on its account, a new build for Vibe's window to catch up
        if acct != VIBE and (acct in held or pause_on(state, acct)):
            return None
        if "stage" not in e:
            if stage == "ask" and asks >= MAX_ASKS:
                return None
            if acct == VIBE:  # it spends no Claude usage: no working, open or Claude build limit holds it
                has_room, builds_full = True, False
            else:
                has_room, builds_full = feature_room(state, update=is_update(e), acct=acct), stage == "build" and claude_builds_full(state, e["repo"])
            if stage != "ask" and not uncapped(e["repo"], stage) and (not has_room or (stage == "design" and designs >= MAX_DESIGNS) or builds_full
                                    or (stage in ("build", "change") and runs_full(state, e["repo"]))):
                return None
        return None if e["repo"] in bad else acct

    line = [i for i in items if waits_for_build(i)] + state["pending"]
    read_vibe_for_balance(state, line)
    by_repo = builds_by_repo(line, order)
    for turn in line:
        if start_account(turn) is None:
            continue
        build = turn_stage(turn) == "build"
        for pick in by_repo if build else [turn]:
            acct = start_account(pick)
            if acct is None:
                continue
            if not prechecks_ok(state, pick["repo"], acct):
                if scope_of(acct) in state["paused"]:
                    held.add(acct)  # no chat of this account may start anywhere
                else:
                    bad.add(pick["repo"])  # this repo has a problem; one in another repo may start
                continue
            start_turn(state, turn, pick)
            return
        if build:
            by_repo = []  # none of them can start now


def start_turn(state, turn, pick):
    """Starts `pick` in `turn`'s turn. A failed start is tried once more: a finished design stays as it was, and an entry
    goes back to its place in line."""
    spill = spill_line(state, pick, turn_stage(pick))  # decided once, before the item takes its place
    balanced = None if spill else balancing(state, pick, turn_stage(pick))
    pick.pop("balanced", None)  # of a start before this one
    pick.pop("spill", None)
    if balanced:
        pick["balanced"] = balanced
    if spill:
        pick["spill"] = spill
    if "stage" in pick:
        start_stage(state, pick, "build")
        return
    before, stage = list(state["pending"]), stage_of(pick)
    take_turn(state["pending"], turn, pick)
    item = {k: v for k, v in pick.items() if k not in ("at", "from")}
    item.update({"stage": stage, "history": []})
    write_on(item["key"])
    state["items"][item["key"]] = item
    if not start_stage(state, item, stage) and item["stage"] != "stopped":
        pick.pop("spill", None)
        pick.update({k: item[k] for k in (*START_FAIL, "setupFolder") if k in item})  # a failed start: one more try later
        state["pending"] = before
        state["items"].pop(item["key"])


def feature_work(state):
    return bool(state["pending"]) or any(i["stage"] in ACTIVE + OPEN_PR or waits_for(i) or i.get("watch")
                                         for i in state["items"].values())


def has_work(state):
    """A feature in line or at work, or a due step that is still to be reminded: the loop must run."""
    return feature_work(state) or bool(steps_to_remind(state))


# --- Memory (pc.py, pc_linux.py; docs/autopilot.md) --------------------------------------------------------------


def pc():
    return load_module("pc", PC_FILE)


def low_memory(ram, commit):
    return ram < LOW_RAM or commit < LOW_COMMIT


def memory_text(ram, commit):
    return f"{ram / 2**30:.1f} GB RAM and {commit / 2**30:.1f} GB commit free"


def temp_full(space):
    """True when `space`, the (used, total) of /tmp or None, is TEMP_FULL percent full or more."""
    return bool(space) and space[0] * 100 >= space[1] * TEMP_FULL


def temp_text(used, total):
    """One line: how full /tmp is, its 3 largest entries and the size of the rest."""
    def size(n):
        return f"{n / 2**30:.1f} GB" if n >= 2**30 else f"{n / 2**20:.0f} MB"

    largest = sorted(pc().temp_sizes(), key=lambda entry: -entry[1])[:3]
    # Any program names the files in /tmp: a name stays on its line, and short
    names = ", ".join(f"{''.join(c if c.isprintable() else '?' for c in name)[:40]} {size(n)}" for name, n in largest)
    return (f"/tmp is {used * 100 // total}% full ({used / 2**30:.1f} of {total / 2**30:.1f} GB). Largest: {names}; "
            f"the rest {size(max(0, used - sum(n for _, n in largest)))}")


def watch_temp(state):
    """A normal tick's look at /tmp: one NOTE, at once, when it is TEMP_FULL percent full, and the next only after it was
    under TEMP_CLEAR. Deletes nothing. A failed reading raises."""
    space = pc().temp_space()
    if temp_full(space):
        if "tmp-full" not in state["reported"]:
            report(state, "tmp-full", "NOTE", temp_text(*space), now=True)
    elif not space or space[0] * 100 < space[1] * TEMP_CLEAR:
        unreport(state, "tmp-full")


def memory_log():
    """memory_log.py: the memory numbers over time, in `memory.csv`."""
    return load_module("autopilot_memory_log", os.path.join(HERE, "memory_log.py"))


def chats_open(state):
    """The processes that hold a Claude chat or a run of a Vibe stage (also its checks), each once, or None when agent
    view cannot be read."""
    chats = seen_chats(accounts_on())
    if chats is None:
        return None
    # A stage's Claude review is in both; a stage that is held or waits keeps the token of a run that ended
    return len({row["pid"] for row in chats.values() if row.get("pid")}
               | {token_pid(t) for t in step_pids(state) if pid_alive(t)})


def log_memory(state):
    """A normal tick's look for the memory log: a NOTE, at once, when Linux ended a program since the last look, and one
    line in the file each MEMORY_LOG_EVERY, also at once after such an end. Does nothing where `pc()` has no numbers
    (Windows). A failed reading raises."""
    numbers = pc().memory_numbers(HOME)
    if not numbers:
        return
    seen, path = state.setdefault("memoryLog", {}), os.path.join(HOME, memory_log().FILE)
    boot, kills = numbers["boot"], numbers["kills"]
    # The count starts at 0 again after a restart. The first look has nothing to compare with
    new = kills - (seen["kills"] if seen["boot"] == boot else 0) if seen else 0
    if new > 0:
        report(state, f"oom:{boot}:{kills}", "NOTE", f"Linux ended {new} program(s) for lack of memory since the last look: "
               f"a build, test or chat that just stopped may be one. The numbers over time: {path}", now=True)
    seen.update(boot=boot, kills=kills, ended=seen.get("ended", 0) + max(new, 0))
    now = time.time()
    if new <= 0 and 0 <= now - seen.get("at", 0) < MEMORY_LOG_EVERY:
        return
    memory_log().add(DISK, path, memory_log().row(f"{datetime.now():%Y-%m-%d %H:%M}", numbers, chats_open(state), seen["ended"]))
    seen.update(at=now, ended=0)


def clean_temp(state):
    """Removes the temp folder of each feature that has no stage at work and whose folder no process uses
    (item_temp.py). Call it only in a tick that could see the chats. Once a feature is merged or dropped, the test and
    review copies in its folder go with it. A folder that stays for another reason, such as git work in it: one NOTE, and
    no second one while the folder is there. A chat that I opened again keeps its folder too, also one of an earlier
    stage: agent view shows it as running, while its `claude` process does not hold the folder. Removes nothing when
    agent view cannot be read."""
    if not sys.platform.startswith("linux"):
        return
    temps = item_temps()
    top = temps.root(HOME)
    with temps.locked(top):  # a chat that starts meanwhile waits, so none starts between the look and the removal
        sweep_temps(state, temps, top)


def sweep_temps(state, temps, top):
    """`clean_temp` under its lock."""
    there = set(os.listdir(top))
    keep = {temps.name(i["key"]) for i in state["items"].values() if i["stage"] in ACTIVE}
    ended = [i for i in state["items"].values()
             if i.get("chat") and not i["chat"].get("vibe") and temps.name(i["key"]) in there - keep]
    noted = {folder: temps.chats(os.path.join(top, folder)) for folder in there - keep}  # also of earlier stages
    if ended or any(noted.values()):
        on = accounts_on()
        chats = seen_chats(on)  # a noted chat can be on each account
        if chats is None or any(account_of(i) not in on for i in ended):
            return  # blind, also for a chat of an account that is not set up now
        keep |= {temps.name(i["key"]) for i in ended if (chat_of(i, chats) or {}).get("pid")}
        keep |= {folder for folder, ids in noted.items()  # also a chat that cannot be looked up: its account is not set up
                 if any(acct not in on or (chats.get(sid) or {}).get("pid") for sid, acct in ids)}
    over = {temps.name(i["key"]) for i in state["items"].values() if i["stage"] in temps.OVER}
    removed, kept = temps.sweep(top, keep, over)
    for folder in removed:
        log(f"removed the temp folder {folder}")
    for folder, why in kept.items():
        report(state, f"temp:{folder}", "NOTE", f"The temp folder {os.path.join(top, folder)} stays: {why[:180]}. "
               "Save what you need; in the agent VM your chat can then remove it, else remove it by hand")
    for key in [k for k in state["reported"] if k.startswith("temp:")]:
        if not os.path.isdir(os.path.join(top, key[len("temp:"):])):
            unreport(state, key)


def build_env():
    """What a stage chat and a Vibe step get for their builds and tests: tests that see at most 8 processors, 4 while memory
    is low, so they use less memory, and a Gradle daemon that ends after 10 idle minutes (not after its default 3 hours)."""
    try:
        low = low_memory(*pc().memory())
    except OSError as e:  # a stage still starts; the tick tells me about the reading
        log(f"memory could not be read ({e}): it counts as not low")
        low = False
    return {"DOTNET_PROCESSOR_COUNT": str(min(4 if low else 8, os.cpu_count() or 8)),
            "GRADLE_OPTS": f"{os.environ.get('GRADLE_OPTS', '')} {GRADLE_IDLE}".strip()}


def watch_memory(state):
    """A normal tick's look at the memory. While it is low, only one build or change works at a time (`run_cap`), and
    Firefox is closed once nobody is at the PC. A failed reading raises; a failure with Firefox leaves the cap as is."""
    ram, commit = pc().memory()
    free, m = memory_text(ram, commit), state.setdefault("memory", {})
    low = low_memory(ram, commit)
    if low != bool(m.get("low")):
        log(f"memory is low ({free}): only 1 build or change works at a time" if low else f"memory is back ({free})")
    m["low"] = low
    try:
        tend_firefox(m, free)
        unreport(state, "firefox")
    except Exception as e:  # noqa: BLE001  the cap for low memory stays
        report(state, "firefox", "NOTE", f"Firefox could not be checked or closed: {e!r}"[:300])


def tend_firefox(m, free):
    """Logs how the last close went, then closes Firefox while memory is low, once per low period when it stays open."""
    if before := m.pop("closing", None):  # the close of the last normal tick
        stayed = pc().firefox_windows()
        log(f"Firefox {'stayed open' if stayed else 'closed'}: before the close {before}, now {free}")
        if not stayed:
            m.pop("tried", None)  # opened again and left alone later: it may close again
    if not m["low"]:
        m.pop("tried", None)
        m.pop("private", None)
    elif not m.get("tried"):
        close_firefox(m, free)


def close_firefox(m, free):
    """Closes Firefox the normal way, as its close button does (never by force), when there was no input for CLOSE_IDLE and
    no full-screen program is in front. Not while a private window is open: its tabs do not come back. A title that does
    not end as a normal window's does may be a private one (another language, a cut title), so it holds the close too."""
    if pc().idle_seconds() < CLOSE_IDLE or pc().full_screen():
        return
    windows = pc().firefox_windows()
    if not windows:
        return
    if not all(title.endswith(FIREFOX_TITLES) for _, title in windows):
        if not m.get("private"):
            log("memory is low, but Firefox has a private or unknown window open, so it stays open: its tabs would be lost")
        m["private"] = True
        return
    log(f"memory is low and nobody is at the PC: closing Firefox ({len(windows)} window(s)), {free}")
    for window, _ in windows:
        pc().close_window(window)
    m.update(tried=True, closing=free)


def queue_empty(state):
    """commands/autopilot.md, step 7: no feature in line or at work, no open PR and no deploy under watch."""
    return all(p.get("question") for p in state["pending"]) and not any(
        i["stage"] in FEATURE + OPEN_PR or i.get("watch") for i in state["items"].values())


def watching(state):
    return any(i.get("watch") for i in state["items"].values())


def merge_to_come(item):
    """An open PR the autopilot may merge: your repo with a usable `## After a merge` section, published by its chat, not
    held by a watch-out and not waiting for a fix."""
    res = load_json(item_file(item["key"], "result.json"), None)
    if item.get("waitsFix") or not isinstance(res, dict) or res.get("published") is not True or not own_repo(item["repo"]):
        return False
    if any(holds_merge(x) for x in watch_outs(res)):
        return False
    return not section_problem(after_merge(item["repo"]), item["repo"])


def work_expected(state):
    """A feature or an ask in line, a chat at work or a merge of the autopilot to come, so the /rs:autopilot chat gets
    lines again soon. What only waits for you does not count, nor does a deploy watch."""
    return bool(state["pending"]) or any(
        i["stage"] in ACTIVE and not (i.get("held") or i.get("asking") or i.get("chatState") == "blocked")
        or i["stage"] in OPEN_PR and merge_to_come(i) for i in state["items"].values())


def lines_due(state, lines):
    """Returns whether the waiter hands out the inbox `lines` now: one that cannot wait, one that waited HOLD_TIME, or
    nothing else that would wake the chat (an empty queue, no work expected, a loop that does not run)."""
    return (any(e["kind"] not in HELD_KINDS or e.get("now") or utcnow() - parse_utc(e["at"]) >= HOLD_TIME
                for e in lines)
            or queue_empty(state) or not work_expected(state) or not loop_alive(state))


def line_parts(state, lines):
    """The parts of commands/autopilot.md that the inbox `lines` need. The /rs:autopilot chat reads a part only then."""
    parts = set()
    if any(e["kind"] in ("HELD", "ASKS", "LOGIN", "PERMISSION", "BROKEN") for e in lines):
        parts.add("problems.md")
    if any(e["kind"] == "MERGE" for e in lines):
        parts.add("merging.md")
    if any(e["kind"] == "ANSWER" and state["items"].get(e["key"], {}).get("title", "").startswith("Health ") for e in lines):
        parts.add("empty-queue.md")
    return parts


# An add-on's function of this name wraps this one (addons/*/autopilot.py)
def status_parts(state, lines):
    """What `status` names: the parts its `lines` need, and those for no answer yet about unattended work, a held or
    blocked chat and an empty queue."""
    parts = line_parts(state, lines)
    if load_module("unattended", UNATTENDED).should_ask():
        parts.add("unattended.md")
    if any((i.get("held") or i.get("chatState") == "blocked") and i["stage"] in ACTIVE for i in state["items"].values()):
        parts.add("problems.md")
    if queue_empty(state):
        parts.add("empty-queue.md")
    return parts


def read_first(part):
    print(f"Read {os.path.join(HERE, 'chat', part).replace(os.sep, '/')} first")


def stop_replaced(item, chats):
    """A resume comes back as a copy of the chat, and Claude Code can start the old chat again by itself: stop it."""
    for old in item.get("replaced", []):
        if (chats.get(old) or {}).get("pid"):
            code, out, err = end_process({"id": old, **chat_account(account_of(item))})
            log(f"{item['key']}: stopped the earlier chat {old} again, which ran next to its copy" + ("" if code == 0 else f" ({err or out})"))


def watch_deploys(state):
    """The deploy watches and the waits for a fix. A watch that fails must not hold up the features: it is logged,
    tried again on the next tick or check round, and told once from the third failure in a row."""
    for item in list(state["items"].values()):
        if item.get("waitsFix"):
            check_fix_wait(state, item)
        if watch := item.get("watch"):
            try:
                # Between two check rounds nothing is tried, so such a tick must not clear the count
                due = "next" not in watch or utcnow() >= parse_utc(watch["next"])
                check_watch(state, item)
                if due:
                    watch.pop("tickFails", None)
            except Exception as e:  # noqa: BLE001
                log(f"{item['key']}: the deploy watch failed: {e!r}")
                watch["tickFails"] = watch.get("tickFails", 0) + 1
                if watch["tickFails"] >= 3:
                    report(state, f"watchfail:{item['key']}:{watch['sha']}", "NOTE", f"{label(item)}: the deploy watch "
                           f"of {watch['sha'][:7]} failed 3 times in a row: {e!r}"[:300], item["key"])


def tick(state, first, progress):
    _small.clear()
    track_away(state)
    watch_deploys(state)
    remind_due(state)
    account_checks(state)
    pace_report(state)
    usage_pauses(state)
    if not _tick["early"]:
        try:
            watch_memory(state)
            unreport(state, "memory")
        except Exception as e:  # noqa: BLE001  it must not stop the features
            report(state, "memory", "NOTE", f"The memory check failed, so builds go on as before: {e!r}"[:300])
            state.pop("memory", None)
        try:
            watch_temp(state)
            unreport(state, "tmp-check")
        except Exception as e:  # noqa: BLE001  it must not stop the features
            report(state, "tmp-check", "NOTE", f"The check of the space in /tmp failed: {e!r}"[:300])
        try:
            log_memory(state)
            unreport(state, "memory-log")
        except Exception as e:  # noqa: BLE001  it must not stop the features
            report(state, "memory-log", "NOTE", f"The memory log failed, so a program that Linux ends may go unseen: {e!r}"[:300])
    for repo in state.pop("fetchAgain", []):
        forget_fetch(repo)
    for item in list(state["items"].values()):  # Vibe stages have no chat: before the read of agent view, which may be blind
        if item["stage"] in ACTIVE and vibe_item(item):
            if _tick["early"] and (item["vibe"].get("stepFails") or item["vibe"].get("tickFails")):
                continue  # a step that failed is tried again at the normal tick
            try:
                vibe_check(state, item, first)
                item["vibe"].pop("tickFails", None)
            except Exception as e:  # noqa: BLE001  one stage must not stop the others
                v = item["vibe"]
                v["tickFails"] = v.get("tickFails", 0) + 1
                log(f"{item['key']}: the Vibe check failed ({v['tickFails']}): {e!r}")
                if v["tickFails"] >= 3 and not item.get("held"):
                    vibe_hold(state, item, f"the Vibe check failed 3 times: {e!r}"[:300], retry=True)
    active = [i for i in state["items"].values() if i["stage"] in ACTIVE and not vibe_item(i)]
    # The primary's agent view is always read; another account's only while a chat of it works, so a folder with no login
    # never blinds the primary's chats
    chats = seen_chats(tuple(a for a in accounts_on() if a == PRIMARY or any(account_of(i) == a for i in active))) if active else {}
    if chats is None:  # blind: no chat may count as gone, and none starts
        state["agentsFails"] = state.get("agentsFails", 0) + (0 if _tick["early"] else 1)  # three normal ticks
        if state["agentsFails"] >= 3:
            report(state, "agents:down", "NOTE", f"`claude agents --json` failed {state['agentsFails']} times in a row, so "
                   f"the RS Autopilot cannot see its chats and waits. See {LOG}")
        return
    if state.pop("agentsFails", 0):
        unreport(state, "agents:down")
    progress["chats"] = True  # the first normal tick that read the chats handles a restart
    state["chatsAt"] = now_iso()  # when the chats were last read: a blind tick sets "beat" too
    for item in list(state["items"].values()):
        try:
            if item["stage"] in ACTIVE and not vibe_item(item):
                stop_replaced(item, chats)
                if item.get("chat"):
                    lower_chat(item, item["chat"], (chat_of(item, chats) or {}).get("pid"))  # also one in a new process
                    if not check_cost(state, item, chats):  # before check_chat, which may resume it
                        check_chat(state, item, chats, first)
            elif item["stage"] in OPEN_PR:
                check_pr(state, item)
            elif waits_for(item):
                check_waiting(state, item)
            if item.pop("tickFails", None):
                unreport(state, f"tickfail:{item['key']}")
        except Exception as e:  # noqa: BLE001  one feature must not stop the others
            item["tickFails"] = item.get("tickFails", 0) + 1
            item.pop("prChecked", None)  # so the next tick reads the PR again, and a lasting fault is counted
            log(f"{item['key']}: the check failed ({item['tickFails']}): {e!r}")
            if item["tickFails"] >= 3:
                report(state, f"tickfail:{item['key']}", "NOTE",
                       f"{label(item)}: checking it failed 3 times in a row: {e!r}"[:300], item["key"])
    for item in list(state["items"].values()):
        if item["stage"] in ACTIVE and item.get("asking"):
            try:
                answer_at_night(state, item)
            except Exception as e:  # noqa: BLE001  one feature must not stop the others
                log(f"{item['key']}: the night answer failed: {e!r}")
    limit_check(state)  # the reset time may have passed
    start_next(state)
    try:  # every tick: the loop can end right after the tick in which the last stage ended
        clean_temp(state)
        unreport(state, "temp-clean")
    except Exception as e:  # noqa: BLE001  it must not stop the features
        report(state, "temp-clean", "NOTE", f"The temp folders of features could not be cleaned: {e!r}"[:300])
    save_queue_now(state)


def loop_alive(state):
    return pid_alive(state.get("loop"))


def code_files():
    """Every code file the loop can load: this one, the scripts and hooks it loads, setup.py, and the add-ons. No test
    folders: a changed test restarts nothing."""
    files = {SELF}
    for pattern in (os.path.join(RS, "scripts", "*.py"), os.path.join(RS, "scripts", "autopilot", "*.py"),
                    os.path.join(RS, "scripts", "autopilot", "hooks", "*.py"), os.path.join(RS, "hooks", "*.py"),
                    os.path.join(RS, "setup.py"), os.path.join(RS, "addons", "*", "*.py")):
        files.update(glob.glob(pattern))
    return sorted(files)


def code_time():
    """When each code file the loop can load changed, as one text: another text means a file changed, came or went.
    None when one cannot be read."""
    try:
        return " ".join(str(os.path.getmtime(path)) for path in code_files())
    except OSError:
        return None


def restart_on_new_code(state, born):
    """After a pull changed one of the loop's code files: starts a loop on the new code, hands it the loop's place in
    the state, and returns True, so this loop ends. Call it with the lock held."""
    if code_time() in (None, born):
        return False
    try:
        tok, _ = spawn_detached([PYTHON, "-I", SELF, "loop", "--new-code"], os.path.join(HOME, "loop.out"), env=loop_env())
    except OSError as e:
        report(state, f"newcode:{born}", "NOTE", f"the loop's code changed, but a loop on the new code did not start "
               f"({e}): this loop goes on with the old code. `stop`, then `start`, runs the new code")
        return False
    state["loop"] = tok  # the new loop finds its own token there and goes on; this one ends
    log(f"loop: its code changed; a loop on the new code takes over (pid {token_pid(tok)})")
    return True


def changed_at(path):
    return DISK.changed_at(path)


def wake():
    """Ends the loop's sleep, so it ticks now. Call it after the state lock is released."""
    try:
        with open(WAKE, "a", encoding="utf-8"):
            pass
        os.utime(WAKE)
    except OSError as e:
        log(f"wake: {e}")  # the normal tick still comes


def step_pids(state):
    """The processes the state names for the Vibe stages: a Vibe run, a wait for checks, a Claude review."""
    return {i["vibe"]["pid"] for i in state["items"].values()
            if i["stage"] in ACTIVE and vibe_item(i) and (i.get("vibe") or {}).get("pid")}


def nap(woken, watch):
    """Sleeps until the next tick: TICK seconds. It ends early when the wake file changed from `woken` or a process in
    `watch` ended, then SOON later, so that what woke it has ended too."""
    end = time.monotonic() + TICK
    while time.monotonic() < end:
        if changed_at(WAKE) != woken or not all(pid_alive(t) for t in watch):
            time.sleep(SOON)
            return
        time.sleep(1)


def read_vibe_plan(state):
    """Vibe's plan usage for the status line and for balancing: scripts/vibe_plan.py decides when a read is due, and it
    runs detached."""
    try:
        load_module("vibe_plan", VIBE_PLAN).loop_read(state, HOME, pid_alive, lambda args: spawn_detached([PYTHON, "-I", *args], LOG))
    except Exception as e:  # noqa: BLE001  a number in the status line must not stop the loop
        log(f"vibe plan usage: the read did not start: {e!r}")


def update_vibe(state):
    """Keeps Vibe up to date: starts scripts/vibe_update.py once a day, detached, so a slow install never holds a build, and
    tells what its last run could not do, once per cause (docs/autopilot.md, The Vibe builder)."""
    try:
        seen = state.get("vibeUpdate") or {}
        if pid_alive(seen.get("pid")):
            return
        found = load_module("vibe_update", VIBE_UPDATE).read_state(HOME)
        if problem := found.get("problem"):
            report(state, f"vibe-update:{problem['key']}", "NOTE", problem["text"])
        else:
            for key in [k for k in state["reported"] if k.startswith("vibe-update:")]:
                unreport(state, key)
        every = VIBE_REPAIR_EVERY if found.get("ownBroken") else VIBE_UPDATE_EVERY
        if 0 <= time.time() - seen.get("at", 0) < every:
            return
        if not found and not load_module("vibe_run", VIBE_RUN).vibe_command():
            return  # this PC has no Vibe
        tok, _ = spawn_detached([PYTHON, "-I", VIBE_UPDATE, "--folder", HOME], LOG)
        state["vibeUpdate"] = {"at": time.time(), "pid": tok}
    except Exception as e:  # noqa: BLE001  an update must not stop the loop
        log(f"vibe update: it did not start: {e!r}")


def clean_chats(state):
    """Starts scripts/chat_cleanup.py once a day, detached, as removing gigabytes takes a while, and tells each
    problem of its last run once. While disk space is low it runs with a short age, and one NOTE tells that such a run
    left it low (docs/autopilot.md, Clean-up of old chats)."""
    try:
        seen = state.get("chatCleanup") or {}
        if pid_alive(seen.get("pid")):
            return
        ended = seen.pop("check", False)  # true at the first look after a run with the short age ended
        problems = {f"chat-cleanup:{key}": text for key, text in
                    ((load_json(os.path.join(HOME, "chat-cleanup.json"), None) or {}).get("problems") or {}).items()}
        for key, text in problems.items():
            report(state, key, "NOTE", text)
        if not {"chat-cleanup:state", "chat-cleanup:path"} & set(problems):  # with one of them the run looked at no chat
            for key in [k for k in state["reported"] if k.startswith("chat-cleanup:") and k not in problems]:
                unreport(state, key)
        free = shutil.disk_usage(os.path.expanduser("~")).free
        low = free < LOW_DISK
        if free >= DISK_CLEAR:
            seen.pop("low", None)
            unreport(state, "disk-low")
        elif low and ended:
            report(state, "disk-low", "NOTE", f"Only {free / 2**30:.1f} GB of disk space is free, also after the clean-up "
                   f"of chats idle {LOW_DISK_HOURS} hours. Free space, or the disk fills", now=True)
        wait = CHAT_CLEANUP_LOW_EVERY if low else CHAT_CLEANUP_EVERY
        if 0 <= time.time() - seen.get("at", 0) < wait and (seen.get("low") or not low):
            return
        age = ["--hours", str(LOW_DISK_HOURS)] if low else []
        tok, _ = spawn_detached([PYTHON, "-I", CHAT_CLEANUP, "--folder", HOME, *age], LOG)
        state["chatCleanup"] = {"at": time.time(), "pid": tok, **({"low": True, "check": True} if low else {})}
    except Exception as e:  # noqa: BLE001  a clean-up must not stop the loop
        log(f"chat clean-up: it did not start: {e!r}")


def gallery_job(state):
    """Run scripts/gallery.py when a feature ended and either optional clone exists; report both result files once."""
    try:
        seen = state.get("gallery") or {}
        if pid_alive(seen.get("pid")):
            return
        found = {}
        for kind, name in (("gallery", "gallery.json"), ("ref", "ref.json")):
            result = load_json(os.path.join(HOME, name), None) or {}
            for key, text in (result.get("problems") or {}).items():
                found[f"{kind}:{key}"] = text
        for key, text in found.items():
            report(state, key, "NOTE", text)
        for key in [k for k in state["reported"] if k.startswith(("gallery:", "ref:")) and k not in found]:
            unreport(state, key)
        if not state.get("galleryDue") or not os.path.isfile(GALLERY):
            return
        gallery = load_module("gallery", GALLERY)
        clones = (gallery.default_clone(), gallery.default_ref_clone())
        if not any(os.path.isdir(clone) for clone in clones):
            return  # both options are off; keep galleryDue until one clone exists
        # no `-I` here: gallery.py needs Pillow, which on Windows can be in the user site-packages, left out by `-I`
        tok, _ = spawn_detached([PYTHON, GALLERY, "--folder", HOME], LOG)
        state["gallery"] = {"at": time.time(), "pid": tok}
        state.pop("galleryDue", None)
    except Exception as e:  # noqa: BLE001  a gallery run must not stop the loop
        log(f"gallery: it did not start: {e!r}")


def addon_jobs(state):
    """The loop's own jobs of the add-ons, once per tick: none here, an add-on replaces it."""


def cmd_loop(first=True):
    """The loop. `first`: its ticks up to the first normal one that reads the chats handle a restart of the PC; a loop
    started on new code has none. A tick comes every TICK seconds, sooner when something wakes the loop, and SOON after a
    tick that started a chat."""
    me = proc_token(os.getpid())
    while True:
        try:
            with Locked():
                state = load()
                if loop_alive(state) and token_pid(state["loop"]) != os.getpid():
                    print("another loop runs")
                    return
                state["loop"] = me
                save_old_answers(state)
                save(state)
            break
        except StateError as e:  # the ticks below log it and go on the same way
            log(f"loop: {e}")
            time.sleep(TICK)
    log(f"loop started (pid {os.getpid()})")
    try:
        pc().lower_priority(os.getpid())  # before it starts anything: what it starts gets the same
    except OSError as e:
        log(f"loop: could not be set to below-normal priority: {e}")
    born = code_time()
    normal = None  # time.monotonic() at the start of the last tick that was not early
    while True:
        progress, watch = {}, set()
        woken = changed_at(WAKE)  # read before the tick, so a wake during the tick counts
        early = normal is not None and time.monotonic() - normal < TICK - SOON
        if not early:
            normal = time.monotonic()
        _tick.update(early=early, started=False)
        try:
            with Locked():
                state = load()
                if state.get("loop") != me:
                    log("loop: another loop took over, this one ends")
                    return
                before = step_pids(state)
                running = {t for t in before if pid_alive(t)}
                try:
                    tick(state, first, progress)
                finally:
                    watch = running | (step_pids(state) - before)  # one that ended during the tick wakes at once
                    state["beat"] = now_iso()
                    read_vibe_plan(state)  # before the loop may end: the last read starts detached
                    update_vibe(state)
                    clean_chats(state)
                    gallery_job(state)
                    addon_jobs(state)
                    if not has_work(state):
                        state["loop"] = None
                    new_loop = bool(state.get("loop")) and restart_on_new_code(state, born)
                    save(state)  # also after a failed tick: a chat it started stays recorded
            if not state.get("loop"):
                save_queue()  # outside the lock, which it takes: the last tick skips it while a sync runs
                log("loop: nothing left, the loop ends")
                return
            if new_loop:
                return
        except SystemExit as e:
            log(f"loop: {e}")
        except Exception as e:  # noqa: BLE001  one bad tick must not end the loop
            log(f"tick failed: {e!r}")
        if progress.get("chats") and not early:  # an early tick resumes no failed, stopped or missing chat, except one whose usage limit is over
            first = False
        if _tick["started"]:
            time.sleep(SOON)  # more may have room
        else:
            nap(woken, watch)


def spawn_loop(state):
    """Starts the loop when it does not run. Call it with the lock held; it saves the state."""
    if why := interactive_only():  # a revert restores the site first, and must not fail here
        save(state)
        return f"the loop does not start: {why}"
    state["stoppedByHand"] = None
    if loop_alive(state):
        save(state)
        return f"the loop runs (pid {token_pid(state['loop'])})"
    save(state)
    tok, outside = spawn_detached([PYTHON, "-I", SELF, "loop"], os.path.join(HOME, "loop.out"), env=loop_env())
    if not outside:
        log("the loop could not leave Claude Code's job")
        return (f"loop started (pid {token_pid(tok)}), but Windows did not let it leave this chat's process group: it "
                f"ends when this chat closes. Run `start` from a terminal to keep it running")
    return f"loop started (pid {token_pid(tok)})"


def cmd_start(go=False):
    """Starts the loop when it does not run. A usage-limit pause stays: the /rs:autopilot chat runs `start` by itself
    after a restart. Only `--go`, which I ask for in my own words, ends the pause at once, and lifts the usage gate for each
    window that is over now, until it resets."""
    with Locked():
        state = load()
        if go:
            end_limit(state)
            over = {}
            for acct in accounts_on():  # the usage gate too: lift each window that is over now, until it resets
                try:
                    over.update({w[0]: w[2].timestamp() for w in usage_reading(acct)[1] if w[1] >= limits(acct)["usageStop"]})
                except USAGE_ERRORS:
                    pass
            if over:
                state["usageGo"] = over
                print("usage gate lifted: " + ", ".join(f"{name} until {when(datetime.fromtimestamp(t, timezone.utc))}"
                                                        for name, t in over.items()))
        if not has_work(state):
            save(state)
            print("nothing to run: hand a feature over with `add`, or add a due step to an `## Open steps` section")
            return
        print(spawn_loop(state))


def cmd_stop():
    with Locked():
        state = load()
        kill_tree(state.get("loop"))
        state["loop"] = None
        state["stoppedByHand"] = now_iso()
        save(state)
    log("loop stopped by hand")
    print("loop stopped; its Claude chats keep running; a Vibe run, check or review at work ends, and `start` picks it up "
          "again.")


def need_tools():
    """Exits with the fix when a tool the autopilot calls is missing."""
    for tool, how in (("claude", "the Claude Code CLI"), ("gh", f"the GitHub CLI ({'winget install --id GitHub.cli' if os.name == 'nt' else 'apt install gh'})"),
                      ("git", "Git")):
        if not shutil.which(tool):
            sys.exit(f"The RS Autopilot needs {how} on PATH. Install it, open a new terminal or chat, and hand it over again.")
    if os.name == "nt" and not shutil.which("claude.exe"):  # Windows starts `claude` as claude.exe, wherever it is on PATH
        sys.exit(f"The RS Autopilot needs the native claude.exe, but PATH has only {shutil.which('claude')}. Windows cannot "
                 f"start that file directly, and through cmd.exe it would change the quotes in the prompt. Install the "
                 f"native Claude Code (it puts claude.exe in ~/.local/bin), then hand it over again.")


def refuse_in_flight(key, title, old, queued, items):
    """Exits when the key is in line or has a chat at work, so a second hand-over never restarts it, when another feature
    with other words has the same key, or while its merge may still need a revert."""
    known = queued or old
    if known and known.get("title") != title and (queued or old.get("stage") not in ("done", "closed", "dropped")):
        sys.exit(f"{key} is taken by \"{known.get('title')}\": give this one a title that differs in its first 40 "
                 f"letters, or `drop {key}` first")
    if queued:
        sys.exit(f"{key} is in line already: `drop {key}` first to hand it over again")
    if old.get("stage") in ACTIVE and old.get("question"):
        sys.exit(f"{key} still works on its question: send the follow-up once its answer is in, or `drop {key}` first")
    if old.get("stage") in ACTIVE:
        sys.exit(f"{key} is in its {old['stage']} stage: its chat works on it. `drop {key}` first to start it over, "
                 f"or hand it over with --change once its PR is open")
    if old.get("watch"):  # a new hand-over would drop the watch, and with it the way to revert a break
        sys.exit(f"{key} has a deploy under watch (`status` says until when): hand it over once the watch ends, or "
                 f"`drop {key}` first, which ends the watch")
    # The same for the first merge of a pair: the second one's watch took its own over, and may still name it for a revert
    reverted = (old.get("revert") or {}).get("sha")
    second = next((i for i in items.values() if (i.get("with") or {}).get("key") == key and i.get("stage") != "dropped"
                   and (i.get("watch") or (i.get("broken") and not (i.get("revert") or {}).get("sha"))
                        or (same_pr((i.get("broken") or {}).get("names"), old.get("pr")) and not reverted))), None)
    if second:
        sys.exit(f"{key} shares a deploy with {second['key']}, which is under watch or broken: hand it over once that "
                 f"watch ends and any revert a BROKEN line asks for has merged, or `drop {second['key']}` first")


def cmd_add(repo, title, brief=None, note=None, start_from=None, request=None, pr=None, question=None, design_only=False,
            builder=None, self_queued=False):
    """Hands a feature or question over."""
    need_tools()
    repo = os.path.abspath(repo)
    if git(repo, "rev-parse", "--show-toplevel")[0] != 0:
        sys.exit(f"{repo} is not a git repo: give the repo's folder with --repo")
    repo = os.path.normpath(git(repo, "rev-parse", "--show-toplevel")[1])
    if problem := builder == VIBE and encoding_problem({"repo": repo, "builder": VIBE}, "build"):
        sys.exit(problem)
    if builder == VIBE and not builder_checks(repo):
        sys.exit(f"--builder vibe needs a line `Builder checks: {{command}}` in {notes_readme(repo)}: "
                 "the loop runs those checks after a Vibe build and before it publishes")
    key = key_of(repo, title, ask=question is not None)
    if note:
        note = os.path.abspath(note)
        if not os.path.isfile(note):
            sys.exit(f"no note at {note}")
    with Locked():
        state = load()
        old = state["items"].get(key) or {}
        queued = next((p for p in state["pending"] if p["key"] == key), None)
    refuse_in_flight(key, title, old, queued, state["items"])
    if question is not None and old.get("stage") == "answered" and (old.get("chat") or {}).get("id"):
        return follow_up(key, question, self_queued)
    # Another feature whose title starts alike has this key too, and a merged one's note is done with
    if not note and old.get("title") == title and old.get("stage") not in ("merged", "done"):
        note = old.get("note")
    pr = pr or (old.get("pr") if old.get("stage") in ACTIVE + OPEN_PR else None)  # a merged or closed PR is over
    if request:
        if not pr:
            sys.exit(f"{key} has no PR the RS Autopilot knows: give it with --pr <url>")
        try:
            info = gh_pr(pr, "url,state,isDraft,author,isCrossRepository")
            # As `prs` marks it. A repo that is not yours may belong to an organisation, so only a fork is outside there
            outside = pr_origin(info) == "outside" and (info.get("isCrossRepository") is not False or own_repo(repo))
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
            sys.exit(str(e))
        if info.get("state") != "OPEN":
            sys.exit(f"{pr} is not open: hand the feature over without --change to work it again")
        if outside:  # its change chat would run an outsider's code and read their text on this PC
            sys.exit(f"Refused: {pr} is from outside (a fork, or another account than yours or Dependabot's), and the "
                     "RS Autopilot never works on such a PR. To use its idea, hand it over as a feature of its own, without "
                     "--change and --pr.")
        # a change request means the PR is not ready; the change chat publishes it again
        if not info.get("isDraft") and (problem := draft_pr(pr)):
            sys.exit(f"gh pr ready --undo {pr} failed: {problem}. Set the PR to draft on GitHub, then hand the change "
                     "over again")
        start_from = "change"
    elif old.get("stage") == "ready":
        sys.exit(f"{key} has an open PR, {old.get('pr')}: hand it over with --change \"<what to change>\"")
    if start_from == "build" and not note:
        sys.exit(f"{key} has no note yet: give it with --note <file>, or hand it over without --from build")
    earlier = None
    if request:  # where the last review finished, so a Vibe change reviews only what came after (`first_round`)
        last = load_json(item_file(key, "result.json"), None)
        if isinstance(last, dict) and last.get("reviewClean"):
            earlier = {"head": str(last["reviewClean"]), "findings": last.get("reviewFindings")}
        else:
            earlier = old.get("earlierReview")
    clear_old_files(key)  # you decided it may go on now
    with Locked():
        state = load()
        old = state["items"].get(key) or {}
        queued = next((p for p in state["pending"] if p["key"] == key), None)
        refuse_in_flight(key, title, old, queued, state["items"])  # again under the lock: another `add` may have come first
        state["items"].pop(key, None)
        for chat_id in old.get("replaced", []):
            end_process({"id": chat_id, **chat_account(account_of(old))})
        clear_reports(state, key)
        item = {"key": key, "title": title, "repo": repo, "brief": brief, "note": note, "pr": pr, "request": request,
                "question": question, "after": old.get("after"), "designOnly": design_only, "builder": builder,
                "selfQueued": self_queued, "earlierReview": earlier,
                "updatedMain": old.get("updatedMain") if request else None,
                "prTitle": old.get("prTitle") if request else None, "titled": old.get("titled") if request else None}
        if untrusted := trust_clone(state, item):  # after clear_reports, which would drop its NOTE
            log(f"{key}: trust{untrusted}")
        state["pending"].append(entry_of(item, start_from))
        loop = spawn_loop(state)
        line = start_order(state, build_order()[0])
        before = line[:[e["key"] for e in line].index(key)]
        ahead = sum(1 for e in before if start_from == "build" or "stage" not in e)  # only a build waits behind a waiting design
    stage = start_from or ("ask" if question is not None else "design")
    log(f"{key} handed over at {stage}")
    print(f"{key} ({label(item)}) handed over; it starts at {stage}" + (f" after {ahead} before it in line" if ahead else "")
          + f". {loop}.")


def follow_up(key, question, self_queued=False):
    """A follow-up on an answered ask: the same chat carries on with it, so it keeps what it found."""
    with Locked():
        state = load()
        item = state["items"][key]
        item["selfQueued"] = self_queued
        n = 1 + sum(1 for f in os.listdir(os.path.join(ITEMS, key)) if f.startswith("answer-"))
        kept = item_file(key, f"answer-{n}.md")
        earlier, latest = item.pop("answer", None), item_file(key, "answer.md")
        if os.path.exists(latest):
            if earlier and os.path.exists(earlier) and os.path.samefile(earlier, latest):
                for e in state["inbox"] + (state.get("lastBatch") or {}).get("lines", []):  # lines no chat may have read yet
                    if e.get("key") == key and e["kind"] == "ANSWER":
                        e["text"] = e["text"].replace(earlier, kept)
            os.replace(latest, kept)  # the earlier answer stays
        clear_old_files(key)
        item.update({"question": question, "stage": "ask"})
        item.setdefault("history", []).append(f"{now_iso()} follow-up")
        write_on(key)
        if untrusted := trust_clone(state, item):
            log(f"{key}: trust{untrusted}")
        # A follow-up goes to its chat at once, outside MAX_ASKS: it is the same chat and the same question
        if not resume(state, item, FOLLOW_UP.format(title=item["title"], question=question), counted=False):
            item.update({"stage": "answered", "answer": kept if os.path.exists(kept) else earlier})
            release_on(key)
            save(state)
            sys.exit(f"{key}: starting the ask chat again failed; see {LOG}. Ask the follow-up again.")
        loop = spawn_loop(state)
    log(f"{key}: follow-up sent")
    print(f"{key} ({label(item)}): the follow-up went to its ask chat {item['chat']['id']}. {loop}.")


# Printed by `answer`: the waiter that woke the /rs:autopilot chat has exited, and a chat that starts the next one inside
# another command loses its lines (commands/autopilot.md, step 3).
WAIT_AGAIN = ("Wait again unless a waiter of this chat still runs: start it as its own Bash call with run_in_background: true "
              "and timeout: 7200000, never inside another command: python \"{self}\" wait --take-over")


def deliver_answers(state, item, text):
    """Sends `text` to the feature's waiting chat as the answers to it, which carries on. Returns why it could not, or
    None. Call it with the lock held; it does not save the state."""
    key, c = item["key"], item["chat"]
    blocked = item.get("chatState") == "blocked"  # a permission prompt or a question in its own chat
    questions = item_file(key, "questions.json")
    spent = c.get("costAsk")  # the loop asked this one itself (`check_cost`)
    if spent is not None:
        choice = re.search(r"(?im)^\s*-?\s*Cost\s*:\s*(go on|stop)\b", text)
        if not choice:  # deny by default: no money is spent on a guess
            return "the cost question takes `- Cost: Go on` or `- Cost: Stop`"
        if choice.group(1).lower() == "stop":
            if os.path.exists(questions):
                os.remove(questions)
            c.pop("costAsk")
            stop_item(state, item, f"you stopped it at ${spent:.2f} of the {c['stage']} chat's cost; the branch and any "
                                   "draft PR stay")
            forget_asking(state, item)
            return None
    asked = read(questions, errors="replace").strip() if os.path.exists(questions) else None
    if asked is not None:  # out of the way first: the chat may ask again right after it starts
        os.remove(questions)
    old_result = item_file(key, "result.json")
    if os.path.exists(old_result):  # a held result is old once the chat carries on: it writes a new one
        os.remove(old_result)
    # Stopping a blocked chat also ends the prompt it waits on, so that call does not run
    code, out, err = end_process(c)
    problem = None
    if blocked and code != 0:
        problem = f"stopping the {c['stage']} chat {c.get('id')} failed: {(err or out)[:200]}"
    elif not resume(state, item, ANSWERS.format(title=item["title"], stage=c["stage"], text=text) if spent is None else
                    COST_GO_ON.format(title=item["title"], stage=c["stage"], spent=spent, more=CHAT_CAP, text=text),
                    counted=False):
        problem = f"starting the {c['stage']} chat again failed; see {LOG}"
    if problem:
        if asked is not None:  # the question still waits
            write(questions, asked)
        return problem
    if asked is not None:
        with open(item_file(key, "qa.md"), "a", encoding="utf-8") as f:
            f.write(f"\n## {datetime.now():%Y-%m-%d %H:%M} {c['stage']}\n\n{asked}\n\n{text}\n")
        with open(item_file(key, "words.md"), "a", encoding="utf-8") as f:  # the answers alone: each helper gets them
            f.write(f"{text.strip()}\n")
    if spent is not None:
        c.pop("costAsk")
        c["cap"] = spent + CHAT_CAP
    forget_asking(state, item)


def forget_asking(state, item):
    """The item waits for nothing any more: its marks, its inbox lines and their reports go."""
    key = item["key"]
    for k in ("asking", "held"):
        item.pop(k, None)
    state["inbox"] = [e for e in state["inbox"]
                      if not (e.get("key") == key and e["kind"] in ("QUESTIONS", "HELD", "ASKS", "PERMISSION"))]
    for k in [k for k in state["reported"] if k.startswith((f"questions:{key}:", f"held:{key}:", f"wait:{key}:"))]:
        unreport(state, k)


def night_choices(questions):
    """(header, recommended option, question) of each question, or None when a question has not exactly one option marked
    `(Recommended)`, or has `needsUser`: then all of them wait for you."""
    if not isinstance(questions, list) or not questions:
        return None
    picks = []
    for q in questions:
        if not isinstance(q, dict) or q.get("needsUser"):
            return None
        options = q.get("options") if isinstance(q.get("options"), list) else []
        best = [str(o.get("label")) for o in options if isinstance(o, dict) and RECOMMENDED in str(o.get("label")).lower()]
        if len(best) != 1:
            return None
        picks.append((str(q.get("header") or q.get("question")), best[0], " ".join(str(q.get("question")).split())))
    return picks


def auto_answers_until():
    """The local time the night auto answers end (09:00 on the date in the flag), or None: off is the default and
    `auto-answers on` holds for one night. A missing or unreadable flag means off; an expired flag stays on disk,
    the date check alone turns the answers off."""
    try:
        end = datetime.fromisoformat(f"{read(AUTO_ON).strip()}T{NIGHT_TO:02}:00").astimezone()
    except ValueError:  # no flag, or an unreadable one
        return None
    return end if utcnow() < end else None


def answer_at_night(state, item):
    """From NIGHT_FROM to NIGHT_TO: a build or change question that has waited NIGHT_WAIT gets its recommended options,
    only while `auto-answers on` holds for this night (off by default), and unless one of your answers is on its way
    (`answers.md` is there). A design question always waits, and so does a round with pictures in `images/`: you look
    at those yourself."""
    if auto_answers_until() is None:
        return
    key, c, now = item["key"], item.get("chat") or {}, utcnow()
    images = item_file(key, "images")
    if (NIGHT_TO <= now.astimezone().hour < NIGHT_FROM or c.get("stage") not in ("build", "change") or not item.get("asking")
            or item.get("held") or item.get("chatState") == "blocked" or now - parse_utc(item["asking"]) < NIGHT_WAIT
            or item.get("nightFailed") == item["asking"]  # one try per round: after a failed one it waits for you
            or os.path.exists(item_file(key, "answers.md"))
            or os.path.isdir(images) and os.listdir(images)
            or not vibe_item(item) and pause_on(state, account_of(item))):
        return
    picks = night_choices(load_json(item_file(key, "questions.json"), None))
    if not picks:
        return
    text = "\n".join(f"- {header}: {choice}" for header, choice, _ in picks) + (
        "\n\nThe user is asleep: the RS Autopilot picked each recommended option by its night rule. Record them as the "
        "autopilot's choice, not the user's.")
    if problem := deliver_answers(state, item, text):
        item["nightFailed"] = item["asking"]
        log(f"{key}: the night answer was not sent: {problem}")
        return
    choices = "; ".join(f"{header}: {choice}" for header, choice, _ in picks)
    item["nightAnswered"] = {"at": now_iso(), "choices": choices, "headers": [header for header, _, _ in picks]}
    report(state, f"night:{key}:{item['nightAnswered']['at']}", "NOTE",
           f"{key} ({label(item)}): answered at night with the recommended options. {choices}", key)
    log_decisions(item, picks)


def cmd_auto_answers(what):
    """`auto-answers off|on`: whether a build or change question at night gets its recommended option by itself. Off by
    default; `on` holds for that night only and ends by itself at 09:00 local the next morning."""
    if what not in ("off", "on"):
        sys.exit("auto-answers takes: off | on")
    if what == "on":
        now = utcnow().astimezone()
        end = next_morning(now)  # from now, not the flag: a re-read returns None once the end has passed
        write(AUTO_ON, f"{end:%Y-%m-%d}\n")
    elif os.path.exists(AUTO_ON):
        os.remove(AUTO_ON)
    log(f"auto answers {what}, by hand")
    if what == "on":
        print(f"Auto answers are on until {when(end)} local: from {NIGHT_FROM}:00 to {NIGHT_TO:02}:00 "
              f"a build or change question that waited {int(NIGHT_WAIT.total_seconds() // 60)} minutes gets its "
              f"recommended option.")
    else:
        print("Auto answers are off: every question waits for you.")


def log_decisions(item, picks):
    """Adds each night choice to the `## Decisions` of the day's file in RS.AI's projects/claude-improvement/."""
    now = utcnow().astimezone()
    path = os.path.join(NOTES, "claude-improvement", f"{now:%Y%m%d}-decisions-while-auto.md")
    try:
        if not os.path.exists(path):
            write(path, f"# Decisions taken by the RS Autopilot at night ({now:%Y-%m-%d})\n\n## Decisions\n")
        for header, choice, question in picks:
            line = f"- {now:%H:%M} · {label(item)} · {header}: {choice}. Asked: {question}"
            if not add_line(path, "Decisions", short(line, 250)):
                log(f"{item['key']}: {path} is not UTF-8, so it did not get this line: {line}")
    except OSError as e:
        log(f"{item['key']}: writing {path} failed: {e}")


def cmd_answer(key):
    """Sends the answers the /rs:autopilot chat wrote to the feature's chat, which carries on with them."""
    answers = item_file(key, "answers.md")
    try:
        text = read(answers).strip()
    except ValueError as e:  # not UTF-8
        sys.exit(f"{key}: nothing sent: {e}. Write the file again, for example with the Write tool, then run `answer {key}` again.")
    if not text:
        sys.exit(f"write the answers to {answers} first")
    with Locked():
        state = load()
        item = state["items"].get(key)
        waits = item and item["stage"] in ACTIVE and item.get("chat") and \
            (item.get("asking") or item.get("held") or item.get("chatState") == "blocked")
        if item and (night := item.get("nightAnswered")):
            asks = load_json(item_file(key, "questions.json"), None)
            asks = {str(q.get("header") or q.get("question")) for q in asks or [] if isinstance(q, dict)}
            if not waits or any(h not in asks and f"- {h}:" in text for h in night["headers"]):  # they answer the night's
                late = item_file(key, "answers.late.md")
                os.replace(answers, late)  # else they would pass for the answers to a later question
                sys.exit(f"{key}: nothing sent: at {hm(night['at'])} the RS Autopilot answered these questions itself "
                         f"({night['choices']}). Your answers are in {late}.")
        if not waits:
            sys.exit(f"{key} has no chat of the RS Autopilot that waits")
        if problem := deliver_answers(state, item, text):
            save(state)
            sys.exit(f"{key}: {problem}. The answers stay in {answers}: run `answer {key}` again.")
        os.remove(answers)
        save(state)
    c = item["chat"]
    if item["stage"] == "stopped":  # the answer to the cost question
        print(f"{key}: stopped; the branch and any draft PR stay")
        print(WAIT_AGAIN.format(self=Path(SELF).as_posix()))
        return
    later = " once a place is free" if (item.get("vibe") or {}).get("queued") and c.get("vibe") else ""
    print(f"{key}: answers sent; the {c['stage']} chat {c['id']} carries on{later}")
    print(WAIT_AGAIN.format(self=Path(SELF).as_posix()))


def away():
    """True when Claude Code's presence file is set up and gone: you are not at the PC. Never true where nothing keeps that
    file (KNOWS_AWAY), so nothing merges alone there; the waiter prints AWAY there all the same, for the pushes."""
    p = os.environ.get("CLAUDE_CLIENT_PRESENCE_FILE")
    return KNOWS_AWAY and bool(p) and not os.path.exists(os.path.expanduser(p))


def output_is_file():
    """True when stdout is a file, as for a Bash call of Claude Code. False for a terminal, a pipe or /dev/null (a job
    started with `&` inside another command), where the waiter's lines would be lost. True for a stream with no file (a test)."""
    try:
        return stat.S_ISREG(os.fstat(sys.stdout.fileno()).st_mode)
    except io.UnsupportedOperation:
        return True


def waiter_record():
    """What `waiter-chat.json` records: the current waiter's pid and start, and the session, account and process of its chat."""
    try:
        return json.loads(read(WAITER_CHAT) or "{}")
    except ValueError:
        return {}


def waiter_chat():
    """Which chat started the current waiter, as `waiter-chat.json` records it."""
    w = waiter_record()
    session = f"chat with session {w['session'][:8]}" if w.get("session") else "a chat with no session id recorded"
    return f"{session} (waiter pid {w.get('pid', '?')}, started {hm(w['at']) if w.get('at') else '?'})"


# An add-on's function of this name replaces this one (addons/*/autopilot.py)
def this_account():
    """The account of the chat that runs this command."""
    return PRIMARY


def autopilot_chat_line():
    """Whether the /rs:autopilot chat is open, for `status`: ListAgents shows no chats of the other account."""
    w = waiter_record()
    if not w:
        return "RS Autopilot chat: none has started a waiter on this PC"
    waiting = pid_alive(read(WAITER).strip())
    if w.get("chat"):
        is_open = "open" if pid_alive(w["chat"]) else "closed"
    else:  # a record from before the chat's process was kept
        is_open = "open" if waiting else "not known whether it is open"
    return (f"RS Autopilot chat: {is_open}" + (f", on the {w['account']} account" if w.get("account") else "")
            + f" (session {str(w.get('session') or '?')[:8]}); its waiter {'runs' if waiting else 'does not run'}")


IDLE = "IDLE: nothing is queued or expected, only what waits for you. Start no new waiter."


def cmd_wait(take_over=False):
    """The waiter of the /rs:autopilot chat: exits, and so wakes that chat, when the inbox has lines that are due
    (`lines_due`), when nothing is left, or when another chat took over. While work is expected or the computer is always
    on, it also exits after KEEP_WARM; else it prints IDLE then and waits on. One waiter at a time; `--take-over` makes this
    chat the one."""
    if not output_is_file():
        sys.exit("Refused: this waiter's output is not a file (a terminal, a pipe or /dev/null), so its lines would be lost. Start "
                 "`autopilot.py wait --take-over` only as its own Bash call with run_in_background: true and timeout: "
                 "7200000, never inside another command or with `&`.")
    me = proc_token(os.getpid())
    if pid_alive(read(WAITER).strip()) and not take_over:
        print("A waiter already waits for the RS Autopilot. Do not re-arm.")
        return
    session, before = os.environ.get("CLAUDE_CODE_SESSION_ID") or "", waiter_record()
    # The command as this chat read it: kept from the chat's first waiter, so a change while it runs is noticed. A record
    # of this chat without one was written before it was kept: that chat read an older command
    same = session and before.get("session") == session
    command = before.get("command", "") if same else text_hash(COMMAND)
    chat = os.environ.get("CLAUDE_PID") or ""
    record = {"session": session, "pid": os.getpid(), "at": now_iso(), "command": command, "account": this_account(),
              "chat": proc_token(int(chat)) if chat.isdigit() else ""}
    write(WAITER_CHAT, json.dumps(record))
    write(WAITER, me)  # after WAITER_CHAT, so a waiter that sees WAITER change reads the new chat
    try:
        with Locked():  # this chat waits again, so it has handled the last lines: a later chat must not get them again
            state = load()
            if state.pop("lastBatch", None):
                save(state)
    except StateError:
        raise
    except SystemExit:  # a long loop tick holds the lock; the next wait clears them
        pass
    seen, looked = None, 0.0
    warm_computer = always_on()
    started, idle = utcnow(), False
    while True:
        marks = (changed_at(STATE), changed_at(WAITER))
        if marks == seen and time.monotonic() - looked < WAIT_TICK:
            time.sleep(WAIT_LOOK)
            continue
        holder = read(WAITER).strip()
        if not holder:  # another waiter is writing the file: the next look reads it
            time.sleep(WAIT_LOOK)
            continue
        if holder != me:
            session = waiter_record().get("session")
            if session and session == os.environ.get("CLAUDE_CODE_SESSION_ID"):  # this chat started a waiter again
                print("RE-ARMED: this chat's newer waiter waits now. Do not re-arm.")
            else:
                print(f"TAKEN OVER by {waiter_chat()}: that chat answers for the RS Autopilot now. Do not re-arm.")
            return
        try:
            with Locked():
                state = load()
                warm = utcnow() - started >= KEEP_WARM
                keep = warm and (warm_computer or work_expected(state))  # time to wake the chat while its cache is warm
                lines = state["inbox"]
                if lines and (keep or lines_due(state, lines)):
                    state["inbox"] = []
                    # kept until the next batch: `status` shows it, should this chat close before it reads them
                    state["lastBatch"] = {"at": now_iso(), "lines": lines}
                    save(state)
                else:
                    lines = []  # held lines stay in the inbox, so a waiter that ends or is taken over loses none
        except StateError:
            raise
        except SystemExit:  # a long loop tick holds the lock: try again
            continue
        if lines:
            pushed = ("READY", "STOPPED", "DUE", "QUESTIONS", "HELD", "ASKS", "PERMISSION", "LOGIN", "SETUP")
            if (away() or not KNOWS_AWAY) and any(e["kind"] in pushed for e in lines):
                print("AWAY: you are not at the PC" if KNOWS_AWAY else "AWAY: it is not known whether you are there, so push")
            if (now := text_hash(COMMAND)) != command:
                print(f"CHANGED: commands/autopilot.md changed since this chat read it: read {COMMAND.replace(os.sep, '/')} in full "
                      "again before you act on the lines below")
                write(WAITER_CHAT, json.dumps({**record, "command": now}))
            for part in sorted(line_parts(state, lines)):
                read_first(part)
            for e in lines:
                print(f"{e['kind']} {e['text']}")
            if not warm_computer and not work_expected(state) and not watching(state):
                print(IDLE)
            return
        if not has_work(state):
            print("NOTHING LEFT: no feature is in line, working or waiting for a merge, and no step reminder is to come. "
                  "Do not re-arm.")
            return
        if not loop_alive(state) and state.get("stoppedByHand"):
            print("LOOP STOPPED: the loop was stopped by hand; `start` starts it again. Do not re-arm.")
            return
        if not loop_alive(state):
            print("LOOP DOWN: the RS Autopilot loop does not run. Run `start`, then re-arm.")
            return
        if keep:
            reason = "" if warm_computer else ", and work is queued or expected"
            print(f"KEEP WARM: 55 minutes without a line{reason}. Only start the next waiter.")
            return
        if warm and not idle and not watching(state):  # the chat reads it when this waiter is stopped at 2 hours
            print(IDLE, flush=True)
            idle = True
        seen, looked = marks, time.monotonic()  # read before the lock: a change during the read is seen next time


def cmd_cleaned(key):
    """The /rs:autopilot chat cleaned up after the merge: the feature leaves the status."""
    with Locked():
        state = load()
        item = state["items"].get(key)
        if not item or item["stage"] != "merged":
            sys.exit(f"{key} has no merged PR that waits for its clean-up")
        item["stage"] = "done"
        item.setdefault("history", []).append(f"{now_iso()} cleaned up")
        save(state)
        forget_checks(key)
    print(f"{key}: done")


def cmd_merge(key, sha, allowed=False, said_yes=False, with_key=None):
    """The /rs:autopilot chat merges a PR alone, after a MERGE line (or, with `allowed` and no `sha`, after you allowed
    merging in this chat) and its own checks of the merge order and of what is held for you. `said_yes` (with
    `allowed`): you said to merge it although its watch-out holds it for you, and a draft that waits for another PR
    (`turnAfter`), or that its chat or the loop left unpublished (`draftBecause`), is published first. `with_key`: the item merged
    just before, whose deploy this merge takes along (`pair_check`). Checks the loop's part of the rule again, then
    merges exactly the commit it checked. Starts the deploy watch and prints the MERGED line itself."""
    with Locked():
        state = load()
        item = state["items"].get(key)
        if not item or not item.get("pr"):
            sys.exit(f"{key} has no PR the RS Autopilot knows")
        try:
            pr = gh_pr(item["pr"], PR_STATE)
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
            sys.exit(f"{key}: not merged: {e}")
        head = pr.get("headRefOid") or ""
        why = merge_check(state, item, pr, allowed, said_yes)
        if not loop_alive(state):
            why.append("the RS Autopilot loop does not run, so nothing would read the merge or watch its deploy: run `start` first")
        if not allowed and (len(sha) < 7 or not head.lower().startswith(sha.lower())):
            why.append(f"its head is {head[:7] or 'unknown'}, not {sha[:7]}: a commit came after the MERGE line")
        pair = None
        if with_key:
            problem, pair = pair_check(state, item, with_key)
            if problem:
                why.append(f"no shared deploy: {problem}")
        if why:
            sys.exit(f"{key}: not merged: {'; '.join(why)}")
        when = ("after you said yes in this chat" if said_yes else "as you allowed") if allowed \
            else "while you were away"
        published = held_draft(item, pr, said_yes)
        if published:
            try:
                code, out, err = ready_pr(item["repo"], item["pr"])
            except (subprocess.SubprocessError, OSError) as e:
                code, out, err = 1, "", str(e)
            if code != 0:
                sys.exit(f"{key}: not merged: gh pr ready failed: {(err or out)[:300]}")
            log(f"{key}: {item['pr']} published at {head[:7]} after you said yes")
        try:
            code, out, err = merge_pr(item["repo"], item["pr"], head)
        except (subprocess.SubprocessError, OSError) as e:
            sys.exit(f"{key}: gh pr merge did not end, so it may have merged: check {item['pr']} ({str(e)[:200]})")
        if code != 0:
            sys.exit(f"{key}: not merged: gh pr merge failed: {(err or out)[:300]}"
                     + (f"; the PR is published now (`gh pr ready` ran): run `autopilot.py merge {key} --said-yes` again" if published else ""))
        at = now_iso()
        item.pop("prChecked", None)  # when read_merged fails below, the loop reads the PR on its next tick
        state.setdefault("fetchAgain", []).append(item["repo"])  # a start before that read must see the merge too
        if pair:
            item["with"] = pair  # the loop cancels that merge's run once this one's shows
            when += f", one deploy with {with_key}"
        item.setdefault("history", []).append(f"{at} merged alone at {head[:7]} {when}")
        log(f"MERGED ALONE {key} {item['pr']} at {head[:7]} {when}")
        item["chatWaits"] = True  # until this command prints the MERGED line: else the loop's line comes at once
        save(state)
        merged, line = read_merged(item["pr"]), None
        if merged:
            try:
                line = mark_merged(state, item, merged, inbox=False)
                save(state)
            except Exception as e:  # noqa: BLE001  the PR is merged: the loop reads it, and its line comes at once
                log(f"{key}: handling the merge failed: {e!r}")
    print(f"{key} ({label(item)}): merged {item['pr']} at {head[:7]}, {hm(at)}, {when}.")
    print(f"MERGED {line}" if line else "The MERGED line comes through the waiter within a minute or so.")


def cmd_unhold(key, run_url, why=None):
    """The /rs:autopilot chat clears `Before the merge` holds of a finished PR. `run_url`: the one hold, proven by a
    GitHub Actions run of its repo that passed at the PR's head. `why`: every hold, none of which is one of the three
    things that hold a PR (docs/autopilot.md → What holds a PR). Both judgements are the chat's: the log keeps each
    text. A draft the loop kept for the holds alone (`heldDraft`) is published when its review covers the head."""
    m = re.search(r"/actions/runs/(\d+)", run_url or "")
    why = " ".join((why or "").split())
    if bool(m) == bool(why) or (run_url and not m):
        sys.exit('unhold needs <key> and one of --run <url of the GitHub Actions run> or --why "<reason>"')
    with Locked():
        state = load()
        item = state["items"].get(key)
        res = load_json(item_file(key, "result.json"), None) if item else None
        if not item or item.get("stage") != "ready" or not item.get("pr") or not isinstance(res, dict):
            sys.exit(f"{key} has no finished PR the RS Autopilot knows")
        lines = watch_outs(res)
        holds = [x for x in lines if holds_merge(x)]
        if not holds or (m and len(holds) != 1):
            sys.exit(f"{key}: not cleared: {len(holds)} watch-outs hold it" + (", and this clears the only one" if m else ""))
        if m:
            try:
                head = gh_pr(item["pr"], PR_STATE).get("headRefOid") or ""
                code, out, err = run(["gh", "run", "view", m[1], "--repo", repo_slug(item["pr"]), "--json",
                                      "headSha,status,conclusion"], 60)
                if code != 0:
                    sys.exit(f"{key}: not cleared: gh run view failed: {(err or out)[:200]}")
                found = json.loads(out)
            except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
                sys.exit(f"{key}: not cleared: {e}")
            if not head or found.get("headSha") != head:
                sys.exit(f"{key}: not cleared: that run is not at the PR's head {head[:7]}")
            if (found.get("status"), found.get("conclusion")) != ("completed", "success"):
                sys.exit(f"{key}: not cleared: that run did not pass ({found.get('conclusion') or found.get('status')})")
        by = f"by {run_url}" if m else f"because: {why}"
        cleared = {x: HOLD.match(x.strip()).group(1).strip() for x in holds}
        # The new line must not start with the prefix, or it would still hold
        start = f"Proven at {head[:7]} by {run_url}" if m else f"Cleared ({why})"
        res["watchOut"] = [f"{start}: {cleared[x]}" if x in cleared else x for x in lines]
        published = ""
        if res.pop("heldDraft", False):
            try:
                stays = review_refusal(item["repo"], res, gh_pr(item["pr"], PR_STATE).get("headRefOid") or "")
                code, out, err = (0, "", "") if stays else ready_pr(item["repo"], item["pr"])
            except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
                sys.exit(f"{key}: not cleared: {e}")
            if code != 0:
                sys.exit(f"{key}: not cleared: gh pr ready failed: {(err or out)[:200]}")
            res.update(published=not stays, draftBecause=stays)
            published = f"{item['pr']} stays a draft: {stays}" if stays else f"{item['pr']} is published"
            log(f"{key}: {published}")
        save_json(item_file(key, "result.json"), res)
        item.pop("prChecked", None)  # so the loop offers the merge at once
        for was in cleared.values():
            item.setdefault("history", []).append(f"{now_iso()} hold cleared {by}: {was[:200]}")
            log(f"{key}: hold cleared {by}: {was}")
        save(state)
    for was in cleared.values():
        print(f"{key} ({label(item)}): the hold is cleared: {was}")
    if published:
        print(published)


def read_merged(url):
    """The PR once GitHub says it merged, with its merge commit, else None after MERGE_READS tries."""
    for tried in range(MERGE_READS):
        if tried:
            time.sleep(MERGE_PAUSE)
        try:
            pr = gh_pr(url, PR_STATE)
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
            log(f"reading {url} after its merge failed: {e}")
            continue
        if pr.get("state") == "MERGED" and (pr.get("mergeCommit") or {}).get("oid"):
            return pr
    return None


def cmd_revert(key, why=None):
    """Restores the live site after a BROKEN line: opens the revert PR, merges it, has the loop watch its deploy, hands
    the fix over as a new feature, and makes the features built on the reverted PR wait for that fix. `why`: what
    failed; the BROKEN line's text when not given. Run it again after a failure: it goes on with the revert PR it
    opened."""
    with Locked():
        state = load()
        item = state["items"].get(key)
        if not item or not item.get("pr") or not item.get("mergeCommit"):
            sys.exit(f"{key} has no merged PR the RS Autopilot knows")
        rv = dict(item.get("revert") or {})
        why = why or (item.get("broken") or {}).get("what")
        if not why:
            sys.exit(f'{key}: the loop saw no break: give what failed with --why "<text>"')
    if rv.get("sha"):
        print(f"{key}: restored already: {rv['url']} merged at {day_hm(rv['merged'])}")
        return
    if refusal := owner_refusal(item["pr"]):  # before a revert PR is opened
        sys.exit(f"{key}: restore failed: {refusal}")
    try:
        if not rv.get("url"):
            rv = {"url": open_revert(item, why), "at": now_iso()}
            with Locked():
                state = load()
                state["items"][key]["revert"] = rv
                save(state)
            log(f"{key}: opened the revert {rv['url']} of {item['pr']}: {why}")
        sha = merge_revert(item, rv["url"])
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
        log(f"{key}: restore failed: {e}")
        sys.exit(f"{key}: restore failed: {e}")
    with Locked():
        state = load()
        item = state["items"][key]
        item["revert"] = {**rv, "merged": now_iso(), "sha": sha}
        item.setdefault("history", []).append(f"{now_iso()} reverted with {rv['url']} ({sha[:7]})")
        start_watch(state, item, "revert", sha, rv["url"], item["revert"]["merged"])
        state.setdefault("fetchAgain", []).append(item["repo"])  # the loop's fetch of the repo predates the revert
        fix = item["revert"]["fix"] = hand_over_fix(state, item, why, rv["url"])
        park_dependents(state, item["pr"], fix)
        loop = spawn_loop(state)
    log(f"{key}: reverted: {rv['url']} merged ({sha[:7]}); the fix goes on as {fix}")
    print(f"{key} ({label(item)}): reverted: {rv['url']} merged at {hm(item['revert']['merged'])} ({sha[:7]}). "
          + ("Its deploy is under watch: a break there comes as `restore failed`. " if item.get("watch") else "")
          + f"The fix is in line as {fix}. {loop}.")


def cmd_drop(key):
    """Lets go of a feature or an ask. A chat at work is stopped first: once the autopilot lets go, its guard no longer
    holds, and no chat may go on unattended without it."""
    with Locked():
        state = load()
        before = len(state["pending"])
        state["pending"] = [p for p in state["pending"] if p["key"] != key]
        item = state["items"].get(key)
        dropped = len(state["pending"]) < before
        note = f"{key} was not handed over" if item is None and not dropped else ""
        if item and item["stage"] not in ("done", "closed", "dropped"):
            c = item.get("chat") or {}
            if item["stage"] in ACTIVE and c.get("id"):
                code, out, err = end_process(c)
                chats = agents() if code != 0 else {}
                if chats is None or (chat_of(item, chats) or {}).get("pid"):  # keep the guard on a chat that may run
                    sys.exit(f"{key} is not dropped: stopping its chat {c['id']} failed ({(err or out)[:150]}). Run "
                             f"`{launcher(account_of(item))} stop {c['id']}`, then `drop {key}` again.")
                note = (f"its Vibe run is stopped; its worktree {item['vibe']['worktree'].replace(chr(92), '/')} and branch stay" if vibe_item(item) else
                        f"its chat {c['id']} is stopped; `{launcher(account_of(item))} attach {c['id']}` opens the conversation again")
                if not c.get("stopped"):  # as stop_chat does: what it cost is recorded once
                    c["stopped"] = now_iso()
                    vibe_record_cost(item) if vibe_item(item) else record_cost(item, c)
            elif item["stage"] in OPEN_PR or waits_for(item):
                note = "the RS Autopilot no longer reads its PR"
            item["stage"], dropped = "dropped", True
            item.pop("limited", None)
            item.setdefault("history", []).append(f"{now_iso()} dropped by hand")
            release_on(key)
        elif item:
            note = f"it was {item['stage']} already"
        if item and item.pop("watch", None):
            note = (f"{note}; " if note else "") + "its deploy watch ends"
        if dropped:
            clear_reports(state, key)
        if item is None and not dropped:
            why = saved_queue().forget(here(), state, key)
            if why == "":
                dropped, note = True, "it was only in the saved queue"
            elif why:
                note = f"the saved queue was not changed: {why}"
        if dropped:  # a dropped fix holds nothing back. A stop for the fix stays yours: handing the fix over again ends it
            for i in state["items"].values():
                if i.get("waitsFix") == key and not stopped_for_fix(i):
                    i.pop("waitsFix")
                    log(f"{i['key']}: its fix {key} was dropped; it may merge alone again")
        save(state)
        if dropped:
            forget_checks(key)
    if not dropped and item is None:
        sys.exit(f"nothing dropped: {note}")
    log(f"{key} dropped by hand")
    print(f"{key} dropped" + (f"; {note}" if note else ""))


# --- Logins ----------------------------------------------------------------------------------------------------------

def login_line(state, cause, text):
    """One LOGIN line per cause, for the /rs:autopilot chat: it asks what to do and pushes. Never acts by itself."""
    report(state, f"login:{cause}", "LOGIN", text)


PART_TITLE = re.compile(r"PR (\d+) of ")  # the title of one PR of a plan: `PR {n} of {feature}`
# A note's line that says its work is built. After `Status:` any case counts; elsewhere only a capital, so a wrapped
# sentence that starts with "merged" does not.
DONE_WORDS = "Done|Merged|Built and merged|Designed, built and merged"
DONE_LINE = re.compile(rf"^(?:\*\*)?(?:(?i:status):(?:\*\*)? (?:\*\*)?(?i:{DONE_WORDS})|(?:{DONE_WORDS}))\b.*", re.MULTILINE)
PLAN_PART = re.compile(r"^(?:#{2,4}[ \t]+|\d+\.[ \t]+\*\*)PR[ \t]+(\d)(?:[ \t]+of[ \t]+\d+)?[ \t]*(?:[:(,]|\*\*|$)",
                       re.MULTILINE)  # where a note's plan names one of its PRs; one digit: skips most GitHub PR numbers


def plan_parts(note):
    """The numbers of the PRs the note's plan holds, as its `### PR {n}: …` headings or `1. **PR {n} …` lines say. The
    earlier ones may be trimmed away once built."""
    return sorted({int(n) for n in PLAN_PART.findall(read(note, errors="replace"))}) if note else []


def parts_left(state, item):
    """The parts of the plan that the merge of `item` may leave with no hand-over. For a part (`PR {n} of …`): the later
    ones no item holds. For a whole feature whose plan has a PR 2 or later: all it names, unless parts were handed over,
    as its build may have taken only some."""
    parts = plan_parts(item.get("note"))
    if not parts or parts[-1] < 2:
        return []
    queued = {"items": {p["key"]: p for p in state.get("pending", [])}}
    handed = {int(m[1]) for i in same_note(state, item) + same_note(queued, item)
              if i["key"] != item["key"] and (m := PART_TITLE.match(i.get("title") or ""))}
    own = PART_TITLE.match(item.get("title") or "")
    if own:
        return [p for p in parts if p > int(own[1]) and p not in handed]
    return [] if handed else parts


def designed_only_at(item):
    """When the design of a design-only item ended, or "" for one with no note or no such line in its history."""
    if not item.get("note"):
        return ""
    return max((h.split(" ", 1)[0] for h in item.get("history", []) if " designed only" in h), default="")


def same_note(state, item):
    """The items of this item's repo with its note, also itself."""

    def note(i):
        return os.path.basename(i["note"]).lower()  # by name: a build may move the note into its worktree

    return [i for i in state["items"].values() if i.get("note") and i["repo"] == item["repo"] and note(i) == note(item)]


def merged_since(state, at):
    """True when a PR of the autopilot merged after `at`, a time as `now_iso` writes it."""
    return any(h[:len(at)] > at and h.split(" ", 2)[1:2] == ["merged"]
               for i in state["items"].values() for h in i.get("history", []))


def built_since_design(state, item):
    """True when nothing of this design-only item is left to build. Either a PR for its note merged after its design, also
    under another key (not one for a part: the other parts may not be built). Or its note has a done line (DONE_LINE) above
    the first `## ` heading, with a date on or after the day of the design."""
    designed_at = designed_only_at(item)
    if not designed_at:
        return False
    whole = {i["key"]: i for i in same_note(state, item) if not PART_TITLE.match(i.get("title") or "")}
    if merged_since({"items": whole}, designed_at):
        return True
    return note_done_since(item["note"], designed_at)


def note_done_since(note, since):
    """True when the note has a done line (DONE_LINE) above the first `## ` heading, with a date on or after the day of
    `since`."""
    try:
        top = re.split(r"^## ", read(note), maxsplit=1, flags=re.MULTILINE)[0]
    except ValueError:  # not UTF-8
        return False
    day = parse_utc(since).astimezone().date().isoformat()  # the note's dates are local
    return any(d >= day for line in DONE_LINE.findall(top) for d in re.findall(r"\d{4}-\d{2}-\d{2}", line))


def merged_parts(state, item):
    """The numbers of the parts of this design-only item's plan that merged after its design."""
    designed_at = designed_only_at(item)
    if not designed_at:
        return []
    return sorted({int(part[1]) for i in same_note(state, item)
                   if (part := PART_TITLE.match(i.get("title") or "")) and merged_since({"items": {i["key"]: i}}, designed_at)})


def not_lowered(state):
    """How many of the autopilot's chats and runs have normal priority or higher."""
    chats = {c["proc"] for i in state["items"].values()
             if i["stage"] in ACTIVE and not vibe_item(i) and (c := i.get("chat") or {}).get("proc") and not c.get("stopped")}
    return sum(pc().runs_higher(token_pid(t)) for t in chats | step_pids(state) if pid_alive(t))


def cmd_status():
    state = load()
    batch = state.get("lastBatch")
    if batch and pid_alive(read(WAITER).strip()):  # a chat that waits again has read them
        batch = None
    for part in sorted(status_parts(state, state["inbox"] + (batch["lines"] if batch else []))):
        read_first(part)
    if loop_alive(state):
        print(f"Loop: running (pid {token_pid(state['loop'])}, last tick {hm(state['beat']) if state.get('beat') else 'not yet'})")
    elif has_work(state):
        print(f"Loop: NOT running, and {'features wait' if feature_work(state) else 'a step reminder waits'} for it: run `start`"
              + (f" (stopped by hand at {day_hm(state['stoppedByHand'])})" if state.get("stoppedByHand") else ""))
    else:
        print("Loop: not running, nothing handed over")
    print(autopilot_chat_line())
    end = auto_answers_until()
    if end is not None:
        print(f"Auto answers: on until {when(end)} local (`auto-answers off` ends them at once)")
    game = game_window(state)
    if game is not None:
        start, end = game
        print(f"Game mode: {'on' if utcnow() >= start else 'scheduled'} from {when(start)} local until "
              f"{when(end)} local (`game done` ends it)")
    usage_status(state)
    try:
        ram, commit = pc().memory()
        print(f"Memory: {memory_text(ram, commit)}"
              + (" (low: only 1 build or change works at a time)" if low_memory(ram, commit) else ""))
    except OSError as e:
        print(f"Memory: could not be read ({e})")
    try:
        space = pc().temp_space()
        if temp_full(space):
            print(temp_text(*space))
    except OSError as e:
        print(f"/tmp: could not be checked ({e})")
    if n := not_lowered(state):
        print(f"Priority: not below normal for {n} of the RS Autopilot's chats and runs, which can slow this PC down. A chat "
              f"that could not be set is in {LOG}")
    account_status(state)
    for scope, p in (state.get("paused") or {}).items():
        acct = scope[1:] if scope.startswith("@") else PRIMARY
        where = f" ({acct} account)" if acct != PRIMARY else "" if scope == "*" else " in " + scope
        print(f"Paused{where}: {p['reason']} (since {when(parse_utc(p['since']))})"
              + (limit_plan(state, acct) if scope == scope_of(acct) and p.get("kind") == "limit" else ""))
    for repo, vb in (state.get("vibe") or {}).items():
        if vb.get("paused"):
            print(f"Vibe is paused in {repo} since {when(parse_utc(vb['paused']))} after {vb.get('failovers')} failovers in a row: its builds run on "
                  f"Sonnet until `vibe-resume --repo {repo}`")
        elif vb.get("failovers"):
            print(f"Vibe in {repo}: {vb['failovers']} failover(s) in a row (it pauses at {VIBE_BREAKER})")
    handed = {e["key"] for e in [*state["items"].values(), *state["pending"]]}
    for key, wait in (state.get("setupWaits") or {}).items():
        if key in handed:
            print(f"Waits for your yes on setup files: {key}: {', '.join(wait['files'])} in {wait['folder']}. Read them, "
                  f"then `approve-setup {key} {wait.get('seen')}`")
    checked = state.get("chatsAt")
    stale = not loop_alive(state) or not checked or utcnow() - parse_utc(checked) > timedelta(seconds=2 * TICK)
    seen = f", as checked at {hm(checked)}, not checked since" if checked else ", never checked"
    items = list(state["items"].values())
    groups = (("Questions wait for your answer", lambda i: i["stage"] in ACTIVE and i.get("asking")),
              ("Working or waiting", lambda i: i["stage"] in FEATURE and not i.get("asking")),
              ("Asks at work", lambda i: i["stage"] == "ask" and not i.get("asking")),
              ("Asks answered in the last day (a follow-up goes to the same chat)",
               lambda i: i["stage"] == "answered" and utcnow() - parse_utc(i.get("answeredAt") or "2000-01-01T00:00:00Z") < timedelta(days=1)),
              ("Designed only (`add --from build` starts the build)",
               lambda i: i["stage"] == "designed" and not built_since_design(state, i)),
              ("Open PR", lambda i: i["stage"] in OPEN_PR),
              ("Merged, clean-up not done yet (`cleaned {key}` once it is)", lambda i: i["stage"] == "merged"),
              ("Waits for a PR to merge, or for the fix of a reverted PR (`drop {key}` ends the wait)",
               lambda i: waits_for(i) or waits_for_fix(state, i)),
              ("Stopped, needs you (`drop {key}` clears it, `add` hands it over again)",
               lambda i: i["stage"] == "stopped" and not waits_for(i) and not waits_for_fix(state, i)))
    for title, test in groups:
        rows = [i for i in items if test(i)]
        if rows:
            print(f"\n{title}:")
        for i in rows:
            c = i.get("chat") or {}
            if i.get("asking"):
                what = f"QUESTIONS {i['key']} {c.get('stage')} {item_file(i['key'], 'questions.json')} {label(i)}"
            elif waits_for_build(i):
                held = i.get("held") or encoding_problem(i, "build")  # build_blocked cannot read such a file
                what = f"design done, waits for {', '.join(i['waitsOn'])}" if i.get("waitsOn") else \
                    f"design done, its build waits: {full}" if not held and (full := hold_wait(state, i, "build", stage_acct(state, i, "build"))) else \
                    "design done, waits for a build place" \
                       + (f", held: {held}" if held else f" ({build_blocked(state, i) or 'its turn is under In line'})")
            elif i["stage"] in ACTIVE and vibe_item(i):
                what = f"{i['stage']} on Vibe, step {i['vibe'].get('phase')} (review round {i['vibe'].get('round')})" \
                       + (", its next run waits for a free place" if i["vibe"].get("queued") else "") \
                       + (f", held: {i['held']}" if i.get("held") else "")
            elif i["stage"] in ACTIVE:
                what = f"{i['stage']} chat {c.get('id')}{on_account(i)} {i.get('chatState', '?')}" + (seen if stale else "") \
                       + (f", {i['balanced']}" if i.get("balanced") and i["stage"] in VIBE_STAGES else "") \
                       + (f", {c['spill']}" if c.get("spill") else "") \
                       + (f", held: {i['held']}" if i.get("held") else "")
            elif i["stage"] == "designed":
                parts = merged_parts(state, i)
                what = f"note {i.get('note')}" \
                       + (f"; partly built: PR {', '.join(map(str, parts))} merged" if parts else "")
            elif i["stage"] == "answered":
                what = f"ANSWER {i['key']} {i.get('answer')} {label(i)}"
            elif i["stage"] in OPEN_PR + ("merged",):
                what = f"{i.get('pr')} (base {i.get('base')}, branch {i.get('branch')})" \
                       + (f"; {text}" if i["stage"] != "merged" and (text := unreviewed_text(i)) else "") \
                       + (f"; a draft that waits for {i['turnAfter']} to merge first" if i.get("turnAfter") else "") \
                       + "".join(f"; {cost_text(rec, short=True)}" for rec in i.get("costs") or [])
            else:
                what = i.get("reason", "")
                if f"waits for the fix {i.get('waitsFix')}" in what and not waits_for_fix(state, i):
                    what += ". That fix stopped, was dropped or is gone: hand the fix over again, or drop this feature"
            print(f"- {what}" if i.get("asking") else f"- {i['key']} ({label(i)}): {what}")
    watches = [i for i in items if i.get("watch")]
    if watches:
        print("\nWatching a deploy:")
    for i in watches:
        w = i["watch"]
        print(f"- {i['key']} ({label(i)}): {'the revert ' if w['kind'] == 'revert' else ''}{w['sha'][:7]}, "
              + ("waits for its deploy run" if w["phase"] == "run" else f"checks the site until {hm(w['until'])}"))
    order, order_problem = build_order()
    line = start_order(state, order)
    if line:
        print("\nIn line, not started yet (first in line starts first):")
        print("Builds go by repo: " + (", ".join(order) + ", then any other repo" if order else "in line order")
              + " (`Default build priority` in me/on-demand/unattended.md)" + (f". {order_problem}" if order_problem else ""))
        for p in line:
            if "stage" in p:  # a finished design that waits for its build
                print(f"- {p['key']} ({label(p)}), build of its finished design" + (", self-queued" if p.get("selfQueued") else "")
                      + (f", held: {p['held']}" if p.get("held") else "")
                      + (f", waits for {', '.join(p['waitsOn'])}" if p.get("waitsOn") else ""))
                continue
            print(f"- {p['key']} ({label(p)})" + (f", from {p['from']}" if p.get("from") else "")
                  + (", self-queued" if p.get("selfQueued") else "")
                  + (f", moved to {account_name(stage_account(p, stage_of(p)))}"
                     if len(accounts_on()) > 1 and (p.get("movedDesign") or p.get("moved")) else "")
                  + (f", waits: {problem}" if (problem := encoding_problem(p, stage_of(p))) else "")
                  + (f", waits: {why}" if not problem and (why := hold_wait(state, p, stage_of(p), acct := stage_acct(state, p, stage_of(p)))
                                                           or pace_wait(p, stage_of(p), acct)) else "")
                  + (f", waits for {', '.join(p['waitsOn'])}" if p.get("waitsOn") else "")
                  + (f", waits: {why}" if stage_of(p) in ("build", "change")
                     and run_cap(state) == 1 and (why := runs_full(state, p["repo"])) else ""))
    if state["inbox"]:
        print("\nWaiting in the inbox (the waiter brings these):")
        for e in state["inbox"]:
            print(f"- {e['kind']} {e['text']}")
    if batch:
        print(f"\nLast lines handed to a /rs:autopilot chat ({day_hm(batch['at'])}), in case that chat closed before it "
              f"read them:")
        for e in batch["lines"]:
            print(f"- {e['kind']} {e['text']}")
    for queue_line in saved_queue().status(here(), state):
        print(queue_line)
    print_releases(state)
    print_open_steps(read_open_steps(), brief=True)


def release_news(repo):
    """(the newest version tag on `main`, what merged after it, what went wrong) of a repo that makes releases, or None for
    one with no version tag."""
    def newest():
        code, tag, _ = git(repo, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", "origin/main", timeout=15)
        return tag.strip() if code == 0 else ""
    tag, log_text, problem = "", "", ""
    try:
        tag = newest()
        if not tag:
            return None  # no fetch for the many repos that make no releases
        try:
            code, out, err = git(repo, "fetch", "origin", "--quiet", timeout=15)
            if code != 0:
                problem = f"git fetch failed: {(err or out)[:100]}"
        except subprocess.TimeoutExpired:
            problem = "git fetch took over 15 seconds"
        tag = newest() or tag
        code, log_text, err = git(repo, "log", "--first-parent", "--format=%s%x1f%b%x1e", f"{tag}..origin/main", timeout=15)
        if code != 0:
            log_text, problem = "", f"git log failed: {err[:100]}"
    except subprocess.TimeoutExpired:
        problem = "git took over 15 seconds"
    except OSError as e:
        problem = str(e)[:100]
    merged = []
    for entry in filter(None, (e.strip() for e in log_text.split("\x1e"))):
        subject, _, body = entry.partition("\x1f")
        m = re.match(r"Merge pull request (#\d+) ", subject)
        merged.append(f"{m[1]} ({body.strip().splitlines()[0]})" if m and body.strip() else subject)
    return tag, merged, problem


def not_merged(state, repo_name):
    """The features of the repo the autopilot holds that are not on `main`, each with where it is."""
    stages = {"ready": "open PR", "design": "design", "build": "build", "change": "change", "stopped": "stopped"}
    rows = [(short(i["title"]), stages[i["stage"]]) for i in state["items"].values()
            if i["stage"] in stages and i.get("stoppedStage") != "ask" and os.path.basename(os.path.normpath(i["repo"])).lower() == repo_name]
    rows += [(short(i["title"]), "designed only, no build asked") for i in state["items"].values()
             if i["stage"] == "designed" and os.path.basename(os.path.normpath(i["repo"])).lower() == repo_name
             and not built_since_design(state, i)]
    rows += [(short(p["title"]), "in line") for p in state["pending"]
             if stage_of(p) != "ask" and os.path.basename(os.path.normpath(p["repo"])).lower() == repo_name]
    return [f"{title} ({where})" for title, where in rows]


def print_releases(state):
    """Per app that makes releases: its last version, what merged since, and what is not merged, so in no version yet."""
    linked = project_links()
    try:
        names = sorted(n for n in os.listdir(REPOS) if n.lower() in linked and os.path.exists(os.path.join(REPOS, n, ".git")))
    except OSError:
        return
    if not names:
        return
    with concurrent.futures.ThreadPoolExecutor(len(names)) as pool:
        news = list(pool.map(lambda n: release_news(os.path.join(REPOS, n)), names))
    title = ("\nReleases (a new version goes out once the work you asked for is merged, unless you said not to; an app with "
             "nothing new is left out):")
    for name, found in zip(names, news):
        waiting = not_merged(state, name.lower()) if found else []
        if not found or not (found[1] or waiting or found[2]):
            continue
        if title:
            print(title)
            title = ""
        tag, merged, problem = found
        print(f"- {name}: last version {tag or 'not known'}" + (f" (this may be incomplete: {problem})" if problem else ""))
        if merged:
            print(f"  merged since, for the next version: {'; '.join(merged)}")
        if waiting:
            print(f"  not merged, so in no version yet: {'; '.join(waiting)}")


def on_account(item):
    """` ({account} account; `{command} attach {id}`)` for a chat of another account than the primary, else nothing: the
    attach command is the one that opens the chat from a terminal."""
    acct = account_of(item)
    if acct == PRIMARY:
        return ""
    return f" ({acct} account; `{launcher(acct)} attach {(item.get('chat') or {}).get('id')}`)"


def print_open_steps(steps, brief=False):
    """The open steps grouped with their notes; brief mode counts the rows it leaves out."""
    if not steps:
        return
    now = local_now()
    due = sorted((s for s in steps if s["kind"] == "due"), key=lambda s: s["due"])
    groups = (("Open steps, due now", [s for s in due if s["due"] <= now]),
              ("Open steps, due later", [s for s in due if s["due"] > now]),
              ("Open steps, waiting for an event", [s for s in steps if s["kind"] == "waits"]),
              ("Open steps, when I decide", [s for s in steps if s["kind"] == "decide"]),
              ("Open steps, optional", [s for s in steps if s["kind"] == "optional"]),
              ("Open steps the RS Autopilot cannot read (shape: `- {when} · {what}`)", [s for s in steps if s["kind"] == "unreadable"]))
    for title, rows in groups:
        if not rows:
            continue
        print(f"\n{title}:")
        shown = [s for s in rows if not brief or (s["due"] and s["due"] <= now)
                 or "autopilot chat" in f"{s['when']} {s['what']}".lower()]
        for s in shown:
            if s["kind"] == "due":
                when = f"{s['due']:{DAY_HM}} · "
            elif s["kind"] == "waits":
                when = f"{s['when']} · "
            else:
                when = ""
            print(f"- {when}{s['what']} [{s['file']}]")
        omitted = len(rows) - len(shown)
        if omitted:
            print(f"- {omitted} more {'step' if omitted == 1 else 'steps'}; run `autopilot.py steps` for the rest")


def cmd_steps():
    """Every open step, grouped with its note."""
    steps = read_open_steps()
    if not steps:
        print("No open steps.")
        return
    print_open_steps(steps)


PR_FIELDS = ("number,url,title,state,isDraft,baseRefName,headRefName,mergeable,mergeStateStatus,statusCheckRollup,files,"
             "author,isCrossRepository")


def open_prs(repo):
    """Every open PR of the repo, or raises RuntimeError."""
    command = ["gh", "pr", "list", "--state", "open", "--limit", "100", "--json"]
    code, out, err = run(command + [PR_FIELDS], 120, cwd=repo)
    hidden = code != 0 and checks_hidden(err)
    if hidden:
        code, out, err = run(command + [without_checks(PR_FIELDS)], 120, cwd=repo)
    if code != 0:
        raise RuntimeError(f"gh pr list failed in {repo}: {(err or out)[:200]}")
    prs = json.loads(out or "[]")
    if hidden:
        for pr in prs:
            add_actions_checks(pr)
    return prs


def claim_lines(res, keys=("watchOut", "afterMerge")):
    """The lines `prs` and `news` print for what a build or change chat left in its result.json."""
    names = {"draftBecause": "draft because", "watchOut": "watch out", "afterMerge": "after the merge"}
    return [f"  {names[k]}: {line}" for k in keys
            for line in ([res[k]] if isinstance(res.get(k), str) else res.get(k) or [])]


LOG_LINE = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)")
LOG_ONLY = ("SONNET BUILD ", "OPUS BUILD ", "FAILOVER ")  # reports that are never for the chat


def cmd_news():
    """Every REPORT line of the log since the last `news` (the first run: of the last 24 hours), oldest first with its
    time, without the LOG_ONLY kinds. Under a READY or MERGED line: the item's watch-outs and steps after the merge."""
    text = DISK.read(LOG) or ""
    end = text.rfind("\n") + 1
    mark = load().get("newsRead")  # how many characters of the log the last run read
    first = mark is None or mark > end  # no mark yet, or a new log
    since = f"{datetime.now() - timedelta(hours=24):%Y-%m-%d %H:%M:%S}" if first else ""
    reports, report_goes_on = [], False
    for line in text[0 if first else mark:end].splitlines():
        if m := LOG_LINE.match(line):
            report_goes_on = (m[2].startswith("REPORT ") and not m[2].startswith(LOG_ONLY, len("REPORT "))
                              and m[1] >= since)
            if report_goes_on:
                reports.append([m[1], m[2].removeprefix("REPORT ")])
        elif report_goes_on:
            reports[-1][1] += "\n" + line
    for at, report_text in reports:
        print(f"{at} {report_text}")
        words = report_text.split()
        if words[0] in ("READY", "MERGED"):
            for line in claim_lines(load_json(item_file(words[1], "result.json"), {}) or {}):
                print(line)
    if not reports:
        print(f"No news: no report {'in the last 24 hours' if first else 'since the last run'}.")
    with Locked():
        state = load()
        state["newsRead"] = end
        save(state)


def cmd_prs(repo=None):
    """Every open PR of the repo (or of each repo the autopilot has a PR in), with what the merge order needs: base,
    state, checks, conflicts, the files it shares with the other open PRs, and for the autopilot's own PRs the build
    chat's watch-outs and steps after the merge. A PR another chat opened counts too: it can clash all the same. A fork
    PR, and in your own repos every PR that is not the owner's, shows its author."""
    state = load()
    items = [i for i in state["items"].values() if i.get("pr") and i["stage"] in OPEN_PR + ACTIVE]
    repos = [os.path.normpath(os.path.abspath(repo))] if repo else sorted({os.path.normpath(i["repo"]) for i in items})
    if not repos:
        print("The RS Autopilot has no open PR; give --repo <folder> for every open PR of a repo.")
        return
    by_url = {i["pr"]: i for i in items}
    for r in repos:
        try:
            prs = sorted(open_prs(r), key=lambda p: p["number"])
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
            print(f"{r}: {e}")
            continue
        if not prs:
            print(f"{os.path.basename(r)}: no open PR")
            continue
        files = {pr["number"]: {f["path"] for f in pr.get("files") or []} for pr in prs}
        own = own_repo(r)
        for pr in prs:
            i = by_url.get(pr["url"])
            print(f"#{pr['number']} {pr['title']} [" + (f"{i['key']}, stage {i['stage']}{f', {account_of(i)} account' if account_of(i) != PRIMARY else ''}"
                                                       if i else "not the autopilot's") + "]")
            checks = [check_result(c) for c in current_checks(pr)]
            summary = ", ".join(f"{checks.count(s)} {str(s).lower()}" for s in sorted(set(map(str, checks)))) or "no checks"
            if pr.get("checksFromActions"):
                summary += " (from GitHub Actions: this token cannot read checks)"
            print(f"  {pr['url']}, {'draft' if pr.get('isDraft') else 'published'}, {pr['headRefName']} → "
                  f"{pr['baseRefName']}, mergeable {pr.get('mergeable')} ({pr.get('mergeStateStatus')}), checks: {summary}")
            origin = pr_origin(pr)
            # A repo that is not yours may belong to an organisation: its owner then says nothing about who you are
            if origin != "yours" and (own or pr.get("isCrossRepository")):
                who = (pr.get("author") or {}).get("login") or "an unknown account"
                mark = ("from outside (a fork): never merged" if pr.get("isCrossRepository")
                        else "a Dependabot PR" if origin == "Dependabot" else "not the repo owner's: never merged")
                print(f"  by {who}: {mark}")
            if i and i["stage"] in OPEN_PR and (text := unreviewed_text(i)):
                print(f"  review: {text}")
            res = (load_json(item_file(i["key"], "result.json"), {}) or {}) if i else {}
            for line in claim_lines(res, ("draftBecause", "watchOut", "afterMerge")):
                print(line)
            if i and i.get("waitsFix"):
                print(f"  not yet: built on a PR that was reverted; it waits for the fix {i['waitsFix']}")
            if i and i.get("turnAfter"):
                print(f"  not yet: a draft that waits for {i['turnAfter']} to merge first")
            if i and waits_for_device(i):
                print("  not in the merge order: it waits for you to unlock a device")
            for other, theirs in files.items():
                shared = sorted(files[pr["number"]] & theirs) if other != pr["number"] else []
                if shared:
                    print(f"  shares {len(shared)} file(s) with #{other}: {', '.join(shared[:5])}" + (" …" if len(shared) > 5 else ""))


def agent_rows(cwd):
    """The chats agent view lists as running under the folder, interactive and background: those of each account
    that is set up, each row with its `account`."""
    return [r for acct in accounts_on() for r in agents_json("--cwd", cwd, acct=acct)]


def other_line(r, by_label):
    """One line of `others`. The state is agent view's, which can be stale: a row that says working with no process
    for 3 minutes is gone (as in check_chat). A name like a stage chat's says the autopilot likely started it: an older
    chat of an item in `by_label` (label -> item), or of one that left the state."""
    cid = r.get("id") or (r.get("sessionId") or "")[:8]
    started = r.get("startedAt") or 0
    if r.get("state") == "working" and not r.get("pid") and time.time() * 1000 - started > 3 * 60 * 1000:
        st = "gone (agent view says working, but no process runs)"
    else:
        st = f"agent view says {r.get('status') or r.get('state') or '?'}"
    name = r.get("name") or "no name"
    mark = ""
    if name.count(" · ") >= 2 and name.rpartition(" · ")[2] in STAGE_MODEL:
        item = by_label.get(name.rpartition(" · ")[0])
        mark = f" [an older chat of {item['key']}, now {item['stage']}]" if item \
            else " [named like an RS Autopilot chat; no item with that name is in the state]"
    acct = r.get("account") or PRIMARY
    on = f" on the {acct} account (`{launcher(acct)} attach {cid}`)" if acct != PRIMARY else ""
    return f"- {r.get('kind', 'chat')} chat {cid}{on}, {st}: {name}{mark}"


def cmd_others(repo):
    """The chats in the repo that are not in the autopilot's state, apart from the chat that asks: one of them may hold
    a feature, and the autopilot must not work the same feature next to it."""
    repo = os.path.normpath(os.path.abspath(repo))
    state = load()
    mine = set()
    for i in state["items"].values():
        c = i.get("chat") or {}
        mine |= {c.get("id"), c.get("sessionId"), *i.get("replaced", [])}
    mine.discard(None)
    me = os.environ.get("CLAUDE_CODE_SESSION_ID")
    try:
        rows = agent_rows(repo)
    except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as e:
        sys.exit(f"could not list the chats in {repo}: {e}")
    others = [r for r in rows if r.get("sessionId") != me and not ({r.get("id"), r.get("sessionId")} & mine)]
    if not others:
        print(f"No other chat runs in {repo}.")
        return
    by_label = {label(i): i for i in state["items"].values() if i.get("repo") and i.get("title")}
    for r in others:
        print(other_line(r, by_label))


def option(args, name):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None


# --- RS.AI reviews: one round of one branch (`review`; docs/autopilot.md → RS.AI reviews) ----------------------------

# What protects me. A change of the merge or revert code is in this large file, so the chat names it with --important
REVIEW_IMPORTANT = ("hooks/check-*.py", "hooks/allow-shell-commands.py", "hooks/me-sync.py", "vibe/pre-tool.py",
                    "scripts/autopilot/hooks/guard.py", "scripts/autopilot/git-hooks/*", "hooks/shell_reader.py",
                    "hooks/cs_code.py", "scripts/autopilot/add_file.py", "scripts/run_tree.py", "scripts/main_check.py", "scripts/unattended.py", "addons/*/unattended.py", "setup.py",
                    "addons/*/setup.py",
                    "settings/github-owner.txt")  # the account whose repos may be trusted and merged
REVIEW_SONNET = re.compile(r"((docs|projects)/.*|(.*/)?README)\.md$")  # round 1 of only these: other .md files are instructions
REVIEW_TIMEOUT = 3600  # seconds one place may take
REVIEW_WAIT = 540  # seconds one call waits: a Bash call ends at 10 minutes
REVIEW_POLL = 5
VIBE_REVIEWER = "Vibe (mistral-5-flash, max thinking)"


def review_name(place):
    """What a report calls the place that reviewed, or did not."""
    return VIBE_REVIEWER if place == VIBE else account_name(place)


# An add-on's function of this name wraps this one (addons/*/autopilot.py)
def review_places(changed, round_no, research="", important="", balanced=None):
    """(the places in the order to try, why). `changed` is the branch's files as (git status letter, path); `research` and
    `important` are the chat's reasons (`--claude`, `--important`), `balanced` the line of `balance_readings`, with which a
    fix round goes to `balance_account` first. `review_accounts` says which Claude account comes first and which last."""
    first, last = review_accounts()
    if asked := important or research:  # in each round: a review asked for on Claude never goes to Vibe
        return list(dict.fromkeys([*first, last])), f"Claude only: {asked}"
    if round_no > 1:
        if balanced:
            return list(dict.fromkeys([balance_account(), VIBE, last])), f"round {round_no} checks fixes, and it {balanced}"
        return [VIBE, *first, last], f"round {round_no} checks fixes"
    hit = next((path for _, path in changed if any(fnmatch.fnmatchcase(path, p) for p in REVIEW_IMPORTANT)), "")
    if hit:
        return [*first, last, VIBE], f"important: {hit} is on the list"
    code = next((path for status, path in changed if status != "M" or not path.endswith(".md")), "")
    if code:
        return [*first, VIBE, last], f"code: {code}"
    return [VIBE, *first, last], "text: every changed file is an existing .md file"


def review_model(changed, round_no, flagged):
    """The Claude model of a round: Sonnet for fixes and for docs that nobody flagged, else Opus."""
    return "sonnet" if round_no > 1 or (not flagged and all(REVIEW_SONNET.match(path) for _, path in changed)) else "opus"


# An add-on's function of this name wraps this one (addons/*/autopilot.py)
def review_unavailable(state, place):
    """"" when the place may take an RS.AI review now, else why not. `ceiling_wait` does not count here."""
    if place == VIBE:  # a sign-in that ended shows only in a run, which then goes to the next place
        if spent := vibe_spent():
            return f"its {spent[0]} is used up until {spent[1]:%a %d %b %H:%M}"
        return "" if load_module("vibe_run", VIBE_RUN).vibe_command() else "`vibe` is not on PATH"
    if pause_on(state, place):
        return "it is paused at its usage limit"
    return ""


def review_on(place, job, folder):
    """Runs the round on the place. Returns (report, cost at list price or None, problem); the problem is "" for a
    usable report."""
    worktree = job["worktree"]
    if place == VIBE:
        out, prompt = os.path.join(folder, "vibe"), os.path.join(folder, "prompt.md")
        write(prompt, reviewer_text(job["brief"]))
        code, _, err = run([PYTHON, "-I", VIBE_RUN, "run", "--cwd", worktree, "--prompt-file", prompt, "--out", out,
                            "--session-id", str(uuid.uuid4()), "--thinking", "max", "--branch", job["branch"], "--readonly",
                            "--time-limit", str(REVIEW_TIMEOUT)], REVIEW_TIMEOUT + 600, cwd=worktree)
        done = load_json(os.path.join(out, "exit.json"), {})
        kind = done.get("kind") or f"exit {code}"
        report, usd = read(os.path.join(out, "final.md")), done.get("usd")
        problem = "; ".join(done.get("problems") or []) if kind == "ok" else f"{kind}: {done.get('error') or err[-200:]}"
    else:
        claude = shutil.which("claude")
        if not claude:
            return "", None, "`claude` is not on PATH"
        p = run_tree([claude, *claude_review_flags(job["model"], folder)], REVIEW_TIMEOUT, input=job["brief"], text=True,
                     encoding="utf-8", errors="replace", cwd=worktree, env=review_env(place), creationflags=NO_WINDOW)
        out = os.path.join(folder, f"{place}.json")
        write(out, p.stdout)
        data = load_json(out, None)
        data = data if isinstance(data, dict) else {}
        report, usd = str(data.get("result") or ""), data.get("total_cost_usd")
        problem = ""
        if data.get("is_error") or not data:  # a usage limit and a login that is gone end up here, in claude's own words
            problem = (report or p.stderr or p.stdout).strip()[:200] or f"exit {p.returncode}"
    if not problem and not REPORT_HEAD.search(report):
        problem = "no report in the reviewer's format"
    return report, usd, problem


def review_run(folder):
    """The detached worker of `review`: tries each place in turn and writes result.json. A place whose run changed the
    repo ends it with an error."""
    started, result = time.time(), {"failed": []}
    try:
        job = load_json(os.path.join(folder, "job.json"), None)
        vibe_run = load_module("vibe_run", VIBE_RUN)
        worktree, branch = job["worktree"], job["branch"]
        for place in job["places"]:
            if why := review_unavailable(load(), place):
                result["failed"].append(f"{review_name(place)}: {why}")
                continue
            before = vibe_run.snapshot(worktree, branch)
            try:
                report, usd, problem = review_on(place, job, folder)
            except subprocess.TimeoutExpired as e:  # its own text starts with the whole command line
                report, usd, problem = "", None, f"no answer within {int(e.timeout) // 60} minutes"
            except (OSError, subprocess.SubprocessError) as e:
                report, usd, problem = "", None, str(e)[:200]
            if changed := vibe_run.moved(before, vibe_run.snapshot(worktree, branch), worktree, branch, True):
                result["error"] = f"the run on {review_name(place)} changed the repo: {'; '.join(changed)}"
                break
            if not problem:
                path = os.path.join(folder, "report.md")
                write(path, report)
                by = review_name(place) + ("" if place == VIBE else f" (Claude {job['model'].title()})")
                result.update(report=path, by=by, usd=usd)
                break
            result["failed"].append(f"{review_name(place)}: {problem}")
        else:
            result["error"] = "no place could review it"
    except (Exception, StateError) as e:  # the call that waits must hear why
        result["error"] = f"the review crashed: {e!r}"
    save_review_costs(folder)  # also of a place that failed after it spent
    result["minutes"] = round((time.time() - started) / 60, 1)
    save_json(os.path.join(folder, "result.json"), result)


def review_wait(folder):
    """Waits for the worker and prints what came out. Exit 1: no review. Exit 3: still running, call it again."""
    path, end = os.path.join(folder, "result.json"), time.time() + REVIEW_WAIT
    while not os.path.exists(path):
        if not pid_alive(read(os.path.join(folder, "pid")).strip()) and not os.path.exists(path):
            sys.exit(f"the review ended without a result: see {os.path.join(folder, 'worker.log')}")
        if time.time() > end:
            print(f'Still running. Wait for it with: python "{SELF}" review --wait "{folder}"')
            sys.exit(3)
        time.sleep(REVIEW_POLL)
    result = load_json(path, {})
    failed = "".join(f"\nNot used: {f}" for f in result.get("failed") or [])
    if result.get("error"):
        sys.exit(f"NO REVIEW: {result['error']}{failed}")
    usd = result.get("usd")
    print(f"Report: {result['report']}\nReviewed by: {result['by']}{failed}\nTime: {result['minutes']} min, "
          + ("cost unknown" if usd is None else f"${usd:.2f} at list price"))


def review_worktree(repo, branch):
    """The folder that has `branch` checked out, or None."""
    try:
        return next((folder for folder, lines in worktrees(repo) if f"branch refs/heads/{branch}" in lines), None)
    except VibeFailure as e:
        sys.exit(str(e))


def cmd_review(branch, args):
    """`review <branch>` starts one review round of an RS.AI branch and waits for it."""
    if "--wait" in args:
        if not option(args, "--wait"):
            sys.exit("review --wait needs the folder that the review printed")
        return review_wait(option(args, "--wait"))
    if "--run" in args:  # the detached worker
        return review_run(option(args, "--run"))
    if not branch:
        sys.exit("review needs <branch>, or --wait <folder>")
    repo, since = os.path.abspath(option(args, "--repo") or RS), option(args, "--since")
    text_only = "--text" in args  # the last check of the PR's text: placed and priced as a later round
    round_text = option(args, "--round") or ("2" if since or text_only else "1")
    if round_text not in [str(n) for n in range(1, MAX_ROUNDS + 1)]:
        sys.exit(f"--round takes 1 to {MAX_ROUNDS}")
    round_no = int(round_text)
    research, important = option(args, "--claude"), option(args, "--important")
    for flag, value in (("--claude", research), ("--important", important)):
        if flag in args and not value:
            sys.exit(f"{flag} needs the reason")
    files = {"--note": [], "--previous": []}
    for flag, found in files.items():
        for value in options(args, flag):
            if not os.path.isfile(value):
                sys.exit(f"{flag}: no file {value}")
            found.append(os.path.abspath(value).replace("\\", "/"))
    note = next(iter(files["--note"]), None)
    worktree = review_worktree(repo, branch)
    if not worktree:
        folder = os.path.join(worktree_dir(repo), branch.replace("/", "-")).replace("\\", "/")
        sys.exit(f'`{branch}` is not checked out in a worktree. First run: git -C "{repo}" worktree add "{folder}" {branch}')
    code, _, err = git(worktree, "fetch", "origin")
    if code != 0:
        sys.exit(f"git fetch failed: {err[:200]}")
    if "--since" in args and (not since or git(worktree, "rev-parse", "--verify", "-q", f"{since}^{{commit}}")[0] != 0):
        sys.exit(f"--since: no commit `{since or ''}` in {worktree}")
    if since and git(worktree, "merge-base", "--is-ancestor", since, "HEAD")[0] != 0:
        sys.exit(f"--since: `{since}` is no ancestor of the head of `{branch}`. Pass a commit of this branch, or leave "
                 "--since out to review the whole branch.")
    code, out, err = run(["gh", "pr", "view", branch, "--json", "url,body,baseRefName"], 60, cwd=worktree)
    if code != 0 and "no pull requests found" not in err:
        sys.exit(f"gh pr view {branch} failed, so the PR text is unknown: {err[:200]}")
    pr = json.loads(out) if code == 0 else {}
    base = pr.get("baseRefName") or default_branch(worktree)
    head = git(worktree, "rev-parse", "HEAD")[1]
    code, out, err = git(worktree, "diff", "--name-status", f"origin/{base}...{head}")
    if code != 0:
        sys.exit(f"git diff against origin/{base} failed: {err[:200]}")
    changed = [(parts[0][0], path) for parts in (line.split("\t") for line in out.splitlines()) for path in parts[1:]]
    if not changed:
        sys.exit(f"nothing to review: `{branch}` changes no file against origin/{base}")
    places, why = review_places(changed, round_no, research, important,
                                balance_readings(load()) if round_no > 1 else None)
    if text_only and not (pr.get("body") or "").strip():
        sys.exit(f"--text: `{branch}` has no PR text to check")
    os.makedirs(os.path.join(HOME, "reviews"), exist_ok=True)
    folder = tempfile.mkdtemp(prefix=f"{datetime.now():%Y%m%d-%H%M}-{branch.replace('/', '-')[:40]}-r{round_no}-",
                              dir=os.path.join(HOME, "reviews"))
    body = os.path.join(folder, "pr-body.md")
    write(body, pr.get("body") or "")
    v = {"branch": branch, "worktree": worktree, "base": base, "pr": pr.get("url")}
    brief = (text_brief({"note": note}, v, head, body) if text_only else
             review_brief({"note": note}, v, round_no, head, since=since, body=body))
    if previous := files["--previous"]:
        named = ", ".join(f"`{p}`" for p in previous)
        brief += f"\n\nThe findings of earlier rounds are in {named}: check that no fix brings one back. {AGAIN_MARK}"
    save_json(os.path.join(folder, "job.json"), {"worktree": worktree, "branch": branch, "brief": brief, "places": places,
                                                 "model": review_model(changed, round_no, bool(research or important)),
                                                 # the feature whose chat asked, for the round's cost rows
                                                 "item": os.path.basename(os.path.normpath(STAGE_ITEM)) if STAGE_ITEM else None})
    token, _ = spawn_detached([PYTHON, "-I", SELF, "review", "--run", folder], os.path.join(folder, "worker.log"))
    write(os.path.join(folder, "pid"), token)
    what = "PR text check" if text_only else f"round {round_no}"
    print(f"Review of {branch} at {head[:8]}, {what}. Why this order: {why}. Folder: {folder}", flush=True)
    review_wait(folder)


# --- Vibe checks: a headless Vibe run that proves something for a build or change (docs/autopilot.md → Vibe checks) ---

VIBE_CHECKS = os.path.join(HERE, "vibe_checks.py")
CHECK_FLAGS = ("--name", "--prompt-file", "--system-prompt-file", "--folder", "--add-dir", "--tools", "--wait")


def vibe_checks():
    return load_module("vibe_checks", VIBE_CHECKS)


def forget_checks(key):
    """Stops the Vibe checks of a feature that still run, and removes its records and run folders."""
    checks = vibe_checks()
    with contextlib.suppress(FileNotFoundError):
        for run in os.scandir(checks.folder(HOME, key)):
            with contextlib.suppress(OSError, ValueError):
                kill_tree(read(os.path.join(run.path, "pid")).strip())
    with contextlib.suppress(FileNotFoundError):
        os.remove(checks.path(HOME, key))
    shutil.rmtree(checks.folder(HOME, key), ignore_errors=True)


def options(args, name):
    return [args[i + 1] for i, a in enumerate(args[:-1]) if a == name]


def tool_names(values):
    """The tools of the `--tools a,b` values. A pattern is refused: `--enabled-tools` takes one, and it would turn on tools
    the caller did not name."""
    names = [name for value in values for name in value.split(",") if name]
    if bad := [name for name in names if not vibe_checks().TOOL.fullmatch(name)]:
        sys.exit(f"--tools takes tool names, such as read_file,bash, not {', '.join(bad)}")
    return names


def check_place(path, repo, flag):
    """(`path` resolved, whether the check may write there). Exits for a folder it may not use: it reads only a worktree of
    the feature's repo and the temp folder (`TMPDIR` when it is set), and writes only in the temp folder."""
    if not os.path.isdir(path):
        sys.exit(f"{flag}: no folder {path}")
    real = os.path.realpath(path)

    def within(folder, itself):
        root, at = os.path.normcase(os.path.realpath(folder)), os.path.normcase(real)
        return at.startswith(root + os.sep) or itself and at == root

    try:
        main_checkout, *linked = [folder for folder, _ in worktrees(repo)]
    except VibeFailure as e:
        sys.exit(str(e))
    if any(within(folder, True) for folder in linked):
        return real, False
    # never the main checkout, also one in the temp folder, nor the temp folder itself: other chats work in it
    if not within(main_checkout, True) and within(tempfile.gettempdir(), False):
        return real, True
    sys.exit(f"{flag}: {path} is no worktree of {repo} and no folder in the temp folder ({tempfile.gettempdir()})")


def vibe_check_wait(folder):
    """Waits for the run and prints what came out. Exit 1: no good run. Exit 3: still running, call it again."""
    out, end = os.path.join(folder, "run"), time.time() + REVIEW_WAIT
    while (done := load_json(os.path.join(out, "exit.json"), None)) is None:
        if not pid_alive(read(os.path.join(folder, "pid")).strip()) and not os.path.exists(os.path.join(out, "exit.json")):
            sys.exit(f"NOT A GOOD RUN: the check ended without a result: see {os.path.join(folder, 'wrapper.log')}")
        if time.time() > end:
            print(f'Still running. Wait for it with: python "{SELF}" vibe-check --wait "{folder}"')
            sys.exit(3)
        time.sleep(1)  # a check is short, so it is looked at more often than a review
    answer, usd = read(os.path.join(out, "final.md"), errors="replace"), done.get("usd")
    seconds = (parse_utc(done["ended"]) - parse_utc(done["started"])).total_seconds()
    print(f"Answer:\n{answer}\n\nFolder with the full output: {out}")
    if done.get("denied"):
        print(f"Denied tool calls: {', '.join(done['denied'])}")
    print(f"Time: {seconds:.0f} s, " + ("cost unknown" if usd is None else f"${usd:.4f} at list price"))
    if why := vibe_checks().why_not_good({"folder": folder}):
        sys.exit(f"NOT A GOOD RUN: {why}: {done.get('error') or '; '.join(done.get('problems') or [])}")


def checked_item(key):
    """The item of the build or change that runs a Vibe check. Exits for another stage. The caller holds `Locked`."""
    item = load()["items"].get(key)
    stage = (item or {}).get("stage")
    if stage not in ("build", "change"):
        sys.exit(f"Refused: vibe-check is for a build or change, and {key} is in stage {stage or 'none'}")
    return item


def cmd_vibe_check(args):
    """`vibe-check`: one small headless Vibe run with the guard on, for a proof that needs a live Vibe."""
    checks = vibe_checks()
    if extra := [a for i, a in enumerate(args[1:], 1) if a not in CHECK_FLAGS and args[i - 1] not in CHECK_FLAGS]:
        sys.exit(f"vibe-check takes {', '.join(CHECK_FLAGS)}, not {' '.join(extra)}")
    if bare := [a for i, a in enumerate(args) if a in CHECK_FLAGS and i + 1 >= len(args)]:
        sys.exit(f"{bare[0]} needs a value")
    if "--wait" in args:
        folder = os.path.realpath(option(args, "--wait"))
        if not os.path.normcase(folder).startswith(os.path.normcase(os.path.realpath(os.path.join(HOME, "vibe-checks"))) + os.sep):
            sys.exit("--wait takes the folder that vibe-check printed")
        return vibe_check_wait(folder)
    if not stage_still_on():
        sys.exit("Refused: only the stage chat or Vibe builder of a build or change runs vibe-check")
    key = os.path.basename(os.path.normpath(STAGE_ITEM))
    name, prompt, system = (option(args, flag) for flag in ("--name", "--prompt-file", "--system-prompt-file"))
    if not name or not checks.NAME.fullmatch(name):
        sys.exit("vibe-check needs --name {name}: letters, digits, `.`, `_` and `-`, at most 60")
    for flag, value in (("--prompt-file", prompt), ("--system-prompt-file", system or prompt)):
        if not value or not os.path.isfile(value):
            sys.exit(f"{flag}: no file {value or ''}")
    tools = tool_names(options(args, "--tools")) or list(checks.DEFAULT_TOOLS)
    with Locked():
        item = checked_item(key)
    given = option(args, "--folder")
    cwd, writable = check_place(given, item["repo"], "--folder") if given else (None, False)
    adds = [check_place(folder, item["repo"], "--add-dir")[0] for folder in options(args, "--add-dir")]
    texts = {"prompt.md": read(prompt)} | ({"system-prompt.md": read(system)} if system else {})
    spent = vibe_spent()
    why = f"Vibe's {spent[0]} is used up until {spent[1]:%a %d %b %H:%M}" if spent else ""
    folder = None
    # one lock up to the pid: `drop` and `cleaned` stop each check they find, and none starts after them
    with Locked():
        stage = checked_item(key)["stage"]
        if why:
            record_check(key, {"name": name, "refused": why})
            sys.exit(f"Refused: {why}. Run it after that. {checks.how_to_leave_out(key, name)}")
        os.makedirs(checks.folder(HOME, key), exist_ok=True)
        # claude-usage.py reads the stage from this name
        folder = tempfile.mkdtemp(prefix=f"{datetime.now():%Y%m%d-%H%M}-{stage}-{name}-", dir=checks.folder(HOME, key))
        for file, text in texts.items():
            write(os.path.join(folder, file), text)
        record_check(key, {"name": name, "folder": folder, "tools": tools})
        own = cwd if writable else tempfile.mkdtemp(prefix="vibe-check-")
        command = [PYTHON, "-I", VIBE_RUN, "run", "--check", own, "--cwd", cwd or own, "--prompt-file",
                   os.path.join(folder, "prompt.md"), "--out", os.path.join(folder, "run"), "--session-id", str(uuid.uuid4())]
        command += [word for tool in tools for word in ("--tool", tool)]
        command += [word for add in adds for word in ("--add-dir", add)]
        command += ["--system-prompt-file", os.path.join(folder, "system-prompt.md")] if system else []
        env = {**os.environ, **build_env(), **item_env(key)}
        token, _ = spawn_detached(command, os.path.join(folder, "wrapper.log"), env=env)
        write(os.path.join(folder, "pid"), token)
    print(f"Vibe check `{name}` runs with {', '.join(tools)}, writing only in {own}. Folder: {folder}", flush=True)
    vibe_check_wait(folder)


def record_check(key, run):
    """Adds one record to the Vibe checks of a feature. The caller holds `Locked`: two checks at once lose none, and `drop`
    or `cleaned` cannot remove the records in between."""
    checks = vibe_checks()
    data = checks.load(HOME, key)
    data["runs"].append(run)
    os.makedirs(os.path.dirname(checks.path(HOME, key)), exist_ok=True)
    save_json(checks.path(HOME, key), data)


def cmd_skip_vibe(key, args):
    """`skip-vibe {key} {name}`: your answer to leave a check out."""
    if len(args) != 3 or not vibe_checks().NAME.fullmatch(args[2]):
        sys.exit("skip-vibe needs <key> <name>")
    with Locked():
        item = load()["items"].get(key)
        if not item or item.get("stage") in FINISHED_STAGES:  # its checks are gone, or go at `cleaned`
            sys.exit(f"{key} has no stage of the RS Autopilot that can still be merged")
        record_check(key, {"name": args[2], "skip": True})
    print(f"{key}: the Vibe check `{args[2]}` is left out")


STARTS_AGENTS = ("loop", "start", "add", "answer", "review", "vibe-check", "vibe-resume", "move", "take-up")  # `move` is of an add-on
# The commands after which the saved queue is written at once; the loop writes it too, but it may not run
CHANGES_QUEUE = ("start", "add", "drop", "merge", "cleaned", "unhold", "revert", "move")


def stage_still_on():
    """True when a stage chat or Vibe builder of a feature in this run's autopilot home started it, while the autopilot
    works that feature. A test's throwaway home is another home."""
    if not STAGE_ITEM:
        return False
    home = os.path.dirname(os.path.dirname(os.path.abspath(STAGE_ITEM)))
    return (os.path.normcase(os.path.realpath(home)) == os.path.normcase(os.path.realpath(HOME))
            and os.path.exists(os.path.join(STAGE_ITEM, "autopilot.on")))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:2] and sys.argv[1] in STARTS_AGENTS and not {"--help", "-h", "--wait"} & set(sys.argv) and (why := interactive_only()):
        sys.exit(f"Refused: {why}")
    if os.environ.get("RS_VIBE_CHECK") and sys.argv[1:2] and sys.argv[1] in STARTS_AGENTS:
        sys.exit("Refused: a Vibe check starts no other agent")
    if os.name != "nt" and not sys.platform.startswith("linux"):
        sys.exit("The RS Autopilot runs on Windows and Linux only (RS.AI docs/autopilot.md → Where it may run).")
    args = sys.argv[1:]
    if "--help" in args or "-h" in args:  # before any command runs: `stop --help` must not stop the loop
        print(__doc__)
        return
    if joined := next((a for a in args if re.match(r"--[a-z-]+=", a)), None):  # `option` would skip it silently
        sys.exit(f"write `{joined.split('=', 1)[0]} <value>`, not `{joined}`")
    cmd = args[0] if args else ""
    key = args[1] if len(args) > 1 and not args[1].startswith("-") else None
    if cmd not in AUTOPILOT_FREE and stage_still_on():
        sys.exit(f"Refused: the stage chat or builder of {os.path.basename(STAGE_ITEM)} may run only `autopilot.py "
                 f"{'|'.join(c for c in AUTOPILOT_FREE if not c.startswith('-'))}`: the /rs:autopilot chat runs `{cmd}`.")
    if cmd == "costs" and key in ("import", "report"):  # before the folder below: a PC without the autopilot gets none
        if key == "import":
            cmd_costs_import()
        else:
            since = option(args, "--since")  # compared as text with the rows' dates, so only yyyy-mm-dd is read
            if "--since" in args and not re.fullmatch(r"\d{4}-\d\d-\d\d", since or ""):
                sys.exit("costs report --since takes a date as yyyy-mm-dd")
            cmd_costs_report(since)
        return
    os.makedirs(ITEMS, exist_ok=True)
    if cmd == "loop":
        cmd_loop("--new-code" not in args)
    elif cmd == "start":
        cmd_start("--go" in args)
    elif cmd == "stop":
        cmd_stop()
    elif cmd == "status":
        cmd_status()
    elif cmd == "steps":
        cmd_steps()
    elif cmd == "prs":
        cmd_prs(option(args, "--repo"))
    elif cmd == "news":
        cmd_news()
    elif cmd == "others":
        if not option(args, "--repo"):
            sys.exit("others needs --repo <folder>")
        cmd_others(option(args, "--repo"))
    elif cmd == "wait":
        extra = [a for a in args[1:] if a != "--take-over"]
        if extra:  # a mistyped `--take-over` would start a waiter that does not take over
            sys.exit(f"Refused: wait takes only --take-over, not {' '.join(extra)}. No waiter started.")
        cmd_wait("--take-over" in args)
    elif cmd == "answer" and key:
        cmd_answer(key)
    elif cmd == "approve-setup" and key and len(args) > 2:
        cmd_approve_setup(key, args[2])
    elif cmd == "drop" and key:
        cmd_drop(key)
    elif cmd == "cleaned" and key:
        cmd_cleaned(key)
    elif cmd == "merge" and key:
        other = option(args, "--with")
        if "--with" in args and not (other and ("--allowed" in args or "--said-yes" in args)):
            sys.exit("--with takes the key of the PR merged just before, and goes with --allowed or --said-yes")
        if "--said-yes" in args:
            cmd_merge(key, None, allowed=True, said_yes=True, with_key=other)
        elif "--allowed" in args:
            cmd_merge(key, None, allowed=True, with_key=other)
        elif len(args) < 3:
            sys.exit("merge needs <key> <sha>, the sha of its MERGE line, or <key> --allowed or --said-yes")
        else:
            cmd_merge(key, args[2])
    elif cmd == "unhold" and key:
        cmd_unhold(key, option(args, "--run"), option(args, "--why"))
    elif cmd == "revert" and key:
        cmd_revert(key, option(args, "--why"))
    elif cmd == "auto-answers":
        cmd_auto_answers(key)
    elif cmd == "game":
        if len(args) != 2:
            sys.exit(GAME_USAGE)
        cmd_game(args[1])
    elif cmd == "review":
        cmd_review(key, args)
    elif cmd == "vibe-check":
        cmd_vibe_check(args)
    elif cmd == "skip-vibe" and key:
        cmd_skip_vibe(key, args)
    elif cmd in COMMANDS:  # an add-on's own command
        COMMANDS[cmd](args)
    elif cmd == "add":
        takes_value = ("--repo", "--title", "--brief", "--note", "--from", "--change", "--ask", "--pr", "--builder")
        for i, a in enumerate(args[1:], 1):
            if not a.startswith("--") or args[i - 1] in takes_value:
                continue
            if a in takes_value:
                if i + 1 >= len(args) or args[i + 1].startswith("--"):
                    sys.exit(f"{a} needs a value")
            elif a not in ("--design-only", "--self-queued"):
                sys.exit(f"add takes no {a}")
        repo, title, start_from, request = option(args, "--repo"), option(args, "--title"), option(args, "--from"), option(args, "--change")
        question = option(args, "--ask")
        if not repo or not title:
            sys.exit("add needs --repo <folder> and --title \"<feature>\"")
        if start_from not in (None, "build"):
            sys.exit("--from takes build")
        if sum(1 for x in (request, start_from, question) if x) > 1:
            sys.exit("give one of --change, --from and --ask")
        if question is not None and not question.strip():
            sys.exit("--ask needs the question")
        design_only = "--design-only" in args
        if design_only and (request or start_from or question is not None):
            sys.exit("--design-only starts a design: give none of --change, --from and --ask with it")
        builder = option(args, "--builder")
        if "--builder" in args and builder not in BUILDERS:
            sys.exit("--builder takes claude or vibe")
        cmd_add(repo, title, option(args, "--brief"), option(args, "--note"), start_from, request, option(args, "--pr"),
                question, design_only, builder, "--self-queued" in args)
    elif cmd == "vibe-resume":
        if not option(args, "--repo"):
            sys.exit("vibe-resume needs --repo <folder>")
        cmd_vibe_resume(option(args, "--repo"))
    elif cmd == "take-up":
        for queue_line in saved_queue().take_up(here()):
            print(queue_line)
    elif cmd == "save-queue":
        queue_lines = saved_queue().save_now(here())
        print("\n".join(queue_lines))
        if queue_lines[0].startswith("Queue NOT saved"):
            sys.exit(1)  # `Reset` shows it as a warning
    else:
        sys.exit(__doc__)
    if cmd in CHANGES_QUEUE:
        save_queue()
    # The command released the state lock: the loop may look at its work now
    if wakes(args):
        wake()


# Optional add-ons: each addons/{name}/autopilot.py runs inside this file's namespace, after everything above, and may
# replace the functions above.
ADDON_FILES = os.path.join(RS, "addons", "*", "autopilot.py")
for _path in sorted(glob.glob(ADDON_FILES)):
    with open(_path, encoding="utf-8") as _f:
        exec(compile(_f.read(), _path, "exec"), globals())


if __name__ == "__main__":
    main()
