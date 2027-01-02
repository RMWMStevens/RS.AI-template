#!/usr/bin/env python3
"""Find commands that failed and then worked in another form in at least 3 chats.

Run from any folder: python scripts/repo-facts.py

Reads the retained Claude and Vibe transcripts on this PC. It writes no file and
starts no model. Only repos whose GitHub owner matches settings/github-owner.txt
are included. A deleted worktree still resolves to its main checkout.

A recovery has the same program and first word, different remaining arguments,
and succeeds within the next 6 commands, with no file edit between. Guard and
permission stops do not count as failures. Contradicted facts from `AGENTS.md` or `CLAUDE.md` stand under their repo.
The last line counts repeated failures per tool.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

SCRIPT = "repo-facts.py"
HERE = Path(__file__).resolve().parent
FACT_HEADING = "## Commands that fail here"
READ_ONLY = {
    "awk", "cat", "cut", "echo", "find", "grep", "head", "jq", "less", "ls", "more", "nl",
    "printf", "rg", "sed", "sort", "stat", "tail", "tr", "type", "uniq", "wc", "where", "which",
}
SHELL_ERROR_TEXT = (
    r"command not found|not recognized as an (?:internal|external) command|"
    r"is not recognized|no such file or directory|permission denied|"
    r"access is denied|syntax error|unexpected token"
)
SHELL_ERROR = re.compile(SHELL_ERROR_TEXT, re.IGNORECASE)
SHELL_OWN_ERROR = re.compile(
    r"^(?:(?:[A-Za-z]:)?[^:\r\n]*[\\/])?"
    r"(?:bash|sh|zsh|dash|ksh|powershell|pwsh|cmd)(?:\.exe)?(?:: line \d+)?:"
    r"\s*.*(?:" + SHELL_ERROR_TEXT + r")"
    r"|^(?:'[^']+'|\"[^\"]+\"|[\w.-]+)\s+is not recognized as an internal or external command,?",
    re.IGNORECASE,
)
DENIAL = re.compile(
    r"permission to use .* denied|user doesn't want to proceed|"
    r"tool use (?:was )?rejected|denied by (?:the )?(?:guard|permission rule)|"
    r"pretooluse.*hook error|hook (?:blocked|denied|rejected)",
    re.IGNORECASE,
)
FACT_LINE = re.compile(r"^- `(.*)`: (.*)\. Use `(.*)`\.$")
IGNORED_LEADING = {"cd", "set", "export", "echo"}


def load_script(name: str):
    path = (HERE / name).resolve()
    spec = spec_from_file_location(path.stem.replace("-", "_"), path)
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mine_chats = load_script("mine-chats.py")
vibe_store = load_script("vibe_store.py")
shell_reader = load_script("../hooks/shell_reader.py")
setup = load_script("../setup.py")


@dataclass
class CommandKey:
    program: str
    first: str
    rest: tuple[str, ...]

    @property
    def display(self) -> str:
        return f"{self.program} {self.first}"


@dataclass
class Repo:
    key: str
    name: str
    git_dir: Path


@dataclass
class Event:
    id: str
    tool: str
    chat: str
    order: int
    cwd: str = ""
    created: datetime | None = None
    command: str = ""
    full: str = ""
    key: CommandKey | None = None
    status: str = "unknown"
    error_line: str = ""
    repo: Repo | None = None
    is_edit: bool = False


@dataclass
class Recovery:
    failed: Event
    worked: Event


@dataclass
class Fact:
    line: str
    fails: str
    works: str
    added: datetime | None = None


@dataclass
class FactFile:
    heading: bool = False
    facts: list[Fact] = field(default_factory=list)


def clean_space(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def clip_line(prefix: str, text: str) -> str:
    text = clean_space(text)
    return prefix + text[: max(0, 160 - len(prefix))]


def parse_time(value, milliseconds: bool = False) -> datetime | None:
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / (1000 if milliseconds else 1), timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (ValueError, OverflowError, OSError):
        return None


def parse_command(text: str, powershell: bool = False) -> tuple[str, CommandKey | None]:
    full = clean_space(text)
    if not full:
        return full, None
    try:
        chains = shell_reader.read_chains(text, powershell)
        commands = [command for chain in chains for command in chain if command]
        words = []
        for command in commands:
            candidate = shell_reader.bare_command(command)
            if candidate and shell_reader.program(candidate[0]) not in IGNORED_LEADING:
                words = candidate
                break
        if not words:
            return full, None
        if shell_reader.program(words[0]) == "git":
            while words[1:2] == ["-C"]:
                if len(words) < 3:
                    return full, None
                words = [words[0], *words[3:]]
        if len(words) < 2 or any(shell_reader.filled(word) for word in words[:2]):
            return full, None
        program = shell_reader.program(words[0])
        if program in READ_ONLY:
            return full, None
        first = str(words[1])
        rest = tuple(str(word) for word in words[2:])
        return full, CommandKey(program, first, rest)
    except (ValueError, IndexError, TypeError):
        return full, None


def shell_event(
    event_id: str,
    tool: str,
    chat: str,
    order: int,
    command: str,
    cwd: str,
    created: datetime | None,
    powershell: bool = False,
) -> Event:
    full, key = parse_command(command, powershell)
    return Event(event_id, tool, chat, order, cwd, created, command, full, key)


def text_value(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(part for item in value if (part := text_value(item)))
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        if isinstance(value.get("content"), (str, list, dict)):
            return text_value(value["content"])
    return ""


def rejected(decision) -> bool:
    if isinstance(decision, dict):
        return str(decision.get("decision", "")).lower() in {"reject", "deny", "denied"}
    return str(decision or "").lower() in {"reject", "deny", "denied"}


def shell_error_line(text: str, reported_success: bool) -> str:
    pattern = SHELL_OWN_ERROR if reported_success else SHELL_ERROR
    for line in text.splitlines():
        line = clean_space(line)
        if line and pattern.search(line):
            return line
    return ""


def error_line(text: str, returncode: int | None, shell_only: bool = False) -> str:
    lines = [clean_space(line) for line in text.splitlines() if line.strip()]
    pattern = SHELL_OWN_ERROR if shell_only else SHELL_ERROR
    for line in lines:
        if pattern.search(line) or (not shell_only and re.search(r"error|fatal|failed", line, re.IGNORECASE)):
            return line
    if lines:
        return lines[0]
    return f"Exit code {returncode}" if returncode is not None else "Failed"


def apply_claude_result(event: Event, record: dict, block: dict) -> None:
    if event.is_edit:
        return
    outer = record.get("toolUseResult")
    outer = outer if isinstance(outer, dict) else {}
    parts = [text_value(block.get("content")), text_value(outer.get("stderr")), text_value(outer.get("stdout"))]
    text = "\n".join(part for part in parts if part)[:50000]
    is_error = block.get("is_error") is True
    reported_success = not is_error
    stopped = rejected(record.get("permissionDecision")) or (is_error and bool(DENIAL.search(text)))
    failed = is_error or bool(shell_error_line(text, reported_success))
    event.status = "stopped" if stopped else "failure" if failed else "success"
    event.error_line = error_line(text, None, reported_success) if event.status == "failure" else ""
    if not event.cwd:
        event.cwd = str(record.get("cwd") or "")
    if event.created is None:
        event.created = parse_time(record.get("timestamp"))


def vibe_output(entry: dict) -> tuple[str, int | None]:
    state = entry.get("state") if isinstance(entry.get("state"), dict) else {}
    output = state.get("output") if isinstance(state.get("output"), dict) else {}
    structured = output.get("structured_content") if isinstance(output.get("structured_content"), dict) else {}
    if not structured and isinstance(state.get("structured_content"), dict):
        structured = state["structured_content"]
    parts = [
        text_value(state.get("outputText")),
        text_value(state.get("error")),
        text_value(output.get("content")),
        text_value(structured.get("stderr")),
        text_value(structured.get("stdout")),
    ]
    text = "\n".join(part for part in parts if part)[:50000]
    if not text and structured:
        text = json.dumps(structured, ensure_ascii=False)[:50000]
    code = structured.get("returncode", output.get("returncode"))
    try:
        code = int(code) if code is not None else None
    except (TypeError, ValueError):
        code = None
    return text, code


def apply_vibe_state(event: Event, entry: dict) -> None:
    if event.is_edit:
        return
    state = entry.get("state") if isinstance(entry.get("state"), dict) else {}
    state_status = str(state.get("status") or entry.get("status") or "").lower()
    text, code = vibe_output(entry)
    failed_state = (
        state_status == "failed"
        or entry.get("is_error") is True
        or (code is not None and code != 0)
    )
    reported_success = not failed_state and (code == 0 or state_status in {"completed", "success"})
    stopped = state_status == "skipped" or (failed_state and bool(DENIAL.search(text)))
    failed = failed_state or bool(shell_error_line(text, reported_success))
    if stopped:
        event.status = "stopped"
    elif failed:
        event.status = "failure"
    elif code == 0:
        event.status = "success"
    else:
        event.status = "unknown"
    event.error_line = error_line(text, code, reported_success) if event.status == "failure" else ""


def claude_chat_id(root: Path, path: Path, record: dict) -> str:
    session = record.get("sessionId") or record.get("session_id") or path.stem
    return str(root / path.parent.name / str(session))


def transcript_lines(path: Path) -> list[str]:
    """The JSONL records, split on LF only; a final LF does not make an empty record."""
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def read_claude() -> list[Event]:
    calls: dict[str, Event] = {}
    applied: set[str] = set()
    order = 0
    unreadable = 0
    malformed_records = 0
    for root, _account in mine_chats.transcript_folders():
        for path in sorted(root.glob("*/*.jsonl")):
            try:
                lines = transcript_lines(path)
            except OSError:
                unreadable += 1
                continue
            for line in lines:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    malformed_records += 1
                    continue
                if not any(marker in line for marker in ('"tool_use"', '"tool_result"', '"tool_use_id"', '"toolUseResult"')):
                    continue
                if record.get("isSidechain") or record.get("isMeta"):
                    continue
                message = record.get("message") if isinstance(record.get("message"), dict) else {}
                content = message.get("content") if isinstance(message.get("content"), list) else []
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_use":
                        call_id = str(block.get("id") or "")
                        if not call_id:
                            continue
                        name = str(block.get("name") or "")
                        lower = name.lower()
                        is_shell = lower in {"bash", "git_bash", "powershell", "shell"}
                        is_edit = lower in {"edit", "write", "write_file", "multiedit", "notebookedit"}
                        if not is_shell and not is_edit:
                            continue
                        if call_id in calls:
                            continue
                        order += 1
                        chat = claude_chat_id(root, path, record)
                        if is_edit:
                            event = Event(call_id, "Claude", chat, order, str(record.get("cwd") or ""), parse_time(record.get("timestamp")), is_edit=True)
                        else:
                            command = (block.get("input") or {}).get("command")
                            if not isinstance(command, str):
                                continue
                            event = shell_event(
                                call_id, "Claude", chat, order, command,
                                str(record.get("cwd") or ""), parse_time(record.get("timestamp")),
                                "powershell" in lower,
                            )
                        calls[call_id] = event
                    elif block.get("type") == "tool_result":
                        call_id = str(block.get("tool_use_id") or "")
                        if not call_id or call_id in applied:
                            continue
                        if call_id in calls:
                            apply_claude_result(calls[call_id], record, block)
                            applied.add(call_id)
    if unreadable:
        print(f"Could not read {unreadable} Claude transcript file{'s' if unreadable != 1 else ''}.", file=sys.stderr)
    if malformed_records:
        print(
            f"Could not parse {malformed_records} Claude JSONL record{'s' if malformed_records != 1 else ''}. "
            "Tool calls in malformed records may be missing.",
            file=sys.stderr,
        )
    return list(calls.values())


def vibe_tool(entry: dict) -> tuple[str, dict] | None:
    detail = entry.get("detail") if isinstance(entry.get("detail"), dict) else {}
    name = str(detail.get("toolName") or detail.get("tool_name") or "")
    lower = name.lower()
    if lower in {"file_system.bash", "bash", "git_bash", "powershell", "shell", "file_system.powershell"}:
        return "shell", detail
    if lower in {
        "file_system.edit", "file_system.write_file", "edit", "write_file", "write",
        "file_system.multiedit", "multiedit", "notebookedit",
    }:
        return "edit", detail
    if detail.get("kind") == "shell":
        return "shell", detail
    if detail.get("kind") in {"file_edit", "file_write"}:
        return "edit", detail
    return None


def vibe_command(kind: str, detail: dict) -> str:
    input_data = detail.get("input") if isinstance(detail.get("input"), dict) else {}
    if kind == "shell":
        command = input_data.get("command") or detail.get("command")
        return command if isinstance(command, str) else ""
    return "edit"


def read_vibe() -> list[Event]:
    if not vibe_store.SESSIONS.is_dir():
        return []
    records: dict[str, dict] = {}
    order = 0
    for root in vibe_store.root_folders():
        vibe_store.check_format(root, SCRIPT)
        meta = vibe_store.read_json(root / "meta.json", SCRIPT)
        if meta.get("parent_session_id"):
            continue
        history = root / "history-index"
        indexes = sorted(history.glob("*.json")) if history.is_dir() else []
        environment = meta.get("environment") if isinstance(meta.get("environment"), dict) else {}
        default_cwd = meta.get("cwd") or environment.get("working_directory") or ""
        for index in indexes:
            chunk = root / "chunks" / index.name
            entries = vibe_store.read_json(chunk, SCRIPT)
            if not isinstance(entries, list):
                vibe_store.fail(SCRIPT, f"{chunk} is not a list")
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("type") != "effect":
                    continue
                parsed = vibe_tool(entry)
                if not parsed:
                    continue
                call_id = str(entry.get("id") or "")
                if not call_id:
                    continue
                kind, detail = parsed
                command = vibe_command(kind, detail)
                if not command:
                    continue
                order += 1
                input_data = detail.get("input") if isinstance(detail.get("input"), dict) else {}
                cwd = str(input_data.get("cwd") or detail.get("cwd") or default_cwd)
                if call_id in records:
                    continue
                records[call_id] = {
                    "entry": entry,
                    "kind": kind,
                    "command": command,
                    "chat": str(root),
                    "cwd": cwd,
                    "order": order,
                    "created": parse_time(entry.get("createdAt"), milliseconds=True),
                    "powershell": "powershell" in str(detail.get("toolName") or "").lower(),
                }
    events = []
    for call_id, record in records.items():
        if record["kind"] == "edit":
            event = Event(
                call_id, "Vibe", record["chat"], record["order"], record["cwd"],
                record["created"], is_edit=True,
            )
        else:
            event = shell_event(
                call_id, "Vibe", record["chat"], record["order"], record["command"],
                record["cwd"], record["created"], record["powershell"],
            )
        apply_vibe_state(event, record["entry"])
        events.append(event)
    return events


def git_result(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess | None:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    command = ["git"]
    if cwd is not None:
        command += ["-C", str(cwd)]
    command += args
    try:
        return subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, env=env
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def git_output(args: list[str], cwd: Path | None = None) -> str | None:
    result = git_result(args, cwd)
    return result.stdout if result is not None and result.returncode == 0 else None


def origin_repo(url: str, owner: str) -> tuple[str, str] | None:
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?",
        url.strip(),
    )
    if not match:
        return None
    found_owner, name = match.groups()
    if found_owner.casefold() != owner.casefold() or name in {".", ".."}:
        return None
    return found_owner, name


class RepoResolver:
    def __init__(self):
        self.owner = setup.github_owner()
        if not self.owner:
            raise ValueError(setup.NO_OWNER)
        self.cache: dict[str, Repo | None] = {}

    def main_for_deleted_worktree(self, cwd: Path) -> Path | None:
        parts = cwd.parts
        for index, part in enumerate(parts):
            if part == "( local )" and index + 3 < len(parts) and parts[index + 1] == "worktrees":
                prefix = Path(*parts[:index])
                return prefix / parts[index + 2]
        match = re.fullmatch(r"(.+)\.worktrees", cwd.parent.name)
        if match:
            return cwd.parent.parent / match.group(1)
        return None

    def resolve(self, cwd_text: str) -> Repo | None:
        if not cwd_text:
            return None
        cwd = Path(cwd_text)
        cache_key = os.path.normcase(str(cwd))
        if cache_key in self.cache:
            return self.cache[cache_key]
        candidates = [cwd] if cwd.is_dir() else []
        main = self.main_for_deleted_worktree(cwd)
        if main is not None and main.is_dir():
            candidates.append(main)
        repo = None
        for candidate in candidates:
            common = git_output(["rev-parse", "--path-format=absolute", "--git-common-dir"], candidate)
            if not common:
                continue
            git_dir = Path(common.strip())
            urls = git_output(["--git-dir", str(git_dir), "remote", "get-url", "--all", "origin"])
            if not urls:
                continue
            url_lines = [line.strip() for line in urls.splitlines() if line.strip()]
            if len(url_lines) != 1:
                continue
            parsed = origin_repo(url_lines[0], self.owner)
            if parsed:
                owner, name = parsed
                repo = Repo(f"{owner.casefold()}/{name.casefold()}", name, git_dir)
                break
        self.cache[cache_key] = repo
        return repo


def assign_repos(events: list[Event], resolver: RepoResolver) -> tuple[list[Event], Counter]:
    owned = []
    all_chats = set()
    owned_chats = set()
    for event in events:
        event.repo = resolver.resolve(event.cwd)
        chat = (event.tool, event.chat)
        all_chats.add(chat)
        if event.repo is not None:
            owned.append(event)
            owned_chats.add(chat)
    excluded = Counter(tool for tool, chat in all_chats - owned_chats)
    return owned, excluded


def streams(events: list[Event]):
    grouped = defaultdict(list)
    for event in events:
        if event.repo is not None:
            grouped[(event.tool, event.chat, event.repo.key)].append(event)
    for stream in grouped.values():
        stream.sort(key=lambda event: (event.created or datetime.min.replace(tzinfo=timezone.utc), event.order))
        yield [event for event in stream if event.status != "stopped"]


def find_recoveries(events: list[Event]) -> list[Recovery]:
    recoveries = []
    for stream in streams(events):
        for index, failed in enumerate(stream):
            if failed.status != "failure" or failed.key is None or failed.is_edit:
                continue
            seen = 0
            for later in stream[index + 1 :]:
                if later.is_edit:
                    break
                if not later.command:
                    continue
                seen += 1
                if seen > 6:
                    break
                if (
                    later.status == "success"
                    and later.key is not None
                    and later.key.program == failed.key.program
                    and later.key.first == failed.key.first
                    and later.key.rest != failed.key.rest
                ):
                    recoveries.append(Recovery(failed, later))
                    break
    return recoveries


def loop_counts(events: list[Event]) -> Counter:
    counts = Counter()
    for stream in streams(events):
        previous = []
        for event in stream:
            if event.is_edit:
                previous = []
                continue
            if not event.command:
                continue
            if event.status == "failure" and any(
                old.status == "failure" and old.full == event.full for old in previous[-6:]
            ):
                counts[event.tool] += 1
            previous.append(event)
            previous = previous[-6:]
    return counts


def git_repo_result(repo: Repo, args: list[str]) -> subprocess.CompletedProcess | None:
    return git_result(["--git-dir", str(repo.git_dir)] + args)


def git_repo_output(repo: Repo, args: list[str]) -> str | None:
    result = git_repo_result(repo, args)
    return result.stdout if result is not None and result.returncode == 0 else None


def parent_lacks_file(repo: Repo, sha: str, file_name: str) -> bool | None:
    """Return True only for a verified root or a parent without the file."""
    parents = git_repo_result(repo, ["rev-list", "--parents", "-n", "1", sha])
    if parents is None or parents.returncode != 0:
        return None
    revisions = parents.stdout.split()
    if len(revisions) == 1:
        return True
    if len(revisions) < 2:
        return None
    listing = git_repo_result(repo, ["ls-tree", revisions[1], "--", file_name])
    if listing is None or listing.returncode != 0:
        return None
    return not listing.stdout.strip()


def fact_addition(repo: Repo, line: str, file_name: str = "AGENTS.md") -> datetime | None:
    log = git_repo_result(repo, ["log", "--format=%H%x09%cI", f"-S{line}", "origin/main", "--", file_name])
    if log is None or log.returncode != 0:
        return None
    for row in log.stdout.splitlines():
        sha, _tab, timestamp = row.partition("\t")
        current = git_repo_result(repo, ["show", f"{sha}:{file_name}"])
        if current is None or current.returncode != 0:
            return None
        if line not in current.stdout.splitlines():
            continue
        parent = git_repo_result(repo, ["show", f"{sha}^:{file_name}"])
        if parent is None:
            return None
        if parent.returncode != 0:
            if parent_lacks_file(repo, sha, file_name) is True:
                return parse_time(timestamp)
            return None
        if line not in parent.stdout.splitlines():
            return parse_time(timestamp)
    return None


def read_facts(repo: Repo) -> FactFile:
    for file_name in ("AGENTS.md", "CLAUDE.md"):
        listing = git_repo_output(repo, ["ls-tree", "origin/main", "--", file_name])
        if listing is None:
            print(f"Could not read {file_name} from origin/main for {repo.name}: git failed.", file=sys.stderr)
            return FactFile()
        # Only a successful empty tree lookup confirms that the file is absent.
        if not listing.strip():
            continue
        text = git_repo_output(repo, ["show", f"origin/main:{file_name}"])
        if text is None:
            print(f"Could not read {file_name} from origin/main for {repo.name}: git failed.", file=sys.stderr)
            return FactFile()
        break
    else:
        return FactFile()
    result = FactFile()
    in_section = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_section = line.strip() == FACT_HEADING
            result.heading = result.heading or in_section
            continue
        if not in_section or not line.strip():
            continue
        match = FACT_LINE.fullmatch(line)
        if match:
            result.facts.append(Fact(line, clean_space(match.group(1)), clean_space(match.group(3))))
        else:
            print(f"Could not parse fact line: {line}", file=sys.stderr)
    for fact in result.facts:
        fact.added = fact_addition(repo, fact.line, file_name)
        if fact.added is None:
            print(f"Could not date fact line: {fact.line}", file=sys.stderr)
    return result


def contradictions(events: list[Event], facts: FactFile) -> list[tuple[Fact, str]]:
    found = []
    for fact in facts.facts:
        _full, fails = parse_command(fact.fails)
        _full, works = parse_command(fact.works)
        if fails is None:
            print(f"Could not parse the failing command in fact: {fact.line}", file=sys.stderr)
        if works is None:
            print(f"Could not parse the working command in fact: {fact.line}", file=sys.stderr)
        if fact.added is None:
            continue
        directions = set()
        for event in events:
            if event.created is None or event.created <= fact.added or event.key is None:
                continue
            if fails is not None and event.key == fails and event.status == "success":
                directions.add("fails worked")
            if works is not None and event.key == works and event.status == "failure":
                directions.add("works failed")
        for direction in sorted(directions):
            found.append((fact, direction))
    return found


def evidence_by_group(recoveries: list[Recovery]):
    grouped = defaultdict(dict)
    for recovery in recoveries:
        failed = recovery.failed
        group = (failed.repo.key, failed.key.display)
        grouped[group].setdefault((failed.tool, failed.chat), recovery)
    return grouped


def group_lines(display: str, evidence: list[Recovery]) -> list[str]:
    claude = sum(1 for recovery in evidence if recovery.failed.tool == "Claude")
    vibe = sum(1 for recovery in evidence if recovery.failed.tool == "Vibe")
    lines = [f"### {display}", f"Claude chats: {claude}; Vibe runs: {vibe}"]
    for recovery in evidence[:3]:
        lines.append(clip_line("- Failed: ", recovery.failed.command))
        lines.append(clip_line("  Error: ", recovery.failed.error_line))
        lines.append(clip_line("  Worked: ", recovery.worked.command))
    return lines


def render(events: list[Event], facts_by_repo: dict[str, FactFile]) -> str:
    repos = {event.repo.key: event.repo for event in events if event.repo is not None}
    grouped = evidence_by_group(find_recoveries(events))
    qualifying = {group: list(evidence.values()) for group, evidence in grouped.items() if len(evidence) >= 3}
    repos_per_key = defaultdict(set)
    for (repo_key, display), evidence in qualifying.items():
        repos_per_key[display].add(repo_key)
    every = {display for display, repo_keys in repos_per_key.items() if len(repo_keys) >= 2}
    lines = []
    if every:
        lines.append("## Every repo")
        for display in sorted(every):
            evidence = {}
            for (repo_key, group_display), group in grouped.items():
                if group_display == display:
                    for chat, recovery in group.items():
                        evidence.setdefault(chat, recovery)
            if len(lines) > 1:
                lines.append("")
            lines.extend(group_lines(display, list(evidence.values())))
    for repo_key in sorted(repos, key=lambda key: repos[key].name.casefold()):
        repo_lines = []
        facts = facts_by_repo.get(repo_key, FactFile())
        repo_contradictions = contradictions(
            [event for event in events if event.repo and event.repo.key == repo_key], facts
        )
        if facts.heading:
            repo_lines.append(f"Existing facts: {len(facts.facts)} lines")
        for fact, direction in repo_contradictions:
            repo_lines.append(clip_line(f"- Fact contradicted ({direction}): ", fact.line))
        for (group_repo, display), evidence in sorted(qualifying.items()):
            if group_repo == repo_key and display not in every:
                if repo_lines:
                    repo_lines.append("")
                repo_lines.extend(group_lines(display, evidence))
        if repo_lines:
            if lines:
                lines.append("")
            lines.append(f"## {repos[repo_key].name}")
            lines.extend(repo_lines)
    if not lines:
        lines.append("No repo facts found.")
    counts = loop_counts(events)
    lines.extend(["", f"Loops: Claude {counts['Claude']}; Vibe {counts['Vibe']}"])
    return "\n".join(lines) + "\n"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        resolver = RepoResolver()
    except ValueError as error:
        raise SystemExit(f"{SCRIPT}: {error}") from error
    claude = read_claude()
    vibe = read_vibe()
    events = claude + vibe
    owned, excluded = assign_repos(events, resolver)
    print(
        f"Left out: {excluded['Claude']} Claude chats and {excluded['Vibe']} Vibe runs "
        "with no repo of the configured account.",
        file=sys.stderr,
    )
    repos = {event.repo.key: event.repo for event in owned}
    facts = {key: read_facts(repo) for key, repo in repos.items()}
    print(render(owned, facts), end="")


if __name__ == "__main__":
    main()
