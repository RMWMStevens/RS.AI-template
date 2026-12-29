"""Stop and StopFailure hook of a stage chat: wakes the autopilot loop when the chat ended its stage.

Usage: wake.py {key} {home}. It touches `{home}/wake`, which the loop looks at every second, only when the chat wrote
a result file (`questions.json`, `blocked.md` or `result.json`) in the last 5 minutes: after a turn without one the
chat may only have paused, and an early tick could report it as held. It prints nothing and always exits 0.
"""
import os
import sys
import time

RESULTS = ("questions.json", "blocked.md", "result.json")
FRESH_SECONDS = 300


def wrote_a_result(folder: str) -> bool:
    for name in RESULTS:
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, name)) <= FRESH_SECONDS:
                return True
        except OSError:
            continue
    return False


def main(argv: list) -> None:
    try:
        key, home = argv
        if wrote_a_result(os.path.join(home, "items", key)):
            wake = os.path.join(home, "wake")
            with open(wake, "a", encoding="utf-8"):
                pass
            os.utime(wake)
    except (OSError, ValueError):
        pass  # the normal tick still comes


if __name__ == "__main__":
    main(sys.argv[1:])
