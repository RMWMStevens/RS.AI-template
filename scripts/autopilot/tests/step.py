"""What a fake Vibe run does in a test (run through FAKE_VIBE_PLAN's `sh`): commit a file, write the build's files, ask.

    python step.py commit <name>                 write <name> in the working folder and commit it
    python step.py result <item folder> [key=value ...]   write vibe-result.json (with those claims) and pr-body.md there
    python step.py watch <item folder> <text>     set watchOut in vibe-result.json to [text]
    python step.py plant <name>                  write <name> in the working folder and have git ignore it
    python step.py ask <item folder>             write questions.json there
    python step.py ask-empty <item folder>       write an empty questions.json there
"""
import json
import subprocess
import sys
from pathlib import Path


def main():
    what = sys.argv[1]
    if what == "commit":
        Path(sys.argv[2]).parent.mkdir(parents=True, exist_ok=True)
        Path(sys.argv[2]).write_text(f"{sys.argv[2]}\n", encoding="utf-8")
        subprocess.run(["git", "add", sys.argv[2]], check=True)
        subprocess.run(["git", "commit", "-q", "-m", f"add {sys.argv[2]}"], check=True)
    elif what == "plant":
        Path(sys.argv[2]).parent.mkdir(parents=True, exist_ok=True)
        Path(sys.argv[2]).write_text("x = 1\n", encoding="utf-8")
        exclude = Path(subprocess.run(["git", "rev-parse", "--git-path", "info/exclude"], check=True, capture_output=True,
                                      text=True).stdout.strip())
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with open(exclude, "a", encoding="utf-8") as f:
            f.write(f"\n{sys.argv[2]}\n")
    elif what == "result":
        folder = Path(sys.argv[2])
        claims = dict(a.split("=", 1) for a in sys.argv[3:])  # extra claims as key=value
        watch = "Before the merge: set X" if claims.pop("hold", "") else "Check X"  # `hold=1`: it holds the merge
        (folder / "vibe-result.json").write_text(json.dumps({"note": "", "checks": "pass", "watchOut": [watch],
                                                              "afterMerge": ["run Y"], **claims}), encoding="utf-8")
        (folder / "pr-body.md").write_text("What and why.\n", encoding="utf-8")
    elif what == "watch":  # a fix run that writes its own watch-out
        path = Path(sys.argv[2]) / "vibe-result.json"
        claims = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**claims, "watchOut": [sys.argv[3]]}), encoding="utf-8")
    elif what == "ask":
        (Path(sys.argv[2]) / "questions.json").write_text(json.dumps([{"question": "Which way?", "header": "Way", "multiSelect": False,
                                                                       "options": [{"label": "A", "description": "a"}, {"label": "B", "description": "b"}]}]), encoding="utf-8")
    elif what == "ask-empty":  # a finished step that also wrote an empty questions file
        (Path(sys.argv[2]) / "questions.json").write_text("[]", encoding="utf-8")
    else:
        sys.exit(f"unknown step {what}")


if __name__ == "__main__":
    main()
