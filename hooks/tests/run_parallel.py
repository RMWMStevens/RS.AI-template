"""Run the hook tests, the scripts' tests (scripts/*/tests) and the add-ons' tests (addons/*/tests) in parallel, up to 8 runs at a time.
This is the normal check, before you report a change ready. `--runs N` runs at most N at a time. While the temp folder or, on Linux,
the memory has too little free, fewer run at a time, or it waits (`Room`).

Each test file runs as one process, except the big ones in SPLIT, whose tests are dealt over several processes.
That is safe because each run gets its own temp folders: test_me_sync.py also takes a free port per test,
test_me_sync.py, test_vibe_run.py and test_vibe_backend.py copy their repos into a new temp folder in each setUp,
and test_autopilot.py (which test_vibe_backend.py imports) makes a new RS_AUTOPILOT_HOME at import. Importing
test_autopilot.py takes about 0.5 s and its tests are short, so they run in groups. The git-heavy files build their
repos once per process and copy them for each test, so they run 5 tests per process.

The template's tests (scripts/template/tests) run only when a file under TEMPLATE differs from origin/main (committed,
uncommitted or new), or git cannot say: they are slow and make git repos.

Usage, from the RS.AI folder:  python hooks/tests/run_parallel.py [--runs N]
Prints the seconds of each run, longest first, then the output of each failed run. Exit 1 when any run failed.
To debug one failure, run that file or test on its own from its folder, for example
python -m unittest test_autopilot.LoopTests.test_name
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import argparse
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from git_fixture import load, remove_tree

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = [ROOT / "hooks" / "tests", *sorted(ROOT.glob("scripts/*/tests")), *sorted(ROOT.glob("addons/*/tests"))]
SPLIT = {"test_vibe_backend": 5, "test_vibe_run": 5, "test_me_sync": 5, "test_autopilot": 10}  # tests per process
ROOM = 1 << 30  # free bytes in the temp folder that a new run needs: a whole run took 625 MB at its most (2 Jan 2027)
MEMORY_ROOM = 2 * 2**30  # free RAM is under 2 GiB: no second run starts; the whole suite, 8 at once, took up to 1.4 GB (2 Jan 2027)
PATIENCE, LOOK = 600, 5  # seconds: how long to wait for temp room with no run at work, and between two looks
TEMPLATE = ("scripts/template", "addons/template")  # the files whose change runs the template's tests
# The files whose runs took 20 s or more in the Windows test (31 Dec 2026), longest first: they start first, so none
# of them runs on alone at the end. On Windows only: on Linux other files are long, and with this order the whole run
# took longer there. The seconds that a run prints show when this list is out of date.
WINDOWS = os.name == "nt"
LINUX = sys.platform.startswith("linux")
PC_LINUX = load("run_parallel_pc_linux", ROOT / "scripts" / "autopilot" / "pc_linux.py") if LINUX else None
FIRST = ("test_windows_runner", "test_check_destructive_git", "test_windows_autopilot", "test_fresh_code",
         "test_vm_phones", "test_vm_remove", "test_vm_profiles", "test_review", "test_vm_update_pc", "test_vibe_checks",
         "test_vibe_backend", "test_run_tree", "test_second_review", "test_setup_ps1", "test_guard_forms")


def template_changed(root=ROOT):
    """True when a file of TEMPLATE differs from origin/main, or git cannot say (no origin/main, no git)."""
    commands = (("diff", "--name-only", "--merge-base", "origin/main"), ("ls-files", "--others", "--exclude-standard"))
    for command in commands:
        try:
            result = subprocess.run(["git", "-C", str(root), *command, "--", *TEMPLATE], capture_output=True)
        except OSError:
            return True
        if result.returncode or result.stdout:
            return True
    return False


def test_ids(suite):
    for item in suite:
        yield from test_ids(item) if isinstance(item, unittest.TestSuite) else [item.id()]


def ids_of(folder, stem):
    """The test ids of one file. Importing a test file can set env vars and make temp folders (test_autopilot.py
    does both): put the env back and run each new module's tearDownModule, so the runs start clean and nothing is
    left behind. A file that fails to import stops the runner with its error."""
    env, before = dict(os.environ), set(sys.modules)
    sys.path.insert(0, str(folder))
    loader = unittest.TestLoader()
    try:
        ids = list(test_ids(loader.loadTestsFromName(stem)))
    finally:
        sys.path.remove(str(folder))
        for name in set(sys.modules) - before:
            getattr(sys.modules[name], "tearDownModule", lambda: None)()
        os.environ.clear()
        os.environ.update(env)
    if loader.errors:
        raise SystemExit("\n".join(loader.errors))
    return ids


def start_order(jobs):
    """The runs in the order they start: on Windows the files of FIRST, then the others as they came."""
    if not WINDOWS:
        return jobs

    def rank(job):
        stem = job[1][0].partition(".")[0]
        return FIRST.index(stem) if stem in FIRST else len(FIRST)

    return sorted(jobs, key=rank)


def runs_of(folder):
    """The (folder, test names) of each process. Within each folder, whole files go first, then the split files,
    so a long whole file that FIRST does not name does not start last."""
    whole, split = [], []
    for path in sorted(folder.glob("test*.py")):
        if path.stem not in SPLIT:
            whole.append((folder, [path.stem]))
            continue
        ids = ids_of(folder, path.stem)
        groups = -(-len(ids) // SPLIT[path.stem])
        split += [(folder, ids[i::groups]) for i in range(groups)]  # every n-th test, so slow neighbours spread out
    return whole + split


def low_memory():
    """True on Linux when free RAM is under 2 GiB; False on other platforms."""
    if not LINUX:
        return False
    return PC_LINUX.memory()[0] < MEMORY_ROOM


def little_room():
    """True when the temp folder has less than ROOM free."""
    return shutil.disk_usage(tempfile.gettempdir()).free < ROOM


def shortage():
    """(temp folder low, memory low): why a new run must wait."""
    return little_room(), low_memory()


class Room:
    """Holds a run back while the temp folder has less than ROOM free (in the VM it is in memory, and other work fills it
    too) or Linux has less than MEMORY_ROOM free RAM. Active runs finish before another starts. With none active, little
    temp room waits up to PATIENCE seconds; little memory starts one run at once. While either shortage lasts, runs go
    one at a time. Prints the memory shortage once."""

    def __init__(self):
        self.changed, self.running, self.stuck = threading.Condition(), 0, None  # stuck: since when temp room is low and no run is at work
        self.memory_noted = False

    @contextlib.contextmanager
    def __call__(self):
        with self.changed:
            while True:
                room_low, memory_low = shortage()
                if not room_low:
                    self.stuck = None
                if not memory_low:
                    self.memory_noted = False
                if not room_low and not memory_low:
                    break
                if memory_low and not self.memory_noted:
                    print("little memory: one run at a time", flush=True)
                    self.memory_noted = True
                if not self.running:
                    if not room_low:
                        break  # only memory is low: a run makes the VM grow, waiting does not
                    if self.stuck is None:
                        self.stuck = time.monotonic()
                        print(f"little room in {tempfile.gettempdir()}: waiting up to {PATIENCE} s", flush=True)
                    if time.monotonic() - self.stuck >= PATIENCE:
                        break
                self.changed.wait(LOOK)
            self.running += 1
        try:
            yield
        finally:
            with self.changed:
                self.running -= 1
                self.changed.notify_all()


def run(job, room):
    """Returns the job, the process's result and the seconds it took. Each run has a temp folder of its own, removed after
    it: what its tests leave behind does not add up over the whole run."""
    folder, names = job
    with room():
        temp = tempfile.mkdtemp(prefix="r")
        try:
            started = time.monotonic()
            result = subprocess.run([sys.executable, "-B", "-m", "unittest", *names], cwd=folder, capture_output=True,
                                    text=True, encoding="utf-8", errors="replace",
                                    env={**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), temp)})
            return job, result, time.monotonic() - started
        finally:
            with contextlib.suppress(OSError):  # on Windows a process can still hold a file: `own_temp` takes the rest
                remove_tree(temp)


def label(job):
    """The file of a run, and for a split file also which of its tests it holds."""
    folder, names = job
    stem, _, first = names[0].partition(".")
    name = f"{folder.relative_to(ROOT).as_posix()}/{stem}"
    return f"{name} ({len(names)} tests from {first})" if first else name


def main(argv=()):
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=8)
    at_once = parser.parse_args(list(argv)).runs
    folders = FOLDERS
    template_tests = ROOT / "scripts" / "template" / "tests"
    if template_tests in folders and not template_changed():
        folders = [folder for folder in folders if folder != template_tests]
        print("template tests skipped: no file of the template differs from origin/main", flush=True)
    jobs = start_order([job for folder in folders for job in runs_of(folder)])
    room = Room()
    with ThreadPoolExecutor(at_once) as pool:
        done = list(pool.map(lambda job: run(job, room), jobs))
    failed = [(job, result) for job, result, _ in done if result.returncode]
    sys.stdout.reconfigure(errors="replace")  # a redirected output is cp1252 on Windows: an odd character must not hide the report
    print("seconds per run, longest first:")
    for job, _, seconds in sorted(done, key=lambda item: item[2], reverse=True):
        print(f"{seconds:7.1f} s  {label(job)}")
    for (folder, names), result in failed:
        print(f"FAILED in {folder.relative_to(ROOT)}: {' '.join(names)}\n{result.stderr}{result.stdout}")
    print(f"{len(jobs) - len(failed)} of {len(jobs)} runs passed")
    return 1 if failed else 0


@contextlib.contextmanager
def own_temp():
    """One temp folder for this process and the ones it starts, removed at the end, also after a failed run or Ctrl+C:
    tests leave folders behind, and /tmp can be in memory."""
    folder = tempfile.mkdtemp(prefix="r")  # short: Windows paths and Unix sockets have a length limit
    try:
        with unittest.mock.patch.dict(os.environ, dict.fromkeys(("TMPDIR", "TEMP", "TMP"), folder)), \
                unittest.mock.patch.object(tempfile, "tempdir", folder):
            yield folder
    finally:
        try:
            remove_tree(folder)
        except OSError as e:  # the result of the run stands; on Windows a process can still hold a file
            print(f"could not remove the run's temp folder {folder}: {e}", file=sys.stderr)


if __name__ == "__main__":
    with own_temp():
        code = main(sys.argv[1:])
    sys.exit(code)
