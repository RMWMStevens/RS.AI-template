"""Runs hooks/check-destructive-git.py the way Claude Code starts it, against a throwaway repo with a local remote. The
tables of kill-by-name commands call the hook's check in this process; a few cases still run the hook end to end.

Each command here is only text that the hook reads: no test runs one, in a shell or any other way. Never run one by hand either,
also not to compare (docs/guards.md). A path in one is relative or in the temp folder of its test, and `hook` refuses the user folder.
The word that deletes carries the mark of own_home.py, taken off just before the hook gets the text."""
import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from git_fixture import copy_repos, remove_tree, turn_off_git_maintenance  # noqa: E402
from own_home import unmarked  # noqa: E402

turn_off_git_maintenance()
HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "check-destructive-git.py")
spec = importlib.util.spec_from_file_location("check_destructive_git", HOOK)
hook_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook_module)


def git(*args, cwd=None):
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.test", *args], cwd=cwd,
                   check=True, capture_output=True)


def bash_path(path):
    """C:/x as Git Bash writes it: /c/x."""
    path = path.replace("\\", "/")
    return f"/{path[0].lower()}{path[2:]}" if os.name == "nt" and path[1:2] == ":" else path


def run_hook(command, tool, home, cwd=None):
    """Runs the hook as Claude Code does. Returns (exit code, stderr)."""
    env = dict(os.environ, HOME=home, USERPROFILE=home)  # the removal log goes to the temp folder
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": unmarked(command)}, "cwd": cwd})
    r = subprocess.run([sys.executable, "-I", HOOK], input=payload, capture_output=True, text=True, env=env)
    return r.returncode, r.stderr


class DestructiveGitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """The repo and its origin, built once: each test gets a copy."""
        cls.template = tempfile.mkdtemp(prefix="rs-git-guard-template-")
        cls.addClassCleanup(remove_tree, cls.template)
        origin, repo = os.path.join(cls.template, "origin.git"), os.path.join(cls.template, "repo")
        git("init", "--bare", "-b", "main", origin)
        git("init", "-b", "main", repo)
        git("commit", "--allow-empty", "-m", "first", cwd=repo)
        git("remote", "add", "origin", origin, cwd=repo)
        git("push", "-u", "origin", "main", cwd=repo)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rs-git-guard-test-")
        self.repo = os.path.join(self.tmp, "repo").replace("\\", "/")
        copy_repos(self.template, self.tmp)

    def tearDown(self):
        subprocess.run(["git", "-C", self.repo, "worktree", "prune"], capture_output=True)
        remove_tree(self.tmp)

    def hook(self, command, tool="Bash", cwd=None):
        self.assertNotRegex(command, r"(?i)~[/\\]|\$\{?(?:env:)?(?:HOME|USERPROFILE)\b", "a test names no real user folder")
        code, self.stderr = run_hook(command, tool, self.tmp, cwd)
        return code

    def dirty(self, path, name="only-here.txt"):
        with open(os.path.join(path, name), "w", encoding="utf-8") as fh:
            fh.write("made up\n")

    def worktree(self, name, extra_commit):
        path = os.path.join(self.tmp, name).replace("\\", "/")
        git("worktree", "add", "-b", name, path, "main", cwd=self.repo)
        if extra_commit:
            git("commit", "--allow-empty", "-m", "only here", cwd=path)
        return path

    def test_a_merged_worktree_given_as_git_bash_paths_may_go(self):
        path = self.worktree("merged", extra_commit=False)
        self.assertEqual(self.hook(f'git -C {bash_path(self.repo)} worktree remove "{bash_path(path)}"'), 0)

    def test_unpushed_work_given_as_git_bash_paths_is_blocked(self):
        path = self.worktree("unpushed", extra_commit=True)
        self.assertEqual(self.hook(f'git -C {bash_path(self.repo)} worktree remove "{bash_path(path)}"'), 2)

    def test_the_head_of_a_pull_request_whose_branch_is_gone_may_go_and_a_newer_commit_not(self):
        path = self.worktree("squashed", extra_commit=True)
        git("push", "origin", "squashed:refs/pull/3/head", cwd=self.repo)  # what GitHub keeps after it deletes the branch
        remove = f'git -C "{self.repo}" worktree remove "{path}"'
        self.assertEqual(self.hook(remove), 0)
        self.assertEqual(self.hook(f'git -C "{self.repo}" branch -D squashed'), 0)
        git("commit", "--allow-empty", "-m", "after the pull request", cwd=path)
        self.assertEqual(self.hook(remove), 2)
        self.assertIn("not the head of a pull request", self.stderr)

    def commit_file(self, path, name, message):
        self.dirty(path, name)
        git("add", name, cwd=path)
        git("commit", "-m", message, cwd=path)

    def test_work_whose_same_changes_are_on_main_may_go_and_a_block_names_the_commits_that_are_not(self):
        path = self.worktree("rewritten", extra_commit=False)
        self.commit_file(path, "one.txt", "first change")
        self.commit_file(path, "two.txt", "second change")
        git("commit", "--allow-empty", "-m", "other work", cwd=self.repo)  # so the copies get other hashes
        git("cherry-pick", "rewritten~1", cwd=self.repo)
        git("push", "origin", "main", cwd=self.repo)
        remove = f'git -C "{self.repo}" worktree remove "{path}"'
        self.assertEqual(self.hook(remove), 2)
        self.assertIn("1 commit(s)", self.stderr)
        self.assertIn("second change", self.stderr)
        self.assertNotIn("first change", self.stderr)
        git("cherry-pick", "rewritten", cwd=self.repo)
        self.assertEqual(self.hook(remove), 2)  # only on the local main
        git("push", "origin", "main", cwd=self.repo)
        self.assertEqual(self.hook(remove), 0)
        self.assertEqual(self.hook(f'git -C "{self.repo}" branch -D rewritten'), 0)
        git("merge", "--no-edit", "main", cwd=path)  # a merge can hold a conflict solved by hand
        self.assertEqual(self.hook(remove), 2)
        self.assertIn("Merge branch", self.stderr)

    def test_the_default_branch_keeps_nothing_by_its_own_name(self):
        git("commit", "--allow-empty", "-m", "not pushed", cwd=self.repo)
        git("switch", "-c", "other", cwd=self.repo)
        self.assertEqual(self.hook(f'git -C "{self.repo}" branch -D main'), 2)
        self.assertIn("not pushed", self.stderr)
        git("push", "origin", "main", cwd=self.repo)
        self.assertEqual(self.hook(f'git -C "{self.repo}" branch -D main'), 0)

    def test_text_typed_into_a_running_shell_names_its_repo(self):
        self.worktree("typed", extra_commit=False)
        for command, code in (("git branch -D typed", 2), (f'git -C "{self.repo}" branch -D typed', 0)):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.repo, "typed": True})
            r = subprocess.run([sys.executable, "-I", HOOK], input=payload, capture_output=True, text=True,
                               env=dict(os.environ, HOME=self.tmp, USERPROFILE=self.tmp))
            self.assertEqual(r.returncode, code, r.stderr)

    def test_the_same_change_with_other_indentation_is_only_here(self):
        path = self.worktree("indented", extra_commit=False)
        for folder, text in ((path, "if x:\n    old()\n    new()\n"), (self.repo, "if x:\n    old()\nnew()\n")):
            for content in ("if x:\n    old()\n", text):
                with open(os.path.join(folder, "a.py"), "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(content)
                git("add", "a.py", cwd=folder)
                git("commit", "-m", "call new" if content == text else "call old", cwd=folder)
        git("push", "origin", "main", cwd=self.repo)
        self.assertEqual(self.hook(f'git -C "{self.repo}" worktree remove "{path}"'), 2)
        self.assertIn("1 commit(s)", self.stderr)
        self.assertIn("call new", self.stderr)

    def test_an_origin_that_never_answers_does_not_hold_the_hook(self):
        path = self.worktree("stalled", extra_commit=True)
        with socket.create_server(("127.0.0.1", 0)) as server:  # it accepts and never answers
            git("remote", "set-url", "origin", f"http://127.0.0.1:{server.getsockname()[1]}/x.git", cwd=self.repo)
            started = time.monotonic()
            self.assertEqual(self.hook(f'git -C "{self.repo}" worktree remove "{path}"'), 2)
        self.assertLess(time.monotonic() - started, 20)

    def test_unpushed_work_given_as_windows_paths_is_blocked(self):
        path = self.worktree("unpushed2", extra_commit=True)
        self.assertEqual(self.hook(f'git -C "{self.repo}" worktree remove "{path}"'), 2)

    def test_a_forced_removal_is_blocked_while_the_worktree_holds_files(self):
        path = self.worktree("forced", extra_commit=False)
        remove = f'git -C "{self.repo}" worktree remove'
        for command in (f'{remove} --force "{path}"', f'{remove} -f "{path}"', f'{remove} "{path}" --force'):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command), 0)  # clean
        self.dirty(path)
        for command in (f'{remove} --force "{path}"', f'{remove} -f "{path}"', f'{remove} "{path}" --force',
                        f'{remove} -ff "{bash_path(path)}"', f'{remove} --for "{path}"'):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command), 2)
                self.assertIn("only-here.txt", self.stderr)
                self.assertIn("Commit, stash", self.stderr)
        self.assertEqual(self.hook(f'{remove} --force "{path}"', tool="PowerShell"), 2)
        self.assertEqual(self.hook(f'{remove} "{path}"'), 0)  # git itself refuses this one
        git("add", "only-here.txt", cwd=path)  # staged, not committed
        self.assertEqual(self.hook(f'{remove} --force "{path}"'), 2)

    def test_a_forced_removal_reads_a_relative_path_from_git_c_or_the_session_folder(self):
        path = self.worktree("relative", extra_commit=False)
        commands = ((f'git -C "{self.repo}" worktree remove --force ../relative', None),
                    ("git worktree remove --force ../relative", self.repo))
        for command, cwd in commands:
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=cwd), 0)
        self.dirty(path)
        for command, cwd in commands:
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=cwd), 2)
                self.assertIn("only-here.txt", self.stderr)

    def test_a_forced_removal_is_blocked_when_the_status_cannot_be_read(self):
        path = self.worktree("unread", extra_commit=False)
        os.mkdir(os.path.join(self.repo, "unread"))  # a plain folder with the worktree's name
        for command in (f'git -C "{self.repo}" worktree remove --force "$WT"',
                        f'git -C "{self.repo}" worktree remove --force "{self.tmp}/$name"',
                        f'git -C "{self.repo}" worktree remove --force unread',
                        f'git -C "{self.repo}" worktree remove --force no-such-folder',
                        f'mkdir n; cd n; git -C "../repo" worktree remove --force ../unread', "S='cd repo'; git worktree remove --force unread"):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=self.tmp), 2)
                self.assertIn("full path", self.stderr)
        self.assertEqual(self.hook(f'cd "{self.tmp}" && git -C "{self.repo}" worktree remove --force "{path}"'), 0)

    def test_a_forced_removal_of_a_folder_that_is_gone_may_go(self):
        path = self.worktree("gone", extra_commit=False)
        remove_tree(path)
        self.assertEqual(self.hook(f'git -C "{self.repo}" worktree remove --force "{path}"'), 0)

    def test_a_branch_made_from_the_remote_main_blocks_until_it_is_pushed(self):
        git("branch", "tracked", "origin/main", cwd=self.repo)  # sets branch.tracked.remote
        git("switch", "tracked", cwd=self.repo)
        git("commit", "--allow-empty", "-m", "only here", cwd=self.repo)
        git("switch", "main", cwd=self.repo)
        command = f'git -C "{self.repo}" branch -D tracked'
        self.assertEqual(self.hook(command), 2)
        git("push", "origin", "tracked", cwd=self.repo)
        self.assertEqual(self.hook(command), 0)

    def test_a_detached_worktree_blocks_only_with_a_commit_no_branch_holds(self):
        path = os.path.join(self.tmp, "detached").replace("\\", "/")
        git("worktree", "add", "--detach", path, "main", cwd=self.repo)
        command = f'git -C "{self.repo}" worktree remove "{path}"'
        self.assertEqual(self.hook(command), 0)
        git("commit", "--allow-empty", "-m", "only here", cwd=path)
        self.assertEqual(self.hook(command), 2)


    def test_a_delete_in_a_loop_is_checked_like_any_other(self):
        self.worktree("loop-unpushed", extra_commit=True)
        git("branch", "loop-merged", cwd=self.repo)
        for command, tool, code in ((f"for i in 1\ndo\n  git -C {self.repo} branch -D loop-unpushed\ndone", "Bash", 2),
                                    (f"for i in 1; do git -C {self.repo} branch -D loop-merged; done", "Bash", 0),
                                    (f"if ($true) {{ git -C {self.repo} branch -D loop-unpushed }}", "PowerShell", 2),
                                    (f"if ($true) {{ git -C {self.repo} branch -D loop-merged }}", "PowerShell", 0)):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, tool=tool), code)

    def test_a_name_the_shell_fills_in_is_blocked_and_the_message_says_to_write_each_one_out(self):
        for command, tool in ((f'for b in a b; do git -C {self.repo} branch -D "$b"; done', "Bash"),
                              (f"git -C {self.repo} branch --merged | xargs git -C {self.repo} branch -D", "Bash"),
                              (f'git -C {self.repo} worktree remove "$WT"', "Bash"),
                              ('git -C "$REPO" branch -D a', "Bash"),
                              (f"$list | ForEach-Object {{ git -C {self.repo} branch -D $_ }}", "PowerShell")):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, tool=tool), 2)
                self.assertIn("write one command for each", self.stderr)
        self.assertEqual(self.hook("git branch -d $b"), 2)
        self.assertIn("git branch -d/-D $b", self.stderr)
        self.assertIn('`git branch -d "$b"`', self.stderr)

    def test_git_itself_keeps_an_unmerged_branch_from_a_delete_without_force(self):
        """Why `git branch -d "$b"` passes."""
        self.worktree("not-merged", extra_commit=True)
        git("worktree", "remove", os.path.join(self.tmp, "not-merged"), cwd=self.repo)
        r = subprocess.run(["git", "-C", self.repo, "branch", "-d", "not-merged"], capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.hook(f'for b in not-merged; do git -C {self.repo} branch -d "$b"; done'), 0)

    def test_a_full_worktree_path_is_checked_also_when_a_variable_names_the_repo(self):
        clean, unpushed = self.worktree("full-clean", extra_commit=False), self.worktree("full-unpushed", extra_commit=True)
        self.assertEqual(self.hook(f'git -C "$REPO" worktree remove "{clean}"'), 0)
        self.assertEqual(self.hook(f'git -C "$REPO" worktree remove "{unpushed}"'), 2)
        self.assertIn("exists on no remote", self.stderr)

    def test_names_with_letters_outside_the_windows_code_page_are_read(self):
        """\u00c1 in UTF-8 holds a byte that cp1252 does not know, and \u00e3 reads as two other letters there."""
        merged, unpushed = self.worktree("s\u00e3o-\u00c1-merged", False), self.worktree("s\u00e3o-\u00c1-unpushed", True)
        for path, code in ((merged, 0), (unpushed, 2)):
            with self.subTest(path=path):
                payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": f'git -C {self.repo} worktree remove "{path}"'}},
                                     ensure_ascii=False)  # as Claude Code sends it: not escaped
                r = subprocess.run([sys.executable, "-I", HOOK], input=payload.encode("utf-8"), capture_output=True,
                                   env=dict(os.environ, HOME=self.tmp, USERPROFILE=self.tmp))
                self.assertEqual(r.returncode, code, r.stderr)
        self.assertIn("branch : s\u00e3o-\u00c1-unpushed", r.stderr.decode("utf-8"))

    def test_a_delete_after_a_cd_is_checked_in_the_folder_it_leads_to(self):
        merged, unpushed = self.worktree("cd-merged", extra_commit=False), self.worktree("cd-unpushed", extra_commit=True)
        git("branch", "cd-kept", "cd-unpushed", cwd=self.repo)
        for tool, move in (("Bash", f"cd {bash_path(self.repo)} &&"), ("PowerShell", "Set-Location .\\repo;")):
            for delete, code in (("git branch -D cd-kept", 2), ("git worktree remove ../cd-unpushed", 2), ("git worktree remove --force ../cd-merged", 0),
                                 ("git -C ../cd-merged branch -D cd-kept", 2)):
                with self.subTest(command=f"{move} {delete}", tool=tool):
                    self.assertEqual(self.hook(f"{move} {delete}", tool=tool, cwd=self.tmp), code)
                    if code:
                        self.assertIn("exists on no remote", self.stderr)
        self.dirty(merged)
        self.assertEqual(self.hook("cd repo && git worktree remove --force ../cd-merged", cwd=self.tmp), 2)
        self.assertIn("only-here.txt", self.stderr)
        git("push", "origin", "cd-unpushed", cwd=unpushed)
        self.assertEqual(self.hook("cd repo && git branch -D cd-kept", cwd=self.tmp), 0)

    def test_a_cd_that_may_not_hold_for_the_delete_does_not_hide_the_folder_it_runs_in(self):
        git("branch", "kept", cwd=self.repo)
        git("commit", "--allow-empty", "-m", "only here", cwd=self.repo)
        git("branch", "-f", "kept", "HEAD", cwd=self.repo)
        git("reset", "--hard", "HEAD~1", cwd=self.repo)
        os.mkdir(os.path.join(self.tmp, "other"))
        d = "git branch -D kept"
        for command, tool in ((f"cd ../other; f() {{ {d}; }}; cd ../repo; f", "Bash"), (f"cd ../other; trap '{d}' EXIT; cd ../repo", "Bash"),
                              (f"cd ../other; for i in 1 2; do {d}; cd ../repo; done", "Bash"), (f"(case a in a) cd ../other;; esac); {d}", "Bash"),
                              (f"cd ../other; (cd ../repo\ncat <<EOF\n$(date)\nEOF\n{d})", "Bash"), (f"coproc cd ../other; {d}", "Bash"),
                              (f"pushd ../other; eval popd; {d}", "Bash"), (f"Set-Location ../other; {d}", "Bash"), (f"cd ../other extra; {d}", "Bash"),
                              (f"cd ../other; function f {{ {d} }}; cd ../repo; f", "PowerShell")):
            with self.subTest(command=command, tool=tool):
                self.assertEqual(self.hook(command, tool=tool, cwd=self.repo), 2)
                self.assertIn("exists on no remote", self.stderr)

    def test_a_relative_worktree_after_a_cd_through_a_link_is_read_from_the_real_folder(self):
        """git reads `..` from the real folder. A clean worktree at the path as text must not hide the one that goes."""
        os.makedirs(os.path.join(self.tmp, "deep", "in"))
        self.dirty(self.worktree("trees", extra_commit=False))
        git("worktree", "add", "-b", "clean", os.path.join(self.tmp, "deep", "trees"), "main", cwd=self.repo)
        link, real = os.path.join(self.tmp, "deep", "lnk"), os.path.normpath(self.repo)
        if os.name == "nt":  # a junction: a symlink needs rights that a user may not have
            subprocess.run(["cmd", "/c", "mklink", "/J", link, real], check=True, capture_output=True)
        else:
            os.symlink(real, link)
        self.addCleanup(lambda: os.path.lexists(link) and (os.rmdir if os.name == "nt" else os.unlink)(link))
        full = link.replace("\\", "/")
        for command, tool in (("cd lnk && git worktree remove --force ../trees", "Bash"), ("cd lnk; git worktree remove --force ../trees", "PowerShell"),
                              (f'git -C "{full}" worktree remove --force ../trees', "Bash")):
            with self.subTest(command=command, tool=tool):
                self.assertEqual(self.hook(command, tool=tool, cwd=os.path.join(self.tmp, "deep")), 2)
                self.assertIn("only-here.txt", self.stderr)
        os.rmdir(link) if os.name == "nt" else os.unlink(link)

    def test_a_cd_in_a_text_that_was_not_read_blocks_a_relative_forced_removal(self):
        self.worktree("hidden-cd", extra_commit=False)
        remove = "git worktree remove --force ../hidden-cd"
        self.assertEqual(self.hook(f"pushd .; {remove}", cwd=self.repo), 0)
        for other in ("pushd", "(cd)", "A=1 pushd ."):
            with self.subTest(other=other):
                self.assertEqual(self.hook(f"S='cd ../other'; {other}; eval \"$S\"; {remove}", cwd=self.repo), 2)
        self.assertEqual(self.hook(f"Start-Process git -WorkingDirectory .; $s='cd ../other'; iex $s; {remove}", tool="PowerShell", cwd=self.repo), 2)

    def test_a_tag_with_the_name_of_the_branch_does_not_hide_its_commits(self):
        self.worktree("tagged", extra_commit=True)
        git("worktree", "remove", os.path.join(self.tmp, "tagged"), cwd=self.repo)
        git("tag", "tagged", "main", cwd=self.repo)
        self.assertEqual(self.hook("git branch -D tagged", cwd=self.repo), 2)

    def test_a_worktree_given_by_its_name_is_found_also_next_to_a_folder_of_that_name(self):
        path, _ = self.worktree("by-name", extra_commit=False), self.worktree("by-name-unpushed", extra_commit=True)
        self.assertEqual(self.hook("git worktree remove --force by-name", cwd=self.repo), 0)
        self.dirty(path)
        git("init", os.path.join(self.repo, "by-name"))  # git takes the worktree, not this one
        for command, cwd in (("git worktree remove --force by-name", self.repo), ("cd repo && git worktree remove --force by-name", self.tmp)):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=cwd), 2)
                self.assertIn("only-here.txt", self.stderr)
        self.assertEqual(self.hook("cd repo && git worktree remove by-name-unpushed", cwd=self.tmp), 2)
        self.assertIn("exists on no remote", self.stderr)

    def outside_temp(self):
        """Makes the hook take another folder for the temp folder, so the repos of this test are no throwaway ones."""
        os.makedirs(os.path.join(self.tmp, "real-temp"))
        return patch.dict(os.environ, {name: os.path.join(self.tmp, "real-temp") for name in ("TEMP", "TMP", "TMPDIR")})

    def test_a_deleted_folder_with_work_in_it_is_blocked_and_one_without_may_go(self):
        os.makedirs(os.path.join(self.tmp, "trees"))
        clean, unpushed, unsaved = (self.worktree(f"trees/{name}", extra_commit=name == "unpushed") for name in ("clean", "unpushed", "unsaved"))
        self.dirty(unsaved)
        trees = os.path.dirname(clean)
        with self.outside_temp():
            for command, tool in ((f'DELETE-rm -rf "{unsaved}"', "Bash"), (f"DELETE-rm -r -f {bash_path(unpushed)}/", "Bash"),
                                  (f"DELETE-rm -rf {trees}", "Bash"), (f"cd {trees} && DELETE-rm -rf uns*", "Bash"), (f"cd {unsaved}; DELETE-rm -rf ./*", "Bash"),
                                  (f'W={trees}; for n in clean unsaved; do DELETE-rm -rf "$W/$n"; done', "Bash"),
                                  (f"DELETE-Remove-Item -Recurse -Force '{unsaved}'", "PowerShell"),
                                  (f'$w = "{unpushed}"; DELETE-Remove-Item -LiteralPath $w -Recurse', "PowerShell"),
                                  (f'cmd /c "DELETE-rmdir /s /q {unsaved}"'.replace("/trees/", "\\trees\\"), "PowerShell"),
                                  (f'cmd /c "DELETE-rmdir /s/q {unsaved}"', "PowerShell"),
                                  (f"DELETE-Remove-Item -Recurse '{unsaved}' -WarningAction SilentlyContinue", "PowerShell"),
                                  (f"DELETE-Remove-Item -Recurse -InformationAction Ignore '{unsaved}'", "PowerShell"),
                                  (f"python -c \"import shutil; shutil.DELETE-rmtree('{unsaved}')\"", "Bash")):
                with self.subTest(command=command):
                    self.assertEqual(self.hook(command, tool), 2)
                    self.assertRegex(self.stderr, "only-here.txt|only here")
            os.makedirs(os.path.join(unsaved, "node_modules", "x"))
            for command, tool in ((f'DELETE-rm -rf "{clean}"', "Bash"), (f"DELETE-rm -rf {unsaved}/node_modules", "Bash"),
                                  (f"cd {trees}; DELETE-rm -rf cl*", "Bash"),
                                  (f"cd {unsaved} && DELETE-rm -rf node_modules/*", "Bash"), ('DELETE-rm -rf "./$UNKNOWN_FOLDER/x"', "Bash"),
                                  (f"echo 'DELETE-rm -rf {unsaved}'", "Bash"), (f"DELETE-rm {unsaved}/x.log", "Bash"),
                                  (f"DELETE-rm -rf {trees}/gone", "Bash"),
                                  (f"DELETE-Remove-Item -Recurse -Force '{clean}'", "PowerShell"), (f'cmd /c "DELETE-rmdir /q {unsaved}"', "PowerShell"),
                                  (f"DELETE-Remove-Item -Recurse '{unsaved}' -Include *.pyc", "PowerShell"),
                                  (f"DELETE-Remove-Item -Recurse '{unsaved}' -WhatIf", "PowerShell"),
                                  (f"DELETE-Remove-Item -Recurse '{unsaved}' -wi", "PowerShell"),
                                  (f"python -c \"print('shutil.DELETE-rmtree(\\'{unsaved}\\')')\"", "Bash")):
                with self.subTest(command=command):
                    self.assertEqual(self.hook(command, tool), 0, self.stderr)

    def test_a_deleted_clone_is_blocked_for_a_commit_of_any_branch_or_a_stash_that_no_remote_has(self):
        clone = os.path.join(self.tmp, "clone").replace("\\", "/")
        git("clone", os.path.join(self.tmp, "origin.git"), clone)
        with self.outside_temp():
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 0, self.stderr)
            git("branch", "merged", cwd=clone)
            git("commit", "--allow-empty", "-m", "only here", cwd=clone)  # on main itself: the clone's own main goes too
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 2)
            self.assertIn("only here", self.stderr)
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}/.git"), 2)
            git("push", cwd=clone)
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 0, self.stderr)
            self.commit_file(clone, "a.txt", "a file")
            git("push", cwd=clone)
            with open(os.path.join(clone, "a.txt"), "a", encoding="utf-8") as f:
                f.write("more\n")
            git("stash", cwd=clone)
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 2)
            self.assertIn("refs/stash", self.stderr)
            started = os.path.join(self.tmp, "started").replace("\\", "/")
            git("init", started)
            self.dirty(started)
            self.assertEqual(self.hook(f"DELETE-rm -rf {started}"), 0, self.stderr)  # no commit yet: a plain folder

    def test_a_clone_that_holds_only_what_it_fetched_may_go(self):
        """Such a clone has no remote refs: one at a tag, a mirror, a submodule at a tag."""
        self.commit_file(self.repo, "a.txt", "released")
        git("tag", "v1", cwd=self.repo)
        git("push", "origin", "v1", cwd=self.repo)  # the commit is on no remote branch
        origin = "file://" + ("" if self.tmp.startswith("/") else "/") + os.path.join(self.tmp, "origin.git").replace("\\", "/")
        build, at_tag, by_hand, mirror, parent = (os.path.join(self.tmp, *p).replace("\\", "/") for p in (
            ("build",), ("build", "_deps", "lib"), ("by-hand",), ("mirror.git",), ("parent",)))
        git("clone", "--depth", "1", "--branch", "v1", origin, at_tag)
        git("init", by_hand)
        git("fetch", "--depth", "1", origin, "v1", cwd=by_hand)
        git("checkout", "FETCH_HEAD", cwd=by_hand)
        git("clone", "--mirror", origin, mirror)
        git("clone", self.repo, parent)
        git("-c", "protocol.file.allow=always", "submodule", "add", origin, "sub", cwd=parent)
        git("checkout", "v1", cwd=f"{parent}/sub")
        git("commit", "-am", "add a submodule", cwd=parent)
        git("push", "origin", "HEAD:refs/heads/parent", cwd=parent)
        git("update-ref", "-d", "refs/tags/v1", cwd=os.path.join(self.tmp, "origin.git"))  # so origin does not tell either
        folders = (at_tag, build, by_hand, mirror, f"{parent}/sub", parent)
        with self.outside_temp():
            for folder in folders:
                with self.subTest(folder=folder):
                    self.assertEqual(self.hook(f"DELETE-rm -rf {folder}"), 0, self.stderr)
            for work in (at_tag, by_hand, f"{parent}/sub"):  # a tag on it does not make it a commit of someone else
                git("commit", "--allow-empty", "-m", "only here", cwd=work)
                git("tag", "mine", cwd=work)
            tree = os.path.join(self.tmp, "mirror-tree")
            git("worktree", "add", "-b", "work", tree, "main", cwd=mirror)
            git("commit", "--allow-empty", "-m", "only here", cwd=tree)
            for folder in folders:
                with self.subTest(work_in=folder):
                    self.assertEqual(self.hook(f"DELETE-rm -rf {folder}"), 2)
                    self.assertIn("no remote ref contains the tip", self.stderr)
            git("checkout", "-b", "aside", cwd=f"{parent}/sub")
            git("checkout", "main", cwd=f"{parent}/sub")
            self.assertEqual(self.hook(f"DELETE-rm -rf {parent}"), 2)  # the other branches of a submodule go with the clone around it
            os.remove(os.path.join(at_tag, ".git", "logs", "HEAD"))
            self.assertEqual(self.hook(f"DELETE-rm -rf {at_tag}"), 2)  # without the log nothing says where the commit came from

    def test_a_block_for_a_whole_clone_names_ways_out_that_work(self):
        clone, plain = (os.path.join(self.tmp, name).replace("\\", "/") for name in ("clone", "plain"))
        git("clone", os.path.join(self.tmp, "origin.git"), clone)
        self.commit_file(clone, "a.txt", "only here")
        git("init", "-b", "main", plain)
        git("commit", "--allow-empty", "-m", "only here", cwd=plain)
        with self.outside_temp():
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 2)
            self.assertNotIn("Recover with", self.stderr)
            self.assertNotIn("stash", self.stderr)
            self.assertIn("ask the user to delete the folder", self.stderr)
            self.assertIn("lets no command delete a whole repo", self.stderr)
            git("push", "origin", "main", cwd=clone)
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 0, self.stderr)
            self.dirty(clone, "a.txt")
            self.dirty(clone)
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 2)
            self.assertIn(f"{os.path.normpath(clone)}: the delete of this folder", self.stderr)
            self.assertIn("A stash is no way out", self.stderr)
            git("stash", "-u", cwd=clone)
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 2)
            self.assertIn("git stash pop", self.stderr)
            git("stash", "drop", cwd=clone)
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 0, self.stderr)
            self.assertEqual(self.hook(f"DELETE-rm -rf {plain}"), 2)
            self.assertIn("git remote add origin", self.stderr)
            git("remote", "add", "origin", os.path.join(self.tmp, "origin.git"), cwd=plain)
            git("push", "origin", "main:refs/heads/plain", cwd=plain)
            self.assertEqual(self.hook(f"DELETE-rm -rf {plain}"), 0, self.stderr)
            self.commit_file(clone, "b.txt", "not pushed")
            with open(os.path.join(clone, ".git", "refs", "heads", "broken"), "w", encoding="utf-8") as f:
                f.write("1" * 40 + "\n")  # `git rev-list` fails on it
            self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 2)
            self.assertIn("branch : main", self.stderr)
            path, other = self.worktree("tree", extra_commit=True), self.worktree("other", extra_commit=False)
            self.assertEqual(self.hook(f"DELETE-rm -rf {path}"), 2)
            self.assertIn("Recover with", self.stderr)
            self.dirty(path)
            self.dirty(other)
            self.assertEqual(self.hook(f"DELETE-rm -rf {path}; git -C {self.repo} worktree remove --force {other}"), 2)
            self.assertIn(f"{os.path.normpath(path)}: the delete of this folder", self.stderr)
            self.assertIn(f"{os.path.normpath(other)}: `git worktree remove --force`", self.stderr)

    def test_a_broken_git_folder_in_a_worktree_is_not_the_worktree(self):
        path = self.worktree("tree", extra_commit=True)
        self.dirty(path)
        os.makedirs(os.path.join(path, "fixture", ".git"))
        with self.outside_temp():
            self.assertEqual(self.hook(f"DELETE-rm -rf {path}/fixture"), 0, self.stderr)
            self.assertEqual(self.hook(f"DELETE-rm -rf {path}"), 2)

    def unpushed_clone(self, name, bare=False):
        """A clone with one commit that origin does not have, and its git folder."""
        clone = os.path.join(self.tmp, name).replace("\\", "/")
        git("clone", os.path.join(self.tmp, "origin.git"), clone)
        self.commit_file(clone, "a.txt", "not pushed")
        if bare:
            git("clone", "--bare", clone, clone + ".git")
            git("remote", "set-url", "origin", os.path.join(self.tmp, "origin.git"), cwd=clone + ".git")
            return clone + ".git", clone + ".git"
        return clone, f"{clone}/.git"

    def put(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def test_a_folder_delete_is_blocked_when_git_cannot_read_a_repo_that_holds_objects(self):
        def head(text):
            return lambda store: self.put(f"{store}/HEAD", text)

        breaks = {"no-head": lambda store: os.remove(f"{store}/HEAD"), "empty-head": head(""), "garbage-head": head("garbage\n"),
                  "no-refs": lambda store: remove_tree(f"{store}/refs"),
                  "config": lambda store: self.put(f"{store}/config", "[core\n"),
                  "format": lambda store: self.put(f"{store}/config", "[core]\n\trepositoryformatversion = 99\n"),
                  "packed-refs": lambda store: self.put(f"{store}/packed-refs", "garbage\n")}
        with self.outside_temp():
            for name, harm in breaks.items():
                for bare in (False, True):
                    # git takes a bare repo without `refs` for a plain folder, and this check does the same without `HEAD`
                    if bare and name == "no-head":
                        continue
                    with self.subTest(broken=name, bare=bare):
                        repo, store = self.unpushed_clone(f"{name}-{bare}", bare)
                        harm(store)
                        self.assertEqual(self.hook(f"DELETE-rm -rf {repo}"), 2, self.stderr)
                        self.assertIn("git cannot read it", self.stderr)

    def test_a_folder_delete_is_blocked_when_git_or_its_status_fails(self):
        clone = os.path.join(self.tmp, "clone").replace("\\", "/")
        git("clone", os.path.join(self.tmp, "origin.git"), clone)
        empty = os.path.join(self.tmp, "no-programs")
        os.makedirs(empty)
        with self.outside_temp():
            delete = f"DELETE-rm -rf {clone}"
            self.assertEqual(self.hook(delete), 0, self.stderr)
            # An invalid config count makes every git call fail, on each platform.
            for name, value in (("GIT_CONFIG_COUNT", "invalid"), ("PATH", empty)):
                with self.subTest(env=name), patch.dict(os.environ, {name: value}):
                    self.assertEqual(self.hook(delete), 2, self.stderr)
            self.put(f"{clone}/.git/index", "garbage")  # all is pushed, and `git status` cannot say what else is here
            self.dirty(clone)
            self.assertEqual(self.hook(delete), 2, self.stderr)
            self.assertIn("git status cannot be read", self.stderr)

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, "needs a folder this user cannot list")
    def test_a_folder_delete_is_blocked_when_the_objects_cannot_be_listed(self):
        with self.outside_temp():
            for name, closed in (("git-folder", ".git"), ("objects", ".git/objects")):
                with self.subTest(closed=closed):
                    clone, _ = self.unpushed_clone(name)
                    os.chmod(f"{clone}/{closed}", 0)
                    try:
                        self.assertEqual(self.hook(f"DELETE-rm -rf {clone}"), 2, self.stderr)
                    finally:
                        os.chmod(f"{clone}/{closed}", 0o700)

    def test_a_folder_delete_may_go_when_a_broken_git_folder_holds_no_objects(self):
        with self.outside_temp():
            empty, no_objects, nowhere, unborn = (os.path.join(self.tmp, n).replace("\\", "/")
                                                  for n in ("empty", "no-objects", "nowhere", "unborn"))
            for folder in (f"{empty}/.git", f"{no_objects}/.git/refs", nowhere):
                os.makedirs(folder)
            self.put(f"{no_objects}/.git/HEAD", "ref: refs/heads/main\n")
            self.put(f"{nowhere}/.git", f"gitdir: {self.tmp}/gone\n")
            git("init", unborn)
            self.put(f"{unborn}/.git/HEAD", "garbage\n")
            tree = self.worktree("removed", extra_commit=False)
            remove_tree(os.path.join(self.repo, ".git", "worktrees", "removed"))
            for folder in (empty, no_objects, nowhere, unborn, tree):
                with self.subTest(folder=folder):
                    self.assertEqual(self.hook(f"DELETE-rm -rf {folder}"), 0, self.stderr)

    def test_a_worktree_of_a_repo_that_git_cannot_read_is_blocked(self):
        tree = self.worktree("real-temp-tree", extra_commit=False)
        self.put(f"{self.repo}/.git/config", "[core\n")
        with self.outside_temp():
            self.assertEqual(self.hook(f"DELETE-rm -rf {tree}"), 2, self.stderr)

    def test_a_command_that_the_second_reader_fails_on_is_not_blocked_for_that(self):
        self.worktree("unpushed", extra_commit=True)
        broken = "def fail(*_):\n    raise IndexError('made up')\nmodule.Followed.learn = fail\n"
        start = (f"import importlib.util, sys\nspec = importlib.util.spec_from_file_location('x', {HOOK!r})\n"
                 f"module = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\n{broken}module.main()\n")
        env = dict(os.environ, HOME=self.tmp, USERPROFILE=self.tmp)
        for command, code in (("DELETE-rm -f a.log", 0), ("DELETE-rm -f a.log; git branch -D unpushed", 2), ("DELETE-rm -f a.log; pkill app", 2)):
            with self.subTest(command=command):
                r = subprocess.run([sys.executable, "-c", start], capture_output=True, text=True, env=env,
                                   input=json.dumps({"tool_name": "Bash", "tool_input": {"command": unmarked(command)}, "cwd": self.repo}))
                self.assertEqual(r.returncode, code, r.stderr)
                self.assertEqual("made up" in r.stderr, "pkill" not in command)  # that check comes first
        with open(os.path.join(self.tmp, ".claude", "logs", "git-removals.log"), encoding="utf-8") as f:
            self.assertIn("unread", f.read())

    def test_a_script_that_is_run_many_times_is_read_once(self):
        itself = os.path.join(self.tmp, "itself.sh").replace("\\", "/")
        with open(itself, "w", encoding="utf-8") as f:
            f.write(f"bash {itself}\n" * 5 + unmarked("DELETE-rm -f a.log\n"))
        started = time.monotonic()
        self.assertEqual(self.hook(f"bash {itself}", cwd=self.repo), 0, self.stderr)
        self.assertLess(time.monotonic() - started, 5)  # 12 s when each run is read again

    def test_the_old_text_of_a_script_that_the_command_writes_first_does_not_count(self):
        self.worktree("unpushed", extra_commit=True)
        script = os.path.join(self.tmp, "clean.sh").replace("\\", "/")
        with open(script, "w", encoding="utf-8") as f:
            f.write("git branch -D unpushed\n")
        for command in (f"bash {script}", f"cp {script} other.sh; bash {script}"):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=self.repo), 2)
        for command in (f"cat > {script} <<'EOF'\necho done\nEOF\nbash {script}", f"sed -i 's/branch -D/log/' {script} && bash {script}",
                        f"S={script}; cat > \"$S\" <<'EOF'\necho done\nEOF\nbash \"$S\"",
                        f"cp other.sh {script}; bash {script}"):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=self.repo), 0, self.stderr)

    def test_what_runs_in_a_folder_that_the_command_makes_first_is_not_read_from_the_start_folder(self):
        self.worktree("unpushed", extra_commit=True)
        with open(os.path.join(self.repo, "clean.sh"), "w", encoding="utf-8") as f:
            f.write("git branch -D unpushed\n")
        self.assertEqual(self.hook("./clean.sh", cwd=self.repo), 2)
        for command in ("mkdir -p x && cd x && ./clean.sh", "D=x; mkdir $D && cd $D && ./clean.sh",
                        "mkdir x && bash -c 'cd x && ./clean.sh'"):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=self.repo), 0, self.stderr)
        self.dirty(self.repo)
        script = os.path.join(self.tmp, "build.sh").replace("\\", "/")
        with open(script, "w", encoding="utf-8") as f:
            f.write(unmarked("mkdir -p out && cd out && DELETE-rm -rf *\n"))
        with self.outside_temp():
            self.assertEqual(self.hook(f"bash {script}", cwd=self.repo), 0, self.stderr)

    def test_a_loop_that_counts_is_read(self):
        path = self.worktree("tree", extra_commit=True)
        with self.outside_temp():
            for command, code in (("for ((i=0; i<3; i++)); do DELETE-rm -f x$i.log; done", 0),
                                  (f"for ((i=0; i<3; i++)); do DELETE-rm -rf {path}; done", 2), ('X=" "; $X | bash x.sh; DELETE-rm -f y', 0)):
                with self.subTest(command=command):
                    self.assertEqual(self.hook(command, cwd=self.repo), code, self.stderr)
                    self.assertNotIn("could not read", self.stderr)

    def test_a_repo_in_the_temp_folder_may_go_but_not_a_worktree_there_of_a_repo_elsewhere(self):
        self.dirty(self.repo)
        self.assertEqual(self.hook(f"DELETE-rm -rf {self.repo}"), 0, self.stderr)  # this test's own folder is in the temp folder
        with self.outside_temp():
            path = self.worktree("real-temp/tree", extra_commit=False)
            self.assertEqual(self.hook(f"DELETE-rm -rf {path}"), 0, self.stderr)
            self.dirty(path)
            self.assertEqual(self.hook(f"DELETE-rm -rf {path}"), 2)

    def test_a_delete_of_a_branch_written_another_way_is_checked_too(self):
        self.worktree("unpushed", extra_commit=True)
        self.worktree("merged", extra_commit=False)
        scripts = {}
        for name in ("unpushed", "merged"):
            for kind in ("sh", "ps1"):
                scripts[name, kind] = os.path.join(self.tmp, f"{name}.{kind}").replace("\\", "/")
                with open(scripts[name, kind], "w", encoding="utf-8") as f:
                    f.write(f"cd {self.repo}\ngit branch -D {name}\n")
        forms = (("git {branch,-D,NAME}", "Bash"), ("git $(echo branch) -D NAME", "Bash"), ("A=branch; git $A -D NAME", "Bash"),
                 ("git update-ref -d refs/heads/NAME", "Bash"), ("git update-ref -m clean -d refs/heads/NAME", "Bash"),
                 ("git -c alias.branch=log branch -D NAME", "Bash"), ("git -c alias.z='branch -D' z NAME", "Bash"),
                 ("git config alias.z 'branch -D' && git z NAME", "Bash"), ("alias z='git branch -D'\nz NAME", "Bash"),
                 ("python -c \"import subprocess; subprocess.run(['git', 'branch', '-D', 'NAME'])\"", "Bash"),
                 ("python - <<'EOF'\nimport os\nos.system('git branch -D NAME')\nEOF", "Bash"),
                 ("node -e \"require('child_process').execSync('git branch -D NAME')\"", "Bash"),
                 ("iex ('git '+'branch -D NAME')", "PowerShell"), ("bash SCRIPT.sh", "Bash"), ("SCRIPT.sh", "Bash"),
                 ("powershell -NoProfile -File SCRIPT.ps1", "Bash"), ("& SCRIPT.ps1", "PowerShell"))
        for form, tool in forms:
            for name, code in (("unpushed", 2), ("merged", 0)):
                command = form.replace("SCRIPT.sh", scripts[name, "sh"]).replace("SCRIPT.ps1", scripts[name, "ps1"]).replace("NAME", name)
                with self.subTest(command=command):
                    self.assertEqual(self.hook(command, tool, cwd=self.repo), code, self.stderr)

    def test_what_a_script_only_knows_when_it_runs_and_a_text_that_nothing_runs_go(self):
        self.worktree("unpushed", extra_commit=True)
        script = os.path.join(self.tmp, "clean.sh").replace("\\", "/")
        with open(script, "w", encoding="utf-8") as f:
            f.write('cd "$1"\ngit branch -D unpushed\ngit branch -D "$2"\ngit worktree remove --force "$3"\n')
        plain = os.path.join(self.tmp, "plain.sh").replace("\\", "/")
        with open(plain, "w", encoding="utf-8") as f:
            f.write("git branch -D unpushed\n")
        self.assertEqual(self.hook(f"bash -e {plain} -n", cwd=self.repo), 2)  # that `-n` is for the script
        for option in ("-login", "-noprofile", "-norc", "-noediting"):  # one dash, and bash runs the text
            with self.subTest(option=option):
                self.assertEqual(self.hook(f"bash {option} -c 'git branch -D unpushed'", cwd=self.repo), 2)
                self.assertEqual(self.hook(f"bash {option} {plain}", cwd=self.repo), 2)
        for command in (f"bash {script} a b c", f"cat {script}", f"bash -n {plain}", f"sh -xn {plain}",
                        "cat > c.sh <<'EOF'\ngit branch -D unpushed\nEOF\nbash -n c.sh", "git -c alias.log='branch -D' log unpushed",
                        "git update-ref -m 'refs/heads/unpushed' -d refs/tags/x", "python -c \"print('git branch -D unpushed')\"",
                        "python - <<'EOF'\nimport subprocess\nx = 'unpushed'\nsubprocess.run(['git', 'branch', '-D', x])\n# run('git branch -D unpushed')\nEOF",
                        "git update-ref -d refs/tags/unpushed", "git {branch,--list,unpushed}"):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=self.repo), 0, self.stderr)

    def test_a_delete_in_a_folder_that_cannot_be_read_is_blocked_and_the_message_names_the_fix(self):
        for command in ('cd "$REPO" && git branch -D a', "env -C repo git branch -D a", "env --chdir repo git branch -D a", "git -C /tmp/r branch -D a" if os.name == "nt" else "cd $R; git branch -D a", "GIT_DIR=repo/.git git branch -D a",
                        "git --git-dir=repo/.git branch -D a", 'cd "$REPO" && git worktree remove ../a', 'cd "$REPO" && git branch -d a $F'):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=self.tmp), 2)
                self.assertIn("git -C {full path}", self.stderr)
        for command in ('cd "$REPO" && git branch -d a', f'cd "$REPO" && git -C "{self.repo}" branch -D a',
                        f'cd "$REPO" && git worktree remove --force "{self.tmp}/gone"'):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, cwd=self.tmp), 0)


class FoldersReachedTests(unittest.TestCase):
    """In which folders the hook checks a delete, next to the one the call starts in."""
    D = "git branch -D x"

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="rs-git-guard-cd-"))
        os.makedirs(os.path.join(self.tmp, "a", "b"))
        os.mkdir(os.path.join(self.tmp, "c"))

    def tearDown(self):
        remove_tree(self.tmp)

    def reached(self, command, tool):
        """The folders on the drive of the temp folder, and `?` when there can be others."""
        cds = []
        hook_module.parse_targets(command, powershell=tool == "PowerShell", cds=cds)
        found, known, _ = hook_module.folders_reached(self.tmp, cds)
        # On Windows the `/d` of cmd's `cd /d a` also reads as drive D:, which the hook checks too where there is one
        found = [f for f in found if os.path.splitdrive(f)[0] == os.path.splitdrive(self.tmp)[0]]
        return {os.path.relpath(f, self.tmp).replace("\\", "/") for f in found} - {"."} | (set() if known else {"?"})

    def test_every_cd_in_the_command_counts_wherever_it_stands(self):
        d, full = self.D, self.tmp.replace("\\", "/")
        cases = [("Bash", command, {"a"}) for command in (
            f"cd a && {d}", f"{d}; cd a", f"(cd a; ls); {d}", f"x=$(cd a; pwd); {d}", f"cd '{full}/a' >/dev/null && {d}", f"cd {bash_path(full)}/a; {d}",
            f"cd -P -- a; {d}", f"builtin cd a; {d}", f"X=1 cd a; {d}", f"pushd a; popd; {d}", f"cd a; cd -; {d}", f"if ! cd a; then exit; fi; {d}",
            f"f() {{ cd a; }}; f; {d}", f"bash -c 'cd a && {d}'", f"eval 'cd a'; {d}", f"bash <<'EOF'\ncd a\n{d}\nEOF", f"echo don't; cd a; {d}",
            f"cd nowhere; cd a; {d}")]
        cases += [("PowerShell", command, {"a"}) for command in (
            f"Set-Location -LiteralPath 'a' -ErrorAction Stop; {d}", f"Push-Location -Path:.\\a; {d}", f"if (Test-Path a) {{ sl a }}; {d}",
            f'cmd /c "cd /d a && {d}"', f"Start-Process git -ArgumentList 'branch -D x' -WorkingDirectory a")]
        cases += [("Bash", f"cd a && cd b && {d}", {"a", "a/b"}), ("Bash", f"cd c || cd a/b; cd ..; {d}", None), ("Bash", f"cat <<'EOF' > n\ncd a\nEOF\n{d}", set()),
                  ("Bash", f"git commit -m 'cd a'; {d}", set()), ("Bash", f"ls a/cd; {d}", set()), ("PowerShell", f"ls ..\\infra\\cd; {d}", set()), ("PowerShell", f"cd a; cd..; {d}", None)]
        for tool, command, folders in cases:
            with self.subTest(command=command, tool=tool):
                found = self.reached(command, tool)
                if folders is None:  # `..` also leads to the folders above the start
                    self.assertTrue({"a", ".."} <= found and "?" not in found, found)
                else:
                    self.assertEqual(found, folders)

    def test_a_tilde_inside_a_folder_name_is_read_as_it_stands(self):
        """The `~` inside a folder name, as in the Windows short name RUNNER~1, is a letter to the shell."""
        os.mkdir(os.path.join(self.tmp, "RUNNER~1"))
        for tool in ("Bash", "PowerShell"):
            with self.subTest(tool=tool):
                self.assertEqual(self.reached(f"cd RUNNER~1; {self.D}", tool), {"RUNNER~1"})

    def test_a_cd_that_cannot_be_read_can_lead_anywhere(self):
        d = self.D
        cases = [("Bash", command) for command in (f'cd "$X" && {d}', f"cd $(git rev-parse --show-toplevel); {d}", f"cd a*; {d}", f"cd ~-; {d}",
                                                   f"while read -r r; do cd \"$r\"; {d}; done", f"echo a | xargs -I{{}} sh -c 'cd {{}}; {d}'")]
        cases += [("PowerShell", command) for command in (f"cd $x; {d}", f"cd (Join-Path a b); {d}", f"'a' | Set-Location; {d}")]
        # a `~` after a quote, `(`, `=` or `:`
        cases += [("Bash", f"cd \"'~-'\"; {d}"), ("Bash", f'cd "(~-"; {d}'), ("PowerShell", f"cd FileSystem::~x; {d}"),
                  ("PowerShell", f"cd -Path=~x; {d}")]
        cases += [("Bash", f"cd /tmp; {d}")] if os.name == "nt" else []
        for tool, command in cases:
            with self.subTest(command=command, tool=tool):
                self.assertIn("?", self.reached(command, tool))

    def test_too_many_folders_count_as_one_that_cannot_be_read(self):
        for n in range(25):
            os.mkdir(os.path.join(self.tmp, f"d{n}"))
        self.assertIn("?", self.reached("; ".join(f"cd d{n}" for n in range(25)) + f"; {self.D}", "Bash"))


class ReadRemovalTests(unittest.TestCase):
    """Which deletes the hook sees in a command. No repo is needed: the tables call the reader in this process."""
    DELETE = "git branch -D x"

    def seen(self, command, tool):
        """The names the command deletes, `?` for one the hook cannot know."""
        return ["?" if hook_module.filled_in(kind, target, repo) else target
                for kind, target, repo, _ in hook_module.parse_targets(unmarked(command), powershell=tool == "PowerShell")]

    def test_a_delete_is_seen_wherever_the_shell_runs_it(self):
        d = self.DELETE
        bash = (d, f"for i in 1; do {d}; done", f"for i in 1\ndo\n  {d}\ndone", f"if true; then {d}; fi", f"if {d}; then :; fi",
                f"if false; then :; else {d}; fi", f"if false; then :; elif {d}; then :; fi", f"! {d}", f"while true; do {d}; done",
                f"while {d}; do :; done", f"until {d}; do :; done", f"{{ {d}; }}", f"true && {{\n  {d}\n}}", f"({d})", f"echo $({d})",
                f'echo "it is $({d})"', f"said=$({d})", f"echo `{d}`", f'gh pr create --body "see `{d}`"', f"f() {{ {d}; }}; f",
                f"function f {{ {d}; }}", f"case $a in a) {d};; esac", "git branch \\\n  -D \\\n  x", f"echo y | {d}", f"X=1 {d}",
                f"for i in 1; do LC_ALL=C {d}; done", f"time {d}", f"sudo -u me {d}", f"{d} &", f"{d} >/dev/null 2>&1",
                f"{d} 2>&1 | tail -1", f"2>/dev/null {d}", f"# don't\n{d}", f"ls # note\n{d}", f"cat > n <<'EOF'\nit's\nEOF\n{d}",
                f'git commit -m "names <<EOF"\n{d}', f"bash <<'EOF'\n{d}\nEOF", f"cat <<EOF | sudo bash -s\n{d}\nEOF",
                f"cat <<EOF |\n{d}\nEOF\nbash", f"bash <<< 'cd y\n{d}'", f"printf 'cd y\n{d}\n' | bash", f"trap 'echo\n{d}' EXIT",
                f"echo don't; git -C 'C:/a (b)' branch -D x", f'bash -c "cd y; {d}"', f"bash -lc 'echo\n{d}'",
                f'powershell -NoProfile -Command "if ($a) {{ {d} }}"', f"eval '{d}'", f"echo don't; {d}", f"echo $'it\\'s'; {d}",
                "git -c a.b=c branch -D x", "git branch -Dq x", "git branch --delete --force x", "git branch x -D",
                '"C:/Program Files/Git/cmd/git.exe" branch -D x', '"$GIT" branch -D x')
        powershell = (d, f"foreach ($i in 1..2) {{ {d} }}", f"if ($true) {{\n  {d}\n}}", f"if ($a) {{ }} else {{ {d} }}",
                      f"try {{ {d} }} catch {{ }}", f"1 | ForEach-Object {{ {d} }}", f"1 | % {{ {d} }}", f"({d})", f"[void]({d})",
                      f"$said = {d}", f"$said={d}", f"[string]$said = {d}", f"$said = $({d})", f'"it is $({d})"', f"& {d}", f"function f {{ {d} }}",
                      "git branch `\n  -D x", "& 'C:\\Program Files\\Git\\cmd\\git.exe' branch -D x", f"$m = @'\ndon't\n'@\n{d}",
                      f'$m = @"\nfirst `\nsecond\n"@\n{d}',  # a backtick at a line end of a here-string
                      f"<# don't #>\n{d}", f"Invoke-Expression 'git status; {d}; git status'", f"'{d}; ls' | iex",
                      f'powershell -NoProfile -Command "cd y; {d}; ls"')
        for tool, commands in (("Bash", bash), ("PowerShell", powershell)):
            for command in commands:
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.seen(command, tool), ["x"])
        for command in ("if true; then git worktree remove ../wt; fi", "git -c a.b=c worktree remove --force ../wt"):
            self.assertEqual(self.seen(command, "Bash"), ["../wt"])

    def test_a_delete_is_seen_in_a_script_that_the_same_command_writes_and_runs(self):
        d = self.DELETE
        body = f"<<'EOF'\ncd y\n{d}\nEOF\n"
        bash = (f"cat > c.sh {body}bash c.sh", f"cat > c.sh <<'EOF' && bash c.sh\n{d}\nEOF", f"cat > c.sh {body}. ./c.sh",
                f"cat > /tmp/c.sh {body}chmod +x /tmp/c.sh; /tmp/c.sh", f"cat > run {body}./run", f"cat > c.sh {body}bash < c.sh",
                f"cat > c.sh {body}cat c.sh | bash", f"F=c; cat > $F {body}bash -o pipefail $F", f"cat > c.sh {body}bash -c 'cd y; ./c.sh'",
                f"cat > c.ps1 {body}powershell -ExecutionPolicy Bypass -File c.ps1", f"S=$(cat {body})\nbash -c \"$S\"",
                f"S=$(cat {body})\neval \"$S\"", f"S='{d}\nls'\nbash -c \"$S\"", f"S='\n{d}\n'\necho \"$S\" | bash",
                f"read -r -d '' S {body}eval \"$S\"", f"cat <<'EOF' | while read -r l; do eval \"$l\"; done\n{d}\nEOF",
                f"x=$(S='\n{d}\n'\ngit status\nbash -c \"$S\")", f'eval "$(cat {body})"',
                f"S=$(cat <<'EOF'\nT='\n{d}\n'\neval \"$T\"\nEOF\n)\nbash -c \"$S\"",
                f"bash <(cat {body})", f"tee >(bash) {body}", f"{{ bash; }} {body}",
                f"cat > c.sh {body}bash -s < c.sh", f"cat > c.sh {body}bash *.sh", f"cat > c.sh {body}ls *.sh | xargs -n1 bash",
                f"cat > c.sh {body}find . -name '*.sh' -exec bash {{}} \\;", f"S=$(cat {body})\nf() {{ eval \"$1\"; }}; f \"$S\"",
                f"S='\n{d}\n'\nbash -c \"set -e; $S\"")
        powershell = (f"@'\n{d}\n'@ | Set-Content c.ps1\n./c.ps1", f"@'\n{d}\n'@ | Set-Content c.ps1; . .\\c.ps1",
                      f"@'\n{d}\n'@ > c.ps1; powershell -File c.ps1", f"$s = @'\n{d}\n'@\nInvoke-Expression $s",
                      f"$s = @'\n{d}\n'@\npowershell -NoProfile -Command $s", f"$s = @'\n{d}\n'@\n$s | powershell -NoProfile -",
                      f"$b = [scriptblock]::Create(@'\n{d}\n'@)\n& $b", f"$b = [scriptblock]::Create(@'\n{d}\n'@); $b.Invoke()",
                      f"@'\n{d}\n'@ | Set-Content c.ps1\nStart-Process powershell -ArgumentList '-File','c.ps1'",
                      f"$f = 'c.ps1'\n@'\n{d}\n'@ | Set-Content $f\nStart-Process powershell -ArgumentList '-File',$f",
                      f"$s = @'\n{d}\n'@\npowershell -Command \"& {{ $s }}\"", f"$s = @'\n{d}\n'@\nforeach ($l in $s) {{ iex $l }}")
        for tool, commands in (("Bash", bash), ("PowerShell", powershell)):
            for command in commands:
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.seen(command, tool), ["x"])

    def test_a_delete_is_seen_behind_another_name_or_program(self):
        d = self.DELETE
        bash = [f"{prefix} bash <<'EOF'\n{d}\nEOF" for prefix in ("/usr/bin/env", "env -u A", "nice", "nice -n 5", "timeout -k 5 60",
                                                                 "time -p", "stdbuf -oL", "winpty", "wsl")]
        bash += [f"{prefix} {d}" for prefix in ("nice", "env -u A", "time -p", "timeout -s KILL 5", "winpty")]
        bash += ['"$(command -v git)" branch -D x', '"${GIT:-git}" branch -D x', '"$MYGIT" branch -D x', "git.cmd branch -D x",
                 f"cmd <<'EOF'\n{d}\nEOF", f"cat <<'EOF' | cmd\n{d}\nEOF", f'cmd /c "{d}"', f'cmd //c "cd y && {d}"',
                 f"cat <<EOF\nit's\n$(\n{d}\n)\nEOF", f'cat <<EOF\nsay "`{d}`"\nEOF', f"echo $((1<<n))\n{d}\nn",
                 f'powershell -exec bypass -Command "{d}"', f'powershell -NoProfile -Exec Bypass -c "{d}"']
        powershell = ("& $script:git branch -D x", "& $env:GIT branch -D x", "Start-Process git -ArgumentList 'branch -D x'", f'cmd /c "{d}"', f'powershell -exec bypass -Command "ls\n{d}"')
        for tool, commands in (("Bash", bash), ("PowerShell", powershell)):
            for command in commands:
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.seen(command, tool), ["x"])

    def test_a_name_that_the_shell_or_another_command_fills_in_cannot_be_known(self):
        bash = ('for b in x y; do git branch -D "$b"; done', "for b in x y\ndo\n  git branch -D $b\ndone", "git branch -D ${b}",
                'git branch | while read -r b; do git branch -D "$b"; done', "git branch -D $(git branch --merged)", "git branch -D `cat n`",
                "git branch -D fix/{a,b}", "echo x | xargs git branch -D", "echo x | xargs -n1 sh -c 'git branch -D \"$0\"'",
                "git branch | xargs -I{} git branch -D {}", 'git branch -df "$b"',
                'git branch -d --force "$b"', 'git branch -d "$b" --$F', 'git branch -d "$b" -$F', 'git branch -d "$b" --{force,}',
                "git branch -d $b", 'git branch -d "$@"', 'git branch -d "${a[@]}"', 'git branch -d "${a[@]:1}"', 'git branch -d "${@:1}"', 'eval git branch -d "$b"', 'git worktree remove "$WT"', "git worktree remove ../wt-*", "ls ../wt | xargs -n1 git worktree remove",
                "find ../wt -maxdepth 1 -exec git worktree remove {} \\;",
                "git for-each-ref --format='git branch -D %(refname:short)' refs/heads | bash", "printf 'git branch -D %s\\n' x | sh", 'git -C "$REPO" branch -D x', 'git -C "$REPO" worktree remove ../wt')
        powershell = ("foreach ($b in $list) { git branch -D $b }", 'git branch -d "$b" --$f', "git branch -d $b", "git branch -d ${b}", "git branch -d @f", "git branch -D @n", "git worktree remove @w", "$list | ForEach-Object { git branch -D $_ }",
                      "git branch | % { git branch -D $_.Trim() }", "git branch -D (git branch --merged)", "git branch -D ${b}",
                      "git branch -D ($b.Trim())", "$list | % { git branch -D ($_.Trim()) }", "git -C ($r) branch -D x", "git -C ${r} branch -D x",
                      "git -C ${env:R} branch -D x", "git worktree remove ($w.FullName) --force", "git worktree remove --force (Join-Path $a 'b')",
                      "git -C (Get-Location) branch -D x")
        for tool, commands in (("Bash", bash), ("PowerShell", powershell)):
            for command in commands:
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.seen(command, tool), ["?"])

    def test_text_and_harmless_loops_delete_nothing(self):
        d = self.DELETE
        bash = (f'git commit -m "Guard\n\n{d}\n"', f"git commit -m 'Guard\n\ngit branch -D \"$b\"\n'", f'git commit -m "x; {d}"',
                f"git commit -m \"$(cat <<'EOF'\nit's\n{d}\nfor b in a; do git branch -D $b; done\nEOF\n)\"",
                f"cat >> n.md <<'EOF'\n({d})\nEOF", f"cat <<-EOF > n\n\tgit branch -D $b\n\tEOF", f'echo "{d}"', f"echo {d}",
                f'for i in 1; do echo "{d}"; done', f"echo x | xargs echo git branch -D", f"# {d}\nls", "ls # then git branch -D $b",
                f"grep -rn '{d}' docs | head", f"gh pr create --body 'see `{d}`'", f"echo '{{\"command\": \"{d}\"}}' | python x.py",
                'for b in $(git branch --format="%(refname:short)"); do git log -1 "$b"; done', "git branch | xargs -n1 git log -1",
                'for r in a b; do git -C "$r" status -sb; git -C "$r" branch -vv; git -C "$r" worktree list; done',
                'for b in a b; do git worktree add "../$b" -b "$b"; done', 'git push origin --delete "$b"', "git worktree prune",
                'for b in $(git branch --merged); do git branch -d "$b"; done', "git branch --merged | xargs git branch -d",
                "git branch --sort -committerdate", "git branch --contains $S | tr -d ' )'", 'echo "$(git branch --show-current)"',
                "git worktree remove -h", "find . -name 'git-branch*' -exec cat {} \\;", "git branch -D", "git worktree remove",
                "sh tests/run.sh | grep 'git worktree remove $WT'", 'bash notify.sh "git branch -D \\$b was blocked"',
                "source ./env.sh 'git branch -D $b'", "cat log | grep 'git branch -D $b' | bash count.sh",
                f"cat > n.md <<'EOF'\n{d}\nEOF\nbash check.sh n.md", f"git commit -m 'Guard\n\n{d}\n' && bash build.sh",
                f"git add c.sh && git commit -m \"$(cat <<'EOF'\nx\n{d}\nEOF\n)\" && bash c.sh",
                f"cat <<'EOF' | git commit -F - && bash c.sh c.sh\n{d}\nEOF", f"cat <<'EOF'\n$({d})\nEOF",
                f"cat <<EOF > n.md\nit's\n{d}\nEOF", "command -v git; git branch --list", f"bash -c 'x=$(echo \"{d}\")'",
                f"GH='C:/x y/gh.exe'\n\"$GH\" pr create --body \"$(cat <<'EOF'\n{d}\nEOF\n)\"; \"$GH\" pr view",
                f"GH='C:/x y/gh.exe'\ncat > n.md <<'EOF'\n{d}\nEOF\n\"$GH\" pr edit 1 --body-file n.md",
                f"S=C:/tmp/s; cat > $S/n.md <<'EOF'\n{d}\nEOF\nbash $S/check.sh", f"PY=python; cat > n.md <<'EOF'\n{d}\nEOF\n$PY x.py n.md",
                f"trap 'DELETE-rm -f \"$T\"' EXIT; T=$(mktemp); cat > $T <<'EOF'\n{d}\nEOF")
        powershell = (f"git commit -m @'\nGuard: don't\n\n{d}\n'@", f"Write-Output '{d}'", f"# {d}\nls", f"<# don't\n{d}\n#>\nls",
                      f'git commit -m "say `"x; {d}`""', "foreach ($b in git branch --list) { git log -1 $b }",
                      "powershell -File x.ps1 -Text 'git branch -D $b'",
                      f"$gh = 'C:\\x y\\gh.exe'\n& $gh pr create --body @'\n{d}\n'@",
                      f"$r = 'C:\\y'\n@'\n{d}\n'@ | Set-Content $r/n.md; powershell -File \"$r/x.ps1\"",
                      f"$s = @'\n{d}\n'@\n$s | Set-Content n.md",
                      f"@'\n{d}\n'@ | Set-Content n.md; ./build.ps1", "$b = git branch --show-current", "if ($b) { git -C $repo branch -vv }")
        for tool, commands in (("Bash", bash), ("PowerShell", powershell)):
            for command in commands:
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.seen(command, tool), [])


class ReviewGrepTests(unittest.TestCase):
    """In a headless review no `git grep` may open files in a program."""
    STOPPED = ("git grep -Oecho x", "git grep -nOecho x", "git grep x -Oecho", "git grep -e x -O", "git grep -A 3 -Oecho x",
               "git grep --op=echo x", "git grep --open-files-in-pager x", "git -C . grep -O x", "cd a && git grep -O x",
               "git grep -n x | head; git grep -O y", "echo $(git grep -O x)", "git grep $opts x", "git grep -$'\\x4f'echo x",
               "git grep {-O,x}", "git grep -n 'x", "echo x | xargs git grep -Oecho", "xargs git grep -Oecho x", "xargs git grep x",
               "find . -exec git grep -O x {} +", "timeout 5 git grep -O x",
               'bash -c "git grep -O x"', "eval 'git grep -Oecho x'", 'sh -c \'bash -c "git grep -O"\'',
               "eval " * 1100 + "git grep -n TODO")  # too deep to read
    FREE = ("git grep -n TODO", "git grep -i 'a{2,3}$'", "git grep def X-Original", "git grep -n x HEAD -- '*.py'",
            "git log --grep=Open -O x", "xargs grep -O x", "echo git grep -O", "git show --format= -- git grep -O",
            'bash -c "git grep -n TODO"')

    def test_the_word_that_opens_a_program_is_found(self):
        for command in self.STOPPED:
            with self.subTest(command):
                self.assertIsNotNone(hook_module.pager_grep(command, False))
        for command in self.FREE:
            with self.subTest(command):
                self.assertIsNone(hook_module.pager_grep(command, False))

    def test_the_hook_stops_it_only_in_a_review(self):
        with tempfile.TemporaryDirectory() as home:
            with patch.dict(os.environ, {"RS_REVIEW_RUN": "1"}):
                code, said = run_hook("git grep -Oecho x", "Bash", home)
                self.assertEqual((code, "open files in a program" in said), (2, True), said)
                self.assertEqual(run_hook("git grep -n TODO", "Bash", home)[0], 0)
            with patch.dict(os.environ):
                os.environ.pop("RS_REVIEW_RUN", None)
                self.assertEqual(run_hook("git grep -Oecho x", "Bash", home)[0], 0)


class WaiterTests(unittest.TestCase):
    A = "C:/Dev/RS.AI/scripts/autopilot/autopilot.py"
    WAIT = f"python {A} wait --take-over"

    def test_only_the_waiter_alone_in_the_background_goes(self):
        ok = hook_module.waiter_misuse
        right = (self.WAIT, f"cd C:/Dev/RS.AI && {self.WAIT}", f'python "{self.A}" wait --take-over', f"python {self.A} wait",
                 f"python -I {self.A} wait --take-over", f'"C:/Program Files/Python314/python.exe" "{self.A}" wait --take-over',
                 "python3.14 C:/x/autopilot.py wait --take-over", f"python -X utf8 {self.A} wait --take-over",
                 f"PYTHONUTF8=1 python {self.A} wait --take-over", f"timeout 5 python {self.A} wait --take-over",
                 f'cd "C:/path with space" && python "C:/Dev/My Dir/autopilot.py" wait --take-over', 'python "C:/a;b/autopilot.py" wait --take-over',
                 f"cd C:/Dev/RS.AI; python {self.A} wait --take-over", f"python {self.A.replace('/', chr(92))} wait --take-over")
        for command in right:
            self.assertFalse(ok(command, True), command)
        self.assertTrue(ok(self.WAIT, False))  # the foreground
        self.assertTrue(ok(self.WAIT, None))  # no run_in_background in the payload: a foreground call
        for command in (f"{self.WAIT} &", f"{self.WAIT} > /dev/null 2>&1 &", f"{self.WAIT} | head -0", f"{self.WAIT} 2>&1",
                        f"gh run list; {self.WAIT}", f"gh pr list && {self.WAIT}", f"{self.WAIT}; echo done", f"false || {self.WAIT}",
                        f"cd C:/x && python a/autopilot.py status && {self.WAIT}", f"nohup {self.WAIT} &",
                        f"py -3 {self.A} wait --take-over &", f"{self.WAIT}\necho x"):
            self.assertTrue(ok(command, True), command)

    def test_a_waiter_in_the_text_of_a_shell_is_read_too(self):
        ok = hook_module.waiter_misuse
        for command in (f'bash -c "{self.WAIT}"', f"cd C:/x && bash -lc '{self.WAIT}'"):
            self.assertTrue(ok(command, False), command)
            self.assertFalse(ok(command, True), command)
        for command in (f"bash -c '{self.WAIT} &'", f"bash -c '{self.WAIT}' > /dev/null", f"bash -c '{self.WAIT}; echo done'", f"echo x; bash -c '{self.WAIT}'"):
            self.assertTrue(ok(command, True), command)
        for command in ("bash -c 'grep wait autopilot.py'", f"bash -c 'git log'; git commit -m '{self.WAIT} &'", f"bash -c 'python {self.A} status'; sleep 1; wait"):
            self.assertFalse(ok(command, False), command)

    def test_other_autopilot_calls_and_text_that_names_the_waiter_go(self):
        ok = hook_module.waiter_misuse
        for command in (f"python {self.A} status", "python autopilot.py add --title wait --brief x",
                        'git commit -m "start python autopilot.py wait --take-over alone"', "grep -n 'autopilot.py wait' docs/autopilot.md",
                        "cat <<'EOF'\npython autopilot.py wait --take-over &\nEOF"):
            self.assertFalse(ok(command, False), command)

    def run_hook_with(self, command, tool="Bash", background=None):
        home = tempfile.mkdtemp(prefix="rs-git-guard-test-")
        self.addCleanup(remove_tree, home)
        tool_input = {"command": command} if background is None else {"command": command, "run_in_background": background}
        payload = json.dumps({"tool_name": tool, "tool_input": tool_input})
        r = subprocess.run([sys.executable, "-I", HOOK], input=payload, capture_output=True, text=True, env=dict(os.environ, HOME=home, USERPROFILE=home))
        return r.returncode, r.stdout + r.stderr

    def test_a_waiter_written_another_way_is_blocked_in_the_foreground_only(self):
        for command in ("A=x/autopilot.py; python $A wait", "python x/autopilot.py $(echo wait)", "{python,x/autopilot.py,wait}",
                        "python -c \"import subprocess; subprocess.run(['python', 'x/autopilot.py', 'wait'])\""):
            with self.subTest(command=command):
                self.assertEqual(self.run_hook_with(command)[0], 2)
                self.assertEqual(self.run_hook_with(command, background=True)[0], 0)
                self.assertEqual(self.run_hook_with(command.replace("wait", "status"))[0], 0)

    def test_the_hook_blocks_a_foreground_waiter_says_how_to_start_it_and_lets_the_right_call_go(self):
        code, out = self.run_hook_with(f"{self.WAIT} &")
        self.assertEqual(code, 2)
        self.assertIn("run_in_background=true, timeout=7200000", out)
        self.assertEqual(self.run_hook_with(self.WAIT, background=True)[0], 0)
        self.assertEqual(self.run_hook_with(self.WAIT, tool="PowerShell")[0], 0)  # the check reads Bash calls only


class KillByNameTests(unittest.TestCase):
    """The kill-by-name check needs no repo. The tables call it in this process; the end-to-end tests run the hook."""

    def hook(self, command, tool="Bash"):
        home = tempfile.mkdtemp(prefix="rs-git-guard-test-")  # only the end-to-end tests run the hook
        self.addCleanup(remove_tree, home)
        code, self.stderr = run_hook(command, tool, home)
        return code

    def test_the_hook_blocks_a_kill_by_name_and_names_the_pid_way(self):
        for command, tool in (("taskkill //F //T //IM app.exe 2>&1 | tail -2; sleep 3", "Bash"),
                              ("Stop-Process -Name app -Force", "PowerShell")):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command, tool=tool), 2)
                self.assertIn("by its PID", self.stderr)

    def test_a_kill_by_name_written_another_way_is_blocked_too(self):
        for form, tool in (("K=pkill; $K app", "Bash"), ("$(echo pkill) app", "Bash"), ("{pkill,app}", "Bash"),
                           ("python -c \"import os; os.system('taskkill /IM app.exe /F')\"", "Bash"),
                           ("python - <<'EOF'\nimport subprocess\nsubprocess.run(['taskkill', '/IM', 'app.exe'])\nEOF", "Bash"),
                           ('iex ("task"+"kill /IM app.exe")', "PowerShell")):
            with self.subTest(command=form):
                self.assertEqual(self.hook(form, tool), 2)
        for form, tool in (("K=kill; $K 5", "Bash"), ("$(echo kill) 5", "Bash"), ("{kill,5}", "Bash"),
                           ("python -c \"import os; os.system('taskkill /PID 5 /F')\"", "Bash"),
                           ("python - <<'EOF'\nprint('taskkill /IM app.exe')\nx = \"os.system('pkill app')\"\nEOF", "Bash"),
                           ('iex ("task"+"kill /PID 5")', "PowerShell")):
            with self.subTest(command=form):
                self.assertEqual(self.hook(form, tool), 0)

    def test_a_kill_by_name_or_a_waiter_in_a_script_file_is_not_read(self):
        folder = tempfile.mkdtemp(prefix="rs-kill-test-").replace("\\", "/")
        self.addCleanup(remove_tree, folder)
        for name, text in (("name.sh", "pkill app\n"), ("wait.sh", "python x/autopilot.py wait\n")):
            with open(f"{folder}/{name}", "w", encoding="utf-8") as f:
                f.write(text)
            with self.subTest(name=name):
                self.assertEqual(self.hook(f"bash {folder}/{name}"), 0, self.stderr)

    def test_the_hook_lets_a_kill_by_pid_go(self):
        self.assertEqual(self.hook("MSYS_NO_PATHCONV=1 taskkill /PID 4242 /T /F"), 0)

    def test_stopping_a_program_by_name_is_blocked(self):
        for command, tool in (("taskkill //F //T //IM app.exe 2>&1 | tail -2; sleep 3", "Bash"),
                              ("cd /c/x && MSYS_NO_PATHCONV=1 taskkill /IM app.exe", "Bash"),
                              ('taskkill /F /FI "IMAGENAME eq app.exe"', "Bash"),
                              ("cmd /c taskkill /F /IM app.exe", "Bash"),
                              ("taskkill /F /IM app.exe", "PowerShell"),
                              ("Stop-Process -Name app -Force", "PowerShell"),
                              ("Stop-Process -ProcessName app", "PowerShell"),
                              ("stop-process -n app", "PowerShell"),
                              ("spps -Name app", "PowerShell"),
                              ("kill -Name app", "PowerShell"),
                              ("Get-Process -Name app | Stop-Process", "PowerShell"),
                              ("gps app | spps -Force", "PowerShell"),
                              ("Stop-Process -Name:app", "PowerShell"),
                              ("Stop-Process -proc app", "PowerShell"),
                              ("ps app | kill", "PowerShell"),
                              ("ps app | Stop-Process", "PowerShell"),
                              ("sudo pkill -f 'vite dev'", "Bash"),
                              ("killall app", "Bash"),
                              ("cat > notes.md <<'EOF'\nmy note\nEOF\npkill app", "Bash"),
                              ("taskkill /IM app.exe; echo don't", "Bash"),
                              ("echo it's; (pkill app)", "Bash"),
                              ("echo it's | (pkill app)", "Bash"),
                              ("echo it's\n(pkill app)", "Bash"),
                              ("(taskkill /IM app.exe); echo don't", "Bash"),
                              ("echo don't && $(taskkill /IM app.exe)", "Bash"),
                              ("if tasklist | grep -q app; then taskkill //IM app.exe //F; fi", "Bash"),
                              ("for n in a b; do pkill $n; done", "Bash"),
                              ("{ taskkill /IM app.exe; }", "Bash"),
                              ("! pkill app", "Bash"),
                              ("/usr/bin/pkill app", "Bash"),
                              ("C:/Windows/System32/taskkill.exe /IM app.exe", "Bash"),
                              ('taskkill /F /FI "WINDOWTITLE eq dev*"', "Bash"),
                              ("pgrep -f vite | xargs kill", "Bash"),
                              ("kill $(pgrep -f vite)", "Bash"),
                              ("kill -9 $(pidof app)", "Bash"),
                              ("sudo -u x pkill app", "Bash"),
                              ("env pkill app", "Bash"),
                              ("timeout 5 taskkill /IM app.exe", "Bash"),
                              ("nohup pkill app", "Bash"),
                              ("echo `taskkill /IM app.exe`", "Bash"),
                              ("cat <<\\EOF > n.md\nnote\nEOF\npkill app", "Bash"),
                              ("ls # note\npkill app", "Bash"),
                              ('git commit -m "names <<EOF"\npkill app', "Bash"),
                              ('kill "$(pidof app)"', "Bash"),
                              ("kill $(pgrep -f vite || true)", "Bash"),
                              ("kill -9 $(ps aux | grep vite | awk '{print $2}' || true)", "Bash"),
                              ("kill $(pidof app; true)", "Bash"),
                              ("kill `pidof app || true`", "Bash"),
                              ("taskkill //PID $(pgrep app && true) //F", "Bash"),
                              ("kill $(\npidof app\n)", "Bash"),
                              ("timeout -k 5 60 pkill app", "Bash"),
                              ("Stop-Process -Id $(Get-Process app; 1).Id", "PowerShell"),
                              ("Stop-Process -Id $(if (1) { (Get-Process app).Id; })", "PowerShell"),
                              ("if ($true) { Stop-Process -Name app }", "PowerShell"),
                              ("try { Stop-Process -Name app -ErrorAction Stop } catch {}", "PowerShell"),
                              ("& { Stop-Process -Name app }", "PowerShell"),
                              ("Get-Process -Name node | ForEach-Object { Stop-Process -Id $_.Id -Force }", "PowerShell"),
                              ("Get-Process | Where-Object { $_.Name -eq 'app' } | Stop-Process", "PowerShell"),
                              ("Get-Process | Stop-Process", "PowerShell"),
                              ("kill -n app", "PowerShell"),
                              ("kill -proc app", "PowerShell"),
                              ("C:\\Windows\\System32\\taskkill.exe /IM app.exe", "PowerShell"),
                              ("Stop-Process -InputObject (Get-Process app)", "PowerShell"),
                              ("(Get-Process app).Kill()", "PowerShell"),
                              ("Stop-Process `\n  -Name app", "PowerShell"),
                              ("Get-Process app |\n  Stop-Process", "PowerShell"),
                              ("Get-Process |\n  Where-Object { $_.Name -eq 'app' }\n  | Stop-Process", "PowerShell"),
                              ("Get-Process app | ForEach-Object {\n  $_.Kill()\n}", "PowerShell"),
                              ("pgrep vite |\n  xargs kill", "Bash"),
                              ("pgrep vite \\\n  | xargs kill", "Bash"),
                              ("Get-CimInstance Win32_Process -Filter \"Name='app.exe'\" | Remove-CimInstance", "PowerShell"),
                              ("gcim Win32_Process -Filter \"Name='app.exe'\" | Invoke-CimMethod -MethodName Terminate",
                               "PowerShell"),
                              ("Get-WmiObject Win32_Process -Filter \"Name='app.exe'\" | ForEach-Object { $_.Terminate() }",
                               "PowerShell"),
                              ("gwmi Win32_Process | ? { $_.Name -eq 'app.exe' } | % { $_.Terminate() }", "PowerShell"),
                              ("Get-Process app | ForEach-Object Kill", "PowerShell"),
                              ("Get-Process app | % Kill", "PowerShell"),
                              ("wmic process where name='app.exe' delete", "Bash"),
                              ("wmic process where \"name='app.exe'\" call terminate", "Bash"),
                              ("tasklist | findstr app.exe | awk '{print $2}' | xargs -n1 taskkill //F //PID", "Bash"),
                              ('taskkill /F /FI "PID gt 0"', "Bash"),
                              ("taskkill /F /FI", "Bash"),
                              ("bash -c 'taskkill /IM app.exe'", "Bash"),
                              ("cd /c/x && eval \"pkill -f app\"", "Bash"),
                              ("powershell -NoProfile -Command \"Get-Process app | Stop-Process\"", "Bash"),
                              ("iex 'taskkill /IM app.exe'", "PowerShell"),
                              ("Get-Process app | ForEach-Object {\n  $n = $_.Id\n  $_.Kill()\n}", "PowerShell"),
                              ("Get-Process app | foreach Kill", "PowerShell"),
                              ("Get-CimInstance Win32_Process -Property Name,ProcessId | Where-Object Name -eq 'app.exe' "
                               "| Remove-CimInstance", "PowerShell"),
                              ("Get-CimInstance Win32_Process -Filter \"Name='app.exe' AND ProcessId<>4242\" "
                               "| Remove-CimInstance", "PowerShell"),
                              ("wmic process where \"name='app.exe' and processid!=4242\" delete", "Bash"),
                              ("wmic process where (name=\"app.exe\") delete", "Bash"),
                              ("wmic process where (name=\"app.exe\") call terminate", "PowerShell"),
                              ("Invoke-CimMethod -Query \"SELECT * FROM Win32_Process WHERE Name='app.exe'\" "
                               "-MethodName Terminate", "PowerShell"),
                              ("echo x\\\\\npkill app", "Bash"),
                              ("foreach ($p in Get-Process app) {\n  Stop-Process -Id $p.Id\n}", "PowerShell"),
                              ("if (Get-Process app) { Stop-Process -Id 4242 }", "PowerShell"),
                              ("Get-Process app | % {\n  if ($_.Id) {\n    $_.Kill()\n  }\n}", "PowerShell"),
                              ("Get-Process app | Where-Object {\n  $_.CPU -gt 5\n} | Stop-Process", "PowerShell"),
                              ("Get-Process app | Where-Object {\n  $_.CPU -gt 5\n}\n| Stop-Process", "PowerShell"),
                              ("Get-Process app | ForEach-Object -Process {\n  $_.Kill()\n}", "PowerShell"),
                              ("foreach ($p in (Get-Process app)) {\n  $p.Kill()\n}", "PowerShell"),
                              ("echo app | xargs sh -c 'pkill \"$0\"'", "Bash"),
                              ("echo app | xargs -rn 1 sh -c 'pkill \"$0\"'", "Bash"),
                              ("echo app | xargs -0I {} sh -c 'pkill app'", "Bash"),
                              ("pgrep app | xargs -I{} sh -c 'kill {}'", "Bash"),
                              ("find . -name '*.pid' -exec bash -c 'pkill app' \\;", "Bash"),
                              ("echo app | xargs -n 1 -P 4 env X=1 sh -c 'pkill \"$0\"'", "Bash"),
                              ("find . -exec echo {} \\; -exec sh -c 'pkill app' \\;", "Bash"),
                              ('"taskkill /IM app.exe /F"\n| iex', "PowerShell"),
                              ('"taskkill /IM app.exe /F"\n\n  | iex', "PowerShell"),
                              ("bash <<'EOF'\npkill app\nEOF", "Bash"),
                              ("cat <<'EOF' | sh\ntaskkill /IM app.exe\nEOF", "Bash")):
            with self.subTest(command=command):
                self.assertTrue(hook_module.kill_by_name(command, powershell=tool == "PowerShell"))

    def test_stopping_a_program_by_its_pid_may_go(self):
        for command, tool in (("MSYS_NO_PATHCONV=1 taskkill /PID 4242 /T /F", "Bash"),
                              ("bash -c 'kill 4242; echo taskkill /IM app.exe'", "Bash"),
                              ("Stop-Process -Id 4242", "PowerShell"),
                              ("Get-Process -Id 4242 | Stop-Process", "PowerShell"),
                              ("kill 4242", "Bash"),
                              ("kill -n 9 4242", "Bash"),
                              ("Stop-Process -PassThru -Id 5", "PowerShell"),
                              ("Get-Process -Id:5 | Stop-Process", "PowerShell"),
                              ("ps aux | grep app", "Bash"),
                              ("tasklist /FI \"IMAGENAME eq app.exe\"", "Bash"),
                              ("pkill-helper --x", "Bash"),
                              ("Get-Process -PID 5 | Stop-Process", "PowerShell"),
                              ("Get-Process -InputObject $p | Stop-Process", "PowerShell"),
                              ("Stop-Process -Id 5 -ProgressAction SilentlyContinue", "PowerShell"),
                              ("Stop-Process -InputObject $p", "PowerShell"),
                              ("(Get-Process -Id 5).Kill()", "PowerShell"),
                              ("$p.Kill()", "PowerShell"),
                              ("ps -p 4242 -o pid= | xargs kill", "Bash"),
                              ("pgrep -f vite", "Bash"),
                              ("ps aux | grep kill", "Bash"),
                              ("ls ~/.claude/skills", "Bash"),
                              ("cat <<\\EOF > n.md\npkill app\nEOF", "Bash"),
                              ('taskkill /F /FI "PID eq 4242"', "Bash"),
                              ('taskkill //F //T //FI "PID eq 4242"', "Bash"),
                              ("wmic process where processid=4242 delete", "Bash"),
                              ("Get-CimInstance Win32_Process -Filter \"ProcessId=4242\" | Remove-CimInstance", "PowerShell"),
                              ("Get-Process app | Select-Object Id |\n  Out-File kill-list.txt", "PowerShell"),
                              ("ps aux | grep app | grep -v kill", "Bash"),
                              ("ps aux | grep app | head\nkill 4242", "Bash"),
                              ("tasklist | findstr app", "Bash"),
                              ("echo done \\\n  && kill 4242", "Bash"),
                              ('taskkill /F /FI "PID eq 5" /FI "IMAGENAME eq app.exe"', "Bash"),
                              ("Get-CimInstance Win32_UserProfile | Where-Object Special -eq $false | Remove-CimInstance",
                               "PowerShell"),
                              ("wmic useraccount where name='old' delete", "Bash"),
                              ("Invoke-CimMethod -Query \"SELECT * FROM Win32_Process WHERE ProcessId=4242\" "
                               "-MethodName Terminate", "PowerShell"),
                              ("$running = Get-Process app -ErrorAction SilentlyContinue\nif ($running) {\n"
                               "  Stop-Process -Id 4242\n}", "PowerShell"),
                              ('git commit -m "Stop {\nGet-Process app\nStop-Process -Id 5"', "Bash"),
                              ('taskkill /F /FI "PID eq $pid"', "PowerShell"),
                              ('taskkill //F //FI "PID eq $PID"', "Bash"),
                              ("try {\n  Get-Process app | Format-Table\n  Stop-Process -Id 4242\n} catch {}", "PowerShell"),
                              ("cleanup() {\n  pgrep -f vite\n  kill 4242\n}", "Bash"),
                              ("if (Get-Process app -ErrorAction SilentlyContinue) {\n  Stop-Process -Id 4242\n}",
                               "PowerShell"),
                              ("echo {\npgrep app\nkill 4242", "Bash"),
                              ("echo 100% {\npgrep app\nkill 4242\n}", "Bash"),
                              ("test -f x || {\n  pgrep app\n  kill 4242\n}", "Bash"),
                              ("wmic process list brief | grep -v delete", "Bash"),
                              ("Get-CimInstance Win32_Process -Filter \"ParentProcessId=4242\" | Remove-CimInstance",
                               "PowerShell"),
                              ("pgrep app | xargs sh -c 'echo \"kill $0\"'", "Bash"),
                              ("cat x.pid | xargs sh -c 'kill \"$0\"'", "Bash"),
                              ("cat x.pid | xargs -rn 1 sh -c 'kill \"$0\"'", "Bash"),
                              ("xargs echo sh -c 'pkill app' < x", "Bash"),
                              ("bash <<'EOF'\nkill 4242\nEOF", "Bash"),
                              ('grep -rl "taskkill /IM" docs | xargs grep -l bash', "Bash"),
                              ('grep -rl "taskkill /IM" docs | xargs bash -n', "Bash"),
                              ("find . -name 'pkill x' -exec grep -l bash {} +", "Bash"),
                              ('"taskkill /IM app.exe /F"\n| Set-Content n.txt', "PowerShell"),
                              ('"taskkill /IM app.exe /F"\niex "ls"', "PowerShell"),
                              ("@'\n| taskkill /IM app.exe | stops all |\n'@\n| Set-Content n.md", "PowerShell"),
                              ("cat > x.sh <<'EOF'\nls\nEOF\nbash x.sh; cat > n.md <<'EOF'\npkill app\nEOF", "Bash"),
                              ("bash x.sh\ncat > n.md <<'EOF'\npkill app\nEOF", "Bash")):
            with self.subTest(command=command):
                self.assertFalse(hook_module.kill_by_name(command, powershell=tool == "PowerShell"))

    def test_a_long_command_answers_fast(self):
        """In CPU time, and for each command: how busy the PC is does not count."""
        for command in ("git branch -d x; pkill-helper " + text for text in ("| bash; echo " + "a" * 100_000 + "( | bash", "env " * 25_000, "(" * 50_000, "((a " * 25_000, "$(" * 2_000, "{a," * 3_000, "\n" * 100_000,
                                                                              "\ncat <<E" * 12_000, "'" + "{ " * 50_000 + "'")):
            started = time.process_time()
            hook_module.kill_by_name(command)
            hook_module.parse_targets(command)
            self.assertLess(time.process_time() - started, 5, f"{command[:60]} …, {len(command)} characters")

    def test_a_lookup_of_a_kill_by_name_may_go_but_not_a_run_of_what_it_says(self):
        for command in ("command -v pkill", "command -V killall", "command -v pkill >/dev/null 2>&1 || echo no",
                        "ls; command -v pkill && echo yes", "if command -v killall; then ls; fi"):
            with self.subTest(command=command):
                self.assertFalse(hook_module.kill_by_name(command))
        for command in ('"$(command -v pkill)" -f node', 'x=$(command -v pkill); "$x" node', "command -v pkill | xargs -I{} {} node",
                        "command pkill node", "command -p pkill node", "command -v pkill && pkill node", "bash -c 'command -v pkill' | sh"):
            with self.subTest(command=command):
                self.assertTrue(hook_module.kill_by_name(command))

    def test_text_that_names_a_kill_by_name_may_go(self):
        for command in ('git commit -m "Never run taskkill /IM app.exe"',
                        'git commit -m "x; taskkill /IM app.exe"',
                        'git commit -m "Block kills by name\n\npkill app stops every app\n"',
                        'grep -E "pkill|killall" x',
                        "cat >> notes.md <<'EOF'\npkill app stops every app\nEOF"):
            with self.subTest(command=command):
                self.assertFalse(hook_module.kill_by_name(command))


if __name__ == "__main__":
    unittest.main()
