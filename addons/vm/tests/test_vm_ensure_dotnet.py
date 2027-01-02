"""Tests for addons/vm/ensure-dotnet.sh: a copy with /var/lib/rs-vm in a temp folder, a fake home, and stand-ins for curl
and for the installer it downloads, so no SDK is really installed."""
import own_home  # noqa: F401  (first: the empty home of this run)

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]

CURL = """#!/bin/bash
echo "curl $*" >>"$T/calls"
out=
while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift 2;; *) shift;; esac; done
cp "$T/fake-installer.sh" "$out"
"""

FAKE_INSTALLER = """#!/bin/bash
echo "installer $*" >>"$T/calls"
dir=; json=
while [ $# -gt 0 ]; do case $1 in --install-dir) dir=$2; shift 2;; --jsonfile) json=$2; shift 2;; *) shift;; esac; done
version=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["sdk"]["version"])' "$json")
if [ -n "${INSTALL_SLEEP:-}" ]; then sleep "$INSTALL_SLEEP"; fi
mkdir -p "$dir/sdk/$version" "$dir/shared/Microsoft.NETCore.App/$version"
cp "$T/fake-dotnet.sh" "$dir/dotnet"
chmod +x "$dir/dotnet"
printf 'runtime\\n' >"$dir/shared/Microsoft.NETCore.App/$version/runtime.txt"
if [ -n "$INSTALL_FAILS" ]; then
    printf 'partial\\n' >"$dir/shared/Microsoft.NETCore.App/$version/partial.txt"
    exit 1
fi
"""

FAKE_DOTNET = """#!/bin/bash
echo "dotnet $*" >>"$T/calls"
if [ "$1" = "workload" ]; then pwd >>"$T/pwds"; fi
if [ "$1 $2" = "workload list" ]; then
    cat "$T/workloads" 2>/dev/null
fi
if [ "$1 $2" = "workload --version" ]; then
    if [ -n "${WORKLOAD_VERSION_EMPTY:-}" ]; then exit 0; fi
    if [ -f "$T/workload-version" ]; then cat "$T/workload-version"; else
        python3 -c 'import json; print(json.load(open("global.json", encoding="utf-8"))["sdk"]["version"])'
    fi
fi
if [ "$1 $2" = "workload install" ]; then
    printf '%s %s\\n' "$3" "$5" >>"$T/workloads"
    printf '%s\\n' "$5" >"$T/workload-version"
fi
"""


@unittest.skipIf(os.name == "nt", "this script runs in the Linux VM")
class EnsureDotnetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        self.home = self.temp / "home"
        self.home.mkdir()
        (self.temp / "var/lib/rs-vm").mkdir(parents=True)
        (self.temp / "bin").mkdir()
        for name, body in (("curl", CURL), ("fake-installer.sh", FAKE_INSTALLER), ("fake-dotnet.sh", FAKE_DOTNET)):
            path = self.temp / ("bin/" + name if name == "curl" else name)
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)

    def script_copy(self, mark=True):
        text = (ADDON / "ensure-dotnet.sh").read_text(encoding="utf-8")
        text = text.replace("/var/lib/rs-vm", (self.temp / "var/lib/rs-vm").as_posix())
        copy = self.temp / "ensure-dotnet.sh"
        copy.write_text(text, encoding="utf-8")
        if mark:
            (self.temp / "var/lib/rs-vm/dotnet").write_text("", encoding="utf-8")
        return copy

    def environment(self, **env):
        return {**os.environ, "HOME": str(self.home), "T": str(self.temp),
                "PATH": f"{self.temp / 'bin'}:{os.environ['PATH']}", **env}

    def run_script(self, *args, mark=True, **env):
        copy = self.script_copy(mark)
        calls = self.temp / "calls"
        calls.unlink(missing_ok=True)
        done = subprocess.run(["bash", str(copy), *args], capture_output=True, text=True, timeout=60,
                              env=self.environment(**env))
        return done, (calls.read_text(encoding="utf-8").splitlines() if calls.exists() else [])

    def repo(self, name="AppOne", pin='"version": "10.0.405"'):
        folder = self.home / "dev" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "global.json").write_text('{"sdk": {%s, "rollForward": "disable"}}\n' % pin, encoding="utf-8")
        return folder

    def test_without_the_mark_nothing_happens(self):
        done, calls = self.run_script(str(self.repo()), mark=False)
        self.assertEqual((done.returncode, calls), (0, []))

    def test_a_repo_without_a_global_json_is_left_alone(self):
        folder = self.home / "dev" / "Plain"
        folder.mkdir(parents=True)
        done, calls = self.run_script(str(folder))
        self.assertEqual((done.returncode, calls), (0, []))

    def test_a_global_json_without_a_version_is_left_alone(self):
        done, calls = self.run_script(str(self.repo(pin='"rollForward": "latestMajor"')))
        self.assertEqual((done.returncode, calls), (0, []))

    def test_a_malformed_sdk_or_version_fails_loudly(self):
        fragments = (
            '"sdk": false', '"sdk": 0', '"sdk": ""', '"sdk": []', '"sdk": null', '"sdk": "bad"',
            '"sdk": {"version": false}', '"sdk": {"version": 0}', '"sdk": {"version": []}',
            '"sdk": {"version": null}',
        )
        for fragment in fragments:
            with self.subTest(fragment=fragment):
                repo = self.repo()
                (repo / "global.json").write_text("{%s}\n" % fragment, encoding="utf-8")
                done, calls = self.run_script(str(repo))
                self.assertEqual(done.returncode, 1)
                self.assertIn("cannot read sdk.version", done.stderr)
                self.assertEqual(calls, [])

    def test_only_the_sdk_version_is_the_pin(self):
        repo = self.repo()
        (repo / "global.json").write_text('{"version": "../outside", "sdk": {"version": "10.0.405"}}\n', encoding="utf-8")
        done, _ = self.run_script(str(repo))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.home / ".dotnet/sdk/10.0.405/.rs-installed").is_file())

    def test_a_malicious_pin_deletes_nothing(self):
        repo = self.repo(pin='"version": "../../outside"')
        outside = self.home / "outside"
        outside.mkdir()
        sentinel = outside / "keep.txt"
        sentinel.write_text("keep\n", encoding="utf-8")
        done, calls = self.run_script(str(repo))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("unsafe sdk.version", done.stderr)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep\n")
        self.assertEqual(calls, [])

    def test_a_pin_that_is_not_installed_is_installed_with_its_workloads(self):
        done, calls = self.run_script(str(self.repo()), "wasm-tools")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(any(c.startswith("curl ") for c in calls), calls)
        expected = f"installer --jsonfile {self.home}/dev/AppOne/global.json --install-dir {self.home}/.dotnet-staging"
        self.assertIn(expected, calls)
        self.assertTrue((self.home / ".dotnet/sdk/10.0.405/.rs-installed").is_file())
        self.assertIn("dotnet workload install wasm-tools --version 10.0.405", calls)

    def test_a_second_run_installs_nothing_again(self):
        self.run_script(str(self.repo()), "wasm-tools")
        done, calls = self.run_script(str(self.repo()), "wasm-tools")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([c for c in calls if c.startswith(("curl ", "installer "))], [])
        self.assertIn("dotnet workload --version", calls)
        self.assertEqual([c for c in calls if "workload install" in c], [])

    def test_an_empty_workload_version_fails_loudly(self):
        done, calls = self.run_script(str(self.repo()), "wasm-tools", WORKLOAD_VERSION_EMPTY="1")
        self.assertEqual(done.returncode, 1)
        self.assertIn("dotnet workload --version returned no version", done.stderr)
        self.assertEqual([c for c in calls if "workload install" in c], [])

    def test_a_failed_install_is_removed_and_tried_again(self):
        repo = self.repo()
        done, _ = self.run_script(str(repo), INSTALL_FAILS="1")
        self.assertEqual(done.returncode, 1)
        sdk = self.home / ".dotnet/sdk/10.0.405"
        self.assertFalse(sdk.exists(), "the failed staging install is not copied into ~/.dotnet")
        sdk.mkdir(parents=True)  # an interrupted copy of an earlier run
        stale = sdk / "stale-file"
        stale.write_text("partial\n", encoding="utf-8")

        done, calls = self.run_script(str(repo))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(stale.exists(), "the unmarked folder is removed before the second install")
        self.assertTrue((sdk / ".rs-installed").is_file())
        self.assertEqual(len([c for c in calls if c.startswith("installer ")]), 1, calls)

    def test_a_failed_install_leaves_no_partial_shared_folder(self):
        repo = self.repo()
        done, _ = self.run_script(str(repo), INSTALL_FAILS="1")
        self.assertEqual(done.returncode, 1)
        shared = self.home / ".dotnet/shared/Microsoft.NETCore.App/10.0.405"
        self.assertFalse(shared.exists(), "the partial runtime stays in the staging folder")

        done, calls = self.run_script(str(repo))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((shared / "runtime.txt").is_file())
        self.assertFalse((shared / "partial.txt").exists())
        self.assertTrue((self.home / ".dotnet/sdk/10.0.405/.rs-installed").is_file())
        self.assertEqual(list(self.home.glob(".dotnet-staging.*")), [])

    def test_stale_install_paths_are_removed_before_a_new_install(self):
        stale = self.home / ".dotnet-staging.stale"
        stale.mkdir()
        (stale / "partial.txt").write_text("partial\n", encoding="utf-8")
        (self.home / ".dotnet-staging").mkdir()
        temporary = self.home / ".cache/rs-vm/dotnet-install.tmp.stale"
        temporary.parent.mkdir(parents=True)
        temporary.write_text("partial\n", encoding="utf-8")

        done, _ = self.run_script(str(self.repo()))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(list(self.home.glob(".dotnet-staging*")), [])
        self.assertEqual(list(temporary.parent.glob("dotnet-install.tmp.*")), [])
        self.assertTrue((self.home / ".dotnet/sdk/10.0.405/.rs-installed").is_file())

    def test_a_stale_installer_file_is_downloaded_again(self):
        # A cached partial download must never run: while the SDK is missing, the installer is fetched again
        installer = self.home / ".cache/rs-vm/dotnet-install.sh"
        installer.parent.mkdir(parents=True)
        installer.write_text("#!/bin/bash\nexit 1\n", encoding="utf-8")
        done, calls = self.run_script(str(self.repo()))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(any(c.startswith("curl ") for c in calls), calls)
        self.assertEqual(installer.read_text(encoding="utf-8"),
                         (self.temp / "fake-installer.sh").read_text(encoding="utf-8"))
        self.assertTrue((self.home / ".dotnet/sdk/10.0.405/.rs-installed").is_file())

    def test_two_processes_share_one_install_and_one_complete_download(self):
        repo = self.repo()
        copy = self.script_copy()
        env = self.environment(INSTALL_SLEEP="1")
        processes = [subprocess.Popen(["bash", str(copy), str(repo)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True, env=env) for _ in range(2)]
        results = [p.communicate(timeout=60) + (p.returncode,) for p in processes]
        self.assertEqual([r[2] for r in results], [0, 0], results)
        calls = (self.temp / "calls").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len([c for c in calls if c.startswith("installer ")]), 1, calls)
        downloads = [c for c in calls if c.startswith("curl ")]
        self.assertEqual(len(downloads), 1, calls)
        temporary = Path(downloads[0].split(" -o ", 1)[1])
        self.assertNotEqual(temporary, self.home / ".cache/rs-vm/dotnet-install.sh")
        self.assertFalse(temporary.exists(), "the temporary file was renamed")
        installer = self.home / ".cache/rs-vm/dotnet-install.sh"
        self.assertEqual(installer.read_text(encoding="utf-8"), (self.temp / "fake-installer.sh").read_text(encoding="utf-8"))
        self.assertEqual(list(installer.parent.glob("dotnet-install.tmp.*")), [])
        self.assertTrue((self.home / ".dotnet/sdk/10.0.405/.rs-installed").is_file())

    def test_two_pins_stand_side_by_side(self):
        self.run_script(str(self.repo()))
        other = self.repo(name="AppTwo", pin='"version": "10.0.404"')
        done, calls = self.run_script(str(other))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.home / ".dotnet/sdk/10.0.405/.rs-installed").is_file())
        self.assertTrue((self.home / ".dotnet/sdk/10.0.404/.rs-installed").is_file())

    def test_a_new_pin_in_the_same_band_installs_the_workload_at_its_set(self):
        self.run_script(str(self.repo()), "wasm-tools")
        other = self.repo(name="AppTwo", pin='"version": "10.0.406"')
        done, calls = self.run_script(str(other), "wasm-tools")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("dotnet workload install wasm-tools --version 10.0.406", calls)
        self.assertEqual((self.temp / "workload-version").read_text(encoding="utf-8").strip(), "10.0.406")

    def test_the_workload_commands_run_in_the_repo_folder(self):
        self.run_script(str(self.repo()))  # the first pin, without a workload
        other = self.repo(name="AppTwo", pin='"version": "10.0.404"')
        done, _ = self.run_script(str(other), "wasm-tools")
        self.assertEqual(done.returncode, 0, done.stderr)
        # dotnet picks its SDK from the global.json of the folder it runs in, so both workload commands run in the
        # repo, not in the folder of the caller (builder-repos runs in ~/dev/RS.AI, which has no global.json)
        self.assertEqual((self.temp / "pwds").read_text(encoding="utf-8").splitlines(), [str(other), str(other), str(other)])


if __name__ == "__main__":
    unittest.main()
