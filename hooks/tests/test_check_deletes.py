"""The delete check (hooks/check-deletes.py). Each command here is only text that the check reads: no test runs one, in a shell or
any other way. The project and the user folder are empty folders in the temp folder. The word that deletes carries the mark of
own_home.py, which `problem` takes off for the check."""
import own_home  # noqa: F401  (first: the empty home of this run)

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
                        "bash -c \"$TEXT_NOT_SET\""):
            with self.subTest(command):
                self.assertIsNotNone(self.problem(command))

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


if __name__ == "__main__":
    unittest.main()
