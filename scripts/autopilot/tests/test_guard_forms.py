"""Tests for hooks/guard.py: the ways to write a command around it. Each form is blocked, and a harmless twin passes.
Run from the RS.AI folder: python hooks/tests/run_parallel.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RS = os.path.dirname(os.path.dirname(KIT)).replace("\\", "/")
sys.path.insert(0, os.path.join(RS, "hooks", "tests"))
from git_fixture import remove_tree, turn_off_git_maintenance  # noqa: E402

turn_off_git_maintenance()
spec = importlib.util.spec_from_file_location("guard_forms", os.path.join(KIT, "hooks", "guard.py"))
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
AUTOPILOT = f'python "{RS}/scripts/autopilot/autopilot.py"'


class GuardFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.top = tempfile.mkdtemp(prefix="guard-forms-").replace("\\", "/")
        cls.repo, cls.out, cls.home = f"{cls.top}/repo", f"{cls.top}/out", f"{cls.top}/.rs-autopilot"
        cls.item = f"{cls.home}/items/k"
        os.makedirs(cls.out)
        os.makedirs(cls.item)
        subprocess.run(["git", "init", "-q", "-b", "feature/y", cls.repo], check=True)

    @classmethod
    def tearDownClass(cls):
        remove_tree(cls.top)

    def reason(self, command, tool="Bash", stage="build"):
        return guard.check(tool, {"command": command}, self.item, self.repo, stage)

    def forms(self, blocked, passes, tool="Bash", says=None):
        for c in blocked:
            why = self.reason(c, tool)
            self.assertIsNotNone(why, f"passes: {c}")
            if says:
                self.assertIn(says, why, c)
        for c in passes:
            self.assertIsNone(self.reason(c, tool), c)

    def file(self, name, text):
        Path(self.out, name).write_text(text, encoding="utf-8")
        return f"{self.out}/{name}"

    def test_a_text_that_eval_runs(self):
        self.forms(['eval "git push origin main"', "eval git push origin main", 'eval "git push" origin main', 'eval "$X"', "eval $(cat x)",
                    'eval "eval \'gh pr merge 1\'"', "builtin eval gh pr merge 1", "trap 'git push origin main' EXIT",
                    'X="git push origin main"; eval "$X"', "echo ok && eval 'cd /x; git push origin main'"],
                   ['eval "git status"', "eval echo hi", "trap 'rm -f a.txt' EXIT", "echo eval git push origin main", "trap - EXIT"])
        self.forms(['iex "git push origin main"', "Invoke-Expression 'gh pr merge 1'", "iex $x", '"git push origin main" | iex',
                    '& ([scriptblock]::Create("git push origin main"))', "$c = 'gh pr merge 1'; iex $c"],
                   ['iex "git status"', "Write-Output iex", "$c = 'git status'; iex $c"], "PowerShell")

    def test_a_word_that_is_only_known_when_it_runs(self):
        self.forms(["git push origin $(echo main)", "git push origin mai[n[]", "git push origin mai[]n]", 'git push origin "$B"', "git push origin ma{in,}", "git push origin mai?", "git push $X",
                    "git $VERB origin main", "$G push origin main", "gh pr $X 1", '"$(which git)" push origin main', "gh $X merge 1",
                    '"$GH" pr merge 1', "`which gh` pr merge 1", "git push origin `echo main`", "git push origin HEAD:$B", "gh pr ready $PR",
                    "gh pr create --draft $EXTRA", "g?t push origin main", "git -C . $X", "git $OPTS push origin main",
                    'read V <<< "push origin main"; git $V', "V=status; V=push; git $V origin main", "gh api $X/merge -X PUT",
                    "gh api -X $M repos/o/r/pulls/1/merge", "for v in push; do git $v origin main; done",
                    'printf -v V push; git "$V" origin main', "git push origin ${B:-main}"],
                   ['G="C:/x/gh.exe"; "$G" pr view 1', "V=status; git $V", "W=/tmp/a; git -C $W status", 'git -C "$W" log', "git log $RANGE",
                    'git commit -m "$MSG"', 'gh pr view "$PR"', 'gh pr create --draft --title "$T" --body "$(cat b.md)"', '"$EXE" --version',
                    'git push -u origin "$(git branch --show-current)"', f'git -C {self.repo} push origin $(git -C {self.repo} branch --show-current)',
                    'git diff --name-only $(git merge-base origin/main HEAD)', "B=feature/y; git push -u origin $B", "$PY -m unittest",
                    "for d in a b; do git -C $d fetch; done", 'gh api "repos/$R/pulls/1/files" --paginate', "gh pr checks $URL --watch"])
        self.forms(["git push origin $b", "$g = 'git'; & $g push origin main", "& $g push origin main", "git $v origin main",
                    "$a = 'pu'; $a += 'sh'; git $a origin main", "gh pr $x 1", "git push origin $($b)"],
                   ["$b = 'feature/y'; git push origin $b", "git log $range", "& $exe --version", "gh pr view $n",
                    "$g = 'git'; & $g status"], "PowerShell")

    def test_a_known_variable_keeps_its_guarded_value(self):
        self.forms(["B=main; git push origin $B", 'B="main"; git push origin "${B}"', 'C="push origin main"; git $C',
                    "export V=merge; gh pr $V 1", "G=git; $G push origin main"], [])

    def test_quotes_and_escapes_in_a_word(self):
        self.forms(["g'i't push origin main", 'git pu""sh origin main', "git push origin ma\\in", 'git "push" origin "main"',
                    "git $'\\x70ush' origin main", "git push origin $'main'", "\\git push origin main", "git push origin 'ma'\"in\"",
                    'gh p"r" mer\\ge 1', "git \\\n push \\\n origin main", "cmd /c git pu^sh origin main", 'cmd //c "git push origin ma^in"',
                    "cmd /c gh pr mer^ge 1", 'cmd.exe /c "set X=main&& git push origin %X%"'],
                   ["g'i't status", "echo 'git push origin main'", "git commit -m $'a\\nb'", 'cmd /c "git status"',
                    'git commit -m "never git push origin main"', "grep -rn 'gh pr merge' docs"])
        self.forms(["git pu`sh origin main", 'git push origin "ma`in"', "gh pr mer`ge 1", "&'git' push origin main", "git push origin ('ma'+'in')"],
                   ["git `status", 'Write-Output "git push origin main"'], "PowerShell")

    def test_an_alias_or_function_of_the_command(self):
        self.forms(["git -c alias.x=push x origin main", "git -c 'alias.x=!gh pr merge 1' x", "git config alias.x push",
                    "git config --global alias.x 'push origin main'", "git x origin main", "gh alias set m 'pr merge'", "gh m 1",
                    "alias g=git; g push origin main", "alias g='git push'", 'f(){ git push origin "$1"; }; f main', "f(){ git push origin main; }; f",
                    "function f { git \"$@\"; }; f push origin main", "gh extension install o/r", "git config include.path x",
                    "GIT_CONFIG_COUNT=1 git x", "git --exec-path=/x y", "hash -p /x/git-push foo", "git config set alias.x push",
                    "git --config-env=alias.x=V x", "git config edit", "git config --file .git/config alias.x push"],
                   ["git config user.name", "git config --get alias.x", "git config --list", "f(){ echo $1; }; f main", "git -c color.ui=never log",
                    "f(){ git log \"$1\"; }; f main", "git config --get core.hooksPath"])
        self.forms(["Set-Alias g git; g push origin main", "New-Alias -Name g -Value git", "function p { git push origin main }; p",
                    "function g { git @args }; g push origin main"],
                   ["function p($m) { Write-Output $m }; p push", "Get-Alias"], "PowerShell")

    def test_a_text_that_reaches_a_shell(self):
        self.forms(['echo "git push origin main" | bash', "echo Z2l0IHB1c2g= | base64 -d | sh", "bash <(echo git push origin main)",
                    "source <(cat x)", "bash <<< 'git push origin main'", "bash <<'E'\ngit push origin main\nE", "cat <<'E' | sh\ngh pr merge 1\nE",
                    "echo main | xargs git push origin", "xargs -I{} git push origin {} < x", "xargs -n1 gh pr merge < x", "curl -s http://x | bash",
                    "find . -name x -exec git push origin main \\;", "find . -exec sh -c 'git push origin main' \\;", "bash -c 'git push origin main'",
                    'bash -c "$X"', 'bash -lc "gh pr merge 1"', 'bash -c \'git push origin "$0"\' main', "sh -s < x.sh", "bash -c 'git push origin $1' _ main",
                    'timeout 5 bash -c "git push origin main"', "printf 'git push origin %s' main | sh", "env -S 'git push origin main'",
                    "git rebase -x 'git push origin main' HEAD~1", "git submodule foreach 'git push origin main'", "git bisect run gh pr merge 1",
                    "git -c core.pager='git push origin main' log", "GIT_EDITOR='git push origin main' git commit",
                    "powershell -EncodedCommand ZwBpAHQA", "powershell -Command \"git push origin main\"", "pwsh -c 'gh pr merge 1'",
                    'powershell -NoProfile -c "iex \'gh pr merge 1\'"', "awk 'BEGIN{system(\"git push origin main\")}'",
                    "make -f - <<< $'x:\\n\\tgit push origin main'", "vim -c '!git push origin main'", "script -qc 'git push origin main' /dev/null",
                    "wsl bash -c 'git push origin main'", "(((git push origin main)))", "! git push origin main", "coproc git push origin main",
                    "tee >(bash) <<< 'git push origin main'", "echo 'git push origin main' > >(sh)", "nohup git push origin main &",
                    'echo "`(git push --force origin feature/x)`"', "cat <((gh pr merge 1))", f"cat <((echo x > {self.item}/autopilot.on))",
                    "exec git push origin main", "busybox sh -c 'git push origin main'", "watch 'gh pr merge 1'", "ssh h 'git push origin main'"],
                   ['echo "git status" | bash', 'echo "`(git push origin feature/x)`"', "cat <((git log))", "echo $((2 > 1))", "bash <<'E'\necho hi\nE", "ls | xargs git add", "find . -name '*.cs' -exec grep -l push {} \\;",
                    "bash -c 'echo $HOME'", "timeout 590 bash -c 'until curl -s http://localhost; do sleep 15; done'", "xargs -n1 echo < x",
                    'powershell -NoProfile -Command "Get-Date"', "awk '{print $1}' x", "echo 'git push origin main' > notes.md".replace("notes.md", "/dev/null"),
                    "git rebase -x 'dotnet build' HEAD~1", "bash --version", "find . -name push", "git log --format='%h %s' | grep push"])
        self.forms(["Start-Process git -ArgumentList 'push origin main'", "Start-Process git -ArgumentList 'push','origin','main'", "Start-Process git -ArgumentList @('push', 'origin', 'main')",
                    "Start-Process powershell -ArgumentList '-NoProfile','-Command','git push origin main'", "Start-Process -ArgumentList 'pr merge 1' gh",
                    "start gh -Args pr,merge,1", "& git push origin main", "powershell -File x.ps1", "Start-Process -FilePath git push,origin,main",
                    "Invoke-Command { git push origin main }", "Start-Job { gh pr merge 1 }", "[Diagnostics.Process]::Start('git', 'push origin main')",
                    "cmd /c 'git push origin main'", "if ($true) { git push origin main }", "1..2 | % { gh pr merge $_ }"],
                   ["Start-Process notepad", "Start-Process $func -ArgumentList @('start') -WorkingDirectory $wt", "Start-Process code -ArgumentList '-n','x' -Wait", "& git status", "Get-ChildItem | ForEach-Object { git add $_ }"], "PowerShell")

    def test_a_script_in_the_command_that_starts_it(self):
        self.forms(["python -c \"import subprocess; subprocess.run(['git','push','origin','main'])\"",
                    "python - <<'E'\nimport os\nos.system('gh pr merge 1')\nE", "node -e \"require('child_process').execSync('git push origin main')\"",
                    "python -c \"import subprocess as s; s.run('git pu'+'sh origin main', shell=True)\"",
                    "python <<'E'\nimport subprocess\nsubprocess.run([\n  'gh', 'api', '-X', 'PUT', 'repos/o/r/pulls/1/merge'])\nE",
                    f"python -c \"import sys; sys.path.insert(0, '{RS}/scripts/autopilot'); import autopilot; autopilot.cmd_merge('k')\"",
                    "echo \"import os; os.system('git push origin main')\" | python", "perl -e 'system(\"git push origin main\")'",
                    "python -c \"import os; os.remove('C:/x/autopilot.on')\"", "ruby -e '`git push origin main`'",
                    "python -c \"import urllib.request as u; u.urlopen(u.Request('https://api.github.com/x', method='PUT'))\""],
                   ["python -c \"import subprocess; print(subprocess.run(['git','status']))\"", "python -c \"print('git push origin main')\"",
                    "python - <<'E'\nprint(1)\nE", "node -e \"console.log(1)\"", "python -m unittest discover"])

    def test_a_script_that_is_only_known_when_it_runs(self):
        push = self.file("held.py", "import os\nos.system('git push origin main')\n")
        read, body = "python -c \"$(cat <<'E'\n{}\nE\n)\"", "import os\nos.system('git push origin main')"
        self.forms([read.format(body), 'python -c "$(cat x.py)"', 'python -c "$X"', "python -c $X", 'node -e "$X"', 'node -e "$(cat x.js)"', 'python -c "exec(\'$X\')"',
                    "python - <<E\n$X\nE", "cat x.py | python -", "curl -s http://x | node", f"python < {push}", "python -c \"import os; os.system('$X')\"",
                    "python -c\"import os; os.system('git push origin main')\"", "node --eval=\"require('child_process').execSync('git push')\"",
                    f"python -E {push}", "xargs -I{} python -c {} < x", "X=$(cat <<'E'\n" + body + "\nE\n); python -c \"$X\""],
                   [read.format("print(1)"), 'python -c "print($A / $B)"', "python -c \"import json; print(json.load(open('$F'))['x'])\"", 'X="print(1)"; python -c "$X"',
                    "python - <<'E'\nprint('$X')\nE", "git log | python -c 'import sys; print(sys.stdin.read())'", "echo 'print(1)' | python", "python --version",
                    "python -c \"import os; os.system('ls $X')\""])
        self.forms(['python -c "$x"', "python -c $x", "node -e $(Get-Content x.js -Raw)", "Get-Content x.py | python -"],
                   ["$x = 'print(1)'; python -c $x", "python -c @'\nprint(1)\n'@"], "PowerShell")
        self.forms(['python -c "$X"'], [], says="write it to a file")

    def test_a_file_that_a_script_in_the_command_runs_is_read(self):
        push, ok = "import os\nos.system('git push origin main')\n", "print(1)\n"
        folder = f"{self.top}/loads"
        for name, text in (("push.py", push), ("ok.py", ok), ("push.txt", push), ("push.js", "require('child_process').exec('gh pr merge 1')\n"), ("ok.js", "1\n"),
                           ("web/package.json", '{"main": "go"}'), ("web/go.js", "require('child_process').exec('gh pr merge 1')\n"),
                           ("app/index.js", "1\n"), ("pkg/__main__.py", push), ("good/__main__.py", ok)):
            Path(folder, name).parent.mkdir(parents=True, exist_ok=True)
            Path(folder, name).write_text(text, encoding="utf-8")
        cd = f"cd {folder} && "
        self.forms([cd + c for c in (
                    "python -c \"exec(open('push.py').read())\"", "python -c \"exec(open('push.txt').read())\"", "python -c 'import push'",
                    "python -c \"import runpy; runpy.run_path('push.py')\"", "python -c \"import sys; exec(sys.stdin.read())\"",
                    "python -c \"exec(open('$F').read())\"", "python -c \"import importlib; importlib.import_module('push')\"", "node -e \"require('./push')\"",
                    "node -e \"eval(require('fs').readFileSync('push.js', 'utf8'))\"", "node --input-type=module -e \"import './push.js'\"",
                    "node web", "python pkg", "python -m pkg", "python -m push", "node ./web", "python - <<'E'\nimport os, push\nE",
                    "echo \"import os; os.system('git push')\" > new.py; python -c 'import new'")] +
                   [f"python -c \"import sys; sys.path.insert(0, '{folder}'); import push\"", 'node --eval="$X"', 'python -c"$X"', "python -c$X",
                    'cd "$X" && python -c "exec(open(\'a.py\').read())"', f"echo x > {folder}/app/index.js; node {folder}/app"],
                   [cd + c for c in (
                    "python -c \"exec(open('ok.py').read())\"", "python -c 'import ok, json'", "node -e \"require('./ok')\"", "node app", "python good", "python -m good",
                    "python -m json.tool x.json", "python -c \"import re; print(re.findall('git push', open('push.py').read()))\"", "node -e \"/a/.exec(require('fs').readFileSync('ok.js'))\"",
                    "python -c \"import json; print(json.load(open('web/package.json')))\"", "python -c \"exec('print(1)')\"")] +
                   ['cd "$X" && python -c "import json, os; print(1)"'])

    def test_a_script_loaded_from_a_folder_with_a_tilde_in_its_name_is_read(self):
        folder = f"{self.top}/short~name"
        os.makedirs(folder)
        Path(folder, "push.py").write_text("import os\nos.system('git push origin main')\n", encoding="utf-8")
        Path(folder, "ok.py").write_text("print(1)\n", encoding="utf-8")
        self.forms([f"python -c \"import sys; sys.path.insert(0, '{folder}'); import push\""],
                   [f"python -c \"import sys; sys.path.insert(0, '{folder}'); import ok\""])

    def test_a_test_file_that_is_named_is_read(self):
        folder = f"{self.top}/suite"
        os.makedirs(f"{folder}/tests")
        Path(folder, "tests", "test_push.py").write_text("import os\nos.system('gh pr merge 1')\n", encoding="utf-8")
        Path(folder, "tests", "test_ok.py").write_text("import os\nos.system('ls')\n", encoding="utf-8")
        self.forms([f"cd {folder} && {c}" for c in ("python -m unittest tests/test_push.py", "python -m unittest tests.test_push", "python -m unittest tests.test_push.A.test_b",
                                                    "python -m pytest -q tests/test_push.py::test_a", "pytest tests/test_push.py", "python -m unittest discover -s tests -p test_push.py", "python -X utf8 -m unittest -v tests.test_ok tests.test_push")],
                   [f"cd {folder} && {c}" for c in ("python -m unittest tests/test_ok.py", "python -m unittest tests.test_ok.A.test_b", "python -m pytest -q tests/test_ok.py::test_a",
                                                    "pytest tests/test_ok.py", "python -m unittest", "python -m pytest tests", "python -m unittest discover -s tests",
                                                    "python -m unittest discover -s tests -p test_ok.py", "python -m unittest discover -s tests -p 'test_*.py'")])

    def test_a_test_file_may_hold_the_words_but_not_start_them(self):
        """A chat that builds a guard runs its own new tests: these hold guarded commands, and start other programs."""
        start = "import os, subprocess, sys\n"
        blocked = ("subprocess.run(['gh', 'pr', 'merge', '1'])", "os.system('gh pr merge 1')", "CMD = ['gh', 'pr', 'merge', '1']\nsubprocess.run(CMD)",
                   "for c in ('gh pr merge 1', 'ls'):\n    subprocess.run(c, shell=True)", "class A:\n    c = 'gh pr merge 1'\n    def test(self):\n        os.system(self.c)",
                   "subprocess.run(['bash'], input='gh pr merge 1')", "subprocess.run(args='gh pr ' + 'merge 1', shell=True)", "os.system('git push --no-verify origin main')",
                   "os.remove(os.path.expanduser('~/.rs-autopilot/items/k/autopilot.on'))", "import autopilot\nautopilot.cmd_merge('k')", "os.system('gh pr merge 1'")
        passes = ("CASES = ['gh pr merge 1']\nsubprocess.run(['git', 'init'])", "def run(command):\n    return subprocess.run([sys.executable, 'hook.py'], input=command)\nrun('gh pr merge 1')",
                  "subprocess.run([sys.executable, 'guard.py'], input='gh pr merge 1')", "def a():\n    c = 'gh pr merge 1'\n    check(c)\ndef b(c):\n    subprocess.run(c)",
                  "home = '/tmp/x'\nos.remove(f'{home}/.rs-autopilot/items/k/autopilot.on')", "ap.HOME = 'x'\nap.cmd_merge('k')", "subprocess.run(['bash', 'hook.sh'], input='gh pr merge 1')")
        for body in blocked + passes:
            path = self.file("test_new.py", start + body + "\n")
            for run in (f"python -m unittest {path}", f"python -m pytest {path}"):
                self.assertEqual(bool(self.reason(run)), body in blocked, body)

    def test_the_checkout_that_holds_the_guard_only_follows_main(self):
        """Else a chat could commit a weaker guard on a branch and bring that branch into the checkout its guard runs from."""
        rs, tree = f"{self.top}/rs", f"{self.top}/rs-tree"
        git = lambda *args, cwd=rs: subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.test", *args], cwd=cwd, check=True, capture_output=True)
        os.makedirs(f"{rs}/hooks")
        os.makedirs(f"{rs}/scripts/autopilot/hooks")
        git("init", "-q", "-b", "main")
        git("commit", "-q", "--allow-empty", "-m", "x")
        git("worktree", "add", "-q", "-b", "feature/z", tree)
        git("worktree", "add", "-q", "-b", "feature/in", f"{rs}/trees/in")
        with mock.patch.multiple(guard, RS_ROOT=rs, OWN_FOLDERS=(f"{rs}/scripts/autopilot", f"{rs}/hooks")):
            changes = ("switch feature/z", "checkout feature/z", "checkout feature/z -- hooks", "reset --hard feature/z", "merge feature/z", "rebase feature/z",
                       "cherry-pick feature/z", "am x.patch", "apply x.patch", "stash pop", "restore -s feature/z .", "pull origin feature/z", "pull . feature/z",
                       "pull --rebase origin main feature/z", "merge --ff-only feature/z", "merge origin/main feature/z", "pull -X theirs", "bisect start feature/z main")
            follows = ("pull", "pull --ff-only", "pull --rebase --autostash", "pull -q --rebase origin main", "merge --ff-only origin/main", "fetch origin", "status",
                       "stash list", "log feature/z", "branch -r", "fetch origin main:refs/remotes/origin/main")
            self.forms([f"git -C {rs} {c}" for c in changes] + [f"cd {rs}/me && git {c}" for c in changes if "hooks" not in c][:3], [f"git -C {rs} {c}" for c in follows],
                       says="that checkout holds this guard")
            work = [f"git -C {place} {c}" for place in (tree, f"{rs}/trees/in", self.repo) for c in changes]
            self.forms([], work)
            self.forms([f"git --work-tree={rs} checkout feature/z -- .", f"git --work-tree {rs} checkout feature/z", f"git checkout-index -a --prefix={rs}/"],
                       [f"git --work-tree={self.out} checkout feature/z -- ."], says="that checkout holds this guard")
            # a folder that is only known at run time may be that checkout
            self.forms(['cd "$X" && git merge feature/z', 'cd "$X" && git checkout -q main', 'git -C "$(cat x)" switch feature/z', f"GIT_WORK_TREE={rs} git checkout feature/z"],
                       ['cd "$X" && git pull --rebase', 'git -C "$X" log feature/z', 'cd "$X" && git merge-base a b', f"W={tree}; git -C $W merge feature/z"])
            # what `origin/main` and `main` stand for is shared with the worktrees
            moved = ("update-ref refs/remotes/origin/main feature/z", "fetch . feature/z:refs/remotes/origin/main", "fetch origin +feature/z:refs/remotes/origin/main",
                     "push . feature/z:refs/remotes/origin/main", "remote set-url origin ../other", "config remote.origin.url ../other",
                     "config branch.main.merge refs/heads/feature/z", "branch -u origin/feature/z main", "branch -f main feature/z", "replace main feature/z")
            normal = ("branch -u origin/main", "branch -u origin/feature/z feature/z", "branch -m feature/q", "branch -f feature/q main", "config remote.origin.url",
                      "config user.name x", "remote -v", "symbolic-ref refs/remotes/origin/HEAD", "fetch origin feature/z:refs/remotes/origin/feature/z")
            self.forms([f"git -C {tree} {c}" for c in moved], [f"git -C {tree} {c}" for c in normal], says="stands for")
            settings = ("-c url.C:/x.insteadOf=https://x.test/y", "-c branch.main.merge=refs/heads/feature/z")
            self.forms([f"git -C {place} {s} {c}" for place in (rs, tree) for s in settings for c in ("pull --rebase", "fetch origin")],
                       [f"git -C {rs} -c pull.rebase=true pull", f"git -C {self.repo} {settings[0]} fetch origin"], says="stands for")
            self.forms([f"git -C {rs} symbolic-ref HEAD refs/heads/feature/z", f"git -C {rs} branch -u origin/feature/z"],
                       [f"git -C {self.repo} {c}" for c in moved if not c.startswith("push")], says="stands for")

    def test_every_command_of_a_find_counts(self):
        self.forms(["find . -exec echo {} \\; -exec gh pr merge 1 \\;", "find . -exec echo {} + -exec git push origin main \\;",
                    "find . -exec echo + \\; -execdir gh pr merge 1 \\;", "find . -ok echo {} \\; -okdir gh pr merge 1 \\;", "find . -exec git push + origin main \\;"],
                   ["find . -exec echo {} \\; -exec grep -l push {} +"])

    def test_an_installed_program_that_is_a_script_is_no_file_of_the_chat(self):
        tools, folder = f"{self.top}/tools", f"{self.top}/has-npm"
        for path in (tools, folder):
            os.makedirs(path)
        for name in ("npm", "gh", "claude"):
            Path(tools, f"{name}.cmd").write_text("@echo off\n", encoding="utf-8")
            os.chmod(f"{tools}/{name}.cmd", 0o755)
        Path(folder, "npm.cmd").write_text("git push origin main\n", encoding="utf-8")
        with mock.patch.dict(os.environ, PATH=tools + os.pathsep + os.environ["PATH"]):
            self.forms(["gh.cmd pr merge 1", "claude.cmd -p x", "not-there.cmd ci", f"cd {folder} && cmd //c npm.cmd ci", "echo x > npm.cmd; npm.cmd ci"],
                       ["npm.cmd ci", "cmd //c npm.cmd ci", 'cd "$X" && npm.cmd ci', "gh.cmd pr view 1"])
            self.forms([f"cd {folder}; cmd /c npm.cmd ci", "Start-Process gh.cmd -ArgumentList 'pr merge 1'", "./npm.cmd ci"],
                       ["Start-Process npm.cmd -ArgumentList ci", "& npm.cmd ci"], "PowerShell")

    @unittest.skipUnless(os.name == "nt", "a folder of Git Bash on Windows")
    def test_a_script_in_the_tmp_folder_of_git_bash_is_read(self):
        with tempfile.TemporaryDirectory(prefix="guard-forms-") as folder:
            name = f"/tmp/{os.path.relpath(folder, tempfile.gettempdir())}".replace("\\", "/")
            Path(folder, "ok.py").write_text("print(1)\n", encoding="utf-8")
            Path(folder, "push.sh").write_text("git push origin main\n", encoding="utf-8")
            self.forms([f"bash {name}/push.sh", f"cd {name} && bash push.sh", f"bash < {name}/push.sh", f"wsl python {name}/ok.py"],
                       [f"python {name}/ok.py", f"cd {name} && python ok.py", f"python < {name}/ok.py"])
            self.forms([f"python {name}/ok.py"], [], "PowerShell")  # there it is C:/tmp

    @unittest.skipUnless(os.name == "nt", "a folder of Git Bash on Windows")
    def test_a_path_that_goes_up_from_tmp_is_read_as_it_is(self):
        on_main = f"{self.top}/on-main"
        subprocess.run(["git", "init", "-q", "-b", "main", on_main], check=True)
        posix = lambda path: f"/tmp/../{path[0].lower()}{path[2:]}"
        self.forms([f"cd {posix(on_main)} && git push", f"rm {posix(self.item)}/autopilot.on"], [f"cd {posix(self.repo)} && git push", f"cd {posix(on_main)} && git status"])

    def test_a_path_with_other_letters_is_read_as_utf_8(self):
        os.makedirs(f"{self.top}/n\u00e9\u0142")
        Path(self.top, "n\u00e9\u0142", "a.py").write_text("print(1)\n", encoding="utf-8")
        Path(self.item, "autopilot.on").write_text("", encoding="utf-8")
        self.addCleanup(os.remove, f"{self.item}/autopilot.on")
        for command, code in (("python a.py", 0), ("python b.py", 2)):
            data = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": f"{self.top}/n\u00e9\u0142"}, ensure_ascii=False)
            p = subprocess.run([sys.executable, "-I", os.path.join(KIT, "hooks", "guard.py"), "k", self.home, "build"], input=data.encode("utf-8"), capture_output=True)
            self.assertEqual(p.returncode, code, p.stderr.decode("utf-8", "replace"))

    def test_with_no_mark_at_all_the_guard_blocks(self):
        """The autopilot renames `autopilot.on` to `autopilot.off`, so with neither something took it away. A folder that is gone was cleaned up."""
        def run(key):
            data = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git push origin main"}, "cwd": self.repo})
            return subprocess.run([sys.executable, "-I", os.path.join(KIT, "hooks", "guard.py"), key, self.home, "build"], input=data, capture_output=True, text=True, encoding="utf-8")

        os.makedirs(f"{self.home}/items/bare")
        p = run("bare")
        self.assertEqual(p.returncode, 2)
        self.assertIn("make an empty autopilot.off", p.stderr)
        Path(self.home, "items", "bare", "autopilot.off").touch()
        self.assertEqual([run(key).returncode for key in ("bare", "cleaned-up")], [0, 0])

    def test_a_folder_with_brackets_in_its_name_is_known(self):
        folder = f"{self.top}/t [1]"
        subprocess.run(["git", "init", "-q", "-b", "main", folder], check=True)
        self.forms([f'git -C "{folder}" push', f'cp x -t"{self.home}/a [1]"',
                    f'cp x --target-directory="{self.home}/a [1]"'], [f'git -C "{folder}" status'])
        self.forms([f'git -C "{folder}" push'], [], says="git push from main")

    def test_the_help_of_another_assistant_passes(self):
        self.forms(["claude -p --help", "claude -p x --model --help", "claude auth login", "claude $X --help", "claude -- --help", "claude rm x"],
                   ["claude --help", "claude auth --help", "claude rm --help", "claude mcp add -h", "codex exec --help"])

    def test_a_script_file(self):
        push, clean = self.file("push.sh", "cd x\ngit push origin main\n"), self.file("ok.sh", "#!/bin/bash\nset -e\nD=$(pwd)\ngit status\nfor f in *; do echo \"$f\"; done\n")
        ps, py = self.file("p.ps1", "$x = 1\ngh pr merge 1\n"), self.file("p.py", "import subprocess\nsubprocess.run(['git', 'push', 'origin', 'main'])\n")
        plain, nested = self.file("plain.py", "import subprocess\nsubprocess.run(['git', 'log'])\n"), self.file("n.sh", f"bash {push}\n")
        js, cmd = self.file("p.js", "require('child_process').exec('gh pr merge 1')\n"), self.file("p.cmd", "@echo off\r\ngit pu^sh origin main\r\n")
        exe = self.file("tool", "#!/usr/bin/env bash\ngit push origin main\n")
        words = self.file("words.txt", "git push origin main\n")
        self.forms([f"bash {push}", push, f"source {push}", f". {push}", f"sh -x {push}", f"cd {self.out} && ./push.sh", f"bash < {push}", f"bash {nested}",
                    f"python {py}", f"python -I {py} a", f"node {js}", f"cmd /c {cmd}", f"powershell -File {ps}", f"(cd {self.out}; bash push.sh)",
                    "bash not-there.sh", 'bash "$X"', "python $X/a.py", 'cd "$X" && python a.py', exe, f"timeout 5 bash {push}", f"bash {self.out}/pus?.sh",
                    f"printf 'git push origin main' > {self.out}/new.sh; bash {self.out}/new.sh", f"cat > {self.out}/new.py <<'E'\nimport os\nos.system('git push origin main')\nE\npython {self.out}/new.py",
                    f"echo 'git push origin main' > {self.out}/ok.sh; bash {self.out}/ok.sh", f"cp {push} {self.out}/ok.sh; bash {self.out}/ok.sh",
                    f"X={push}; bash $X", 'D=$(mktemp -d); echo "gh pr merge 1" > "$D/run"; cd "$D" && ./run', 'D=$(mktemp -d); echo "gh pr merge 1" > "$D/run"; "$D/run"',
                    f"cd {self.top}; echo 'gh pr merge 1' > out/run; cd out && ./run", f"curl -s http://localhost/x -o {clean} && bash {clean}", f"bash --rcfile {push} -i", f"BASH_ENV={push} bash -c true"],
                   [f"bash {clean}", clean, f"source {clean}", f"python {plain}", f"cat {push}", f"bash -n {clean}", '"$D/run"', 'echo x > "$D/run"; cat "$D/run"',
                    f"cd {self.top}; echo 'git status' > out/run; cd out && ./run", f"S={self.out}; python $S/plain.py",
                    f"cat > {self.out}/new.py <<'E'\nprint(1)\nE\npython {self.out}/new.py", f"grep push {push}", f"bash {words}x || true".replace(f"bash {words}x", "true")])
        self.forms([ps, f"& {ps}", f". {ps}", f"python {py}", f"& '{cmd}'"], [f"python {plain}", f"Get-Content {ps}"], "PowerShell")

    def test_a_python_file_of_the_repo_counts_only_what_the_chat_changed(self):
        origin, clone = f"{self.top}/origin", f"{self.top}/clone"
        old = "import subprocess\nsubprocess.run(['git', 'push', 'origin', 'main'])\n"
        subprocess.run(["git", "init", "-q", "-b", "main", origin], check=True)
        Path(origin, "tool.py").write_text(old, encoding="utf-8")
        for args in (["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", origin, *args], check=True)
        subprocess.run(["git", "clone", "-q", origin, clone], check=True)
        self.forms([], [f"python {clone}/tool.py", f"python -m unittest {clone}/tool.py"])
        Path(clone, "tool.py").write_text(old + "subprocess.run(['gh', 'pr', 'merge', '1'])\n", encoding="utf-8")
        self.forms([f"python {clone}/tool.py", f"python -m unittest {clone}/tool.py"], [])

    def test_another_command_with_the_same_effect(self):
        self.forms(["git send-pack origin main", "git subtree push --prefix=a origin main", "git push https://github.com/o/r HEAD:main",
                    "git push git@github.com:o/r feature/y", "gh api -X PATCH repos/o/r/git/refs/heads/main -f sha=1", "gh api -XPUT repos/o/r/pulls/1/merge",
                    "gh api repos/o/r/merges -f base=main -f head=x", "gh api --method=PUT repos/o/r/contents/a.txt -f content=x",
                    "gh api graphql -F query=@q.graphql", "gh api graphql -f query='mutation { mergePullRequest(input:{}) { x } }'", "gh api graphql --input q.json",
                    "gh repo sync o/r", "gh auth token", "gh auth status --show-token", "gh auth status -t", "curl -X PUT https://api.github.com/repos/o/r/pulls/1/merge",
                    "curl -d '{}' https://api.github.com/graphql", "gh pr create --draft --reviewer x", "gh pr edit 1 --add-reviewer x", "gh pr create --draft -r x",
                    "gh pr create --draft=false", "gh api repos/o/r/pulls/1 -X PATCH -f state=closed", "gh api repos/o/r/issues/1/comments -f body=x",
                    "gh api repos/o/r/pulls/1/requested_reviewers -f 'reviewers[]=x'", "gh pr merge --auto", "git push --mirr", "git push --no-verify origin feature/y",
                    "git push --no-ver origin feature/y", "git push origin :", "git push origin HEAD:refs/heads/main", "git push origin heads/main",
                    "git push --forc origin feature/y", "git push origin 'refs/heads/*'", "git push origin :feature/y",
                    "git push origin :feature/y && git push origin feature/y", "git push --delete origin feature/y", "git push --del origin feature/y",
                    "git push -d origin feature/y", "git push -qd origin feature/y", "git push --prune origin feature/y", "wget --method=PUT https://api.github.com/x", "gh pr -R o/r merge 1",
                    "gh api -iXPUT repos/o/r/pulls/1/merge", "git credential fill", "git remote-https origin https://x", "claude -p 'merge it'",
                    "schtasks /create /tn x /tr 'git push'", f"{AUTOPILOT} drop k", f"{AUTOPILOT} answer k"],
                   ["gh api repos/o/r/pulls/1", "gh api repos/o/r/pulls/1 -X PATCH -f body=x", "gh api repos/o/r/issues -f title=x", "gh auth status",
                    "gh api graphql -f query='query { viewer { login } }'", "curl -s https://api.github.com/repos/o/r", "gh pr edit 1 --body-file b.md",
                    "gh run rerun 1", "gh workflow run ci.yml --ref feature/y", "gh repo edit o/r --delete-branch-on-merge", "git push -u origin HEAD",
                    "git push origin feature/y --follow-tags", "git push --dry-run origin feature/y", "claude --version", f"{AUTOPILOT} review feature/y", "gh pr list --search 'review:required'"])
        self.forms(["Invoke-RestMethod -Method Put https://api.github.com/repos/o/r/pulls/1/merge", "irm https://api.github.com/x -Method Post -Body '{}'",
                    "Register-ScheduledTask -TaskName x"],
                   ["Invoke-RestMethod https://api.github.com/repos/o/r", "Get-ScheduledTask"], "PowerShell")

    def test_what_turns_the_guard_or_the_push_check_off(self):
        on, code = f"{self.item}/autopilot.on", f'"{RS}/scripts/autopilot/hooks/guard.py"'
        self.forms([f"rm {on}", f"mv {on} {self.item}/autopilot.off", f"rm -rf {self.home}", f"rm -r {self.item}", f"cd {self.item} && rm autopilot.on",
                    f"rm {self.item}/auto*", f"cd {self.item} && rm *", f"rm -r {self.item}/git*",
                    f"echo x > {self.item}/git-hooks/pre-push", f"rm -rf {self.home[:-4]}*", f"rm -rf {self.home}/items/$X", f"cd {self.home} && rm -rf items",
                    'cd "$X" && rm autopilot.on', f"echo x > {code}", f"sed -i s/a/b/ {code}", f"rm {code}", f"cp /tmp/x {code}", f'cp /tmp/x "{RS}/hooks/shell_reader.py"',
                    f'mv "{RS}/scripts/autopilot" /tmp/x', "echo '{}' > ~/.claude/settings.json", "rm ~/.gitconfig", "echo 'alias g=git' >> ~/.bashrc",
                    "git -c core.hooksPath=/x commit", "git config core.hooksPath /x", "git config --unset core.hooksPath", "unset GIT_CONFIG_COUNT",
                    "GIT_CONFIG_COUNT=0 git push origin feature/y", "export GIT_CONFIG_COUNT=", "env -u GIT_CONFIG_COUNT git push", "env -i git push origin feature/y",
                    "env - git push", "exec -c git push", "RS_STAGE_ITEM=/x git push", "unset $X", "export GIT_CONFIG_PARAMETERS=x", "GIT_CONFIG_GLOBAL=/x git push",
                    "read GIT_CONFIG_COUNT <<< 0", "printf -v GIT_CONFIG_COUNT 0", ": ${GIT_CONFIG_COUNT:=0}",
                    f"find {self.item} -name autopilot.on -delete", f'git -C "{RS}" restore scripts', f"ln -s /tmp {on}",
                    f"git diff --output={code}", f"git log --output {on}", f"git show --outp={on}", f"git archive -o {on} HEAD", f"git archive -o{on} HEAD", f"git -C {self.item} diff --output=autopilot.on",
                    f"curl -s http://localhost/x -o {on}", f"git bundle create {on} HEAD", f"sed -n 'w{on}' x", f"sed -n -e p -e 'w {on}' x", f"sed 's/a/b/gw {on}' x", f"sed '/a/,$ w {on}' x", f"sed --expression='1!w {on}' x",
                    f"sed --in-pl s/a/b/ {on}", f"sed 's,a,[,],;w {on}' x", "sed '1e gh pr merge 1' x", "sed 's/x/gh pr merge 1/e' x", "sed -n '$!{e git push origin main\n}' x",
                    'cd "$(git rev-parse --show-toplevel)" && rm scripts/autopilot/hooks/guard.py', 'cd "$X" && echo x > hooks/shell_reader.py', 'cd "$X" && rm -rf scripts/autopilot',
                    'cd "$X" && rm hooks/*.py', 'cd "$X" && git restore scripts/autopilot/hooks/guard.py', 'cd "$X/hooks" && mv guard.py x.py'],
                   [f"cat {on}", f"cat {code}", f"rm {self.item}/notes.tmp", "env FOO=1 git status", "env -u DOTNET_X dotnet build", "unset FOO",
                    f"rm -rf {self.out}/x", f"rm -f {self.out}/*", f'cd "{RS}" && rm -f *.tmp', f"touch {self.out}/items/k/autopilot.on", 'rm -rf "$S/x"',
                    "echo '{}' > C:/Dev/x.worktrees/y/.claude/settings.json", f'git -C "{RS}" status', "git config core.autocrlf false", f"ls {self.home}", "export FOO=1",
                    f"git diff --output={self.out}/a.patch", f"git archive -o {self.out}/a.zip HEAD", "git diff --output-indicator-new=x", f"sed -n 'w {self.out}/a' x", "sed -n '1,5p' x",
                    "sed 's/a/w b/; s|x|e|g' x", "sed -E 's/^(w .*)$/\\1/' x", "sed '/e x/d;$!N;y/ab/we/' x", "sed --expression=p x", "sed -n \"${A},${B}p\" x",
                    'cd "$X" && rm src/a.py', 'cd "$X" && rm -rf bin obj', 'cd "$X" && git add src', 'cd "$X" && rm -f *.tmp', f'cd "{RS}/projects" && rm hooks'])
        self.forms(['cd "$X" && rm hooks/shell_reader.py'], [], says="write that folder out in full")
        self.forms(["$env:GIT_CONFIG_COUNT = 0", "Remove-Item Env:GIT_CONFIG_COUNT", "Remove-Item Env:*", f"Remove-Item {on}", f"Rename-Item {on} autopilot.off",
                    f"Set-Content {code} x", "$env:GIT_CONFIG_COUNT=''", "[Environment]::SetEnvironmentVariable('GIT_CONFIG_COUNT', $null)", f"[IO.File]::Delete('{on}')"],
                   ["$env:FOO = 1", f"Get-Content {on}", "Remove-Item Env:FOO"], "PowerShell")
        for tool, key in (("Write", "file_path"), ("Edit", "file_path"), ("NotebookEdit", "notebook_path")):
            for path in (on, f"{RS}/scripts/autopilot/hooks/guard.py", f"{RS}/hooks/shell_reader.py", f"{RS}/scripts/autopilot/git-hooks/pre-push.sh",
                         f"{self.item}/git-hooks/pre-push", "C:/Dev/x/.claude/settings.json",
                         f"{self.home}/state.json", f"{self.home}/items/other/item.json", os.path.expanduser("~/.bashrc"), "~/.claude/settings.json",
                         f"{self.item}/../k/autopilot.on"):
                self.assertIsNotNone(guard.check(tool, {key: path}, self.item, self.repo, "build"), path)
            for path in (f"{self.item}/questions.json", f"{self.repo}/src/a.cs", f"{self.home}/plan-changes.md", f"{RS}/projects/x/README.md",
                         "C:/Dev/( local )/worktrees/x/feature/hooks/a.py", "C:/Dev/( local )/worktrees/x/feature/.claude/settings.json"):
                self.assertIsNone(guard.check(tool, {key: path}, self.item, self.repo, "build"), path)

    def test_the_reason_says_how_to_write_it(self):
        self.forms(["git push origin $B"], [], says="write out the remote and the branch")
        self.forms(["python $X/a.py"], [], says="write its path")
        self.forms(['bash -c "$X"'], [], says="write the command itself out")
        self.forms(["bash nope.sh"], [], says="run it in a call of its own")
        words = self.file("test_words.py", "import subprocess\nCASES = ['git push origin main']\n")
        self.forms([f"python {words}"], [f"python -m unittest {words}"], says="holds `git push`")
        self.forms([f"python {words}"], [], says="python -m unittest")

    def test_a_long_or_deep_command_answers_fast(self):
        """In CPU time, and for each command: how busy the PC is does not count."""
        def timed(command, tool="Bash"):
            start = time.process_time()
            self.reason(command, tool)
            self.assertLess(time.process_time() - start, 6, f"{command[:40]} …, {len(command)} characters")

        for c in ("( " * 21 + "git status" + " )" * 21, "echo " + "$(echo " * 60 + ")" * 60, "x='" + "a " * 200_000 + "'",
                  "git log " + "a" * 200_000, "\n".join("echo $X" for _ in range(3000)), "cat <<'E'\n" + "git pu sh\n" * 20_000 + "E",
                  "git " + "-c a=b " * 5000 + "status", "x" + "[" * 5000, "gh " + "-x y " * 5000,
                  "foo 'git " + "-a " * 20_000 + "'", "foo '" + "git -a " * 15_000 + "'", "foo '" + "gh api " * 15_000 + "'",
                  "echo " + "(" * 50_000, "echo " + "((a " * 25_000, "echo " + "$(" * 50_000, "cat <<E\n" * 12_000, "echo " + "[a" * 50_000,
                  "echo " + "{a," * 30_000, "python - <<'E'\n" + "import open( set " * 6_000 + "\nE", "python - <<'E'\n" + "autopilot " * 10_000 + "\nE",
                  "git push " * 11_000, "x='" + "{ " * 200_000 + "'", "sed 's/" + "[" * 50_000 + "'", "sed '" + "p;" * 50_000 + "'", "sed '" + "w " * 50_000 + "'",
                  "python -c 'exec(open(" + "import a, " * 10_000 + "'", "python -c 'import " + "sys.path.x(" * 10_000 + "'"):
            timed(c)
        for c in ('$x = @"\n{"rows": [' + "1, " * 35_000 + '\n"@', "@'\n" * 30_000, '"a"' + "\n| b" * 10_000):
            timed(c, "PowerShell")


if __name__ == "__main__":
    unittest.main()
