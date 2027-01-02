"""Tests for addons/vm/vm_pictures.py: which files of a VM get a place on this PC. No VM and no network."""

import own_home  # noqa: F401  (first: the empty home of this run)

import importlib.util
import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "vm_pictures.py"
spec = importlib.util.spec_from_file_location("vm_pictures", SCRIPT)
pictures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pictures)


def tar_of(files, link=None):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        for name, body in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
        if link:
            info = tarfile.TarInfo(link)
            info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tar.addfile(info)
    return data.getvalue()


class VmPicturesTest(unittest.TestCase):
    def saved(self, files, link=None):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "a" / "box"
            pictures.save(tar_of(files, link), folder)
            return sorted(p.relative_to(tmp).as_posix() for p in Path(tmp).rglob("*") if p.is_file())

    def test_pictures_keep_their_feature_folder(self):
        self.assertEqual(self.saved({"./feature-1/built.webp": b"x", "./feature-1/notes.md": b"x"}), ["a/box/feature-1/built.webp"])

    def test_no_name_leads_outside_the_folder(self):
        names = {"../../out.png": b"x", "/etc/abs.png": b"x", "C:/Windows/c.png": b"x", "..\\..\\back.png": b"x", "a:stream.png": b"x"}
        for path in self.saved(names):
            self.assertTrue(path.startswith("a/box/"), path)

    @unittest.skipIf(os.name == "nt", "the command runs in the Linux VM")
    def test_a_file_that_changes_while_tar_reads_it_is_no_failure(self):
        with mock.patch.object(pictures.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=b"")) as run:
            pictures.fetch("box", 1)
        remote = run.call_args.args[0][-1]
        for tar_exit, fails in ((1, False), (2, True)):
            with self.subTest(tar_exit=tar_exit), tempfile.TemporaryDirectory() as home:
                (Path(home) / ".rs-autopilot" / "items").mkdir(parents=True)
                (Path(home) / "tar").write_text(f"#!/bin/sh\ncat >/dev/null\nexit {tar_exit}\n", encoding="utf-8")
                (Path(home) / "tar").chmod(0o755)
                done = subprocess.run(["bash", "-c", remote], capture_output=True, timeout=60,
                                      env={**os.environ, "HOME": home, "PATH": f"{home}:{os.environ['PATH']}"})
                self.assertEqual(done.returncode != 0, fails, done.stderr)

    def test_programs_and_links_are_left_out(self):
        self.assertEqual(self.saved({"run.exe": b"x", "x.png.lnk": b"x", "x.bat": b"x"}, link="link.png"), [])


if __name__ == "__main__":
    unittest.main()
