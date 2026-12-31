"""Tests for git-hooks/: the check on a push that git itself runs in a stage chat, with real git and repos of this PC only.
A fake `ssh` that starts the command here makes a bare repo look like a remote elsewhere.
Run from the RS.AI folder: python hooks/tests/run_parallel.py
"""
import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RS = os.path.dirname(os.path.dirname(KIT))
sys.path.insert(0, os.path.join(RS, "hooks", "tests"))
from git_fixture import copy_repos, remove_tree  # noqa: E402

os.environ.setdefault("RS_AUTOPILOT_HOME", tempfile.gettempdir().replace("\\", "/") + "/no-autopilot")
spec = importlib.util.spec_from_file_location("autopilot_push", os.path.join(KIT, "autopilot.py"))
ap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ap)
sys.path.append(os.path.join(KIT, "git-hooks"))
from item_hooks import ready  # noqa: E402
# Loads a script of RS.AI as its own process does, then runs the statements that follow
LOAD = ("import importlib.util, sys\ns = importlib.util.spec_from_file_location('tool', {!r})\n"
        "tool = importlib.util.module_from_spec(s); s.loader.exec_module(tool)\n")


class PushCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """The remote and the repo, built once: each test gets a copy."""
        cls.template = tempfile.mkdtemp(prefix="push-check-template-").replace("\\", "/")
        cls.addClassCleanup(remove_tree, cls.template)
        one = cls("commit")
        one.use(cls.template)
        one.git("init", "-q", "--bare", "-b", "main", one.remote, cwd=one.top)
        one.git("init", "-q", "-b", "main", one.repo, cwd=one.top)
        one.git("remote", "add", "origin", f"host:{one.remote}")
        one.commit()
        one.git("push", "-q", "origin", "main")
        one.git("switch", "-q", "-c", "feature/y")
        one.commit()

    def setUp(self):
        top = tempfile.mkdtemp(prefix="push-check-").replace("\\", "/")
        self.addCleanup(remove_tree, top)
        copy_repos(self.template, top)
        self.use(top)

    def use(self, top):
        self.top = top
        self.remote, self.repo, self.item = f"{self.top}/remote.git", f"{self.top}/repo", f"{self.top}/home/items/k"
        os.makedirs(self.item, exist_ok=True)
        self.on = Path(self.item, "autopilot.on")
        self.on.touch()
        Path(self.top, "ssh.sh").write_text('shift\neval "$@"\n', encoding="utf-8")
        plain = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_CONFIG_", "RS_STAGE_ITEM"))}
        plain |= {"GIT_SSH_COMMAND": f"sh {self.top}/ssh.sh", "GIT_SSH_VARIANT": "simple",
                  "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}
        plain |= {f"GIT_{who}_{what}": "t@example.test" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        self.plain = plain
        with unittest.mock.patch.object(ap, "HOME", f"{self.top}/home"):
            settings = json.loads(ap.chat_settings("k", "build"))
        self.chat = plain | settings["env"] | {"RS_AUTOPILOT_HOME": f"{top}/home"}
        self.ready() if os.path.exists(self.repo) else None

    def ready(self, folder=None):
        """What the guard does before each shell command of the chat."""
        ready(self.item, [folder or self.repo])

    def git(self, *args, env=None, cwd=None, ok=True):
        p = subprocess.run(["git", *args], cwd=cwd or self.repo, env=env or self.plain, capture_output=True, text=True, encoding="utf-8")
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def commit(self, env=None):
        return self.git("commit", "-q", "--allow-empty", "-m", "x", env=env)

    def push(self, *args, env=None):
        return self.git("push", *args, env=env or self.chat, ok=False)

    def own_hook(self, name, text, folder=None):
        path = Path(folder or f"{self.repo}/.git/hooks", name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{text}\n", encoding="utf-8", newline="\n")
        os.chmod(path, 0o755)

    def main_on_the_remote(self):
        return self.git("rev-parse", "main", cwd=self.remote).stdout

    def test_a_push_to_main_or_the_default_branch_is_refused(self):
        before = self.main_on_the_remote()
        for args in (("origin", "HEAD:main"), ("origin", "HEAD:refs/heads/master"), ("origin", "feature/y", "HEAD:main"), ("origin", ":main"),
                     (f"host:{self.remote}", "HEAD:main")):
            p = self.push(*args)
            self.assertNotEqual(p.returncode, 0, args)
            self.assertIn("main changes only through a PR", p.stderr, args)
        self.assertEqual(self.main_on_the_remote(), before)
        self.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        for remote in ("origin", f"host:{self.remote}"):  # a URL has no default branch of its own here
            self.assertIn("push to trunk", self.push(remote, "HEAD:trunk").stderr)

    def test_a_program_that_the_chat_wrote_cannot_push_main_either(self):
        script = Path(self.top, "x.py")
        script.write_text("import subprocess, sys\nsys.exit(subprocess.run(['git', 'pu' + 'sh', 'origin', 'HEAD:ma' + 'in']).returncode)\n")
        p = subprocess.run([sys.executable, str(script)], cwd=self.repo, env=self.chat, capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("BLOCKED by the RS Autopilot's pre-push check", p.stderr)

    def test_a_branch_of_its_own_goes_but_not_with_force(self):
        for args in (("-u", "origin", "HEAD"), ("origin", "feature/y"), ("origin", "HEAD:refs/heads/other")):
            p = self.push(*args)
            self.assertEqual(p.returncode, 0, p.stderr)
        self.git("commit", "-q", "--amend", "--allow-empty", "-m", "another")
        for args in (("--force", "origin", "feature/y"), ("--force-with-lease", "origin", "feature/y"), ("origin", "+feature/y")):
            self.assertIn("never force-push", self.push(*args).stderr, args)
        for args in (("origin", ":other"), ("origin", "--delete", "other"), ("--prune", "origin", "refs/heads/feature/*:refs/heads/*")):
            self.assertIn("a delete of ", self.push(*args).stderr, args)  # with a push after it, a forced push

    def test_a_branch_that_moved_on_the_remote_is_not_overwritten(self):
        self.push("origin", "feature/y")
        other = f"{self.top}/other"
        self.git("clone", "-q", "-b", "feature/y", f"host:{self.remote}", other, cwd=self.top)
        self.git("commit", "-q", "--allow-empty", "-m", "theirs", cwd=other)
        self.git("push", "-q", cwd=other)
        self.assertIn("Run `git fetch`", self.push("-f", "origin", "feature/y").stderr)  # a commit this repo has not seen

    def test_the_repos_own_hooks_still_run_with_their_arguments_and_input(self):
        log = f"{self.top}/log"
        self.own_hook("pre-push", f'echo "pre-push $1" >> {log}; cat >> {log}')
        self.own_hook("commit-msg", f'echo "commit-msg $(cat "$1")" >> {log}')
        self.own_hook("pre-commit", f'echo "pre-commit $PWD" >> {log}')
        self.ready()
        self.commit(self.chat)
        self.assertEqual(self.push("origin", "HEAD").returncode, 0)
        text = Path(log).read_text(encoding="utf-8")
        for part in ("pre-commit ", "commit-msg x", "pre-push origin", "refs/heads/feature/y"):
            self.assertIn(part, text)
        self.own_hook("pre-commit", "exit 1")
        self.assertNotEqual(self.git("commit", "--allow-empty", "-m", "y", env=self.chat, ok=False).returncode, 0)
        self.own_hook("pre-push", "exit 1")
        os.remove(f"{self.repo}/.git/hooks/pre-commit")
        self.commit()
        self.assertNotEqual(self.push("origin", "HEAD").returncode, 0)

    def test_the_hooks_folder_of_the_repo_counts(self):
        self.git("config", "core.hooksPath", "tools/hooks")
        os.makedirs(f"{self.repo}/tools")
        self.own_hook("pre-commit", "echo from-the-repo >&2; exit 1", f"{self.repo}/tools/hooks")
        self.ready()
        p = self.git("commit", "--allow-empty", "-m", "y", env=self.chat, ok=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("from-the-repo", p.stderr)

    def names(self):
        return set(os.listdir(f"{self.item}/git-hooks"))

    def test_only_the_hooks_that_the_repo_has_are_there(self):
        self.assertEqual(self.names(), {"pre-push"})  # so a commit starts none
        self.own_hook("commit-msg.sample", "exit 1")
        self.own_hook("Post-Commit", "exit 0")
        self.own_hook("reference-transaction", "exit 0")
        self.ready()
        self.assertEqual(self.names(), {"pre-push", "post-commit", "reference-transaction"})
        for path in Path(self.item, "git-hooks").iterdir():
            self.assertNotIn(b"\r", path.read_bytes(), path.name)
            self.assertTrue(os.access(path, os.X_OK), path.name)

    def guard(self, command, cwd=None):
        call = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.repo}
        p = subprocess.run([sys.executable, "-I", f"{KIT}/hooks/guard.py", "k", f"{self.top}/home", "build"], input=json.dumps(call),
                           env=self.chat, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_once_the_autopilot_lets_go_the_hooks_of_another_repo_run_and_nothing_blocks(self):
        self.on.rename(self.on.with_suffix(".off"))
        self.own_hook("pre-commit", "exit 0")
        for command in (f'cd "{self.repo}" && git commit -m x', f'git -C "{self.repo}" push origin main'):
            remove_tree(f"{self.item}/git-hooks")
            self.guard(command, self.top)
            self.assertEqual(self.names(), {"pre-push", "pre-commit"}, command)
        remove_tree(f"{self.item}/git-hooks")
        Path(self.item, "git-hooks").write_text("")  # no folder can be made there
        for command in ("ls", "git push origin main", "echo don't; git push"):
            self.guard(command)

    def test_the_guard_makes_the_hooks_before_a_shell_command_and_puts_them_back(self):
        remove_tree(f"{self.item}/git-hooks")

        guard = self.guard
        guard("ls")
        self.assertIn("main changes only", self.push("origin", "HEAD:main").stderr)
        Path(self.item, "git-hooks", "pre-push").write_text("#!/bin/sh\nexit 0\n")  # as `git lfs install --force` does
        Path(self.item, "git-hooks", "post-merge").write_text("#!/bin/sh\nexit 0\n")
        guard("ls")
        self.assertIn("main changes only", self.push("origin", "HEAD:main").stderr)
        self.assertEqual(self.names(), {"pre-push", "post-merge"})
        self.own_hook("pre-commit", "exit 0")
        self.own_hook("commit-msg", "exit 0")
        for command in (f'cd "{self.repo}" && npm test', f'git -C "{self.repo}" commit -m x'):  # the chat itself is elsewhere
            os.remove(f"{self.item}/git-hooks/pre-commit") if "pre-commit" in self.names() else None
            guard(command, self.top)
            self.assertEqual(self.names(), {"pre-push", "post-merge", "pre-commit", "commit-msg"}, command)
        self.on.rename(self.on.with_suffix(".off"))
        remove_tree(f"{self.item}/git-hooks")
        guard("ls")
        self.assertIn("pre-commit", self.names())  # the chat is mine again: the repo's own hooks still run

    def test_hooks_that_npm_puts_in_a_worktree_run_there(self):
        tree = f"{self.top}/tree"
        self.git("worktree", "add", "-q", "-b", "feature/z", tree)
        self.git("config", "core.hooksPath", ".husky/_", cwd=tree)  # in the settings that all worktrees share
        self.own_hook("pre-commit", "echo from-husky >&2; exit 1", f"{tree}/.husky/_")
        self.ready(tree)
        self.assertIn("from-husky", self.git("commit", "--allow-empty", "-m", "y", env=self.chat, cwd=tree, ok=False).stderr)
        self.commit(self.chat)  # the checkout has no such folder, and git runs nothing there

    def test_the_repos_hook_gets_the_input_as_git_gives_it(self):
        self.own_hook("pre-push", f'cat > "{self.top}/$1"')
        self.git("remote", "add", "plain", f"host:{self.remote}")
        for env, remote in ((self.plain, "plain"), (self.chat, "origin")):
            self.git("push", remote, "feature/y:refs/heads/up-to-date", env=env)  # the second time there is nothing to push
        self.assertEqual(Path(self.top, "origin").read_bytes(), b"")
        self.commit()
        self.push("origin", "feature/y")
        self.assertRegex(Path(self.top, "origin").read_bytes(), rb"^refs/heads/feature/y \w+ refs/heads/feature/y 0+\n$")

    @unittest.skipUnless(os.name == "nt", "git runs a hook without a #! line as a shell script on Linux, and so does the stage chat")
    def test_a_hook_of_the_repo_that_cannot_run_stops_git_and_says_so(self):
        self.own_hook("pre-commit", "")
        Path(self.repo, ".git/hooks/pre-commit").write_text("exit 0\n")
        self.ready()
        p = self.git("commit", "--allow-empty", "-m", "y", env=self.chat, ok=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("pre-commit cannot run", p.stderr)

    @unittest.skipUnless(not subprocess.run(["git", "lfs", "version"], capture_output=True).returncode, "no Git LFS")
    def test_a_push_uploads_the_files_of_git_lfs(self):
        """Git LFS puts its upload hook in a clone, but not next to a pre-push that is there already."""
        self.git("lfs", "track", "*.bin", env=self.chat)
        Path(self.repo, "a.bin").write_text("x")
        self.git("add", "-A", env=self.chat)
        self.git("commit", "-q", "-m", "lfs", env=self.chat)
        self.assertFalse(Path(self.repo, ".git/hooks/pre-push").exists())
        self.git("config", "lfs.url", f"file:///{self.remote.lstrip('/')}")
        p = self.push("origin", "feature/y")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue([f for f in Path(self.remote, "lfs", "objects").rglob("*") if f.is_file()], p.stderr)

    def test_once_the_autopilot_lets_go_a_push_to_main_goes(self):
        self.on.rename(self.on.with_suffix(".off"))
        self.assertEqual(self.push("origin", "HEAD:main").returncode, 0)

    def test_a_mark_that_something_took_away_is_no_letting_go(self):
        self.on.unlink()
        self.assertIn("main changes only through a PR", self.push("origin", "HEAD:main").stderr)
        with unittest.mock.patch.object(ap, "ITEMS", os.path.dirname(self.item)):
            ap.release_on("k")
        self.assertEqual(self.push("origin", "HEAD:main").returncode, 0)

    def test_a_check_that_cannot_run_stops_the_push(self):
        gone = self.chat | {"RS_STAGE_ITEM": f"{self.top}/nowhere"}
        self.assertNotEqual(self.push("origin", "HEAD:main", env=gone).returncode, 0)
        shadow = Path(self.top, "bin")  # a `python` that fails
        shadow.mkdir()
        self.own_hook("python", "exit 3", shadow)
        env = self.chat | {"PATH": f"{shadow}{os.pathsep}{os.environ['PATH']}"}
        self.assertNotEqual(self.push("origin", "feature/y", env=env).returncode, 0)

    def test_a_test_repo_on_this_pc_takes_a_push_to_main(self):
        self.git("remote", "add", "local", self.remote)
        self.assertEqual(self.push("local", "HEAD:main").returncode, 0)

    def test_the_loop_a_merge_and_a_revert_started_by_a_stage_chat_are_not_checked(self):
        """autopilot.py runs `merge`, `revert` and the loop. Its own git, and that of a program it starts, push main as they
        do from my own chat; a chat that it starts gets the check again from its settings."""
        code = LOAD.format(os.path.join(KIT, "autopilot.py")) + (
            f"code, out, err = tool.git({self.repo!r}, 'push', 'origin', 'HEAD:main')\nassert code == 0, err\n"
            f"import subprocess\nsubprocess.run(['git', 'commit', '-q', '--allow-empty', '-m', 'y'], cwd={self.repo!r}, check=True)\n"
            f"child = \"import subprocess; subprocess.run(['git', 'push', 'origin', 'HEAD:main'], cwd={self.repo!r}, check=True)\"\n"
            "subprocess.run([sys.executable, '-c', child], check=True)\n"
            "assert 'git-hooks' in tool.chat_settings('k', 'build')\n")
        p = subprocess.run([sys.executable, "-c", code], env=self.chat, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.main_on_the_remote(), self.git("rev-parse", "HEAD").stdout)

    def test_a_vibe_builder_cannot_push_main(self):
        item = {"key": "k", "vibe": {"worktree": self.repo}}
        with unittest.mock.patch.object(ap, "ITEMS", f"{self.top}/home/items"), \
                unittest.mock.patch.object(ap, "HOME", f"{self.top}/home"):
            env = self.plain | {k: v for k, v in ap.vibe_step_env(item).items()
                                if k.startswith(("GIT_CONFIG_", "RS_STAGE_ITEM"))}
        refused = self.push("origin", "HEAD:main", env=env)
        self.assertNotEqual(refused.returncode, 0, refused.stderr)
        self.assertEqual(self.push("origin", "feature/y", env=env).returncode, 0)

    def test_only_the_stage_chat_of_a_working_feature_is_kept_from_merge_and_the_like(self):
        code = LOAD.format(os.path.join(KIT, "autopilot.py")) + (
            "tool.sys.argv = ['autopilot.py', *sys.argv[1:]]\ntool.main()\n")
        env = self.chat | {"RS_AUTOPILOT_HOME": f"{self.top}/home"}

        def run(command, **extra):
            return subprocess.run([sys.executable, "-c", code, command, "k"], env=env | extra, capture_output=True,
                                  text=True, encoding="utf-8")

        for command in ("merge", "revert", "unhold", "drop", "add"):
            with self.subTest(command=command):
                p = run(command)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("Refused: the stage chat or builder of k", p.stderr)
        self.assertNotIn("Refused:", run("status").stderr)
        self.assertNotIn("Refused:", run("drop", RS_AUTOPILOT_HOME=f"{self.top}/other-home").stderr)  # a test's own home
        self.on.rename(Path(self.item, "autopilot.off"))
        self.assertNotIn("Refused:", run("drop").stderr)

    def test_the_free_commands_match_the_guards(self):
        sys.path.append(os.path.join(KIT, "hooks"))
        import guard
        self.assertEqual(ap.AUTOPILOT_FREE, guard.AUTOPILOT_FREE)

    def test_the_sync_of_my_rules_at_the_end_of_a_stage_chat_still_pushes_main(self):
        code = LOAD.format(os.path.join(RS, "hooks", "me-sync.py")) + (
            f"import subprocess\nsubprocess.run(['git', 'push', 'origin', 'HEAD:main'], cwd={self.repo!r}, env=tool.GIT_ENV, check=True)\n")
        p = subprocess.run([sys.executable, "-c", code], env=self.chat, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.main_on_the_remote(), self.git("rev-parse", "HEAD").stdout)


if __name__ == "__main__":
    unittest.main()
