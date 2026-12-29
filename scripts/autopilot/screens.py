"""The mockup check for screens (rules/screens.md): which files are screen files, why a PR that changes one may not be
published yet (`refusal`), and what a design note misses (`note_problem`). The autopilot's guard, its Vibe loop and its
merge check call `refusal`, so they cannot differ. Only repos with a folder in RS.AI's projects/ are checked."""
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

RS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RULES = os.path.join(RS, "scripts", "autopilot", "rules", "screens.md").replace("\\", "/")
EXTENSIONS = (".axaml", ".xaml", ".razor", ".cshtml", ".html", ".css", ".scss", ".jsx", ".tsx", ".svg")
ANDROID_RES = re.compile(r"(?:^|/)res/(?:layout|drawable|values)(?:-[^/]*)?/")
TEST_FOLDER = re.compile(r"(?:^|/)(?:tests?|__tests__|androidtest|[^/]*\.tests?)/", re.IGNORECASE)
SCREEN_FILES_LINE = re.compile(r"^(?:[-*] )?Screen files:[ \t]*(.*?)[ \t]*$", re.MULTILINE | re.IGNORECASE)
FIRST_SCREEN_LINE = re.compile(r"^(?:[-*] )?First screen:[ \t]*\S", re.MULTILINE | re.IGNORECASE)
FEATURE_PART = re.compile(r"^## Feature\b.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)
SCREENS_LINE = re.compile(r"^(?:[-*] )?(?:\*\*)?Screens:(?:\*\*)?[ \t]*(.*?)[ \t]*$", re.MULTILINE | re.IGNORECASE)
PICTURE = re.compile(r"`([^`]+\.(?:png|jpe?g|webp))`", re.IGNORECASE)
REASON = re.compile(r"[ \t]*\([^()]*\)\.?$")  # in brackets at the end of a `Screen files:` or `Screens:` line


def screens_readme(repo):
    """The README of the repo's folder in RS.AI's projects/, or None: such a repo is not checked."""
    spec = importlib.util.spec_from_file_location("sync_rules_screens", os.path.join(RS, "hooks", "sync-rules.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    found = module.project_links(Path(RS) / "projects").get(os.path.basename(os.path.normpath(repo)).lower())
    return str(found[0] / "README.md") if found else None


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def screen_setting(readme_text):
    """(off, extra): the `Screen files:` line of a notes README. `none` turns the check off; else its comma-separated
    patterns add to the screen files (a name, or a path when it holds a `/`). A reason in brackets at the end is ignored."""
    m = SCREEN_FILES_LINE.search(readme_text)
    value = REASON.sub("", m[1]) if m else ""
    value = value.replace("`", "").strip(" .")
    if value.lower() == "none":
        return True, []
    return False, [p.strip() for p in value.split(",") if p.strip()]


def is_screen(path, extra=()):
    """Whether a changed file is part of a screen."""
    path = path.replace("\\", "/")
    if TEST_FOLDER.search(path):
        return False
    low = path.lower()
    if low.endswith(EXTENSIONS) or ANDROID_RES.search(low):
        return True
    return any(fnmatch.fnmatchcase(low if "/" in p else os.path.basename(low), p.lower()) for p in extra)


def git_names(repo, *args):
    """The file names a `git diff` gives, or raises RuntimeError."""
    p = subprocess.run(["git", "-C", repo, "diff", "--name-only", "--no-renames", "-z", *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=60)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[:200])
    return [n for n in p.stdout.split("\0") if n]


def fetch(repo):
    """Fetches origin. Returns what to add to a refusal when that failed, else ""."""
    p = subprocess.run(["git", "-C", repo, "fetch", "origin", "--quiet"], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=180)
    return f" (git fetch failed: {p.stderr.strip()[:200]})" if p.returncode else ""


def picture_kind(path):
    """"png", "jpg" or "webp" by the file's first bytes, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    return "webp" if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else None


def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def load(item_dir):
    """screens.json of the feature's folder as a dict, or None when it is missing or cannot be read."""
    try:
        data = json.loads(Path(item_dir, "screens.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def resolved(base, path):
    return os.path.normpath(os.path.join(base, os.path.expanduser(str(path or ""))))


def file_problem(data, item_dir):
    """What is wrong with screens.json itself and its pictures, or ""."""
    if data is None:
        return "screens.json is missing or cannot be read"
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", str(data.get("head") or "")):
        return "`head` is not the sha of the commit the pictures were made at"
    screens = data.get("screens")
    if not screens:
        return "" if str(data.get("noChange") or "").strip() else "it has no screens and no `noChange` reason"
    if not isinstance(screens, list) or not all(isinstance(s, dict) for s in screens):
        return "`screens` is not a list of screens"
    for s in screens:
        name = s.get("name") or "a screen"
        paths = {}
        for k in ("mockup", "built"):
            paths[k] = resolved(item_dir, s.get(k))
            if not s.get(k) or not os.path.isfile(paths[k]):
                return f"{name}: the {k} picture does not exist ({s.get(k) or 'no path'})"
            if not picture_kind(paths[k]):
                return f"{name}: the {k} picture is no PNG, JPG or WebP ({s.get(k)})"
        if os.path.samefile(paths["mockup"], paths["built"]):
            return f"{name}: the mockup and the built picture are the same file"
        reason = s.get("identical")  # two real screenshots can come out equal; else equal bytes mean a copy
        if not (isinstance(reason, str) and reason.strip()) and digest(paths["mockup"]) == digest(paths["built"]):
            return (f"{name}: the mockup and the built picture are the same. When both are real screenshots that came "
                    f"out equal, say why in `identical`; never pass a copied file")
        if s.get("verdict") != "matches":
            return (f"{name}: the verdict is {s.get('verdict') or 'missing'}, not `matches`: fix the screen, or "
                    f"compare it with a new mockup that the user approved")
    return ""


def check(item_dir, repo, base, head, readme_text, extra):
    """`refusal` without the fetch and retry."""
    changed = [f for f in git_names(repo, f"origin/{base}...{head}") if is_screen(f, extra)]
    if not changed:
        return ""
    data = load(item_dir)
    problem = file_problem(data, item_dir)
    if not problem:
        later = set(git_names(repo, str(data["head"]), head))
        stale = [f for f in changed if f in later]
        if stale:
            problem = f"{', '.join(stale[:3])} changed after the pictures were made ({str(data['head'])[:8]})"
        elif data.get("screens") and not FIRST_SCREEN_LINE.search(readme_text):
            problem = ("this app has no `First screen:` line yet: build one screen, ask the user with both pictures "
                       "(`needsUser`), write the line, then build the others")
    if not problem:
        return ""
    return f"it changes screen files ({', '.join(changed[:3])}), and {problem}"


def refusal(item_dir, repo, base, head, readme):
    """Why the PR (`head` against `base`, in the git folder `repo`) may not be published, with what to do, or "".
    `readme` is the project's notes README; without one the repo is not checked. A git that cannot compare them
    refuses too."""
    if not readme:
        return ""
    text = read(readme)
    off, extra = screen_setting(text)
    if off:
        return ""
    failed = ""
    try:
        try:
            why = check(item_dir, repo, base, head, text, extra)
        except RuntimeError:
            why = None
        if why is None or why:  # a head or base this checkout does not have yet, or an old base: fetch, then decide
            failed = fetch(repo)
            why = check(item_dir, repo, base, head, text, extra)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        return f"the screen check cannot compare {base} and {head[:8]}: {e}{failed}"
    if not why:
        return ""
    return (f"{why}. Read {RULES}: make the pictures and write "
            f"{Path(item_dir, 'screens.json').as_posix()}. Project notes: {Path(readme).as_posix()}")


def note_problem(note, readme):
    """What a design note's `Screens:` part under `## Feature` misses, or "" (R8)."""
    if not readme or screen_setting(read(readme))[0]:
        return ""
    part = FEATURE_PART.search(read(note))
    m = SCREENS_LINE.search(part[0]) if part else None
    if not m:
        return "no `Screens:` part under `## Feature`"
    if REASON.sub("", m[1]).strip(" .`").lower() == "none":
        return ""
    lines, indent = [], 0
    for line in part[0][m.end():].lstrip("\r\n").splitlines():
        text = line.lstrip()
        if text.startswith(("- ", "* ")) and (not lines or len(line) - len(text) == indent):
            indent = len(line) - len(text)
            lines.append(text)
        elif line != text and lines:  # a wrapped line
            lines[-1] += " " + text
        else:
            break
    if m[1]:
        return "`Screens:` takes `none`, or a line per screen under it"
    if not lines:
        return "`Screens:` has no screen under it"
    problems = []
    for line in lines:
        name = line[2:].split(":")[0].strip(" *")
        pictures = PICTURE.findall(line)
        if not re.search(r"\bR\d+\b", line):
            problems.append(f"{name}: no requirement (R1, R2, …)")
        if not pictures:
            problems.append(f"{name}: no mockup picture in backticks (PNG, JPG or WebP)")
        problems += [f"{name}: `{p}` does not exist" for p in pictures
                     if not os.path.isfile(resolved(os.path.dirname(note), p))]
    return "; ".join(problems)
