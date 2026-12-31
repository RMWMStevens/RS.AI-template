"""Run the hook tests, the scripts' tests (scripts/*/tests) and the add-ons' tests (addons/*/tests) in parallel, 8 runs at a time. This
is the normal check, before you report a change ready. `--runs N` runs N at a time, for a PC with less memory.

Each test file runs as one process, except the big ones in SPLIT, whose tests are dealt over several processes.
That is safe because each run gets its own temp folders: test_me_sync.py also takes a free port per test,
test_me_sync.py, test_vibe_run.py and test_vibe_backend.py copy their repos into a new temp folder in each setUp,
and test_autopilot.py (which test_vibe_backend.py imports) makes a new RS_AUTOPILOT_HOME at import. Importing
test_autopilot.py takes about 0.5 s and its tests are short, so they run in groups. The git-heavy files build their
repos once per process and copy them for each test, so they run 5 tests per process.

The template's tests (scripts/template/tests) run only when a file under TEMPLATE differs from origin/main (committed,
uncommitted or new), or git cannot say: they are slow and make git repos.

Usage, from the RS.AI folder:  python hooks/tests/run_parallel.py [--runs N]
Prints the output of each failed run. Exit 1 when any run failed. To debug one failure, run that file or test on
its own from its folder, for example  python -m unittest test_autopilot.LoopTests.test_name
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import argparse
import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = [ROOT / "hooks" / "tests", *sorted(ROOT.glob("scripts/*/tests")), *sorted(ROOT.glob("addons/*/tests"))]
SPLIT = {"test_vibe_backend": 5, "test_vibe_run": 5, "test_me_sync": 5, "test_autopilot": 10}  # tests per process
TEMPLATE = ("scripts/template", "addons/template")  # the files whose change runs the template's tests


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


def runs_of(folder):
    """The (folder, test names) of each process. Within each folder, whole files go first, then the split files,
    so a long whole file does not start last."""
    whole, split = [], []
    for path in sorted(folder.glob("test*.py")):
        if path.stem not in SPLIT:
            whole.append((folder, [path.stem]))
            continue
        ids = ids_of(folder, path.stem)
        groups = -(-len(ids) // SPLIT[path.stem])
        split += [(folder, ids[i::groups]) for i in range(groups)]  # every n-th test, so slow neighbours spread out
    return whole + split


def run(job):
    folder, names = job
    return job, subprocess.run([sys.executable, "-B", "-m", "unittest", *names], cwd=folder, capture_output=True,
                               text=True, encoding="utf-8", errors="replace")


def main(argv=()):
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=8)
    at_once = parser.parse_args(list(argv)).runs
    folders = FOLDERS
    template_tests = ROOT / "scripts" / "template" / "tests"
    if template_tests in folders and not template_changed():
        folders = [folder for folder in folders if folder != template_tests]
        print("template tests skipped: no file of the template differs from origin/main", flush=True)
    jobs = [job for folder in folders for job in runs_of(folder)]
    with ThreadPoolExecutor(at_once) as pool:
        failed = [(job, result) for job, result in pool.map(run, jobs) if result.returncode]
    sys.stdout.reconfigure(errors="replace")  # a redirected output is cp1252 on Windows: an odd character must not hide the report
    for (folder, names), result in failed:
        print(f"FAILED in {folder.relative_to(ROOT)}: {' '.join(names)}\n{result.stderr}{result.stdout}")
    print(f"{len(jobs) - len(failed)} of {len(jobs)} runs passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
