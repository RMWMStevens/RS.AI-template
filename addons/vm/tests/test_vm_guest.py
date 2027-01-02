"""Runs the scripts of addons/vm that run as root in the VM, guest-setup.sh and guest-phones.sh: a copy with its system paths in a
temp folder, and stand-ins for every program that would change the computer."""
import own_home  # noqa: F401  (first: the empty home of this run)

import base64
import hashlib
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1]
PATHS = ("/tmp", "/var/log", "/var/lib/rs-vm", "/etc/rs-ai", "/etc/systemd/system", "/etc/tmpfiles.d",
         "/etc/audit", "/etc/apt", "/etc/ssh", "/usr/share/keyrings", "/usr/sbin", "/dev/shm", "/home/agent")
# All in one pass, so no replacement matches inside the temp folder's own name. A path only: not `tmp.mount.d`
PATH_PATTERN = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, PATHS))})(?![\w.])")
GH_KEY_SHA = "6084d5d7bd8e288441e0e94fc6275570895da18e6751f70f057485dc2d1a811b"  # the pin in guest-setup.sh
TEST_KEY_SHA = hashlib.sha256(b"fake keyring\n").hexdigest()  # what the curl stand-in writes

# Each stand-in writes what it was asked to $T/calls
STAND_INS = {
    "apt-get": """echo "apt $*" >>"$T/calls"
case " $* " in
    *' install '*)
        case " $* " in *' gh '*) [ -z "$GH_INSTALL_FAILS" ] || exit 1;; esac
        case " $* " in
            *google-chrome-stable.*.deb*)
                [ -z "$CHROME_INSTALL_FAILS" ] || exit 1
                echo google-chrome-stable >>"$T/installed";;
        esac
        for a; do echo "$a" >>"$T/installed"; done;;
esac""",
    "dpkg-query": """grep -qx -- "${@: -1}" "$T/installed" 2>/dev/null && printf 'install ok installed' || exit 1""",
    "dpkg": """echo "dpkg $*" >>"$T/calls"
case "$*" in *--print-architecture*) echo amd64;; esac""",
    "runuser": """echo "runuser $4" >>"$T/calls"
HOME="$T/home/agent" bash -c "$4" """,
    "claude": 'echo "claude $*" >>"$T/calls"',
    "systemctl": 'echo "systemctl $*" >>"$T/calls"',
    "mount": 'echo "mount $*" >>"$T/calls"',
    "adb": 'echo "adb $*" >>"$T/calls"',
    "pkill": 'echo "pkill $*" >>"$T/calls"',
    "augenrules": 'echo "augenrules $*" >>"$T/calls"',
    "curl": """echo "curl $*" >>"$T/calls"
args="$*"  # saved first: the loop below shifts the arguments away
out=
while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift 2;; *) shift;; esac; done
case "$args" in
    *cli.github.com/packages/githubcli-archive-keyring.gpg*) printf 'fake keyring\\n' >"$out";;
    *packages.microsoft.com*) printf 'deb\\n' >"$out";;
    *dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb*) printf 'fake chrome deb\\n' >"$out";;
    *mistral.ai/vibe/install.sh*) printf '#!/bin/bash\\n' >"$T/bin/vibe"; chmod +x "$T/bin/vibe";;
esac""",
    "dotnet": """echo "dotnet $*" >>"$T/calls"
if [ "$1 $2" = "tool list" ]; then cat "$T/tools" 2>/dev/null; fi
if [ "$1 $2" = "tool update" ] && ! grep -qi "^powershell" "$T/tools" 2>/dev/null; then
    echo "dotnet tool update requires an installed powershell tool" >&2
    exit 1
fi
if [ "$1 $2" = "tool install" ] || [ "$1 $2" = "tool update" ]; then
    version=
    while [ $# -gt 0 ]; do case $1 in --version) version=$2; shift 2;; *) shift;; esac; done
    echo "powershell      $version        pwsh" >"$T/tools"
fi""",
    "install": """args=()
while [ $# -gt 0 ]; do
    case $1 in -o|-g) shift 2;; *) args+=("$1"); shift;; esac
done
exec /usr/bin/install "${args[@]}" """,
}


@unittest.skipIf(os.name == "nt", "these scripts run in the Linux VM")
class GuestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        for name, body in STAND_INS.items():
            path = self.temp / "bin" / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
            path.chmod(0o755)
        for folder in (*PATHS, "/home/agent"):
            (self.temp / folder.lstrip("/")).mkdir(parents=True, exist_ok=True)
        # What the base block edits or writes beside the stand-ins
        (self.temp / "etc/audit/rules.d").mkdir(parents=True, exist_ok=True)
        (self.temp / "etc/audit/auditd.conf").write_text("flush = INCREMENTAL_ASYNC\nmax_log_file = 8\nnum_logs = 5\n", encoding="utf-8")
        (self.temp / "etc/ssh/sshd_config.d").mkdir(parents=True, exist_ok=True)
        (self.temp / "etc/apt/sources.list.d").mkdir(parents=True, exist_ok=True)
        sshd = self.temp / "usr/sbin/sshd"
        sshd.write_text('#!/bin/bash\necho "sshd $*" >>"$T/calls"\n', encoding="utf-8")
        sshd.chmod(0o755)

    def run_script(self, name, *args, expect=0, keyring_ok=True, **env):
        """Returns what the stand-ins were asked."""
        text = (ADDON / name).read_text(encoding="utf-8")
        text = PATH_PATTERN.sub(lambda m: self.temp.as_posix() + m[0], text)
        if keyring_ok:  # the curl stand-in writes a fake keyring: pin its hash instead of GitHub's
            text = text.replace(GH_KEY_SHA, TEST_KEY_SHA)
        copy = self.temp / name
        copy.write_text(text, encoding="utf-8")
        calls = self.temp / "calls"
        calls.unlink(missing_ok=True)
        done = subprocess.run(["bash", str(copy), *args], capture_output=True, text=True, timeout=60,
                              env={**os.environ, "PATH": f"{self.temp / 'bin'}:{os.environ['PATH']}", "T": str(self.temp), **env})
        log = self.temp / "var" / "log" / "rs-vm-setup.log"
        self.assertEqual(done.returncode, expect, done.stdout + done.stderr + (log.read_text() if log.exists() else ""))
        return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    def read(self, path):
        return (self.temp / path).read_text(encoding="utf-8")

    def test_a_vm_that_is_there_gets_what_it_lacks_once(self):
        calls = self.run_script("guest-setup.sh", "adb", "android")
        installed = " ".join(c for c in calls if c.startswith("apt "))
        for package in ("adb", "openjdk-21-jdk-headless", "g++", "make", "libc6-dev"):
            self.assertIn(f" {package}", installed)
        self.assertNotIn("auditd", installed)  # that is the base, of the first start only
        self.assertFalse((self.temp / "var" / "lib" / "rs-vm" / "state").exists())
        self.assertEqual(self.read("home/agent/Android/Sdk/licenses/android-sdk-license"),
                         "\n24333f8a63b6825ea9c5514f83c2829b004d1fee\n")

        again = self.run_script("guest-setup.sh", "adb", "android")
        self.assertEqual([c for c in again if c.startswith("apt ")], [])
        self.assertEqual(self.read("home/agent/Android/Sdk/licenses/android-sdk-license").count("24333f"), 1)
        self.assertEqual(self.read("home/agent/.profile").count("export ANDROID_HOME="), 1)
        # Else Gradle's process keeps the VM on for 3 hours after a build
        self.assertEqual(self.read("home/agent/.gradle/gradle.properties"), "org.gradle.daemon.idletimeout=600000\n")

    def test_no_switch_installs_nothing(self):
        self.assertEqual(self.run_script("guest-setup.sh"), [])

    def test_the_dotnet_switch_sets_the_agent_folder_and_powershell(self):
        calls = self.run_script("guest-setup.sh", "dotnet")
        installed = " ".join(c for c in calls if c.startswith("apt "))
        self.assertIn(" dotnet-sdk-10.0", installed)  # the apt SDK stays as the base
        self.assertTrue((self.temp / "var/lib/rs-vm/dotnet").is_file())  # the mark of -DotNet
        profile = self.read("home/agent/.profile")
        self.assertIn('[ -x "$HOME/.dotnet/dotnet" ] && export DOTNET_ROOT="$HOME/.dotnet"', profile)
        self.assertIn('PATH="$HOME/.dotnet:$HOME/.dotnet/tools:$PATH"', profile)
        self.assertIn("dotnet tool install --global powershell --version 7.6.11", calls)
        self.assertEqual([c for c in calls if c.startswith("dotnet tool update")], [])

        again = self.run_script("guest-setup.sh", "dotnet")
        self.assertEqual(self.read("home/agent/.profile").count("DOTNET_ROOT"), 1)
        self.assertEqual(self.read("home/agent/.profile").count(".dotnet/tools"), 1)
        self.assertEqual([c for c in again if c.startswith(("dotnet tool install", "dotnet tool update"))], [])
        self.assertEqual([c for c in again if c.startswith("apt ")], [])  # the SDK is there

    def test_an_older_powershell_is_updated_and_then_left_alone(self):
        (self.temp / "tools").write_text("powershell      7.5.4        pwsh\n", encoding="utf-8")

        calls = self.run_script("guest-setup.sh", "dotnet")
        self.assertIn("dotnet tool update --global powershell --version 7.6.11 --allow-downgrade", calls)
        self.assertEqual([c for c in calls if c.startswith("dotnet tool install")], [])

        again = self.run_script("guest-setup.sh", "dotnet")
        self.assertEqual([c for c in again if c.startswith(("dotnet tool install", "dotnet tool update"))], [])

    def test_a_newer_powershell_is_downgraded_and_then_left_alone(self):
        (self.temp / "tools").write_text("powershell      7.7.1        pwsh\n", encoding="utf-8")

        calls = self.run_script("guest-setup.sh", "dotnet")
        self.assertIn("dotnet tool update --global powershell --version 7.6.11 --allow-downgrade", calls)
        self.assertEqual(self.read("tools"), "powershell      7.6.11        pwsh\n")

        again = self.run_script("guest-setup.sh", "dotnet")
        self.assertEqual([c for c in again if c.startswith(("dotnet tool install", "dotnet tool update"))], [])

    def test_gh_comes_from_githubs_own_packages_with_its_key_checked(self):
        calls = self.run_script("guest-setup.sh", "base")
        self.assertTrue(any("cli.github.com/packages/githubcli-archive-keyring.gpg" in c for c in calls), calls)
        self.assertTrue((self.temp / "usr/share/keyrings/githubcli-archive-keyring.gpg").is_file())
        source = self.read("etc/apt/sources.list.d/github-cli.list")
        self.assertIn("https://cli.github.com/packages stable main", source)
        self.assertIn("signed-by=", source)
        self.assertTrue(any(c.endswith(" install -y --no-install-recommends gh") for c in calls), calls)
        self.assertTrue((self.temp / "var/lib/rs-vm/gh").is_file())  # the mark is written after the install
        first = next(c for c in calls if c.startswith("apt ") and " install " in c)
        self.assertNotIn(" gh", first)  # Debian's gh is not in the base packages any more

    def test_a_gh_install_that_fails_is_tried_again_on_the_next_run(self):
        self.run_script("guest-setup.sh", "base", expect=1, GH_INSTALL_FAILS="1")
        # No mark: the source list file alone is not the sign that the newer gh is there, so the next run tries again
        self.assertFalse((self.temp / "var/lib/rs-vm/gh").exists())
        calls = self.run_script("guest-setup.sh", "base")
        self.assertTrue(any(c.endswith(" install -y --no-install-recommends gh") for c in calls), calls)
        self.assertTrue((self.temp / "var/lib/rs-vm/gh").is_file())

    def test_claude_installs_chrome_and_keeps_chromium(self):
        calls = self.run_script("guest-setup.sh", "claude")
        download = next(c for c in calls if "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb" in c)
        installer = re.search(r" -o (\S+) ", download).group(1)
        self.assertRegex(installer, rf"^{re.escape(str(self.temp))}/tmp/google-chrome-stable\.[A-Za-z0-9]+\.deb$")
        self.assertFalse(Path(installer).exists())
        self.assertTrue(any(c.endswith(f" install -y --no-install-recommends {installer}") for c in calls), calls)
        installed = " ".join(c for c in calls if c.startswith("apt "))
        self.assertIn(" chromium ", f" {installed} ")
        self.assertIn(" chromium-headless-shell ", f" {installed} ")

        again = self.run_script("guest-setup.sh", "claude")
        self.assertEqual([c for c in again if c.startswith("apt ") or "dl.google.com" in c], [])

    def test_a_chrome_install_that_fails_is_tried_again_on_the_next_run(self):
        failed_calls = self.run_script("guest-setup.sh", "base", "claude", expect=1, CHROME_INSTALL_FAILS="1")
        download = next(c for c in failed_calls if "dl.google.com" in c)
        installer = re.search(r" -o (\S+) ", download).group(1)
        self.assertRegex(installer, rf"^{re.escape(str(self.temp))}/tmp/google-chrome-stable\.[A-Za-z0-9]+\.deb$")
        self.assertFalse(Path(installer).exists())
        calls = self.run_script("guest-setup.sh", "base", "claude")
        download = next(c for c in calls if "dl.google.com" in c)
        installer = re.search(r" -o (\S+) ", download).group(1)
        self.assertTrue(any(c.endswith(f" install -y --no-install-recommends {installer}") for c in calls), calls)
        self.assertFalse(Path(installer).exists())

    def test_chrome_is_not_installed_without_claude(self):
        calls = self.run_script("guest-setup.sh", "base")
        self.assertFalse(any("dl.google.com" in c or "google-chrome-stable" in c for c in calls), calls)

    def test_a_keyring_that_does_not_match_its_hash_stops_the_setup(self):
        self.run_script("guest-setup.sh", "base", expect=1, keyring_ok=False)
        self.assertIn("does not match its published sha256", self.read("var/log/rs-vm-setup.log"))
        self.assertFalse((self.temp / "etc/apt/sources.list.d/github-cli.list").exists())
        # The ERR trap writes the state, so Wait-Guest stops with the cause instead of waiting 40 minutes
        self.assertIn("failed at line", self.read("var/lib/rs-vm/state"))

    def test_the_log_of_commands_leaves_the_writing_to_linux(self):
        calls = self.run_script("guest-setup.sh", "base")
        self.assertEqual(self.read("etc/audit/auditd.conf"), "flush = NONE\nmax_log_file = 50\nnum_logs = 10\n")
        rules = self.read("etc/audit/rules.d/rs-vm.rules").splitlines()
        self.assertEqual(rules[:2], ["-a always,exclude -F msgtype=PATH", "-a always,exclude -F msgtype=PROCTITLE"])
        self.assertRegex(rules[2], r"^-a always,exit -F arch=b64 -S execve -F auid=\d+ -k agent$")
        self.assertLess(calls.index("pkill -HUP -x auditd"), calls.index("augenrules --load"))

    def test_the_base_can_run_again_without_duplicates(self):
        self.run_script("guest-setup.sh", "base")
        calls = self.run_script("guest-setup.sh", "base")
        self.assertEqual(self.read("home/agent/.profile").count("COLORTERM"), 1)
        self.assertEqual([c for c in calls if "mistral.ai/vibe/install.sh" in c], [])  # Vibe is there
        self.assertEqual([c for c in calls if c.startswith("apt ")], [])  # every package is there
        self.assertEqual(self.read("var/lib/rs-vm/state"), "ready\n")

    def test_tmp_gets_4_gb_and_the_cleaner_runs_each_hour_on_dev_shm(self):
        calls = self.run_script("guest-setup.sh", "base")
        top = self.temp.as_posix()
        self.assertIn("nodev,size=4G,nr_inodes=1m\n", self.read("etc/systemd/system/tmp.mount.d/rs-vm.conf"))
        rules = self.read("etc/tmpfiles.d/rs-vm.conf").splitlines()
        self.assertEqual(rules, [f"e {top}/dev/shm - - - 24h", f"x {top}/tmp/rs-ap"])
        self.assertFalse((self.temp / "etc/tmpfiles.d/tmp.conf").exists())  # /tmp keeps Debian's own rule
        self.assertEqual(self.read("etc/systemd/system/systemd-tmpfiles-clean.timer.d/rs-vm.conf"),
                         "[Timer]\nOnBootSec=\nOnBootSec=15min\nOnUnitActiveSec=1h\n")
        # The new units are read before the running VM gets the size and the timer
        steps = ["systemctl daemon-reload", f"mount -o remount,size=4G {top}/tmp",
                 "systemctl restart systemd-tmpfiles-clean.timer"]
        self.assertEqual([c for c in calls if c in steps], steps)

    def test_the_devices_and_the_key_go_in_and_out(self):
        keys = {"adbkey": base64.b64encode(b"private\n").decode(), "adbkeypub": base64.b64encode(b"public\n").decode()}
        calls = self.run_script("guest-phones.sh", "15555:Acme_P1", "15556:AB-T100", **keys)
        self.assertEqual(self.read("etc/rs-ai/phones"), "10.77.0.1:15555 Acme_P1\n10.77.0.1:15556 AB-T100\n")
        self.assertEqual(self.read("home/agent/.android/adbkey"), "private\n")
        self.assertEqual((self.temp / "home/agent/.android/adbkey").stat().st_mode & 0o777, 0o600)
        unit = self.read("etc/systemd/system/adb-phones.service")
        for port in (15555, 15556):
            self.assertIn(f"ExecStart=-/usr/bin/adb connect 10.77.0.1:{port}\n", unit)
        self.assertIn("systemctl enable --now adb-server.service", calls)
        # The timer waits for the approval: a new connection would ask the device again
        self.assertNotIn("systemctl enable --now adb-phones.timer", calls)

        calls = self.run_script("guest-phones.sh")
        self.assertIn("systemctl disable --now adb-phones.timer adb-server.service", calls)
        self.assertFalse((self.temp / "etc" / "rs-ai" / "phones").exists())
        self.assertEqual(list((self.temp / "etc" / "systemd" / "system").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
