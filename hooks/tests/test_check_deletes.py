"""The delete check (hooks/check-deletes.py). Each command here is only text that the check reads: no test runs one, in a shell or
any other way. The project and the user folder are empty folders in the temp folder. The word that deletes carries the mark of
own_home.py, which `problem` takes off for the check."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from git_fixture import load
from own_home import unmarked

HOOKS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_deletes", HOOKS / "check-deletes.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


class DeletesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "home"
        self.project = self.home / "work" / "shop"
        for folder in (self.project / ".git", self.project / "build", self.home / "Documents", self.home / "work" / "other" / ".git"):
            folder.mkdir(parents=True)
        tree = self.home / "work" / "trees" / "fix"  # a worktree of the project
        (self.project / ".git" / "worktrees" / "fix").mkdir(parents=True)
        (self.project / ".git" / "worktrees" / "fix" / "commondir").write_text("../..\n", encoding="utf-8")
        tree.mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {self.project / '.git' / 'worktrees' / 'fix'}\n", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def problem(self, command, powershell=False, folder=None):
        folder = str(folder or self.project)
        return check.problem(unmarked(command).replace("{home}", self.home.as_posix()), powershell, folder, folder)

    def test_allows_a_delete_in_the_project(self):
        for command in ("DELETE-rm -rf build", "DELETE-rm -rf ./build/*", "DELETE-rm build/a.txt build/b.txt", "DELETE-rmdir build",
                        "cd build && DELETE-rm a.txt", "find . -name '*.pyc' -DELETE-delete", "find build -DELETE-delete",
                        "git DELETE-clean -fdx", "DELETE-rm *.log", "DELETE-rm -rf {home}/work/shop/build",
                        "DELETE-rm -rf {home}/work/trees/fix/build", "D=build; DELETE-rm -rf \"$D\"",
                        "cd nosuch; DELETE-rm -rf {home}/work/shop/build", "robocopy build build/b //DELETE-MIR",
                        "npx DELETE-rimraf build", "mytool 'git push ./x' && DELETE-rm -rf build"):
            with self.subTest(command):
                self.assertIsNone(self.problem(command))

    def test_allows_a_del_statement_of_python(self):
        for command in ("python -c 'x = [1, 2]; DELETE-del x[0]'", "python3 -c 'import os; DELETE-del os.environ[\"A\"]'",
                        "python -I -c 'a = 1\nif a: DELETE-del a'", "python - <<'EOF'\nd = {1: 2}; DELETE-del d[1]\nEOF"):
            with self.subTest(command):
                self.assertIsNone(self.problem(command))

    def test_blocks_a_del_that_is_no_python_statement_or_holds_a_delete(self):
        for command in ("python -c 'import os; os.system(\"DELETE-del x\")'", "python -c 'exec(\"a = 1; DELETE-del a\")'",
                        "python -c 'import shutil; d = {}; DELETE-del d[shutil.DELETE-rmtree(\"x\")]'", "python -c 'for x; DELETE-del x'",
                        "node -e 'a = 1; DELETE-del([\"x\"])'"):
            with self.subTest(command):
                self.assertIn("a script in the command deletes files", self.problem(command))

    def test_allows_a_shell_that_only_checks_a_script(self):
        (self.project / "clean.sh").write_text(unmarked("DELETE-rm -rf ../../Documents\n"), encoding="utf-8")
        for command in ("bash -n clean.sh", "sh -n clean.sh", "bash -xn clean.sh", "bash -n -- clean.sh", 'bash -n "$f"',
                        "find . -name '*.sh' -exec bash -n {} \\;", "ls *.sh | xargs -n1 bash -n",
                        "ls *.sh | xargs -0 -n 1 -P 4 bash -n", "ls *.sh | xargs -n2 -n1 --max-procs=2 bash -n"):
            with self.subTest(command):
                self.assertIsNone(self.problem(command))
        for command in ("bash clean.sh", "bash -n +n clean.sh", "bash -n +o noexec clean.sh", "bash -in clean.sh",
                        "bash --rcfile -n clean.sh", "bash clean.sh -n", "bash -n $f clean.sh", "echo '+n clean.sh' | xargs bash -n",
                        "ls *.sh | xargs -n 2 bash -n", "echo '+n clean.sh' | xargs -n1 -n2 bash -n",
                        'set -- +n clean.sh; bash -n "$@"', 'a=(+n clean.sh); bash -n "${a[@]}"',
                        "echo '+n clean.sh' | xargs -n1 -L1 bash -n"):
            with self.subTest(command):
                self.assertIsNotNone(self.problem(command))

    def test_allows_a_delete_in_the_project_with_powershell(self):
        for command in ("DELETE-Remove-Item -Recurse -Force build", "DELETE-Remove-Item -Path build -ErrorAction Stop",
                        "DELETE-del build/a.txt, build/b.txt"):
            with self.subTest(command):
                self.assertIsNone(self.problem(command, True))

    def test_blocks_a_folder_that_holds_a_worktree_or_repo(self):
        for name in (".claude/worktrees/fix", "build/lib/other", "a[1]/repo"):
            (self.project / name).mkdir(parents=True)
            (self.project / name / ".git").write_text("gitdir: x\n", encoding="utf-8")
        for command in ("DELETE-rm -rf .claude", "DELETE-rm -rf .claude/worktrees", "DELETE-rm -rf .claude/*",
                        "DELETE-rm -rf .claude/*/f*", "DELETE-rm -rf build", "DELETE-rm -rf b*", "DELETE-rm -rf .claude/**",
                        "find build -DELETE-delete", "find 'a[1]' -DELETE-delete"):
            with self.subTest(command):
                self.assertIn("git repo or worktree", self.problem(command))
        for command in ("DELETE-rm -rf build/*.log", "DELETE-rm -rf .claude/*/other", "DELETE-rm -rf build/lib/x",
                        "find . -name '*.pyc' -DELETE-delete"):
            with self.subTest(command):
                self.assertIsNone(self.problem(command))

    def test_blocks_a_search_that_finds_what_git_keeps(self):
        for name in ("refs/heads/main", "objects/pack/a.pack"):
            path = self.project / ".git" / name
            path.parent.mkdir(parents=True)
            path.write_text("x", encoding="utf-8")
        for command in ("find . -name main -DELETE-delete", "find . -name '*.pack' -DELETE-delete",
                        "find . -iname 'MAIN' -DELETE-delete", "cd build; find .. -name main -DELETE-delete"):
            with self.subTest(command):
                self.assertIn("git repo or worktree", self.problem(command))
        self.assertIsNone(self.problem("find build -name main -DELETE-delete"))

    def test_blocks_a_relative_delete_when_the_folder_of_the_shell_is_not_known(self):
        folder = str(self.project)
        self.assertIsNotNone(check.problem(unmarked("DELETE-rm -rf build"), False, None, folder))
        self.assertIsNone(check.problem(unmarked(f"DELETE-rm -rf {self.project.as_posix()}/build"), False, None, folder))

    def test_allows_what_only_names_a_delete(self):
        for command in ("echo 'DELETE-rm -rf /'", "git commit -m 'Block DELETE-rm -rf $HOME'", "git rm old.txt",
                        "grep -r 'DELETE-rm -rf' .", "dotnet format", "git clean -nd", "docker rm web"):
            with self.subTest(command):
                self.assertIsNone(self.problem(command))

    def test_blocks_a_delete_outside_the_project(self):
        for command in ("DELETE-rm -rf $HOME", "DELETE-rm -rf ~", "DELETE-rm -rf ~/Documents", "DELETE-rm -rf \"$HOME\"/*",
                        "DELETE-rm -rf /", "DELETE-rm -rf /*", "DELETE-rm -rf ..", "DELETE-rm -rf ../other/build",
                        "cd ~ && DELETE-rm -rf Documents", "DELETE-rm -rf build ~/Documents", "find ~ -name x -DELETE-delete",
                        "sudo DELETE-rm -rf {home}/Documents", "bash -c 'DELETE-rm -rf ~/Documents'",
                        "echo \"$(DELETE-rm -rf ~/Documents)\"", "cat <<EOF\n$(echo \")\"; DELETE-rm -rf ~/Documents)\nEOF",
                        "git -C ../other DELETE-clean -fd", "rsync -a --DELETE-delete build/ ~/Documents/",
                        "git -C ../other --config-env a.b=HOME DELETE-clean -fd",
                        "git --config-env a.b=HOME -C ../other DELETE-clean -fd",
                        "git -C ../other DELETE-clean -d --forc", "git -C ../other -c clean.requireForce=false DELETE-clean -d",
                        "DELETE-rm -r -- {home}/Documents --help",
                        "robocopy build {home}/Documents //DELETE-MIR", "npx DELETE-rimraf ~/Documents",
                        "npx --yes DELETE-rimraf ~/Documents", "npx DELETE-rimraf@6 ~/Documents", "eval 'DELETE-rm -rf ~/Documents'",
                        "true || DELETE-rm -rf ~/Documents", "bash <<'EOF'\nDELETE-rm -rf ~/Documents\nEOF"):
            with self.subTest(command):
                self.assertIsNotNone(self.problem(command))

    def test_blocks_a_delete_outside_the_project_with_powershell(self):
        for command in ("DELETE-Remove-Item -Recurse -Force $HOME", "DELETE-Remove-Item -Recurse ~", "DELETE-ri -r {home}/Documents",
                        "DELETE-del build,{home}/Documents", "cmd /c \"DELETE-rd /s /q {home}/Documents\"",
                        "[IO.Directory]::DELETE-Delete('{home}/Documents', $true)", "Get-ChildItem ~ | DELETE-Remove-Item -Recurse",
                        "robocopy build {home}/Documents /DELETE-MIR", "DELETE-Format-Volume -DriveLetter D",
                        "DELETE-Clear-RecycleBin -Force", "vssadmin DELETE-delete shadows /all"):
            with self.subTest(command):
                self.assertIsNotNone(self.problem(command, True))

    def test_blocks_a_delete_it_cannot_read(self):
        for command in ("DELETE-rm -rf \"$TARGET_THAT_IS_NOT_SET\"", "DELETE-rm -rf \"$TARGET_THAT_IS_NOT_SET\"/build",
                        "DELETE-rm -rf $(cat list)", "cat list | xargs DELETE-rm -rf",
                        "cd \"$SOMEWHERE_NOT_SET\" && DELETE-rm -rf build", "cd nosuch; DELETE-rm -rf ../build",
                        "cd nosuch; cd ..; DELETE-rm -rf build", "cd nosuch; cd ..; git DELETE-clean -fd",
                        "DELETE-rm -rf {build,../other}", "DELETE-rm -rf */../../other", "find -L . -name x -DELETE-delete",
                        "for f in $(ls); do DELETE-rm \"$f\"; done", "find .claude/* -DELETE-delete",
                        "find buil* -name main -DELETE-delete", "python -c \"import shutil; shutil.DELETE-rmtree('x')\"",
                        "node -e \"require('fs').DELETE-rmSync('x')\"", "python -c \"import os; os.system('DELETE-rm -rf x')\"",
                        "bash -c \"$TEXT_NOT_SET\"", "find . -name zzz , -DELETE-delete",
                        "find . -name zzz -DELETE-delete -o -DELETE-delete", "find -files0-from list -name zzz -DELETE-delete"):
            with self.subTest(command):
                self.assertIsNotNone(self.problem(command))

    def test_allows_a_lookup_of_a_delete_but_not_a_run_of_what_it_says(self):
        for command in ("command -v DELETE-rm", "command -V DELETE-rm >/dev/null 2>&1 || echo no", "if command -v DELETE-shred; then ls; fi",
                        "command -v DELETE-rm && command -v DELETE-rmdir"):
            with self.subTest(command):
                self.assertIsNone(self.problem(command))
        for command in ('"$(command -v DELETE-rm)" -rf ~/Documents', 'K=$(command -v DELETE-rm); "$K" -rf ~/Documents',
                        "command -v DELETE-rm | xargs -I{} {} -rf ~/Documents", "command -v DELETE-rm > x; bash x", "command -p DELETE-rm -rf ~/Documents",
                        "command DELETE-rm -rf ~/Documents", "command -v ls && DELETE-rm -rf ~/Documents", "bash -c 'command -v DELETE-rm' | sh"):
            with self.subTest(command):
                self.assertIsNotNone(self.problem(command))

    def test_blocks_a_delete_that_another_program_starts(self):
        for command in ("env -S 'DELETE-rm -rf ~/Documents'", "env -S'DELETE-rm x'", "env --split-string='FOO=1 DELETE-rm x'",
                        "sudo env -iS 'DELETE-rm x'", "fd x ~/Documents -X DELETE-rm", "fd -x DELETE-rm -rf", "fd --exec=DELETE-rm x",
                        "fdfind -HX DELETE-rm", "fd -xDELETE-rm x", "watch DELETE-rm x", "watch -n1 'ls; DELETE-rm -rf ~/Documents'",
                        "su me -c 'DELETE-rm x'", "su -cDELETE-rm me", "taskset 1 /bin/DELETE-rm x", "strace -f DELETE-rm x",
                        "systemd-run --user DELETE-rm -rf build", "sudo watch git DELETE-clean -fdx", "watch find . -DELETE-delete",
                        "ls | xargs strace DELETE-rm"):
            with self.subTest(command):
                self.assertIn("starts a delete", self.problem(command) or "")
        for command in ("env -S 'python x.py'", "fd DELETE-rm", "fd -e DELETE-del", "watch ls", "su me", "taskset 1 make build",
                        "strace -o DELETE-del.log ls", "systemd-run --user make DELETE-clean", "watch git status", "env FOO=1 DELETE-rm -rf build"):
            with self.subTest(command):
                self.assertIsNone(self.problem(command))

    def test_blocks_the_repo_itself(self):
        for command in ("DELETE-rm -rf .git", "DELETE-rm -rf .", "DELETE-rm -rf *", "DELETE-rm -rf .*", "DELETE-rm -rf ../shop",
                        "DELETE-rm -rf ../trees/fix", "find . -DELETE-delete", "find . ! -name x -DELETE-delete",
                        "find . -name '*' -DELETE-delete", "DELETE-rm -rf .git/refs", "git DELETE-clean -ffdx"):
            with self.subTest(command):
                self.assertIsNotNone(self.problem(command))

    def test_blocks_every_delete_without_a_project(self):
        self.assertIn("no git repo", self.problem("DELETE-rm -rf Documents", folder=self.home))

    def test_blocks_when_the_user_folder_is_a_repo(self):
        (self.home / ".git").mkdir()
        self.assertIn("user folder", self.problem("DELETE-rm -rf Documents", folder=self.home))

    def test_blocks_in_a_backup_and_a_recovery_folder(self):
        for name in ("[ Backups ]", "Recovery-2020-01-01", "Backup"):
            with self.subTest(name):
                repo = self.home / name / "shop"
                (repo / ".git").mkdir(parents=True)
                self.assertIn("backup", self.problem("DELETE-rm -rf build", folder=repo))

    @unittest.skipIf(os.name == "nt", "a link needs admin rights on Windows")
    def test_blocks_through_a_link(self):
        (self.project / "link").symlink_to(self.home / "Documents")
        self.assertIsNotNone(self.problem("DELETE-rm -rf link/a"))
        (self.home / "Documents" / "sub").mkdir()
        (self.project / "deep").symlink_to(self.home / "Documents" / "sub")
        self.assertIsNotNone(self.problem("DELETE-rm -rf deep/../a"))  # the system follows the link before the `..`

    def test_the_message_leaves_a_throwaway_file_where_it_is(self):
        call = json.dumps({"tool_name": "Bash", "cwd": str(self.project),
                           "tool_input": {"command": unmarked("DELETE-rm -rf ../other")}})
        err = io.StringIO()
        with mock.patch.object(check.sys, "stdin", mock.Mock(buffer=io.BytesIO(call.encode()))), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            check.main()
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("Do not try it another way", err.getvalue())
        self.assertIn("A throwaway file of your own (a trial copy, a test picture, a log): leave it where it is, and do not "
                      "report it.", err.getvalue())
        self.assertIn("Anything else: say what you want to delete and why, and give the user the command to run.",
                      err.getvalue())

    def test_reads_a_shell_script_that_is_new(self):
        # The one delete that is written to a file: the check reads it, and it goes with the temp folder
        (self.project / "clean.sh").write_text(unmarked("DELETE-rm -rf ~/Documents\n"), encoding="utf-8")
        self.assertIsNotNone(self.problem("bash clean.sh"))

    def powershell_script(self, text):
        (self.project / "t.ps1").write_text(unmarked(text).replace("{home}", self.home.as_posix()), encoding="utf-8")
        return self.problem("pwsh -NoProfile -File t.ps1")

    def test_allows_a_powershell_key_named_source(self):
        for text in ("$a = @{ Id = $Id; Source = $Source }", "$a = @{ Source = 'winget' }",
                     "$a = [ordered]@{\n    Source = (Get-Date)\n}", "$a = @{ Source = [string]$x }",
                     "$a = @{ Source = if ($x) { 'a' } }"):
            with self.subTest(text):
                self.assertIsNone(self.powershell_script(text))

    def test_blocks_a_powershell_delete_as_the_value_of_source(self):
        outside = "DELETE-Remove-Item -Recurse {home}/Documents"
        for text in (f"$a = @{{ Source = {outside} }}", f"$a = @{{ Source =\n{outside} }}",
                     f"$a = @{{ Source = 'x' | {outside} }}", f"$a = @{{ Source = 'x' && {outside} }}",
                     f"$a = @{{ Source = $b = {outside} }}", f"$a = @{{ Source = Source = {outside} }}",
                     f"$a = @{{ Source = $({outside}) }}"):
            with self.subTest(text):
                self.assertIsNotNone(self.powershell_script(text))

    def test_reads_an_equals_sign_as_a_file_for_any_other_runner(self):
        (self.project / "t.cmd").write_text("source = 1\n", encoding="utf-8")
        for command, powershell in (("cmd /c t.cmd", False), ("source = 1", True)):  # not in a .ps1
            with self.subTest(command):
                self.assertIsNotNone(self.problem(command, powershell=powershell))
        # a dot-source, a program that runs a file `=`, and a script with a `source` of its own
        for text in (". = 1", "bash = 1", "function Source { & ('./' + $args[0] + '.ps1') }\nSource = 1",
                     "Set-Alias -Name source -Value bash\nsource = 1"):
            with self.subTest(text):
                self.assertIsNotNone(self.powershell_script(text))


class TempCommandTests(unittest.TestCase):
    """The form of the one delete that may go outside the project. The temp folders here are made-up names."""
    ROOTS = ("/made-up/tmp", "/made-up/shm")

    def paths(self, command):
        return check.temp_paths(unmarked(command).replace("{t}", self.ROOTS[0]).replace("{s}", self.ROOTS[1]), self.ROOTS)

    def test_reads_one_plain_rm(self):
        for command in ("DELETE-rm {t}/a", "DELETE-rm -rf {t}/a {s}/b.log", "DELETE-rm -r -f -v -d -R -- {t}/a",
                        "DELETE-rm  -f  {t}/x/y_1+2=3@4,5:6 "):
            with self.subTest(command):
                self.assertTrue(self.paths(command))

    def test_reads_no_other_command(self):
        for command in ("DELETE-rm {t}", "DELETE-rm {t}/", "DELETE-rm {t}/a/", "DELETE-rm {t}//a", "DELETE-rm {t}/a/.",
                        "DELETE-rm {t}/a/..", "DELETE-rm {t}/../a", "DELETE-rm '{t}/a'", "DELETE-rm \"{t}/a\"", "DELETE-rm {t}/*",
                        "DELETE-rm {t}/a?", "DELETE-rm {t}/{a,b}", "DELETE-rm {t}/$X", "DELETE-rm {t}/a\\ b", "DELETE-rm ~/a",
                        "DELETE-rm a", "DELETE-rm {t}/a b", "DELETE-rm -i {t}/a", "DELETE-rm --no-preserve-root {t}/a",
                        "DELETE-rm {t}/a; ls", "DELETE-rm {t}/a && ls", "DELETE-rm {t}/a | cat", "DELETE-rm {t}/a > {t}/log",
                        "DELETE-rm {t}/a &", "DELETE-rm {t}/a\n", "DELETE-rm {t}/a\nls", "DELETE-rm\t{t}/a",
                        "sudo DELETE-rm {t}/a", "cd x && DELETE-rm {t}/a", "bash -c 'DELETE-rm {t}/a'", "find {t}/a -DELETE-delete"):
            with self.subTest(command):
                self.assertEqual(self.paths(command), [])


@unittest.skipUnless(sys.platform.startswith("linux"), "the temp folders of the VM")
class TempDeletesTests(unittest.TestCase):
    """What the one delete outside the project may take. The temp folders are two folders of the test."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.tmp, self.shm, self.home = self.base / "tmp", self.base / "shm", self.base / "home"
        self.outside = self.base / "outside"
        self.roots = (str(self.tmp), str(self.shm))
        for folder in (self.tmp, self.shm, self.outside, self.home / ".rs-autopilot", self.base / "project" / ".git"):
            folder.mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "CLAUDE_PROJECT_DIR": str(self.base / "project")})
        env.start()
        self.addCleanup(env.stop)

    def why(self, *paths):
        return check.temp_refusal([str(p) for p in paths], self.roots)

    def folder(self, *names, root=None):
        folder = (root or self.tmp).joinpath(*names)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def git(self, folder, *args):
        done = subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.test", *args],
                              capture_output=True, text=True, check=True)
        return done.stdout

    def repo(self, folder, remote=None, pushed=True):
        """A repo with one commit. `remote`: the bare repo it was pushed to, when `pushed`."""
        folder.mkdir(parents=True, exist_ok=True)
        self.git(folder, "init", "-q", "-b", "main")
        (folder / "a.txt").write_text("a\n", encoding="utf-8")
        self.git(folder, "add", "-A")
        self.git(folder, "commit", "-q", "-m", "first")
        if remote:
            if not remote.exists():
                self.git(self.base, "init", "-q", "--bare", "-b", "main", str(remote))
            self.git(folder, "remote", "add", "origin", str(remote))
            if pushed:
                self.git(folder, "push", "-q", "origin", "main")
        return folder

    def test_allows_plain_files_in_both_temp_folders(self):
        self.folder("trial", "sub")
        (self.shm / "log").write_text("x", encoding="utf-8")
        self.assertIsNone(self.why(self.tmp / "trial", self.shm / "log", self.tmp / "not-there"))

    def test_keeps_the_folders_of_claude_the_system_and_programs(self):
        for name in (".X11-unix", "claude-1000", "cc-daemon", "systemd-private-1", "ssh-abc", "tmux-1000"):
            for root in (self.tmp, self.shm):
                with self.subTest(name, root=root.name):
                    self.assertIn("belongs to", self.why(self.folder(name, "x", root=root)))
                    self.assertIn("belongs to", self.why(root / name))

    def test_takes_a_features_folder_only_when_no_stage_works_it(self):
        state = self.home / ".rs-autopilot" / "state.json"
        feature = self.folder("rs-ap", "shop-login", "build")
        self.assertIn("all features", self.why(self.tmp / "rs-ap"))
        self.assertIn("cannot be checked", self.why(feature))  # no state
        for text in ("{", "[]", "{}"):
            state.write_text(text, encoding="utf-8")
            with self.subTest(text):
                self.assertIn("cannot be checked", self.why(feature))
        for stage in check.ACTIVE:
            state.write_text(json.dumps({"items": {"shop-login": {"stage": stage}}}), encoding="utf-8")
            with self.subTest(stage):
                self.assertIn("works now", self.why(feature))
                self.assertIn("works now", self.why(feature.parent))
        for items in ({"shop-login": {"stage": "pr"}, "other": {"stage": "build"}}, {}):
            state.write_text(json.dumps({"items": items}), encoding="utf-8")
            with self.subTest(items):
                self.assertIsNone(self.why(feature.parent))

    def test_only_the_autopilot_chat_takes_a_broken_copy_of_a_merged_or_dropped_feature(self):
        import item_temp
        autopilot = self.home / ".rs-autopilot"
        feature = self.folder("rs-ap", "shop-login")
        broken = self.folder("rs-ap", "shop-login", "copy", ".git").parent
        (autopilot / "waiter-chat.json").write_text(json.dumps({"session": "boss"}), encoding="utf-8")

        def why(session, path=broken):
            return check.temp_refusal([str(path)], self.roots, session)

        def states(state, finished):
            (autopilot / "state.json").write_text(json.dumps({"items": state}), encoding="utf-8")
            (autopilot / "finished.json").write_text(json.dumps(finished), encoding="utf-8")

        for stage in item_temp.OVER:
            states({}, {"shop-login": {"stage": stage}})
            with self.subTest(stage):
                self.assertIsNone(why("boss"))
                self.assertIsNone(why("boss", feature))
                for other in ("another", "", None):
                    self.assertIn("cannot be told", why(other))
        for state, finished in (({}, {}), ({}, {"shop-login": {"stage": "answered"}}),
                                ({"shop-login": {"stage": "ready"}}, {"shop-login": {"stage": "done"}}),
                                ({}, {"other": {"stage": "done"}})):
            states(state, finished)
            with self.subTest(state=state, finished=finished):
                self.assertIn("cannot be told", why("boss"))
        states({}, {"shop-login": {"stage": "done"}})
        outside = self.folder("trial", "copy", ".git").parent  # not in the feature's folder
        self.assertIn("cannot be told", why("boss", outside))
        clone = self.repo(feature / "clone", self.outside / "origin.git")
        (clone / "new").write_text("x", encoding="utf-8")
        self.assertIn("uncommitted", why("boss", clone))
        (autopilot / "waiter-chat.json").write_text("[]", encoding="utf-8")
        self.assertIn("cannot be told", why("boss"))

    def test_keeps_a_link_and_what_lies_behind_one(self):
        (self.outside / "a").write_text("x", encoding="utf-8")
        (self.tmp / "link").symlink_to(self.outside)
        for path in (self.tmp / "link", self.tmp / "link" / "a"):
            with self.subTest(path):
                self.assertIn("link", self.why(path))
        (self.folder("real") / "link").symlink_to(self.outside)
        self.assertIsNone(self.why(self.tmp / "real"))  # `rm -r` takes the link, not what it points at

    def test_keeps_a_mount(self):
        import item_temp
        inner = self.folder("a", "mounted", "deep")
        with mock.patch.object(item_temp, "mounts", return_value=["/", str(self.base), str(inner.parent)]):
            for path in (self.tmp / "a", inner.parent, inner):
                with self.subTest(path):
                    self.assertIn("mounted", self.why(path))
            self.assertIsNone(self.why(self.folder("b")))

    def test_keeps_what_a_running_program_uses(self):
        import socket
        wait = "import sys; print(flush=True); sys.stdin.read()"
        opened = "import sys; f = open(sys.argv[1]); " + wait
        mapped = "import mmap, sys; f = open(sys.argv[1]); m = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ); f.close(); " + wait
        for kind in ("cwd", "TMPDIR", "open", "mapped", "socket", "program"):
            with self.subTest(kind):
                folder = self.folder(kind)
                file = folder / "f"
                if kind == "socket":
                    server = socket.socket(socket.AF_UNIX)
                    server.bind(str(file))
                    self.assertIn("in use", self.why(folder))
                    server.close()
                    continue
                if kind == "program":
                    import time
                    shutil.copy(shutil.which("sleep"), file)
                    with subprocess.Popen([str(file), "60"], cwd=self.base) as program:
                        try:
                            # Wait for the executable link that the guard reads.
                            deadline = time.monotonic() + 10
                            while time.monotonic() < deadline:
                                with contextlib.suppress(FileNotFoundError):
                                    if os.readlink(f"/proc/{program.pid}/exe") == str(file):
                                        break
                                time.sleep(0.05)
                            else:
                                self.fail("procfs did not expose the running program")
                            self.assertIn("in use", self.why(folder))
                        finally:
                            program.kill()
                    self.assertIsNone(self.why(folder))
                    continue
                file.write_text("x", encoding="utf-8")
                code = {"open": opened, "mapped": mapped}.get(kind, wait)
                env = os.environ | {"TMPDIR": str(folder)} if kind == "TMPDIR" else None
                with subprocess.Popen([sys.executable, "-I", "-c", code, str(file)], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, env=env, cwd=folder if kind == "cwd" else self.base) as program:
                    program.stdout.readline()
                    self.assertIn("in use", self.why(folder))
                    program.stdin.close()
                self.assertIsNone(self.why(folder))

    def test_refuses_when_proc_cannot_be_read(self):
        import item_temp
        with mock.patch.object(item_temp, "PROC", str(self.base / "no-proc")):
            self.assertIn("cannot be checked", self.why(self.folder("a")))

    def test_keeps_a_copy_of_a_real_repo_with_unsaved_work(self):
        remote = self.outside / "origin.git"
        clean = self.repo(self.folder("clean", "shop"), remote)
        self.assertIsNone(self.why(clean))
        dirty = self.repo(self.folder("dirty", "shop"), self.outside / "dirty.git")
        (dirty / "new.txt").write_text("new\n", encoding="utf-8")
        for path in (dirty, dirty.parent, dirty / "a.txt", dirty / ".git"):
            with self.subTest(path):
                self.assertIn("uncommitted", self.why(path))
        unpushed = self.repo(self.folder("unpushed"), self.outside / "unpushed.git", pushed=False)
        self.assertIn("no remote", self.why(unpushed))
        web = self.repo(self.folder("web"))
        self.git(web, "remote", "add", "origin", "git@example.test:someone/web.git")
        self.assertIn("no remote", self.why(web))
        relative = self.repo(self.folder("relative"))
        self.git(relative, "remote", "add", "origin", "../../outside/origin.git")
        self.assertIn("no remote", self.why(relative))

    def test_takes_the_repos_that_tests_made(self):
        import pwd
        alone = self.repo(self.folder("alone"))
        (alone / "new.txt").write_text("new\n", encoding="utf-8")
        within = self.repo(self.folder("within"), self.tmp / "origin.git", pushed=False)
        relative = self.repo(self.folder("relative"))
        self.git(relative, "remote", "add", "origin", "../origin.git")
        tests = self.folder("a", f"pytest-of-{pwd.getpwuid(os.getuid()).pw_name}")
        real = self.repo(tests / "test_0" / "shop", self.outside / "origin.git", pushed=False)
        for path in (alone, within, relative, tests, real, real / "a.txt", self.tmp / "a"):
            with self.subTest(path):
                self.assertIsNone(self.why(path))

    def test_a_worktree_of_a_repo_elsewhere_goes_only_with_git(self):
        main = self.repo(self.outside / "shop", self.outside / "origin.git")
        tree = self.tmp / "trees" / "fix"
        self.git(main, "worktree", "add", "-q", "-b", "fix", str(tree))
        for path in (tree, tree.parent):
            with self.subTest(path):
                self.assertIn("git worktree remove", self.why(path))
        self.assertIsNone(self.why(tree / "a.txt"))  # a part of a worktree with nothing unsaved
        (tree / "new.txt").write_text("new\n", encoding="utf-8")
        self.assertIn("uncommitted", self.why(tree / "a.txt"))

    def test_keeps_a_submodule_commit_that_is_nowhere_else_after_its_checkout_is_gone(self):
        library = self.repo(self.outside / "library", self.outside / "library.git")
        clone = self.repo(self.folder("shop"), self.outside / "shop.git")
        self.git(clone, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.outside / "library.git"), "lib")
        self.git(clone, "commit", "-q", "-m", "library")
        self.git(clone, "push", "-q", "origin", "main")
        self.assertIsNone(self.why(clone))
        self.git(clone / "lib", "commit", "-q", "--allow-empty", "-m", "only here")
        self.git(clone, "submodule", "deinit", "-q", "-f", "lib")
        self.assertIn("no remote", self.why(clone))
        self.assertTrue(library.is_dir())

    def git_guard(self, folder, way=True):
        """The exit code of the git guard on the plain delete of `folder`, with the temp folders of this test."""
        guard = load("check_destructive_git", HOOKS / "check-destructive-git.py")
        call = json.dumps({"tool_name": "Bash", "session_id": "s", "cwd": str(self.base / "project"),
                           "tool_input": {"command": unmarked(f"DELETE-rm -r {folder}")}})
        said = io.StringIO()
        # The test's folders lie in the temp folder, where the git guard keeps no repo: it gets another one
        with mock.patch.object(guard, "delete_check", return_value=check), \
                mock.patch.object(check, "TEMP_ROOTS", self.roots), \
                mock.patch.object(check, "temp_way_open", return_value=way), \
                mock.patch("tempfile.gettempdir", return_value=str(self.tmp)), \
                mock.patch.object(guard.sys, "stdin", io.StringIO(call)), contextlib.redirect_stdout(said), \
                contextlib.redirect_stderr(said), self.assertRaises(SystemExit) as stop:
            guard.main()
        return stop.exception.code

    def test_the_git_guard_passes_a_test_repo_in_the_second_temp_folder_only_with_the_plain_rm(self):
        self.repo(self.folder("trial", root=self.shm))
        self.assertEqual(self.git_guard(self.shm / "trial"), 0)
        self.assertEqual(self.git_guard(self.shm / "trial", way=False), 2)

    def test_keeps_a_bare_copy_with_a_commit_of_its_own_also_when_it_lost_its_refs(self):
        source = self.repo(self.outside / "source", self.outside / "source.git")
        mirror = self.shm / "mirror"
        self.git(self.base, "clone", "-q", "--bare", str(source), str(mirror))
        tip = self.git(mirror, "commit-tree", "-p", "main", "-m", "only here", "main^{tree}").strip()
        self.git(mirror, "update-ref", "refs/heads/main", tip)
        self.assertIn("no remote", self.why(mirror))
        self.assertEqual(self.git_guard(mirror), 2)
        self.git(mirror, "pack-refs", "--all")
        shutil.rmtree(mirror / "refs")
        self.assertIn("cannot be told", self.why(mirror))

    def test_refuses_when_git_cannot_tell(self):
        empty = self.folder("empty", ".git")
        broken = self.repo(self.folder("broken"), self.outside / "origin.git")
        (broken / ".git" / "config").write_text("[remote \n", encoding="utf-8")
        gone = self.folder("gone")
        (gone / ".git").write_text(f"gitdir: {self.outside / 'no-such-folder'}\n", encoding="utf-8")
        no_refs = self.folder("mirror")
        (no_refs / "objects").mkdir()
        (no_refs / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        for path in (empty.parent, broken, gone, no_refs, no_refs / "objects"):
            with self.subTest(path):
                self.assertIn("cannot be told", self.why(path))

    def run_main(self, command, way=True):
        """(exit code, stderr) of the hook for a Bash call of a chat that may (`way`) use the temp folders."""
        call = json.dumps({"tool_name": "Bash", "session_id": "s", "cwd": str(self.base / "project"),
                           "tool_input": {"command": unmarked(command)}})
        err = io.StringIO()
        with mock.patch.object(check.sys, "stdin", mock.Mock(buffer=io.BytesIO(call.encode()))), \
                mock.patch.object(check, "TEMP_ROOTS", self.roots), \
                mock.patch.object(check, "temp_way_open", return_value=way), contextlib.redirect_stderr(err):
            try:
                check.main()
            except SystemExit as stop:
                return stop.code, err.getvalue()
        return 0, err.getvalue()

    def test_the_hook_takes_the_plain_rm_only_from_a_chat_that_may(self):
        command = f"DELETE-rm -r {self.folder('trial')}"
        self.assertEqual(self.run_main(command), (0, ""))
        code, err = self.run_main(command, way=False)
        self.assertEqual(code, 2)
        self.assertIn("outside this project", err)
        self.assertNotIn(check.TEMP_FORM, err)
        self.assertIn("give the user the command", err)

    def test_the_message_gives_the_form_that_works(self):
        code, err = self.run_main(f"cd {self.tmp} && DELETE-rm -r trial")
        self.assertEqual(code, 2)
        self.assertNotIn(check.TEMP_FORM, self.run_main("DELETE-rm -r ~/x")[1])
        self.assertIn(check.TEMP_FORM, err)
        near = self.run_main(f"DELETE-rm -rf '{self.tmp}/trial'")[1]
        self.assertIn(check.TEMP_FORM, near)
        self.assertNotIn("own project folder", near)

    def test_the_message_of_a_refused_temp_path_says_why_and_asks_for_no_command(self):
        code, err = self.run_main(f"DELETE-rm -r {self.folder('claude-1000')}")
        self.assertEqual(code, 2)
        self.assertIn("belongs to Claude Code", err)
        self.assertNotIn("give the user the command", err)


@unittest.skipUnless(sys.platform.startswith("linux") and "microsoft" not in os.uname().release.lower(), "the VM is Linux")
class TempWayTests(unittest.TestCase):
    """Who may use the one delete outside the project. The VM's mark and product name are made up."""
    CALL = {"tool_name": "Bash", "session_id": "s"}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.mark, self.product = folder / "mark", folder / "product"
        self.mark.write_text("", encoding="utf-8")
        self.product.write_text("Virtual Machine\n", encoding="utf-8")
        sys.path.insert(0, str(HOOKS.parent / "scripts"))
        import unattended
        for name, value in (("SWITCH", str(self.mark)), ("PRODUCT", str(self.product))):
            patch = mock.patch.object(unattended, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in check.NOT_MY_CHAT:
            os.environ.pop(name, None)

    def test_open_for_my_claude_chat_in_the_vm(self):
        self.assertTrue(check.temp_way_open(self.CALL))

    def test_closed_outside_the_vm(self):
        self.product.write_text("A real PC\n", encoding="utf-8")
        self.assertFalse(check.temp_way_open(self.CALL))
        self.product.write_text("Virtual Machine\n", encoding="utf-8")
        self.mark.rename(self.mark.with_name("other"))
        self.assertFalse(check.temp_way_open(self.CALL))

    def test_closed_without_the_vm_add_on(self):
        import unattended
        with mock.patch.object(unattended, "in_vm"):
            del unattended.in_vm
            self.assertFalse(check.temp_way_open(self.CALL))

    def test_closed_for_every_other_chat(self):
        for name in check.NOT_MY_CHAT:
            with self.subTest(name), mock.patch.dict(os.environ, {name: "1"}):
                self.assertFalse(check.temp_way_open(self.CALL))
        for call in ({"tool_name": "Bash"}, {"tool_name": "PowerShell", "session_id": "s"}):
            with self.subTest(call):
                self.assertFalse(check.temp_way_open(call))


if __name__ == "__main__":
    unittest.main()
