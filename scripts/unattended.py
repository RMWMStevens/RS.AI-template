"""Whether agents may work unattended on this computer. One answer per computer; without one, none may.

    python unattended.py              prints `autopilot allowed` (exit code 0) or `interactive only: {why}` (1)
    python unattended.py state        prints `ask` when the user was not asked yet (scripts/autopilot/chat/unattended.md), else
                                      `allowed` or `refused: {why}`
    python unattended.py answer {a}   stores the user's answer in ~/.rs-ai/unattended.json: `own-pc` allows it here, `no` does not

Everything that starts an agent with nobody there to approve asks `problem()` first: the autopilot's loop and its chats,
`vibe_run.py`, the reviews, the template's reviewer and the live guard tests. hooks/check-unattended.py asks it for an agent that
a chat starts in its shell. WSL is always refused: it can reach the files of Windows.

An add-on (addons/*/unattended.py) runs in this file's names at its end, and may wrap `problem`, `should_ask`, `answer` and
`always_on`, or add to ANSWERS and SAVED.
"""
import datetime
import glob
import json
import os
import sys

RS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANSWER_FILE = os.path.join(os.path.expanduser("~"), ".rs-ai", "unattended.json")
ASK = os.path.join(RS, "scripts", "autopilot", "chat", "unattended.md").replace(os.sep, "/")
ANSWERS = ["own-pc", "no"]
SAVED = {"own-pc": "Saved: agents may work unattended on this computer.",
         "no": "Saved: unattended work stays off on this computer. README.md → Unattended work says how to change that."}


def is_wsl():
    return sys.platform.startswith("linux") and "microsoft" in os.uname().release.lower()


def stored():
    """(answer, date, None) from the answer file, (None, None, None) with no file, or (None, None, why it cannot be read)."""
    try:
        with open(ANSWER_FILE, encoding="utf-8-sig") as f:
            data = json.load(f)
        if data["answer"] not in ANSWERS:
            raise ValueError(f"`{data['answer']}` is no answer")
        return data["answer"], data.get("date"), None
    except FileNotFoundError:
        return None, None, None
    except (OSError, ValueError, KeyError, TypeError) as e:
        return None, None, f"{ANSWER_FILE} cannot be read as an answer ({e})"


def cannot_work_here():
    """Why this computer can never work unattended, or None."""
    if is_wsl():
        return "this is WSL, which can reach the files of Windows, so it is interactive only."
    if not (sys.platform == "win32" or sys.platform.startswith("linux")):
        return "unattended work runs on Windows and Linux only, so this computer is interactive only."
    return None


def problem():
    """Why no agent may work unattended here, or None when one may."""
    if why := cannot_work_here():
        return why
    said, date, broken = stored()
    if said == "own-pc":
        return None
    if said == "no":
        return (f"unattended work is off on this computer (answered {date}), so it is interactive only. "
                "README.md → Unattended work says how to change that.")
    return (f"{broken or 'nobody said yet whether agents may work unattended on this computer'}, so it is interactive only. "
            f"Ask me first: read {ASK}")


def should_ask():
    """True when the user still has to be asked."""
    return not cannot_work_here() and stored()[0] is None


def always_on():
    """True when the computer stays on, so the waiter keeps the autopilot chat warm without expected work."""
    return False


def answer(value):
    """Stores the user's answer. Ends the program when this computer cannot take it."""
    if value not in ANSWERS:
        sys.exit(f"unattended.py: `{value}` is no answer. Give one of: {', '.join(ANSWERS)}.")
    if value == "own-pc" and (why := cannot_work_here()):
        sys.exit(f"Refused: {why}")
    os.makedirs(os.path.dirname(ANSWER_FILE), exist_ok=True)
    with open(ANSWER_FILE, "w", encoding="utf-8") as f:
        json.dump({"answer": value, "date": datetime.date.today().isoformat()}, f)
        f.write("\n")
    print(SAVED[value])


def require():
    """Ends the program with the reason when no agent may work unattended here."""
    if why := problem():
        sys.exit(f"Refused: {why}")


def main(args):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args[:1] == ["answer"] and len(args) == 2:
        answer(args[1])
        return 0
    if args == ["state"]:
        why = problem()
        print("ask" if should_ask() else f"refused: {why}" if why else "allowed")
        return 0
    if args:
        print(__doc__)
        return 1
    why = problem()
    print(f"interactive only: {why}" if why else "autopilot allowed")
    return 1 if why else 0


for _addon in sorted(glob.glob(os.path.join(glob.escape(RS), "addons", "*", "unattended.py"))):
    with open(_addon, encoding="utf-8") as _file:
        exec(compile(_file.read(), _addon, "exec"), globals())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
