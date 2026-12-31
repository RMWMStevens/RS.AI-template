"""Runs `addons/vm/idle-off.sh check` with stand-ins for `ps` and `ss`: what keeps the VM on."""
import own_home  # noqa: F401  (first: the empty home of this run)

import os
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "idle-off.sh")
LEFT_BEHIND = "systemd\n(sd-pam)\ndbus-daemon\nadb\n"


@unittest.skipIf(os.name == "nt", "idle-off.sh runs in the Linux VM")
class IdleOffTests(unittest.TestCase):
    def check(self, agent=LEFT_BEHIND, root="/sbin/init\n", connection="", ps_extra=""):
        with tempfile.TemporaryDirectory() as folder:
            programs = {"ps": f'case "$*" in "-u agent"*) printf %s "$AGENT";; *) printf %s "$ROOT"; {ps_extra or ":"};; esac',
                        "ss": 'printf %s "$CONNECTION"'}
            for name, body in programs.items():
                path = os.path.join(folder, name)
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(f"#!/bin/bash\n{body}\n")
                os.chmod(path, 0o755)
            env = {**os.environ, "PATH": folder + os.pathsep + os.environ["PATH"], "AGENT": agent, "ROOT": root, "CONNECTION": connection}
            result = subprocess.run(["bash", SCRIPT, "check"], capture_output=True, text=True, encoding="utf-8", timeout=30, env=env)
            self.assertEqual(result.stderr, "")
            return result.stdout.strip()

    def test_nothing_runs(self):
        self.assertEqual(self.check(), "nothing")

    def test_a_connection_keeps_it_on(self):
        self.assertEqual(self.check(connection="0 0 10.77.0.2:22 10.77.0.1:50000\n"), "a connection from the PC")

    def test_a_program_of_the_user_keeps_it_on(self):
        self.assertEqual(self.check(agent=LEFT_BEHIND + "python\nclaude\npython\n"), "programs: claude python")

    def test_an_update_of_debian_keeps_it_on(self):
        self.assertEqual(self.check(root="/sbin/init\n/usr/bin/apt-get -y update\n"), "updates: apt-get")

    def test_the_service_that_only_waits_for_updates_does_not(self):
        waits = "/usr/bin/python3 /usr/share/unattended-upgrades/unattended-upgrade-shutdown --wait-for-signal\n"
        self.assertEqual(self.check(root=waits), "nothing")

    def test_it_does_not_find_its_own_search(self):
        # The real ps also lists the programs that the script started next to it, such as a grep in the same pipe
        real = shutil.which("ps")
        self.assertEqual(self.check(ps_extra=f"sleep 0.3; {real} -o args= --ppid $PPID"), "nothing")


if __name__ == "__main__":
    unittest.main()
