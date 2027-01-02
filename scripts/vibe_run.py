"""One Mistral Vibe run, checked: the launcher that the autopilot loop, `autopilot.py review` and `/rs:maintain`'s fix step share.

    python vibe_run.py run --cwd <folder> --prompt-file <file> --out <folder> [--session-id <uuid> | --resume <id>]
        [--model mistral-5-flash] [--thinking high]   (new sessions only: a resumed session keeps its own)
        [--time-limit 10800]
        [--branch <name>]       check that only this branch moved (a git worktree on that branch)
        [--readonly]            a review run: the worktree must come back unchanged
        [--checks "<command>"]  the repo's build and test command, run again after Vibe says it is done
        [--ensure-dotnet <script> [--workload <name>]...]
                                install the pinned SDK and workloads before Vibe and again before the checks
        [--measure]             also measure the memory of the checks: one more run of them
        [--allow <folder>]      one more folder the run may write in (repeat it); the worktree, the run folder, the folder of
                                the prompt file and the temp folder are always allowed
        [--check <folder>]      a check run (`autopilot.py vibe-check`): it writes only in <folder>, starts only with our
                                guard, without MCP servers, connectors and subagents, and takes no VIBE_ variable from the caller
        [--tool <name>]         a tool the run may use (repeat it): all others are off
        [--add-dir <folder>]    one more folder the run may read (repeat it)
        [--system-prompt-file <file>]
        [--price-limit 5]       dollars at list price; a check run has none without it
    python vibe_run.py checks --cwd <folder> --out <folder> --checks "<command>"
        [--ensure-dotnet <script> [--workload <name>]...] [--measure]   only the checks, no Vibe: writes exit.json
    python vibe_run.py findings <report.md>   the findings of a reviewer report, as JSON

`run` starts `vibe -p` with the sign-in of Vibe itself (`MISTRAL_API_KEY` is removed from its environment: a set key wins in
`-p` and moves the cost off the Pro allowance), waits, and writes `<out>/exit.json`. Just before the start it removes
the old temp files that would stop Vibe (`clear_leftovers`). A new session in a worktree whose `AGENTS.md` imports files
with `@{path}` gets their text before its prompt (`<out>/prompt-with-imports.md`): Vibe follows no import. In exit.json:
`kind` ok, missing (no `vibe`), signin, 402, limit (exit code 3: a limit, a refusal or the time limit; or a spent week,
with any exit code but 0), price (`PRICE_LIMIT` reached, also exit code 3), ensure-dotnet (the SDK or workload install
failed), guard (no start: the run would not have our guard), project-files (no start: a `.vibe` that is not the default
branch's) or crash (anything else); `damage`, what a run that
failed did to the repo; `problems`, what the check found that Vibe did not say; `denied`, the tool calls the guard hook denied; `checks`;
`usage` and `usd`, a list-price estimate, never money spent. Exit code 0: ok and no problems; 1: Vibe or the SDK install
failed, or the guard refused the start (the caller fails over only for Vibe's own kinds, and holds for ensure-dotnet);
2: the check found a mismatch (the caller stops).

The environment of the run holds `RS_VIBE_BUILDER=1`: `vibe/pre-tool.py` then denies `git push` and every `gh` call, so
the caller pushes and opens the PR, and a write or edit outside the folders in `RS_VIBE_ALLOW` (see `--allow`). Its
`VIBE_MODELS` makes the run compact at `COMPACT_AT` tokens and gives Vibe the list prices for `--max-price`; your own Vibe chats keep Vibe's default.
Tested with Vibe 3.2.7 (`--output json`, `--output-dir`, the session journal).
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = "vibe_run.py"
CHECKS_LIMIT = 1800  # seconds
DOTNET_LIMIT = 600  # seconds for an SDK and workload install; run_tree ends its whole process tree at the limit
# A .NET build's helper processes end with the build, instead of waiting 15 minutes with their memory (docs/autopilot.md → Memory)
NO_NODE_REUSE = {"MSBUILDDISABLENODEREUSE": "1"}
# The measured run starts its own .NET compiler and Gradle, and compiles Kotlin inside Gradle, so the peak holds them: a
# compiler or daemon that already runs is not counted
OWN_HELPERS = {"UseSharedCompilation": "false"}
GRADLE_OWN = "-Dorg.gradle.daemon=false -Dorg.gradle.project.kotlin.compiler.execution.strategy=in-process"
SIGN_IN = re.compile(r"sign-in has expired|not signed in|sign in again|expired or was revoked|vibe --setup", re.I)
# Billing's sentence for a spent week, "You've used your weekly included Vibe usage"
WEEK_SPENT = re.compile(r"weekly included Vibe usage", re.I)
IMPORT = re.compile(r"(?<![^\s(])@([^\s`]+)")  # `@docs/x.md`, not an email address
CODE = re.compile(r"(?ms)^[ \t]*(```|~~~).*?(?:^[ \t]*\1|\Z)|(`+)(?:(?!\n[ \t]*\n).)+?\2")  # a block, or a span
PRICE_LIMIT = 5  # dollars at list price for one run with its subagents
# Tokens at which a run's chat is summarised, instead of Vibe's 400,000: each call sends the whole chat again
COMPACT_AT = 250_000
# Vibe ignores an entry without `name` and `provider`, with only a warning (3.2.9). Other omitted fields keep the values of Vibe's model catalog.
# The catalog has no prices, and Vibe counts a model without prices as free, so this entry sets the list prices that --max-price uses.
COMPACT_MODELS = [{
    "alias": "mistral-5-0-flash",
    "name": "mistral-5-0-flash",
    "provider": "mistral",
    "auto_compact_threshold": COMPACT_AT,
    "input_price": 0.21,
    "cached_input_price": 0.025,
    "output_price": 0.60,
}]
PAYMENT = re.compile(r"\b402\b|payment required|allowance|quota|insufficient (?:credit|fund)", re.I)
DENIED = re.compile(r"Denied tool '([^']+)'")
TAIL = 30  # lines of a failing check kept in exit.json
LEFTOVER_AGE = 3600  # seconds: a temp file of Vibe's plugin store lives only while one file is copied
GUARD_HOOK = "rs-ai-guard"  # the name of our `pre_tool` hook in ~/.vibe/hooks.toml (setup.py `VIBE_HOOK_BLOCK`)
# What a check run sets: an MCP server, a connector or a subagent would be a tool outside `--tool`
CHECK_ENV = {"VIBE_ENABLE_MCP": "false", "VIBE_ENABLE_CONNECTORS": "false", "VIBE_ENABLE_SUBAGENTS": "false"}
# What a `.vibe` folder can hold that changes a check's guard or tools. Vibe keeps the first of two hooks with one name and
# reads a project's before mine, an agent file replaces `--enabled-tools`, and a config can move the model
CHECK_REFUSES = ("hooks.toml", "config.toml", "agents", "plugins")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def vibe_command():
    """The `vibe` to start: VIBE_BIN (the one a stage keeps, or a test's stand-in), else the version the autopilot keeps
    up to date (vibe_update.py), else `vibe` on PATH, else None."""
    return os.environ.get("VIBE_BIN") or load("vibe_update").current() or shutil.which("vibe")


def write_folders(cwd, out, prompt_file, extra=()):
    """The folders a run may write in: its worktree, its run folder, the folder of its prompt, the temp folder and
    the `--allow` folders. vibe/pre-tool.py denies a write or edit anywhere else."""
    folders = [cwd, out, Path(prompt_file).resolve().parent, tempfile.gettempdir(), *extra]
    return [str(Path(f).resolve()) for f in folders]


def vibe_env(base=None, allow=()):
    env = dict(base if base is not None else os.environ)
    env.pop("MISTRAL_API_KEY", None)
    env.update(NO_NODE_REUSE)
    env["RS_VIBE_BUILDER"] = "1"
    env["VIBE_MODELS"] = json.dumps(COMPACT_MODELS)
    env["VIBE_DISABLED_TOOLS"] = json.dumps(["unified_harness_scratchpad"])
    env["RS_VIBE_ALLOW"] = os.pathsep.join(allow)
    # The run's own name for the test phone lock (phone_lock.py), never that of the chat that started the loop
    env["CLAUDE_CODE_SESSION_ID"], env["CLAUDE_PID"] = f"vibe-{os.getpid()}", str(os.getpid())
    return env


def hooks_in(file):
    """The hooks of a hooks.toml, or [] when there is no file. Raises OSError or ValueError when it cannot be read."""
    import tomllib
    if not os.path.exists(file):
        return []
    hooks = tomllib.loads(Path(file).read_text(encoding="utf-8")).get("hooks", [])
    return [h for h in hooks if isinstance(h, dict)] if isinstance(hooks, list) else []


def takes_the_guards_name(folder):
    """Whether the project's `.vibe/hooks.toml` in `folder` has a hook named as our guard: Vibe would keep that one."""
    try:
        hooks = hooks_in(os.path.join(folder, ".vibe", "hooks.toml"))
    except (OSError, ValueError):
        return False  # Vibe cannot read it either, so it replaces nothing
    return any(str(h.get("name", "")).strip().casefold() == GUARD_HOOK for h in hooks)


def adapters():
    """The `vibe/pre-tool.py` of this RS.AI, and of its main checkout when this is a worktree (the live test of a branch)."""
    folders = [HERE.parent]
    code, common = git(HERE.parent, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if code == 0 and Path(common).name == ".git":
        folders.append(Path(common).parent)
    return [(f / "vibe" / "pre-tool.py").as_posix() for f in folders]


def guard_is_ours():
    """Whether my Vibe's hooks.toml holds the guard as setup.py writes it: the first hook of that name (Vibe keeps the
    first), for every tool, strict. The command may lack the argument `bash=$BASH_VERSION`: a hooks.toml from an older setup
    has none, and the adapter then reads more strictly."""
    try:
        hooks = hooks_in(load("vibe_store").VIBE_HOME / "hooks.toml")
    except (OSError, ValueError):
        return False
    hook = next((h for h in hooks if h.get("name") == GUARD_HOOK), {})
    return (hook.get("type") == "pre_tool" and hook.get("strict") is True and "match" not in hook
            and hook.get("command") in {f"python -I '{adapter}'{argument}" for adapter in adapters()
                                        for argument in ("", " bash=$BASH_VERSION")})


def guard_problem(cwd, add_dirs, check):
    """Why the run must not start, or "": it would not have our guard, or, for a check, a project file would change what
    it may use."""
    for folder in [cwd, *add_dirs]:
        if takes_the_guards_name(folder):
            return f"{folder}: its .vibe/hooks.toml has a hook named `{GUARD_HOOK}`, which would replace the guard"
        if check:
            if found := next((n for n in CHECK_REFUSES if os.path.lexists(os.path.join(folder, ".vibe", n))), None):
                return f"{folder}: its .vibe/{found} can change the guard or the tools of a check"
    if check:
        home = Path(os.path.realpath(Path.home()))
        for parent in Path(os.path.realpath(cwd)).parents:  # Vibe looks for a config.toml upward from its folder
            if parent != home and os.path.lexists(parent / ".vibe" / "config.toml"):
                return f"{parent}: its .vibe/config.toml would apply to the check"
    if not guard_is_ours():
        return ("~/.vibe/hooks.toml is missing or its guard is not RS.AI's, so Vibe would run without it. "
                "Fix: run `python setup.py --vibe` in RS.AI")
    return ""


def project_files_problem(folders):
    """Why the run must not start, or "": a folder's `.vibe` is not that of its default branch. Vibe reads a trusted
    project's files before mine (hooks, agents, config), and a run could have written them."""
    for folder in folders:
        if not os.path.lexists(os.path.join(folder, ".vibe")):
            continue
        default = git(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")[1].removeprefix("origin/") or "main"
        spec = ":(icase).vibe"  # Vibe reads `.Vibe` too where the disk ignores case
        changed = (("diff", "--name-only", "--ignore-submodules=none", f"origin/{default}...HEAD", "--", spec),
                   ("status", "--porcelain", "--ignored", "--untracked-files=all", "--ignore-submodules=none", "--", spec))
        answers = [git(folder, *args) for args in (*changed, ("ls-files", "--stage", "-v", "--", spec))]
        if any(code for code, _ in answers):
            return f"{folder}: git cannot say whether its .vibe is that of origin/{default}"
        # `H 100…` is a plain file that `status` looks at: a lower-case or `S` mark hides a change, and what a link or a
        # submodule holds can change unseen
        if any(out for _, out in answers[:-1]) or any(not line.startswith("H 100") for line in answers[-1][1].splitlines()):
            return f"{folder}: its .vibe is not that of origin/{default}, and it can change Vibe's guard, tools and model"
    return ""


def clear_leftovers():
    """Removes the temp files that Vibe runs left behind in its plugin store. Vibe removes them itself once they are a day
    old, but on Windows it cannot remove a read-only one, so from then on every start fails. Only files over an hour old,
    and no folders: the files in those can be hard links to the store's own files. Prints one line on stderr when it
    removed a file or could not (also when it cannot list the folder), and never fails."""
    folder = load("vibe_store").VIBE_HOME / "logs" / "session" / "plugins" / "tmp"
    before, removed, stuck = time.time() - LEFTOVER_AGE, 0, []
    try:
        entries = list(os.scandir(folder))
    except FileNotFoundError:  # no temp folder yet
        return
    except OSError as error:
        entries, stuck = [], [f", could not read {folder}: {error}"]
    for entry in entries:
        try:
            if not entry.is_file(follow_symlinks=False) or entry.stat(follow_symlinks=False).st_mtime > before:
                continue
            os.chmod(entry.path, stat.S_IREAD | stat.S_IWRITE)
            os.unlink(entry.path)
            removed += 1
        except FileNotFoundError:  # another run removed it
            pass
        except OSError as error:
            stuck.append(f", could not remove {entry.path}: {error}")
    if removed or stuck:
        print(f"{SCRIPT}: leftover temp files of Vibe's plugin store: removed {removed}{''.join(stuck)}", file=sys.stderr)


def repo_imports(cwd):
    """The files that the worktree's AGENTS.md imports with `@{path}`, also through each other: Claude Code follows these,
    Vibe does not. A path is relative to the file that names it; an `@` in code does not count; a file outside the
    worktree, also through a link, is never read. Returns ([(path in the repo, text)], [each `.md` name not read])."""
    root = Path(os.path.realpath(cwd))
    files, missing, seen, todo = [], [], set(), [root / "AGENTS.md"]
    for n, path in enumerate(todo):  # it grows on the way
        path = Path(os.path.realpath(path))
        if not path.is_relative_to(root) or not path.is_file():
            continue
        seen.add(path)
        text = path.read_text(encoding="utf-8", errors="replace")
        if n:
            files.append((path.relative_to(root).as_posix(), text))
        for name in IMPORT.findall(CODE.sub(" ", text)):
            name = name.rstrip(".,;:!?)]}\"'")
            found = Path(os.path.realpath(path.parent / os.path.expanduser(name)))
            if found in seen:
                continue
            seen.add(found)
            if found.is_relative_to(root) and os.path.isfile(found):
                todo.append(found)
            elif name.lower().endswith(".md"):
                missing.append(name)
    return files, missing


def with_imports(cwd, prompt_file, out):
    """The prompt file of a new session: `prompt_file` itself, or a copy with the files that AGENTS.md imports before it."""
    files, missing = repo_imports(cwd)
    if not files and not missing:
        return prompt_file
    parts = ["# Files that AGENTS.md imports\n\nThe files that this repo's `AGENTS.md` imports with `@` are already here, "
             "each under its path: do not read them again."]
    parts += [f"## {name}\n\n{text.strip()}" for name, text in files]
    for name in missing:
        parts.append(f"`{name}`: imported, but missing or outside the repo, so not here.")
        print(f"{SCRIPT}: AGENTS.md imports {name}, which is missing or outside the repo: not read", file=sys.stderr)
    path = Path(out) / "prompt-with-imports.md"
    path.write_text("\n\n".join([*parts, "---", Path(prompt_file).read_text(encoding="utf-8")]), encoding="utf-8")
    return path


def command(vibe, prompt_file, out, model, thinking, session_id=None, resume=None, time_limit=10800,
            price_limit=PRICE_LIMIT, tools=(), add_dirs=(), system_prompt_file=None, check=False):
    """The `vibe -p` command line. A run is new (`--session-id`) or goes on with answers (`--resume`). Vibe counts the price
    of each run from zero, also of one that resumes. `price_limit` None: no limit."""
    cmd = [vibe, "-p", "--prompt-file", str(prompt_file)]
    if not resume:
        cmd += ["--model", model, "--thinking", thinking]  # Vibe 3.2.7 refuses both on a resumed session: it keeps them
    cmd += ["--trust", "--auto-approve", "--output", "json", "--output-dir", str(out), "--time-limit", str(time_limit)]
    cmd += [] if price_limit is None else ["--max-price", str(price_limit)]
    cmd += ["--resume", resume] if resume else ["--session-id", session_id] if session_id else []
    cmd += ["--agent", "default"] if check else []  # not the project's `default_agent`
    cmd += [word for tool in tools for word in ("--enabled-tools", tool)]
    cmd += [word for folder in add_dirs for word in ("--add-dir", str(folder))]
    cmd += ["--system-prompt-file", str(system_prompt_file)] if system_prompt_file else []
    return cmd


def classify(code, text, export):
    """The kind of a finished run: ok, signin, 402, price (PRICE_LIMIT reached), limit or crash. `text` is stderr plus the model's error message."""
    if code == 0:
        return "ok"
    if (export or {}).get("outcome") == "price_limit":
        return "price"
    error = (export or {}).get("error") or {}
    seen = f"{text}\n{error.get('message') or ''} {error.get('code') or ''}"
    if SIGN_IN.search(seen):
        return "signin"
    if WEEK_SPENT.search(seen):
        return "limit"
    if PAYMENT.search(seen):
        return "402"
    return "limit" if code == 3 else "crash"


def load(name):
    """The script `{name}.py` next to this one, as a module: `python -I` leaves this folder off the import path."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(cwd, *args):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout.strip()


def in_own_repo(cwd):
    """Whether `cwd` shares its git common folder with the repo this script is in (a worktree of it counts)."""
    def common(folder):
        return os.path.normcase(git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")[1])
    own = common(HERE.parent)
    return bool(own) and own == common(cwd)


def hand_commit_ok(cwd, sha):
    """Whether a hand commit on the default branch touches only `me/` and `projects/`: it has files, and all of them are
    under those folders. `--no-renames` lists both sides of a move, `-z` keeps non-ASCII names unquoted."""
    code, out = git(cwd, "diff-tree", "--no-commit-id", "--name-only", "-r", "--no-renames", "-z", sha)
    files = [f for f in out.split("\0") if f]
    return code == 0 and bool(files) and all(f.startswith(("me/", "projects/")) for f in files)


def snapshot(cwd, branch):
    """What a run must not change but the item's branch: the default branch (tip and the number of its reflog entries),
    the tags, and the remote ref of the branch (only the caller pushes)."""
    default = git(cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")[1].removeprefix("origin/") or "main"
    return {"branch": git(cwd, "symbolic-ref", "--short", "HEAD")[1], "head": git(cwd, "rev-parse", "HEAD")[1],
            "default": default, "tip": git(cwd, "rev-parse", "--verify", "-q", f"refs/heads/{default}")[1],
            "reflog": len(git(cwd, "reflog", "show", "--format=%gs", f"refs/heads/{default}")[1].splitlines()),
            "tags": git(cwd, "tag", "--list", "--format=%(refname) %(objectname)")[1],
            "status": git(cwd, "status", "--porcelain")[1],
            "remote": git(cwd, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{branch}")[1]}


def moved(before, after, cwd, branch, readonly):
    """The problems a run left: anything but the item's branch moved, or a review changed the worktree."""
    problems = []
    if after["branch"] != branch:
        problems.append(f"the worktree is on `{after['branch'] or 'a detached head'}`, not on `{branch}`")
    elif before["head"] != after["head"]:
        if not git(cwd, "merge-base", "--is-ancestor", before["head"], after["head"])[0] == 0:
            problems.append(f"`{branch}` was rewritten: {before['head'][:8]} is no longer in it")
    if readonly and (before["head"] != after["head"] or before["status"] != after["status"]):
        problems.append("a review run changed the worktree (it must only read)")
    elif not readonly and after["status"]:
        problems.append("the run left changes that are not committed (the loop pushes commits only): "  # SOFT_PROBLEMS in autopilot_body.py
                        + "; ".join(after["status"].splitlines()[:5]))
    if before["tip"] != after["tip"]:
        entries = git(cwd, "reflog", "show", "--format=%H %gs", f"refs/heads/{after['default']}")[1].splitlines()
        new = entries[:max(len(entries) - before["reflog"], 0)]
        # Git's own moves are fine. hooks/me-sync.py commits me/ and projects/ on the default branch and rebases it
        # when a chat starts or ends, and a chat may commit those folders there with any message, so a `commit: `
        # passes by its files, only in the repo this script is in. The hashes come from the reflog, which keeps the
        # ones made during the run even when a later rebase gives them new hashes.
        mine = ("pull", "merge", "fast-forward", "update by push", "rebase (finish)")
        own = in_own_repo(cwd)
        refused = []
        for entry in new:
            sha, _, subject = entry.partition(" ")
            if subject.startswith(mine):
                continue
            if own and subject.startswith("commit: ") and hand_commit_ok(cwd, sha):
                continue
            refused.append(f"{sha[:8]} {subject[:50]}")  # short, so a caller's cut keeps more than one
        if refused or not new:
            more = f"; and {len(refused) - 5} more" if len(refused) > 5 else ""
            problems.append(f"`{after['default']}` moved by something other than a pull: "
                            f"{'; '.join(refused[:5]) + more if refused else 'no reflog entry'}")
    gone = set(before["tags"].splitlines()) - set(after["tags"].splitlines())  # a tag another chat's fetch brought in is no problem
    if gone:
        problems.append("a tag was removed or moved: " + ", ".join(sorted(g.split(" ")[0] for g in gone)))
    if before["remote"] != after["remote"]:
        problems.append(f"`origin/{branch}` moved: only the caller pushes")
    return problems


def run_in(folder, checks, extra):
    return load("run_tree").run_tree(checks, CHECKS_LIMIT, shell=True, cwd=folder, text=True, encoding="utf-8", errors="replace",
                                     env={**os.environ, **NO_NODE_REUSE, **extra})


def ensure_dotnet(cwd, script, workloads):
    """Installs the SDK and workloads in the detached run, not in the autopilot's locked tick. Returns the error text,
    else None. run_tree ends the installer and its children at DOTNET_LIMIT."""
    if os.name == "nt" or not script:
        return None
    try:
        done = load("run_tree").run_tree(["bash", script, cwd, *workloads], DOTNET_LIMIT,
                                        text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return f"ensure-dotnet did not end within {DOTNET_LIMIT // 60} minutes; its process tree was stopped"
    except OSError as error:
        return f"ensure-dotnet could not run ({type(error).__name__}: {error})"
    if done.returncode:
        return f"ensure-dotnet failed (exit {done.returncode}): {(done.stderr or done.stdout).strip()[:300]}"
    return None


def tail_of(p):
    return "\n".join((p.stdout + p.stderr).strip().splitlines()[-TAIL:])


def run_checks(cwd, checks, measured=False):
    """Runs the repo's checks again. Returns {'ran': True, 'ok': bool, 'tail': the last lines of a failure}, plus what
    `measure` says when they pass and `measured` asks for it."""
    try:
        p = run_in(cwd, checks, {})
    except subprocess.TimeoutExpired:
        return {"ran": True, "ok": False, "tail": f"the checks did not end within {CHECKS_LIMIT // 60} minutes"}
    ok = p.returncode == 0
    return {"ran": True, "ok": ok, "tail": "" if ok else tail_of(p), **(measure(cwd, checks) if ok and measured else {})}


def measure(cwd, checks):
    """Runs the checks once more, in a clean copy of the worktree's commit, so nothing is skipped as up to date. Returns
    {'peakGb': the most memory they held at one time, rounded up to 0.1 GB}, else {'peakError': why}."""
    copy = tempfile.mkdtemp(prefix="rs-measure-")
    git = ["git", "-C", cwd, "worktree"]
    try:
        peak = load("autopilot/pc" if os.name == "nt" else "autopilot/pc_linux").peak_meter()
        subprocess.run([*git, "add", "--detach", copy, "HEAD"], check=True, capture_output=True, timeout=300)
        gradle = f"{os.environ.get('GRADLE_OPTS', '')} {GRADLE_OWN}".strip()
        p = run_in(copy, checks, {**OWN_HELPERS, "GRADLE_OPTS": gradle})
        if p.returncode:  # a failed run can stop early, so its peak says nothing
            return {"peakError": f"the checks fail in a clean copy: {tail_of(p)}"}
        return {"peakGb": -(-peak() * 10 // 2**30) / 10}
    except (OSError, AttributeError, subprocess.SubprocessError) as e:  # AttributeError: neither Windows nor Linux
        return {"peakError": str(e)}
    finally:
        subprocess.run([*git, "remove", "--force", copy], capture_output=True)
        shutil.rmtree(copy, ignore_errors=True)


def drop_copies(out):
    """Removes the copy of the session that Vibe writes into the output folder (hundreds of MB a day). Only this run reads it,
    and Vibe keeps its own under ~/.vibe/logs. What is left: export.json, out.json, final.md, exit.json, the prompt."""
    for name in ("session", "subagents"):
        shutil.rmtree(Path(out) / name, ignore_errors=True)


def final_text(out_json):
    """The model's last message: the last assistant message of the `--output json` array."""
    try:
        entries = json.loads(out_json)
    except ValueError:
        return ""
    for e in reversed(entries if isinstance(entries, list) else []):
        if isinstance(e, dict) and e.get("type") == "message" and e.get("role") == "assistant":
            return "".join(c.get("text", "") for c in e.get("content") or [] if isinstance(c, dict)).strip()
    return ""


def guard_notices(value, found):
    """Adds each guard denial in a journal record or an output entry to `found` as {notice id: (createdAt, tool)}: a notice
    of a pre_tool hook that ended in an error (the other hook points also report `error`). Text that only quotes a
    denial, such as a tool result, is not a notice and does not count."""
    if isinstance(value, list):
        for item in value:
            guard_notices(item, found)
    elif isinstance(value, dict):
        detail = value.get("detail")
        if value.get("type") == "notice" and isinstance(detail, dict) and detail.get("kind") == "hook_completed" \
                and detail.get("scope") == "pre_tool" and detail.get("status") == "error":
            text = str(value.get("message") or detail.get("content") or "")
            tool = DENIED.search(text)
            found[value.get("id") or (value.get("createdAt"), text)] = (value.get("createdAt"), tool.group(1) if tool else "?")
            return
        for item in value.values():
            guard_notices(item, found)


def denials(out, out_json, started):
    """(tools, problem): the tool calls the guard hook denied in this run, one per notice, in order. The notices come from
    the session journal in the output folder and from the `--output json` stream, by notice id: the journal can miss the
    early records of a long run, and the stream of a resumed run also holds the notices of the runs before it, so only
    notices from `started` (an ISO time) on count. A journal that is not there, or has a line that is not JSON, is a
    problem: the check cannot say what was denied."""
    folder = Path(out) / "session" / "journal"
    files = sorted(folder.glob("*.jsonl")) if folder.is_dir() else []
    if not files:
        return [], f"no session journal in {folder}: Vibe's output format changed, update scripts/vibe_run.py"
    found = {}
    for f in files:
        # Not splitlines(): it also splits on U+2028 and the like, which JSON allows as they are inside a string
        lines = f.read_text(encoding="utf-8", errors="replace").split("\n")
        for number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError as error:
                if number == len(lines):  # no newline after it
                    return [], f"{f.name} line {number} is cut off: Vibe did not finish writing it"
                return [], f"{f.name} line {number} is not JSON ({error}): update scripts/vibe_run.py if Vibe's journal format changed"
            if '"hook_completed"' in line:
                guard_notices(record, found)
    try:
        guard_notices(json.loads(out_json), found)
    except ValueError:
        pass  # a run that died early prints no JSON: the journal is then the only record
    start_ms = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp() * 1000
    ordered = sorted((created if isinstance(created, int) else 0, tool) for created, tool in found.values()
                     if not isinstance(created, int) or created >= start_ms)
    return [tool for _, tool in ordered], None


def list_price(out):
    """(tokens, usd) of the run from its export.json at list price, as scripts/vibe-usage.py reads it. usd is None when
    no list price is known."""
    try:
        usage = load("vibe-usage")
        rows = usage.run_rows([out])
    except SystemExit as e:  # the reader says what changed
        return None, None, str(e)
    if not rows:
        return None, None, f"no export.json in {out}"
    tokens = {k: sum(r[k] for r in rows) for k in ("input", "cached", "output")}
    prices = [r["usd"] for r in rows]
    return {"model": rows[0]["model"], **tokens}, (None if None in prices else round(sum(prices), 4)), None


def run(args):
    load("unattended").require()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    result = {"kind": "crash", "exit": None, "started": now(), "problems": [], "denied": [], "checks": {"ran": False},
              "estimate": "list price"}
    if not (args.readonly or args.check):
        error = ensure_dotnet(args.cwd, args.ensure_dotnet, args.workload)
        if error:
            result.update(kind="ensure-dotnet", error=error, ensurePhase="before-vibe")
            return finish(out, result)
    if args.check:  # before anything reads them: the caller's VIBE_BIN, VIBE_HOME and config variables count for nothing
        for name in [n for n in os.environ if n.upper().startswith("VIBE_") or n.upper() == "AGENTS_HOME"]:
            del os.environ[name]
    vibe = vibe_command()
    if not vibe:
        result.update(kind="missing", error="`vibe` is not on PATH: install Mistral Vibe (uv tool install mistral-vibe) and sign in with `vibe --setup`")
        return finish(out, result)
    if problem := guard_problem(args.cwd, args.add_dir, bool(args.check)):
        result.update(kind="guard", error=problem)
        return finish(out, result)
    if problem := project_files_problem([args.cwd, *args.add_dir]):
        result.update(kind="project-files", error=problem)
        return finish(out, result)
    before = snapshot(args.cwd, args.branch) if args.branch else None
    # a resumed session still has them
    prompt_file = args.prompt_file if args.resume else with_imports(args.cwd, args.prompt_file, out)
    price_limit = args.price_limit
    if price_limit is None and not args.check:  # a check run has none: its count and price are not capped
        price_limit = PRICE_LIMIT
    cmd = command(vibe, prompt_file, out, args.model, args.thinking, args.session_id, args.resume, args.time_limit,
                  price_limit, args.tool, args.add_dir, args.system_prompt_file, bool(args.check))
    err = out / "err.txt"
    if args.check:
        env = {**vibe_env(allow=[str(Path(args.check).resolve())]), **CHECK_ENV, "RS_VIBE_CHECK": "1"}
    else:
        env = vibe_env(allow=write_folders(args.cwd, out, args.prompt_file, args.allow))
    clear_leftovers()
    try:
        with open(out / "out.json", "w", encoding="utf-8") as o, open(err, "w", encoding="utf-8") as e:
            # not run_tree(): it captures the output, and this goes to files
            p = subprocess.Popen(cmd, cwd=args.cwd, env=env, stdin=subprocess.DEVNULL, stdout=o, stderr=e,
                                 start_new_session=os.name != "nt")
            try:
                code = p.wait(timeout=args.time_limit + 300)
            except subprocess.TimeoutExpired:
                load("run_tree").end_tree(p)  # with what Vibe started, which would go on in the worktree
                p.wait()
                code = 3  # the time limit of Vibe itself did not end it: same kind as a limit
            except BaseException:
                load("run_tree").end_tree(p)
                raise
    except OSError as error:
        result.update(error=f"could not start {vibe}: {error}")
        return finish(out, result)
    out_json = (out / "out.json").read_text(encoding="utf-8", errors="replace")
    try:
        export = json.loads((out / "export.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        export = None
    err_text = err.read_text(encoding="utf-8", errors="replace")
    result.update(exit=code, kind=classify(code, err_text, export), outcome=(export or {}).get("outcome"),
                  stop_reason=(export or {}).get("stop_reason"), sessionId=(export or {}).get("session_id") or args.session_id or args.resume)
    if result["kind"] != "ok":
        message = ((export or {}).get("error") or {}).get("message") or (err_text.strip().splitlines() or [""])[-1]
        result["error"] = str(message)[:300]
    final = final_text(out_json)
    (out / "final.md").write_text(final, encoding="utf-8")
    tools, problem = denials(out, out_json, result["started"]) if export is not None else ([], None)
    result["denied"] = tools
    if problem and result["kind"] == "ok":
        result["problems"].append(problem)
    tokens, usd, why = list_price(out) if export is not None else (None, None, None)
    result.update(usage=tokens, usd=usd)
    if why and result["kind"] == "ok":
        result["problems"].append(why)
    if before is not None:  # also after a failed run: it may have damaged the repo before it stopped
        problems = moved(before, snapshot(args.cwd, args.branch), args.cwd, args.branch, args.readonly)
        if result["kind"] == "ok":
            result["problems"] += problems
        else:  # work half done is left uncommitted, which is no damage
            damage = [p for p in problems if not p.startswith("the run left changes")]
            if damage:
                result["damage"] = damage
                result["error"] = "; ".join([*damage, result["error"]])[:300]
    if result["kind"] == "ok":
        if args.checks:
            # Vibe may have moved global.json: read the pin again now, immediately before the checks.
            error = ensure_dotnet(args.cwd, args.ensure_dotnet, args.workload)
            if error:
                result.update(kind="ensure-dotnet", error=error, ensurePhase="after-vibe")
                return finish(out, result)
            result["checks"] = run_checks(args.cwd, args.checks, args.measure)
            if not result["checks"]["ok"]:
                last = (result["checks"]["tail"].splitlines() or [""])[-1]
                result["problems"].append(f"the repo's checks fail after the run: {last}".rstrip(": "))
    if result["kind"] == "ok" and not result["problems"]:  # a run that failed keeps them, to find the cause
        drop_copies(out)
    return finish(out, result)


def checks_only(args):
    """The repo's checks with no Vibe run: the same exit.json, for the loop."""
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    result = {"kind": "ok", "exit": 0, "started": now(), "problems": [], "denied": [], "checks": {"ran": False}}
    error = ensure_dotnet(args.cwd, args.ensure_dotnet, args.workload)
    if error:
        result.update(kind="ensure-dotnet", exit=None, error=error, ensurePhase="checks")
        return finish(out, result)
    result["checks"] = run_checks(args.cwd, args.checks, args.measure)
    if not result["checks"]["ok"]:
        result["problems"].append("the repo's checks fail")
    return finish(out, result)


def finish(out, result):
    result["ended"] = now()
    part = Path(out) / "exit.json.tmp"  # replaced in one step: the loop reads exit.json while a run ends
    part.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(part, Path(out) / "exit.json")
    print(json.dumps({k: result.get(k) for k in ("kind", "exit", "problems", "denied", "usd", "error")}, ensure_ascii=False))
    return 0 if result["kind"] == "ok" and not result["problems"] else 1 if result["kind"] != "ok" else 2


# --- Reviewer reports ------------------------------------------------------------------------------------------------

HEADING = re.compile(r"^###\s+(\d+)\.\s*(.+)$")


def findings(report):
    """The findings of an `agents/reviewer.md` report: {'findings': [{n, sev, section, file, line, introduced, size, text, again}],
    'seen': [line, ...]}. A heading reads `### {n}. {severity} · {section} · `{file}:{line}` · introduced: yes|no`."""
    items, seen, current, where = [], [], None, None
    for line in report.splitlines():
        m = HEADING.match(line)
        if m:
            parts = [p.strip() for p in m.group(2).split("·")]
            loc = re.search(r"`([^`]+)`", m.group(2))
            current = {"n": int(m.group(1)), "sev": parts[0], "section": parts[1] if len(parts) > 1 else "",
                       "file": (loc.group(1) if loc else "").rsplit(":", 1)[0],
                       "line": int(n.group(1)) if loc and (n := re.search(r":(\d+)(?:[-–]\d+)?$", loc.group(1))) else None,
                       "introduced": not re.search(r"introduced:\s*no", m.group(2), re.I),
                       "size": (re.search(r"size:\s*(small|major)", m.group(2), re.I) or [None, ""])[1].lower(), "text": "",
                       "again": bool(re.search(r"again:\s*yes", m.group(2), re.I))}
            items.append(current)
            where = "finding"
        elif line.startswith("## "):
            where = "seen" if line[3:].strip().lower().startswith("seen nearby") else None
            current = None
        elif where == "finding" and current is not None:
            current["text"] += line + "\n"
        elif where == "seen" and line.lstrip().startswith("- "):
            seen.append(line.lstrip()[2:].strip())
    for f in items:
        f["text"] = f["text"].strip()
    return {"findings": items, "seen": seen}


def main():
    ap = argparse.ArgumentParser(prog=SCRIPT, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--cwd", required=True)
    r.add_argument("--prompt-file", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--session-id")
    r.add_argument("--resume")
    r.add_argument("--model", default="mistral-5-flash")
    r.add_argument("--thinking", default="high")
    r.add_argument("--time-limit", type=int, default=10800)
    r.add_argument("--branch")
    r.add_argument("--readonly", action="store_true")
    r.add_argument("--allow", action="append", default=[])
    r.add_argument("--checks")
    r.add_argument("--measure", action="store_true", help="also measure the memory of the checks: one more run of them")
    r.add_argument("--check", help="a check run that writes only in this folder")
    r.add_argument("--tool", action="append", default=[])
    r.add_argument("--add-dir", action="append", default=[])
    r.add_argument("--system-prompt-file")
    r.add_argument("--price-limit", type=float)
    c = sub.add_parser("checks")
    c.add_argument("--cwd", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--checks", required=True)
    c.add_argument("--measure", action="store_true")
    for parser in (r, c):
        parser.add_argument("--ensure-dotnet", help="the add-on's SDK and workload installer, run before Vibe and checks")
        parser.add_argument("--workload", action="append", default=[])
    f = sub.add_parser("findings")
    f.add_argument("report")
    args = ap.parse_args()
    if args.cmd == "findings":
        print(json.dumps(findings(Path(args.report).read_text(encoding="utf-8")), ensure_ascii=False, indent=1))
        return 0
    if args.cmd == "checks":
        return checks_only(args)
    if bool(args.session_id) == bool(args.resume):
        sys.exit(f"{SCRIPT}: give exactly one of --session-id and --resume")
    if args.readonly and not args.branch:
        sys.exit(f"{SCRIPT}: --readonly needs --branch")
    if os.environ.get("RS_VIBE_CHECK"):
        sys.exit(f"{SCRIPT}: a check run starts no other Vibe")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
