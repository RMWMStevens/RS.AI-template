"""Searches a project's notes in RS.AI's projects/ and the repo's own Markdown docs, best match first.

Run: python {RS.AI}/scripts/notes.py find "{words}" [--repo {folder}] [--without {file name}]

- `--repo` is the repo to search from; the default is the folder the command runs in. It must be a git repo
  (a worktree is one). The project's folder in RS.AI's projects/ is found through the `Lokale map:` lines of
  hooks/sync-rules.py, also from a worktree, whose parent folder carries the repo's name.
- The notes are the `{yyyyMMdd}-*.md` files of that project folder; `work/` and dated subfolders are skipped,
  as hooks/sync-rules.py skips them: they hold run logs. `--without` leaves one file name out (a feature's own note).
- The docs are the Markdown files the repo's git tracks. In RS.AI itself `projects/` is left out: those files are
  the notes, not docs. A repo with no linked project folder gets only this part, which holds its own `notes/` too.
- Ranking: bm25 over the whole text, plus twice the rare-word weight for words in the title and file name.
- It reads the files at each call and writes nothing. A file that cannot be read is skipped and named on stderr.

Exit codes: 2 for no search words, a folder that is no git repo or a git call that fails, 0 otherwise, also when
nothing matches.
"""
import collections
import functools
import importlib.util
import math
import os
import re
import subprocess
import sys
from pathlib import Path

RS = Path(__file__).resolve().parent.parent
MAX_NOTES = 20
MAX_DOCS = 10
MAX_LINE = 170  # characters of one result line, so 20 notes and 10 docs stay within the output budget
MAX_TITLE = 60
STOP = set("a an and are as at be by for from in into is it its no not of on or per that the then this to up when with "
           "without what".split())
NOTE_NAME = re.compile(r"\d{8}-.+\.md$")
HEADING = re.compile(r"^# (.+)", re.M)
PR_LINK = re.compile(r"#(\d{1,5})\b|/(?:pull|issues)/(\d+)\b")
COMMIT_LINK = re.compile(r"/commit/([0-9a-f]{7,40})\b")
FILE_NAME = re.compile(r"[\w()./-]+\.(?:md|py|ps1|cs|csproj|json|ya?ml|toml|tsx?|jsx?|css|html|bicep|sql|sh)\b")


def load_sync_rules():
    """hooks/sync-rules.py as a module, for the `Lokale map:` links that name a repo's project folder."""
    spec = importlib.util.spec_from_file_location("sync_rules", RS / "hooks" / "sync-rules.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@functools.lru_cache(maxsize=None)
def stem(word):
    for end in ("ing", "ed", "es", "s"):
        if word.endswith(end) and len(word) - len(end) >= 4:
            return word[:-len(end)]
    return word


def words(text):
    """The searchable words of a text: lower case, without stop words, stemmed."""
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 1]


def git(folder, *args):
    """The output of one git call in `folder`, or raises RuntimeError with git's own words in one line."""
    try:
        out = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=30,
                             env=dict(os.environ, LC_ALL="C"))  # git's words stay English, so they can be matched
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(" ".join(str(e).split())) from e
    if out.returncode != 0:
        raise RuntimeError(" ".join(out.stderr.split()) or f"git exit {out.returncode}")
    return out.stdout


def first_link(text):
    """The first PR or commit the text links, as `#123` or `commit abc1234`, or ""."""
    found = [(m.start(), f"#{m.group(1) or m.group(2)}") for m in PR_LINK.finditer(text)]
    found += [(m.start(), f"commit {m.group(1)[:7]}") for m in COMMIT_LINK.finditer(text)]
    return min(found)[1] if found else ""


def named_files(text):
    """The up to 4 files the text names most, as a list. Brackets are stripped before counting, so `(hooks/x.py`
    and `hooks/x.py` count as one file."""
    counts = collections.Counter(name.strip("()") for name in FILE_NAME.findall(text))
    return [name for name, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4] if name]


def read_record(path, shown):
    """One searchable file: its shown path, title and word counts. None when unreadable. The link and the named
    files are read from the text only when the record is printed (line), which keeps the search fast."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        print(f"notes.py: skipped {shown}: {e}", file=sys.stderr)
        return None
    heading = HEADING.search(text[:1000])
    title = heading.group(1).strip() if heading else path.stem
    stem_name = re.sub(r"^\d{8}-", "", path.stem).replace("-", " ")
    return {"path": shown, "title": title, "text": text,
            "full": collections.Counter(words(text)), "head": set(words(title + " " + stem_name))}


def rank(records, query):
    """The records that match, best first: bm25 over the text plus twice the idf of the query words in the title."""
    if not records or not query:
        return []
    df = collections.Counter(w for r in records for w in r["full"])
    sizes = {id(r): sum(r["full"].values()) for r in records}
    avg = sum(sizes.values()) / len(records) or 1.0

    def idf(w):
        return math.log(1 + (len(records) - df[w] + 0.5) / (df[w] + 0.5))

    def score(r):
        full, size = r["full"], sizes[id(r)]
        bm25 = sum(idf(w) * full[w] * 2.2 / (full[w] + 1.2 * (0.25 + 0.75 * size / avg)) for w in query if full[w])
        title = sum(idf(w) for w in query if w in r["head"])
        return bm25 + 2 * title

    scored = [(score(r), r) for r in records]
    return [r for s, r in sorted(scored, key=lambda x: (-x[0], x[1]["path"])) if s > 0]


def line(record):
    """One result line: path, title, first PR or commit linked, and the files named most, within MAX_LINE."""
    parts = [record["path"], record["title"][:MAX_TITLE]]
    link = first_link(record["text"])
    if link:
        parts.append(link)
    files = named_files(record["text"])
    while files and len(" | ".join([*parts, ", ".join(files)])) > MAX_LINE:
        files.pop()
    if files:
        parts.append(", ".join(files))
    text = " | ".join(parts)
    while len(text) > MAX_LINE and len(parts[1]) > 20:  # a long path: shorten the title before the line itself
        parts[1] = parts[1][:-1]
        text = " | ".join(parts)
    return text[:MAX_LINE]


def project_folders(repo):
    """The project folders in RS.AI's projects/ that link to `repo`'s folder name, also from a worktree. A README
    that cannot be read is skipped and named."""
    sync = load_sync_rules()
    links = sync.project_links(RS / "projects",
                               unreadable=lambda path, e: print(f"notes.py: skipped {path}: {e}", file=sys.stderr))
    return sync.linked_projects(repo, links)


def note_records(folders, without):
    """The notes of the project folders: the dated `.md` files directly in them, `without` left out."""
    records = []
    for folder in folders:
        try:
            paths = sorted(folder.iterdir())
        except OSError as e:
            print(f"notes.py: skipped {folder}: {e}", file=sys.stderr)
            continue
        for path in paths:
            if not path.is_file() or not NOTE_NAME.match(path.name) or path.name == without:
                continue
            shown = path.relative_to(RS).as_posix() if path.is_relative_to(RS) else str(path)
            record = read_record(path, shown)
            if record:
                records.append(record)
    return records


def doc_records(root, without):
    """The Markdown files the repo tracks, as records, `without` (a file name) left out. In RS.AI itself `projects/`
    is left out too (those are notes)."""
    out = git(root, "ls-files", "-z")
    own = (root / "hooks" / "sync-rules.py").is_file() and (root / "projects").is_dir()
    records = []
    for name in out.split("\0"):
        if not name.lower().endswith(".md") or (own and name.startswith("projects/")) or Path(name).name == without:
            continue
        record = read_record(root / name, name)
        if record:
            records.append(record)
    return records


def search(repo, query, without=None):
    """The output of `find` for `query` in `repo`, and the exit code. `repo` is a folder in the git repo."""
    try:
        root = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    except RuntimeError as e:
        if "not a git repository" in str(e):
            return f"notes.py: {repo} is no git repo. Run it in the repo, or pass --repo {{folder}}.", 2
        return f"notes.py: git failed in {repo}: {e}", 2
    try:
        docs = doc_records(root, without)
    except RuntimeError as e:
        return f"notes.py: git failed in {repo}: {e}", 2
    query_words = words(query)
    folders = project_folders(root)
    notes = note_records(folders, without) if folders else []
    found_notes = rank(notes, query_words)
    found_docs = rank(docs, query_words)
    if not found_notes and not found_docs:
        return f"Nothing matches \"{query}\". Try other words, or fewer of them.", 0
    parts = []
    if folders:
        parts.append(f"{len(found_notes)} of {len(notes)} notes match \"{query}\":")
        parts += [line(r) for r in found_notes[:MAX_NOTES]]
    if docs:
        parts.append("")
        parts.append(f"Repo docs, {len(found_docs)} of {len(docs)} match:")
        parts += [line(r) for r in found_docs[:MAX_DOCS]]
    return "\n".join(parts), 0


def main(argv):
    args = argv[1:]
    if not args or args[0] != "find":
        print('notes.py: give the words to find, like: notes.py find "shopping list" [--repo {folder}]')
        return 2
    given, repo, without = [], None, None
    rest = args[1:]
    while rest:
        if rest[0] == "--repo" and len(rest) > 1:
            repo, rest = rest[1], rest[2:]
        elif rest[0] == "--without" and len(rest) > 1:
            without, rest = rest[1], rest[2:]
        elif rest[0].startswith("--"):
            print(f"notes.py: unknown option {rest[0]}")
            return 2
        else:
            given.append(rest[0])
            rest = rest[1:]
    query = " ".join(given)
    if not words(query):  # also words that are all left out, such as "the and"
        print('notes.py: give the words to find, like: notes.py find "shopping list"')
        return 2
    text, code = search(Path(repo) if repo else Path.cwd(), query, without)
    print(text)
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv))
