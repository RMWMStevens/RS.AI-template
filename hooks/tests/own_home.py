"""Gives a test run a home folder of its own, and takes the mark off the delete commands in test text.

Every test file imports it first (hooks/tests/test_delete_text.py fails a file that does not). The import points HOME and
USERPROFILE at an empty temp folder, for this process and the ones it starts, so no test reads or changes the real user folder
(but for the .NET tools there, which stay on PATH).
The folder holds only the answer `own-pc`, so the stand-ins for agents that tests start work on every computer. It is removed when
the process ends.

In test text, the word that deletes carries the mark `DELETE-` (`DELETE-rm -rf ~/x`, `git DELETE-clean -fdx`,
`find . -DELETE-delete`), so a command copied into a shell does nothing. `unmarked` takes the mark off in memory, just before the
text goes to the code under test. A test's label and failure message keep the marked text.
"""
import json
import os
import tempfile

MARK = "DELETE-"

# .NET global tools (PowerShell for the script tests) lie in the home folder: keep them findable. Before HOME changes below.
_tools = os.path.join(os.path.expanduser("~"), ".dotnet", "tools")
if os.path.isdir(_tools) and _tools not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + _tools

_home = tempfile.TemporaryDirectory(prefix="rs-test-home-", ignore_cleanup_errors=True)
HOME = os.path.realpath(_home.name)
os.makedirs(os.path.join(HOME, ".rs-ai"))
with open(os.path.join(HOME, ".rs-ai", "unattended.json"), "w", encoding="utf-8") as _file:
    json.dump({"answer": "own-pc"}, _file)
os.environ["HOME"] = os.environ["USERPROFILE"] = HOME
for _name in ("CLAUDE_CONFIG_DIR", "VIBE_HOME"):  # they name folders outside the home folder
    os.environ.pop(_name, None)
os.environ.pop("RS_CHAT_STAGE", None)  # in a stage chat of the autopilot it would add its guard to check-write-edit.py
os.environ.pop("RS_CHAT_ACCOUNT", None)  # a stage chat names its account: hooks under test would take it as theirs
os.environ["RS_PHONE_ADB"] = ""  # no adb for phone_lock.py: adb's server ignores HOME, so a test would lock a real phone
# With TMPDIR a feature's temp folder (item_temp.ROOT), the guard under test stops writes to /tmp that tests expect to
# pass: a folder one level down, removed when the process ends, holds the run's temp files
if os.path.dirname(os.environ.get("TMPDIR", "")) == "/tmp/rs-ap":
    _temp = tempfile.TemporaryDirectory(prefix="t-", ignore_cleanup_errors=True)
    os.environ["TMPDIR"] = tempfile.tempdir = _temp.name


def unmarked(text):
    """Returns `text` with the marks taken off: the command as the code under test must read it."""
    return text.replace(MARK, "")
