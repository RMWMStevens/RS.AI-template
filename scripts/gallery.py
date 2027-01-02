"""Copies project pictures and read-only reference files into optional sibling clones, then commits and pushes them.
The autopilot starts this when a feature ends (docs/autopilot.md, Picture gallery and reference files).

    python gallery.py [--clone {folder}] [--ref-clone {folder}] [--items {folder}] [--projects {folder}]
                      [--folder {folder}]

- The default clones are `{setup}.Gallery` and `{setup}.Ref` next to the setup folder. A missing default clone turns
  off only that side. An explicitly named missing clone is a problem. Each clone must be clean; the script pulls,
  writes, commits and pushes it independently. It never deletes or overwrites hand work. Exactly the staged leftovers
  of a failed run, recorded in `gallery-staged.json` or `ref-staged.json`, are committed by the next run.
- Pictures come from `--items` (default `~/.rs-autopilot/items`) and `--projects` (default `projects/`). Git-ignored
  project files and folders named `before`, `after`, `work` or `ref` are skipped. Pictures become full-size WebP at
  quality 85; a picture that cannot be converted keeps its own bytes and extension, with a loud problem.
- The Gallery layout is `{project}/{feature}/{yyyyMMdd}-{HHmm}-{kind}-{screen}.webp`. A feature with no folder of its
  own and at most two pictures uses `{project}/small-changes/` and puts the feature slug in each file name.
  `.gallery-folders.json` can map an old `project/feature` folder to its canonical one for new copies. Existing folders
  are never rearranged.
- Git blob ids, not local state alone, prevent exact duplicates. `.gallery-state.json` in the Gallery clone records
  present and removed picture blob ids, so a deleted picture stays deleted on a computer with empty local state.
- Reference files come from `projects/{project}/{feature}/ref/` folders and keep their bytes and relative paths in
  Ref; a `ref/` folder elsewhere is reported with the supported path. Its `README.md` is required. Files over 100 MiB,
  likely secrets or bank data in text, and destination collisions with different bytes are reported and skipped. A
  file is scanned when it is first copied. Text is a file with a UTF-16 byte order mark or without NUL bytes; other
  (binary) content needs the chat's review.
- Problems go to `{folder}/gallery.json` and `{folder}/ref.json`; any problem gives exit code 1. Valid work is still
  committed, and a failed push is tried again on the next run.
"""
import argparse
import hashlib
import importlib.util
import io
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path

RS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNC_RULES = os.path.join(RS_ROOT, "hooks", "sync-rules.py")  # reads the `Lokale map:` lines that link a repo to its notes
ME_SYNC = os.path.join(RS_ROOT, "hooks", "me-sync.py")
ABOUT = __doc__
RESULT = "gallery.json"  # {"at", "added", "sources": {sha256: path in the clone, or "" when the picture was removed}, "problems": {key: text}}
REF_RESULT = "ref.json"
STAGED = "gallery-staged.json"  # the status entries a run staged, recorded before its commit, removed after it
REF_STAGED = "ref-staged.json"
KEEP_BYTES = "* -text -ident -filter -working-tree-encoding"  # no Git attribute may change a reference file
MANIFEST = ".gallery-state.json"  # present and removed Git blob ids, shared by every computer through the clone
ALIASES = ".gallery-folders.json"  # optional {old project/feature: canonical project/feature} for new copies
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
SKIP_FOLDERS = {"before", "after", "work", "ref"}  # repo snapshots, scratch and reference files
QUALITY = 85  # WebP quality; the size stays the source's
MAX_REF_BYTES = 100 * 1024 * 1024  # GitHub's 100 MB file limit
NOTE_PATH = re.compile(r"projects/([^/]+)/([^/]+)\.md$", re.IGNORECASE)
DATED = re.compile(r"\d{8}-")
KIND_PREFIX = re.compile(r"(built|mockup|shot)[-_](.+)", re.IGNORECASE)
IBAN_START = re.compile(r"\b[A-Z]{2}\d{2}", re.IGNORECASE)
# The IBAN length per country, the registry's formats and the uncatalogued ones, from
# https://en.wikipedia.org/wiki/International_Bank_Account_Number. Only these are tested: data sets are full of other
# IDs that start with two letters and two digits.
IBAN_LENGTHS = {pair[:2]: int(pair[2:]) for pair in (
    "AD24 AE23 AL28 AT20 AZ28 BA20 BE16 BG22 BH22 BI27 BR29 BY28 CH21 CR22 CY28 CZ24 DE22 DJ27 DK18 DO28 EE20 EG29 "
    "ES24 FI18 FK18 FO18 FR27 GB22 GE22 GI23 GL18 GR27 GT28 HN28 HR21 HU28 IE22 IL23 IQ23 IS26 IT27 JO30 KW30 KZ20 "
    "LB28 LC32 LI21 LT20 LU20 LV21 LY25 MC27 MD24 ME22 MK19 MN20 MR27 MT31 MU30 NI28 NL18 NO15 OM23 PK24 PL28 PS29 "
    "PT25 QA29 RO24 RS22 RU33 SA24 SC31 SD18 SE24 SI19 SK24 SM27 SO23 ST25 SV28 TL23 TN24 TR26 UA29 VA22 VG24 XK20 "
    "YE30 "
    "AO25 BF28 BJ28 CF27 CG27 CI28 CM27 CV25 DZ26 GA27 GQ27 GW25 IR26 KM27 MA28 MG27 ML28 MZ25 NE28 SN28 TD27 TG28"
).split()}
BANK_FIELD = re.compile(
    r"^[ \t]*(?:iban|account(?:[ \t]*number)?|sort[ \t]*code|routing[ \t]*number|balance|transaction[ \t]*date|"
    r"rekening|bedrag|mutatie)[ \t]*[,;:][ \t]*\S+", re.IGNORECASE | re.MULTILINE)


class Problem(Exception):
    """Why one picture or one step failed. Collected, reported, and the run ends with exit code 1."""


def default_clone():
    """The optional Gallery clone next to the setup folder."""
    return os.path.join(os.path.dirname(RS_ROOT), os.path.basename(RS_ROOT) + ".Gallery")


def default_ref_clone():
    """The optional reference-file clone next to the setup folder."""
    return os.path.join(os.path.dirname(RS_ROOT), os.path.basename(RS_ROOT) + ".Ref")


def autopilot_folder():
    return os.environ.get("RS_AUTOPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".rs-autopilot")


def log(text):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}", flush=True)


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def norm(path):
    """A path for comparing: links and case resolved (Windows is case-insensitive)."""
    return os.path.normcase(os.path.realpath(path))


def slug(text):
    """A file-name part from a screen name or file stem: lower case, words joined by `-`."""
    return re.sub(r"[^\w]+", "-", text.lower()).strip("-_")[:60] or "picture"


def run_git(clone, args, timeout):
    """git in the clone, its output captured. Raises Problem when it takes longer than `timeout` seconds."""
    try:
        return subprocess.run(["git", "-C", clone, *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Problem(f"`git {' '.join(args)}` took longer than {timeout} s in {clone}") from None


def git(clone, *args, timeout=120):
    """git in the clone. Raises Problem with the output when it fails or takes too long."""
    r = run_git(clone, args, timeout)
    if r.returncode:
        raise Problem(f"`git {' '.join(args)}` failed in {clone}: {' '.join((r.stderr or r.stdout).split())[:300]}")
    return r.stdout


def git_ok(clone, *args):
    """Whether a git command exits 0. Raises Problem only when it takes too long."""
    return run_git(clone, args, 120).returncode == 0


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def blob_object_format(clone):
    """The Git object format of the clone, so blob ids use the repository's own hash."""
    algorithm = git(clone, "rev-parse", "--show-object-format").strip()
    if algorithm not in ("sha1", "sha256"):
        raise Problem(f"unsupported Git object format {algorithm!r} in {clone}")
    return algorithm


def blob_id(data, algorithm):
    """The Git blob id of data, using the object format that `git rev-parse` reported."""
    digest = hashlib.new(algorithm)
    digest.update(f"blob {len(data)}\0".encode("ascii"))
    digest.update(data)
    return digest.hexdigest()


def head_picture_blobs(clone):
    """{path in the clone: blob id} for pictures in HEAD; an empty repository has none."""
    if not git_ok(clone, "rev-parse", "--verify", "HEAD"):
        return {}
    found = {}
    for entry in git(clone, "ls-tree", "-r", "-z", "HEAD").split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        if path.lower().endswith(PICTURES):
            found[path] = meta.split()[2]
    return found


def repo_json(clone, name):
    """A JSON object from the clone root, or None when the file is absent. Invalid content fails loudly."""
    path = os.path.join(clone, name)
    if os.path.islink(path):  # also a broken one: the script would read or write outside the clone
        raise Problem(f"{name} in {clone} is a link; replace it with the file")
    if not os.path.exists(path):
        return None
    data = read_json(path)
    if not isinstance(data, dict):
        raise Problem(f"{name} in {clone} must hold a JSON object; fix it or remove it")
    return data


def load_manifest(clone):
    """The present and removed picture blob ids recorded in the Gallery clone."""
    data = repo_json(clone, MANIFEST)
    if data is None:
        return set(), set(), False
    values = []
    for key in ("present", "removed"):
        value = data.get(key)  # a missing list is not an empty one: removed pictures would come back
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise Problem(f"{MANIFEST} in {clone} has a non-list or non-string {key} entry")
        values.append(set(value))
    return values[0], values[1], True


def resolve_manifest_conflict(clone):
    """Resolve rebase conflicts only in the manifest: union both removed lists and rebuild present from HEAD. Each
    local commit can conflict in turn. False when the rebase stops on anything else."""
    while True:
        unmerged = [path for path in git(clone, "diff", "--name-only", "--diff-filter=U", "-z").split("\0") if path]
        if unmerged != [MANIFEST]:
            return False
        removed = set()
        for stage in (2, 3):
            result = run_git(clone, ["show", f":{stage}:{MANIFEST}"], 120)
            if result.returncode:
                continue
            try:
                data = json.loads(result.stdout)
                value = data.get("removed")
            except (ValueError, AttributeError):
                raise Problem(f"cannot resolve {MANIFEST}: stage {stage} is not a JSON object") from None
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise Problem(f"cannot resolve {MANIFEST}: stage {stage} has an invalid removed list")
            removed.update(value)
        present = set(head_picture_blobs(clone).values())
        removed -= present
        text = json.dumps({"present": sorted(present), "removed": sorted(removed)}, indent=1) + "\n"
        with open(os.path.join(clone, MANIFEST), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        git(clone, "add", "--", MANIFEST)
        result = run_git(clone, ["-c", "core.editor=true", "rebase", "--continue"], 300)
        if not result.returncode:
            return True
        if not git(clone, "diff", "--name-only", "--diff-filter=U"):  # no next conflict: name what stopped it
            raise Problem(f"`git rebase --continue` failed in {clone}: "
                          f"{' '.join((result.stderr or result.stdout).split())[:300]}")


def folder_parts(folder):
    """The project and feature of a safe relative `project/feature` folder name."""
    parts = folder.split("/")
    # `:` is a Windows drive (`C:/x`), which os.path.join would follow out of the clone
    if len(parts) != 2 or any(part in ("", ".", "..") for part in parts) or "\\" in folder or ":" in folder:
        raise Problem(f"unsafe gallery folder {folder!r} in {ALIASES}; use project/feature")
    return parts


def load_aliases(clone):
    """The optional explicit old-to-canonical folder mapping for new Gallery copies."""
    data = repo_json(clone, ALIASES) or {}
    for old, new in data.items():
        if not isinstance(old, str) or not isinstance(new, str):
            raise Problem(f"{ALIASES} in {clone} must map string folder names to string folder names")
        folder_parts(old)
        folder_parts(new)
    return data


def ignored_project_paths(projects, paths):
    """The paths under projects/ that Git ignores. A folder outside a Git repo has no ignore rules."""
    if not paths or not git_ok(projects, "rev-parse", "--is-inside-work-tree"):
        return set()
    relative = [os.path.relpath(path, projects).replace(os.sep, "/") for path in paths]
    try:
        result = subprocess.run(["git", "-C", projects, "check-ignore", "--stdin", "-z"],
                                input="\0".join(relative) + "\0", capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        raise Problem("`git check-ignore` took longer than 120 s") from None
    if result.returncode not in (0, 1):
        raise Problem(f"`git check-ignore` failed: {' '.join((result.stderr or result.stdout).split())[:300]}")
    ignored = set(result.stdout.split("\0"))
    return {path for path, rel in zip(paths, relative) if rel in ignored}


def valid_iban(text):
    """Whether text holds an IBAN: a known country code, that country's length and a right check digit. Text stuck to
    its end does not hide it."""
    for match in IBAN_START.finditer(text):
        length = IBAN_LENGTHS.get(match.group()[:2].upper())
        if not length:
            continue
        candidate = ""
        for i in range(match.start(), len(text)):  # no slice: it would copy the rest of the file at every match
            char = text[i]
            if char in " -":
                continue
            if not char.isascii() or not char.isalnum():
                break
            candidate += char.upper()
            if len(candidate) == length:
                rearranged = candidate[4:] + candidate[:4]
                if int("".join(str(int(char, 36)) for char in rearranged)) % 97 == 1:
                    return True
                break
    return False


def ref_text(data):
    """The data as text to scan, or None when it is binary. PowerShell 5.1 `>` writes UTF-16 and bank exports can be
    cp1252, so more than UTF-8 counts: latin-1 reads every byte, and what the scan looks for is ASCII."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def ref_text_problem(path, data, me_sync):
    """A likely secret or bank field in a text file, without returning the matched value. Binary data is not scanned."""
    text = ref_text(data)
    if text is None:
        return ""
    violations = me_sync.secret_lines(path, text)
    if violations:
        line, label = violations[0]
        return f"possible secret at line {line} ({label}); remove it or mark a synthetic value with secret-ok"
    if valid_iban(text) or BANK_FIELD.search(text):
        return "possible bank data in text; remove it before copying"
    return ""


def to_webp(path):
    """The picture as WebP bytes, at its own size. Raises Problem when it cannot be read or converted."""
    try:
        from PIL import Image
    except ImportError:
        raise Problem("Pillow is not installed, so no picture can become WebP: install it with "
                      "`python -m pip install Pillow`") from None
    try:
        with Image.open(path) as img:
            img.load()
            if img.mode == "P":
                img = img.convert("RGBA" if "transparency" in img.info else "RGB")
            elif img.mode not in ("RGB", "RGBA", "L", "LA"):
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, "WEBP", quality=QUALITY)
            return buf.getvalue()
    except Problem:
        raise
    except Exception as e:
        raise Problem(f"cannot read or convert {path}: {e}") from None


def ext_of(path):
    """The source's own extension, lowercased: what a picture that cannot become WebP is kept as."""
    return os.path.splitext(path)[1].lower() or ".png"


def walk_pictures(root):
    """Every picture under root, skipping the folders that hold no gallery material."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in SKIP_FOLDERS and not d.startswith("."))
        for name in sorted(filenames):
            if name.lower().endswith(PICTURES):
                yield os.path.join(dirpath, name)


def ref_walk_error(problems, error):
    """Record a folder scan error; os.walk continues with readable siblings."""
    path = error.filename or "(unknown folder)"
    problems[f"ref:{path}"] = f"cannot read folder {path}: {error}"


def walk_files(root, problems):
    """Every file under a reference folder, including dotfiles. Reported and left out: Git data and `.gitattributes`,
    which can make the checkout on another computer hold other bytes, and linked files and folders."""
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda error: ref_walk_error(problems, error)):
        for name in sorted(dirnames):
            if name.lower() == ".git":
                path = os.path.join(dirpath, name)
                problems[f"ref:{path}"] = f"Git data at {path} was skipped; keep it out of ref/"
            elif os.path.islink(os.path.join(dirpath, name)):  # os.walk does not enter it
                path = os.path.join(dirpath, name)
                problems[f"ref:{path}"] = f"linked folder {path} was not copied; put the files themselves in ref/"
        dirnames[:]= sorted(d for d in dirnames if d.lower() != ".git")
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            if name.lower() in (".git", ".gitattributes"):
                problems[f"ref:{path}"] = f"Git data at {path} was skipped; keep it out of ref/"
                continue
            if os.path.islink(path):
                problems[f"ref:{path}"] = f"linked file {path} was not copied; put the file itself in ref/"
                continue
            yield path


def load_module(name, path):
    """A sibling script as a module, the way scripts/autopilot/autopilot_body.py loads hooks/sync-rules.py."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def linked_repo_map(projects):
    """{repo folder name, lowercased: project folder name} from the `Lokale map:` lines, read through
    hooks/sync-rules.py's project_links, so the parsing lives in one place (a UTF-16 README, as PowerShell 5.1 `>`
    writes, reads the same here as in the rule sync). Only a README directly in a project folder links its repo:
    project_links sees the READMEs in nested folders too."""
    root = Path(projects)
    if not root.is_dir():
        return {}
    found = {}
    for name, parents in load_module("sync_rules", SYNC_RULES).project_links(root).items():
        for parent in parents:
            if parent.parent == root:
                found.setdefault(name, parent.name)
                break
    return found


def note_title(note):
    """The first `# ` heading of a note, or "" when it cannot be read."""
    for line in read_text(note).splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def item_target(item_dir, mapping):
    """((project, feature, title), problem) for an item folder: where its pictures go in the gallery."""
    key = os.path.basename(item_dir)
    info = read_json(os.path.join(item_dir, "item.json")) or {}
    note = (info.get("note") or "").replace("\\", "/")
    m = NOTE_PATH.search(note)
    if m:
        project, feature = m.group(1), m.group(2)
    else:
        repo = os.path.basename((info.get("repo") or "").rstrip("/\\"))
        project = mapping.get(repo.lower())
        if not project:
            return None, (f"item {key}: its pictures have no project. Its note is not in projects/ and its repo "
                          f"{repo or '(none)'!r} is on no `Lokale map:` line. Give it a note in projects/ or add the "
                          f"line to the project's README.md")
        stem = os.path.splitext(os.path.basename(note))[0] if note else ""
        feature = stem if DATED.match(stem) else key
    title = note_title(note) if note else ""
    return (project, feature, title or str(info.get("title") or "")), None


def screen_index(items):
    """{normalized path: (kind, screen slug)} from every item's screens.json: which picture is which screen."""
    index = {}
    if not os.path.isdir(items):
        return index
    for key in sorted(os.listdir(items)):
        data = read_json(os.path.join(items, key, "screens.json"))
        if not isinstance(data, dict):
            continue
        for entry in data.get("screens") or []:
            if not isinstance(entry, dict):
                continue
            screen = slug(str(entry.get("name") or ""))
            for kind in ("mockup", "built"):
                if entry.get(kind):
                    index[norm(str(entry[kind]))] = (kind, screen)
    return index


def kind_and_screen(path, source, index):
    """(kind, screen slug) for one source picture: screens.json first, then the file name, then the source."""
    hit = index.get(norm(path))
    if hit:
        return hit
    stem = os.path.splitext(os.path.basename(path))[0]
    m = KIND_PREFIX.match(stem)
    if m:
        return m.group(1).lower(), slug(m.group(2))
    if stem.lower() in ("built", "mockup", "shot"):
        return stem.lower(), "picture"
    return ("mockup" if source == "projects" else "shot"), slug(stem)


def target_base(path, kind, screen, feature=None):
    """The file name without its extension: mtime, kind, optional feature slug, then screen."""
    when = datetime.fromtimestamp(os.path.getmtime(path))
    feature_part = f"-{slug(feature)}" if feature else ""
    separator = "--" if feature else "-"
    return f"{when:%Y%m%d-%H%M}-{kind}{feature_part}{separator}{screen}"


def collect(args, mapping, index):
    """Every source picture as (path, project, feature, title, kind, screen), and the problems found on the way."""
    sources, problems, project_paths = [], {}, []
    if os.path.isdir(args.items):
        for key in sorted(os.listdir(args.items)):
            item_dir = os.path.join(args.items, key)
            if not os.path.isdir(item_dir):
                continue
            pics = list(walk_pictures(item_dir))
            if not pics:
                continue  # no pictures: nothing to place, so no project is needed
            target, problem = item_target(item_dir, mapping)
            if problem:
                problems[f"item:{key}"] = problem
                continue
            project, feature, title = target
            for path in pics:
                kind, screen = kind_and_screen(path, "items", index)
                sources.append((path, project, feature, title, kind, screen))
    else:
        problems["items"] = f"no item folder at {args.items}: pass --items or create it"
    if os.path.isdir(args.projects):
        for project in sorted(os.listdir(args.projects)):
            pdir = os.path.join(args.projects, project)
            if not os.path.isdir(pdir):
                continue
            for feature in sorted(os.listdir(pdir)):
                fdir = os.path.join(pdir, feature)
                if not os.path.isdir(fdir) or feature.lower() in SKIP_FOLDERS or feature.startswith("."):
                    continue
                # `git check-ignore` fails on a path through a link, which would stop the whole picture run
                link = next((folder for folder in (pdir, fdir) if os.path.islink(folder)), "")
                if link:
                    problems[f"projects:{link}"] = f"linked folder {link} was skipped; put the pictures in projects/ itself"
                    continue
                title = note_title(os.path.join(pdir, feature + ".md"))
                for path in walk_pictures(fdir):
                    project_paths.append(path)
                    kind, screen = kind_and_screen(path, "projects", index)
                    sources.append((path, project, feature, title, kind, screen))
    else:
        problems["projects"] = f"no projects folder at {args.projects}: pass --projects"
    ignored = ignored_project_paths(args.projects, project_paths)
    return [source for source in sources if source[0] not in ignored], problems


def collect_ref(projects):
    """Reference files as (path, project, feature, relative path), with provenance problems."""
    sources, problems = [], {}
    if not os.path.isdir(projects):
        return sources, {"projects": f"no projects folder at {projects}: pass --projects"}
    for dirpath, dirnames, _ in os.walk(projects, onerror=lambda error: ref_walk_error(problems, error)):
        dirnames[:] = [d for d in dirnames  # a repo snapshot or scratch checkout holds no reference files
                       if (d == "ref" or d.lower() not in SKIP_FOLDERS) and not d.startswith(".")]
        for name in sorted(dirnames):
            if name != "ref":
                continue
            dirnames.remove(name)
            ref = os.path.join(dirpath, name)
            if os.path.islink(ref):
                problems[f"ref:{ref}"] = f"linked folder {ref} was not copied; put the files themselves in ref/"
                continue
            rel =os.path.relpath(ref, projects).replace(os.sep, "/")
            parts = rel.split("/")
            if len(parts) != 3 or not DATED.match(parts[1]):
                feature = next((part for part in reversed(parts[1:-1]) if DATED.match(part)), "{yyyyMMdd}-{slug}")
                project = parts[0] if len(parts) > 1 else "{project}"
                expected = f"projects/{project}/{feature}/ref/"
                problems[f"ref:{ref}"] = f"unsupported Ref folder {ref}: move it to {expected}"
                continue
            project, feature = parts[:2]
            try:
                with os.scandir(ref):
                    pass
            except OSError as error:
                ref_walk_error(problems, error)
                continue
            readme = os.path.join(ref, "README.md")
            try:
                mode = os.stat(readme).st_mode
            except FileNotFoundError:
                mode = None
            except OSError as error:
                problems[f"ref:{ref}"] = f"cannot stat {readme}: {error}"
                continue
            if mode is None or not stat.S_ISREG(mode) or os.path.islink(readme):  # a linked one is not copied
                problems[f"ref:{ref}"] = (f"no README.md in {ref}: name what the files are, their source link, "
                                          "licence and fetch script, if any")
                continue
            for path in walk_files(ref, problems):
                source_rel = os.path.relpath(path, ref).replace(os.sep, "/")
                sources.append((path, project, feature, source_rel))
    return sources, problems


def canonical_folder(project, feature, aliases):
    """The canonical project and feature for new copies, after the explicit alias mapping."""
    return folder_parts(aliases.get(f"{project}/{feature}", f"{project}/{feature}"))


def feature_folders(project, feature, aliases):
    """The Gallery folders of one canonical feature: its own and those its aliases name."""
    canonical = f"{project}/{feature}"
    return {canonical} | {old for old, new in aliases.items() if new == canonical}


def existing_feature_blobs(head, project, feature, aliases):
    """Unique existing picture blob ids for one canonical feature, including its aliases and small-change files."""
    folders = feature_folders(project, feature, aliases)
    feature_slugs = {slug(folder.split("/")[1]) for folder in folders}
    small = re.compile(r"^\d{8}-\d{4}-(?:built|mockup|shot)-(" + "|".join(map(re.escape, sorted(feature_slugs))) +
                       r")--", re.IGNORECASE)
    found = set()
    for path, blob in head.items():
        parts = path.split("/")
        if len(parts) != 3:
            continue
        folder = "/".join(parts[:2])
        if folder in folders or (folder == f"{project}/small-changes" and small.match(parts[2])):
            found.add(blob)
    return found


def place(clone, rel, data):
    """Write data at rel in the clone. Returns (rel, True), or (rel, False) when the same bytes are already there. A
    name taken by other bytes gets a `-2`, `-3`, … suffix, so two different pictures in one minute both keep."""
    base, ext = os.path.splitext(rel)
    n = 1
    while True:
        candidate = rel if n == 1 else f"{base}-{n}{ext}"
        full = os.path.join(clone, candidate.replace("/", os.sep))
        if not os.path.exists(full):
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(data)
            return candidate, True
        with open(full, "rb") as f:
            if f.read() == data:
                return candidate, False
        n += 1


def readme_key(name):
    """Sort key for a gallery file name: its date and time, then the name, so newest first reads best on a phone."""
    m = re.match(r"(\d{8})-(\d{4})", name)
    return ((m.group(1) + m.group(2)) if m else "", name)


def write_readme(clone, folder, title):
    """The README of one feature folder: its pictures, newest first. Returns True when the text changed."""
    full = os.path.join(clone, folder.replace("/", os.sep))
    pics = sorted((f for f in os.listdir(full) if f.lower().endswith(PICTURES)), key=readme_key, reverse=True)
    if os.path.basename(folder) == "small-changes":
        title = "Small changes"
    lines = [f"# {title or os.path.basename(folder)}", ""]
    for name in pics:
        lines += [f"![{os.path.splitext(name)[0]}]({name})", ""]
    text = "\n".join(lines).rstrip("\n") + "\n"
    path = os.path.join(full, "README.md")
    if read_text(path) == text:
        return False
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return True


def status_entries(clone):
    """The clone's status as raw `XY path` entries, NUL-separated so paths are never quoted. Raises Problem."""
    return sorted(e for e in git(clone, "status", "--porcelain", "-z").split("\0") if e)


def failed_run_leftovers(clone, state_folder, staged_name):
    """The status entries a failed run left staged, or None when the dirty tree is not exactly that record."""
    recorded = read_json(os.path.join(state_folder, staged_name))
    if not isinstance(recorded, list) or not recorded:
        return None
    if any(len(e) < 3 or e[0] in " ?" or e[1] != " " for e in recorded):
        return None  # only fully staged entries are a failed run's own leftovers
    current = status_entries(clone)
    return current if current == recorded else None


def prepare_clone(clone, state_folder, staged_name):
    """Require a clean, up-to-date clone; finish only the staged leftovers recorded for this kind of clone."""
    if not os.path.isdir(clone):
        raise Problem(f"no clone at {clone}: clone the repo there first, or pass its clone argument")
    git(clone, "rev-parse", "--is-inside-work-tree")
    if git(clone, "status", "--porcelain").strip():
        leftovers = failed_run_leftovers(clone, state_folder, staged_name)
        if leftovers is None:
            raise Problem(f"the clone at {clone} has uncommitted changes: commit or stash them by hand. The script "
                          f"never overwrites hand work")
        git(clone, "commit", "-m", f"Commit {len(leftovers)} file{'s' if len(leftovers) != 1 else ''} "
            f"that a failed run left staged")
        os.remove(os.path.join(state_folder, staged_name))
    has_head = git_ok(clone, "rev-parse", "--verify", "HEAD")  # a fresh clone of an empty repo has no commit
    has_upstream = git_ok(clone, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if has_head and has_upstream:  # a local commit without an upstream has nothing to pull from
        try:
            git(clone, "pull", "--rebase", timeout=300)
        except Problem:
            try:
                resolved = staged_name == STAGED and resolve_manifest_conflict(clone)
            except Problem:
                git_ok(clone, "rebase", "--abort")
                raise
            if not resolved:
                git_ok(clone, "rebase", "--abort")  # other conflicts stay hand work
                raise


def push_if_ahead(clone):
    """Push what local commits hold, also a push that failed on an earlier run. Raises Problem when it fails."""
    if not git_ok(clone, "rev-parse", "--verify", "HEAD"):
        return
    if not git_ok(clone, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"):
        git(clone, "push", "-u", "origin", "HEAD", timeout=300)  # a fresh clone of a new repo has no upstream yet
    elif git(clone, "rev-list", "--count", "@{u}..HEAD").strip() != "0":
        git(clone, "push", timeout=300)


def record_staged(clone, state_folder, staged_name):
    """Record the staged status entries before commit, so the next run can finish this clone's failed run."""
    os.makedirs(state_folder, exist_ok=True)
    path = os.path.join(state_folder, staged_name)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(status_entries(clone), f, indent=1)
    os.replace(path + ".tmp", path)


def commit(clone, added, folders, state_folder, staged_name, noun, extra_paths=(), message=None, force=False):
    """Stage the touched paths and commit, recording the staged entries first for failed-run recovery.
    Returns (committed, added paths that Git did not stage)."""
    n = len(added)
    if message is None:
        where = (f" in {len(folders)} folders" if len(folders) > 1 else
                 f" in {sorted(folders)[0]}" if folders else "")
        message = f"Add {n} {noun}{'s' if n != 1 else ''}{where}"
    paths = set(extra_paths) | (set(added) if force else set(folders))
    for path in sorted(paths):
        git(clone, "add", *(["-f"] if force else []), "--", path)
    staged = set(git(clone, "diff", "--cached", "--name-only", "-z").split("\0"))
    missing = [path for path in added if path not in staged]
    if git_ok(clone, "diff", "--cached", "--quiet"):
        return False, missing
    record_staged(clone, state_folder, staged_name)
    git(clone, "commit", "-m", message)
    os.remove(os.path.join(state_folder, staged_name))
    return True, missing


def save_result(folder, name, added, sources, problems):
    """Write one clone's result atomically and log each problem without any source or reference content."""
    result = {"at": f"{datetime.now():%Y-%m-%d %H:%M}", "added": added}
    if sources is not None:
        result["sources"] = sources
    result["problems"] = problems
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    os.replace(path + ".tmp", path)
    for text in problems.values():
        log(f"PROBLEM {text}")


def read_new_pictures(args, blob_paths, removed, copied, aliases, algorithm):
    """Return pending unique pictures and the problems found while reading the sources."""
    mapping = linked_repo_map(args.projects)
    index = screen_index(args.items)
    sources, problems = collect(args, mapping, index)
    pending, by_blob = [], {}
    for path, raw_project, raw_feature, title, kind, screen in sources:
        try:
            digest = sha256(path)
            if digest in copied:
                continue
            conversion_problem = ""
            try:
                data, ext = to_webp(path), ".webp"
            except Problem as e:
                conversion_problem = f"{e}; kept with its own bytes as {ext_of(path)} instead"
                with open(path, "rb") as f:
                    data = f.read()
                ext = ext_of(path)
            blob = blob_id(data, algorithm)
            if blob in removed:
                copied[digest] = ""
                continue
            if blob in by_blob:
                by_blob[blob]["digests"].append(digest)
                continue
            if blob in blob_paths:
                copied[digest] = blob_paths[blob]
                continue
            project, feature = canonical_folder(raw_project, raw_feature, aliases)
            if (project, feature) != (raw_project, raw_feature):
                title = note_title(os.path.join(args.projects, project, feature + ".md"))
            item = {"path": path, "project": project, "feature": feature, "title": title,
                    "kind": kind, "screen": screen, "data": data, "ext": ext,
                    "blob": blob, "digests": [digest], "problem": conversion_problem}
            pending.append(item)
            by_blob[blob] = item
        except Problem as e:
            problems[f"picture:{path}"] = str(e)
        except OSError as e:
            problems[f"picture:{path}"] = f"cannot read {path}: {e}"
    return pending, problems


def place_groups(clone, pending, head, aliases, blob_paths, copied, present):
    """Place pending pictures in their feature groups and write the touched README files."""
    added, touched, titles, problems = [], set(), {}, {}
    groups = {}
    for item in pending:
        groups.setdefault((item["project"], item["feature"]), []).append(item)
    for (project, feature), items in sorted(groups.items()):
        existing = existing_feature_blobs(head, project, feature, aliases)
        folders = feature_folders(project, feature, aliases)
        own = any(path.rsplit("/", 1)[0] in folders for path in head)
        small = not own and len(existing | {item["blob"] for item in items}) <= 2
        folder = f"{project}/small-changes" if small else f"{project}/{feature}"
        for item in items:
            path = item["path"]
            try:
                base = target_base(path, item["kind"], item["screen"], feature if small else None)
                rel, written = place(clone, f"{folder}/{base}{item['ext']}", item["data"])
                blob_paths[item["blob"]] = rel
                for digest in item["digests"]:
                    copied[digest] = rel
                present.add(item["blob"])
                if written:
                    added.append(rel)
                    touched.add(folder)
                    if item["title"] and folder not in titles:
                        titles[folder] = item["title"]
                if item["problem"]:
                    problems[f"picture:{path}"] = item["problem"]
            except Problem as e:
                problems[f"picture:{path}"] = str(e)
            except OSError as e:
                problems[f"picture:{path}"] = f"cannot write {path}: {e}"
    for folder in sorted(touched):
        write_readme(clone, folder, titles.get(folder, ""))
    return added, touched, problems


def run_gallery(args):
    """Copy new unique pictures to the Gallery clone and record its blob manifest."""
    problems = {}
    state_path = os.path.join(args.folder, RESULT)
    copied = (read_json(state_path) or {}).get("sources") or {}
    added, touched = [], set()
    try:
        prepare_clone(args.clone, args.folder, STAGED)
    except Problem as e:
        problems["clone"] = str(e)
    if not problems:
        try:
            push_if_ahead(args.clone)
        except Problem as e:
            problems["push"] = str(e)
        try:
            head = head_picture_blobs(args.clone)
            old_present, old_removed, manifest_exists = load_manifest(args.clone)
            aliases = load_aliases(args.clone)
            initial_present = set(head.values())
            present = set(initial_present)
            removed = (old_removed - present) | (old_present - present)
            newly_removed = old_present - initial_present
            algorithm = blob_object_format(args.clone)
            blob_paths = {blob: path for path, blob in head.items()}
            pending, found = read_new_pictures(args, blob_paths, removed, copied, aliases, algorithm)
            problems.update(found)
            added, touched, found = place_groups(args.clone, pending, head, aliases, blob_paths, copied, present)
            problems.update(found)
            removed -= present
            manifest_dirty = not manifest_exists or present != old_present or removed != old_removed
            extra = []
            if manifest_dirty:
                text = json.dumps({"present": sorted(present), "removed": sorted(removed)}, indent=1) + "\n"
                path = os.path.join(args.clone, MANIFEST)
                if read_text(path) != text:
                    with open(path, "w", encoding="utf-8", newline="\n") as f:
                        f.write(text)
                extra.append(MANIFEST)
            if added or manifest_dirty:
                try:
                    message = None
                    if not added:
                        message = "Record removed gallery pictures" if newly_removed else "Record gallery picture state"
                    committed, _ = commit(args.clone, added, touched, args.folder, STAGED, "picture", extra, message)
                    if committed:
                        push_if_ahead(args.clone)
                except Problem as e:
                    problems["git"] = str(e)
        except Problem as e:
            problems["run"] = str(e)
        except OSError as e:
            problems["run"] = f"the run stopped: {e}"
    save_result(args.folder, RESULT, len(added), copied, problems)
    log(f"added {len(added)} pictures in {len(touched)} folders")
    return len(added), problems


def keep_bytes(clone):
    """Turn off Git's line-end and other conversions in the Ref clone: core.autocrlf, often true on Windows, would
    store other bytes than the source's. info/attributes beats every .gitattributes for this clone; the committed one
    keeps the checkouts of other computers as they are. Returns the paths to commit with the files."""
    info = git(clone, "rev-parse", "--git-path", "info/attributes").strip()
    for name in (info, ".gitattributes"):
        path = os.path.join(clone, name)
        old = read_text(path)
        if old.rstrip().split("\n")[-1] != KEEP_BYTES:  # the last line wins, also over a hand-made `* text=auto`
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write(("\n" if old and not old.endswith("\n") else "") + KEEP_BYTES + "\n")
    return [".gitattributes"]


def run_ref(args):
    """Copy safe reference files unchanged to the Ref clone, independently of the Gallery."""
    problems = {}
    added, touched = [], set()
    try:
        prepare_clone(args.ref_clone, args.folder, REF_STAGED)
    except Problem as e:
        problems["clone"] = str(e)
    if not problems:
        try:
            push_if_ahead(args.ref_clone)
        except Problem as e:
            problems["push"] = str(e)
        try:
            sources, found = collect_ref(args.projects)
            problems.update(found)
            me_sync = load_module("ref_me_sync", ME_SYNC)
            tracked = set(git(args.ref_clone, "ls-files", "-z").split("\0")) - {""}
            nested = sorted(p for p in tracked if p.lower().endswith("/.gitattributes"))
            if nested:
                raise Problem(f"{', '.join(nested)} in {args.ref_clone} can change the bytes of a checkout: remove it "
                              "and commit; no reference file is copied until then")
            for path, project, feature, source_rel in sources:
                try:
                    size = os.path.getsize(path)
                    if size > MAX_REF_BYTES:
                        problems[f"ref:{path}"] = f"{size} bytes is over GitHub's 100 MB limit; split or remove the file"
                        continue
                    with open(path, "rb") as f:
                        data = f.read()
                    rel = f"{project}/{feature}/{source_rel}"
                    full = os.path.join(args.ref_clone, rel.replace("/", os.sep))
                    there = os.path.exists(full)
                    if there:
                        with open(full, "rb") as f:
                            if f.read() != data:
                                problems[f"ref:{path}"] = f"{rel} already holds different bytes; resolve that by hand"
                                continue
                        if rel in tracked:
                            continue  # scanned when it was first copied: the scan of a large file takes seconds
                    problem = ref_text_problem(path, data, me_sync)
                    if problem:
                        problems[f"ref:{path}"] = problem
                        continue
                    if not there:
                        os.makedirs(os.path.dirname(full), exist_ok=True)
                        with open(full, "xb") as f:
                            f.write(data)
                    added.append(rel)
                    touched.add(f"{project}/{feature}")
                except Problem as e:
                    problems[f"ref:{path}"] = str(e)
                except OSError as e:
                    problems[f"ref:{path}"] = f"cannot copy {path}: {e}"
            if added or tracked:  # also with nothing new: a line added by hand can undo the root rule
                try:
                    committed, missing = commit(args.ref_clone, added, touched, args.folder, REF_STAGED,
                                                "reference file", keep_bytes(args.ref_clone),
                                                None if added else "Keep the bytes of reference files", force=True)
                    for rel in missing:
                        problems[f"ref:{rel}"] = "Git did not stage the copied file; check its ignore rules and Git data"
                    if committed:
                        push_if_ahead(args.ref_clone)
                except Problem as e:
                    problems["git"] = str(e)
        except Problem as e:
            problems["run"] = str(e)
        except OSError as e:
            problems["run"] = f"the run stopped: {e}"
    save_result(args.folder, REF_RESULT, len(added), None, problems)
    log(f"added {len(added)} reference files in {len(touched)} folders")
    return len(added), problems


def run(args):
    """Run each enabled clone independently. Returns (total added, problems prefixed by clone kind)."""
    total, combined = 0, {}
    if args.clone:
        added, problems = run_gallery(args)
        total += added
        combined.update({f"gallery:{key}": text for key, text in problems.items()})
    if args.ref_clone:
        added, problems = run_ref(args)
        total += added
        combined.update({f"ref:{key}": text for key, text in problems.items()})
    return total, combined


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="gallery.py", description=ABOUT,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clone", help="the local Gallery clone; default: {setup}.Gallery when it exists")
    ap.add_argument("--ref-clone", help="the local Ref clone; default: {setup}.Ref when it exists")
    ap.add_argument("--items", default=os.path.join(autopilot_folder(), "items"), help="the RS Autopilot's item folders")
    ap.add_argument("--projects", default=os.path.join(RS_ROOT, "projects"), help="the projects/ notes folder")
    ap.add_argument("--folder", default=autopilot_folder(), help="where gallery.json and ref.json are kept")
    args = ap.parse_args()
    if args.clone is None:
        candidate = default_clone()
        args.clone = candidate if os.path.isdir(candidate) else None
    if args.ref_clone is None:
        candidate = default_ref_clone()
        args.ref_clone = candidate if os.path.isdir(candidate) else None
    _, problems = run(args)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
