# Windows test

RS.AI's tests on Windows, by themselves: an optional add-on for a Windows PC with Windows Sandbox. Its result is the commit status `Windows test` on the PR. While the test is on, the RS Autopilot merges a RS.AI PR that needs it only after a pass.

## Set it up
The file `settings/windows-test.off` switches the test off: `setup.py` then makes no task (and removes one that is there) and no merge waits for the status. To turn it on: delete the file, commit and push that, run `git pull` in RS.AI on every computer that runs the autopilot (such as the VM), then run `python setup.py` on the PC. Else there is nothing to do by hand. `setup.py` makes the task `RS.AI Windows test` (every 5 minutes, while you are logged on, without administrator rights) on a PC where Windows Sandbox is on, and removes it where the sandbox is off. It takes Git, a Python that is not from the Microsoft Store (the task starts its `pythonw.exe` and `git` by full path, so run `setup.py` again after you remove or move one of them) and `gh` signed in with an account that may write to the repo. `settings/github-owner.txt` must hold the GitHub account of the repo.

## What a run does
- The task runs `runner.py` and `inside.ps1` as git holds them in the newest commit of `main` that passed `scripts/main_check.py`, never the files of the checkout.
- One run tests one thing after another: `main` when this PC never tested it, then the open PRs that need it, the longest published first: by the last time a PR left draft, else by when it was opened. A PR published less than 2 minutes ago waits for a later turn, as one can go back to draft at once. A PR needs it when it is published, targets `main`, is by the account in `settings/github-owner.txt`, is not from a fork, changes a file that is not `.md`, and its head has no result; a head with a `pending` status is tested whatever its files. With the label `windows-test-again`, any such published PR is tested, whatever its files or result.
- A run starts no new test after 60 minutes, when `main` brought a new version of this add-on, or while a full-screen program is open. The next run goes on when that run ends: the task holds the start that came meanwhile (`Queue`). With no start held, as after a run of less than 5 minutes, it starts within 5 minutes. Task Scheduler ends a run after 2 hours, so one that hangs does not block the others. A run that stops on a test that broke off and will be tried again, or on an error, first waits 5 minutes, so a short problem on the PC does not use up the 3 tries at once. For 5 minutes, a later run leaves a head with a result alone, unless it has the label `windows-test-again`: GitHub's list can still show it without one.
- The PR is tested as merged with `main`, without a checkout. The sandbox gets every file outside `projects/` and the README files in it, without history, at most 10 MB.
- What comes out is data: only known file names are read, up to a size limit, never through a link. A missing or odd answer is an `error`, never a pass. A PR's code runs next to the script that writes the answer, so bad code could fake a pass: the review covers that, as for the tests on Linux.
- The output of a test that did not pass goes to `refs/windows-test/…` on GitHub: no branch, no comment. Those of closed PRs are removed at a later run.

## The sandbox
- One sandbox serves all tests and stays on after a run. It has no network, clipboard, printer or graphics card, 4 GB of memory, one folder to read (`in`) and one to write (`out`), and Git and Python, read-only. The set-up copies those two into the sandbox once (about 535 MB): Python starts 4 to 9 times as fast from there as from a folder of the PC.
- The next test uses it only when it is the runner's own, answers a short command, was set up from the same files (Git and Python, the settings, `inside.ps1`) and was clean after its last test. Else the runner stops it and starts a new one.
- Each test runs as a new user that is no administrator, with 8 test runs at a time. After the test the sandbox ends that user's programs, closes their registry (Windows leaves it open), removes the user, their profile, work folder, scheduled tasks and the files they own, and checks that nothing is left.
- A sandbox that someone else opened is never touched: the test waits (`waits: a sandbox is open`).
- To stop the runner's sandbox yourself: `wsb list`, then `wsb stop --id {id}`. The next test starts a new one.

## Git and Python
`installers.json` holds their version, URL and SHA-256. The PC downloads them, checks the sum and unpacks each once in `~/.rs-ai/windows-test/tools/{name}-{version}`; nothing is installed. Git's archive shows a progress window while it unpacks. A new sandbox removes the older versions. An archive with a wrong sum, or one that does not unpack, is tried again after 6 hours, or at once when `installers.json` changes.

For a new version, change all three fields of that program.

## A PR that fails
Only its failed test files run on `main`, in the same sandbox. The status says `main fails too` when one fails there; a file that `main` does not have does not count. A rerun of only the failed files that does not pass saves its output too, as a reference that ends in its step (`main`, `again`, `again-main`), and the log names the failed tests.

When that happens in a sandbox that ran another test before, an earlier test could be the cause. So the failed files of the PR and of `main` run again in a new sandbox. When those of the PR pass there, the whole PR is tested again: a pass always comes from one full run.

## Full-screen programs
A program is full screen when Windows says so, or a window without a title bar covers a whole screen, and it still does 10 s later, so a short flash (of an overlay) counts for nothing.

- A test that runs goes on to its end. A pass is posted at once, a failure after the check of `main`.
- Nothing new starts: no next PR, no check of `main`, no new sandbox. A waiting PR shows `waits: a full-screen program is open`. The sandbox stays on.
- With the file `~/.rs-ai/windows-test/stop-for-games.on`, a full-screen program stops the sandbox: within about 15 s during a test, else at the next run of the task. The stopped test starts again from the start, and it does not count as a try.

## What the status says
| Status | Meaning |
|---|---|
| `success` | all runs and both fixture checks passed; the description has the seconds and the MB written on the PC |
| `failure` | a test failed; the description has the MB written and names the files |
| `error` | no answer: a conflict with `main`, 3 runs that broke off, or an unusable answer |
| `pending` | testing, `failed; testing main too`, or `waits: …` (a full-screen program, another sandbox, Git or Python) |

## In the autopilot
While the test is on:

- `merge` refuses a RS.AI PR that needs the test unless its head passed, or an older commit passed and only docs changed since. `merge {key} --said-yes`, your yes for that PR, merges without it.
- The loop sends a `WINDOWS` line for a pass or a failure, and one `NOTE` for a PR that waits over 2 hours.
- A PR that would conflict once another one merges waits for it as a draft, so it is not tested twice (`docs/autopilot.md` → Turns).
- `python scripts/autopilot/autopilot.py windows-test <key|PR URL>` asks for a new test of the same head, with the label `windows-test-again`.

## When something is off
- The log: `~/.rs-ai/windows-test/log.txt` on the PC. It has a line per sandbox set-up and per test: seconds, MB written on the whole PC, the sandbox's most memory, processor use, and for a test its number in the sandbox and the open handles on the PC. A run with nothing to test writes nothing.
- A test's full output, also of a pass, is in `~/.rs-ai/windows-test/out/{number}/suite.txt` on the PC (`{number}`: the test's number in its sandbox, in the log), until the next sandbox set-up.
- What looked full screen: a `full screen` line in the log, with Windows' signal, the window in front and each window that covers a screen (class, program, size, why it counts or not; never a title). One line per sighting.
- The task: Task Scheduler → `RS.AI Windows test`. To stop the tests, disable it there: `setup.py` makes it again at its next run. A sandbox stays on until you stop it (above).
