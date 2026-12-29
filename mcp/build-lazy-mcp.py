#!/usr/bin/env python3
"""Build lazy-mcp, test the new build and install it in the MCPs folder.

The MCPs folder sits next to the repo root. Nothing is built when the installed exe
already matches the source.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "lazy-mcp"
SELF_TEST = HERE / "test-lazy-mcp.py"
TARGET = HERE.parents[1] / "MCPs" / "lazy-mcp"
EXE = TARGET / "LazyMcp.exe"
HASH_FILE = TARGET / "source.sha256"

VS_INSTALLER = (Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
                / "Microsoft Visual Studio" / "Installer")
CPP_COMPONENT = "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"
INSTALL_ARGS = ["--add", "Microsoft.VisualStudio.Workload.VCTools",
                "--includeRecommended", "--passive", "--norestart"]


class BuildError(Exception):
    pass


def say(text):
    print(text, flush=True)


def capture(command, **options):
    return subprocess.run(command, capture_output=True, text=True, errors="replace", **options)


def source_hash():
    """Returns a hash of the source that is the same with LF and CRLF checkouts."""
    digest = hashlib.sha256()
    files = [p for p in SOURCE.iterdir() if p.is_file() and p.suffix in (".cs", ".csproj")]
    for path in sorted(files, key=lambda p: p.name):
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def is_current(wanted):
    return (EXE.is_file() and HASH_FILE.is_file()
            and HASH_FILE.read_text(encoding="utf-8", errors="replace").strip() == wanted)


def vswhere(*arguments):
    """Returns what vswhere prints, or nothing when there is no Visual Studio Installer."""
    tool = VS_INSTALLER / "vswhere.exe"
    if not tool.is_file():
        return ""
    return capture([str(tool), *arguments]).stdout.strip()


def has_cpp_tools():
    return bool(vswhere("-products", "*", "-requires", CPP_COMPONENT, "-property", "installationPath"))


def installer_command():
    installed = vswhere("-products", "Microsoft.VisualStudio.Product.BuildTools",
                        "-property", "installationPath").splitlines()
    if installed:
        return [str(VS_INSTALLER / "setup.exe"), "modify", "--installPath", installed[0], *INSTALL_ARGS]
    winget = shutil.which("winget")
    if winget:
        return [winget, "install", "--id", "Microsoft.VisualStudio.BuildTools", "--exact",
                "--source", "winget", "--accept-package-agreements", "--accept-source-agreements",
                "--override", " ".join(["--wait", *INSTALL_ARGS])]
    raise BuildError("cannot install the C++ tools: no Build Tools and no winget. Install Visual Studio "
                     "Build Tools with 'Desktop development with C++' by hand and run this again.")


def wait_for_installer():
    """The installer can return while it is still at work."""
    deadline = time.monotonic() + 60 * 60
    while time.monotonic() < deadline:
        running = capture(["tasklist", "/FO", "CSV", "/NH"]).stdout.lower()
        if "vs_installer" not in running and "vs_setup_bootstrapper" not in running:
            return
        time.sleep(10)


def install_cpp_tools():
    command = installer_command()
    say("c++ tools: installing the Visual Studio C++ build tools. Windows asks for admin rights, "
        "then only a progress window shows. It is several GB and takes 10 to 30 minutes.")
    code = subprocess.run(command).returncode  # not captured, so the installer's messages show
    wait_for_installer()
    if not has_cpp_tools():
        raise BuildError(f"the C++ tools are still missing (installer exit code {code}). Add 'Desktop "
                         "development with C++' in the Visual Studio Installer and run this again.")
    say("c++ tools: installed")


def publish(work):
    """Returns the path of a new native exe, built inside the folder 'work'."""
    environment = dict(os.environ)
    # The native link step calls vswhere.exe by its bare name.
    environment["PATH"] = str(VS_INSTALLER) + os.pathsep + environment.get("PATH", "")
    result = capture([shutil.which("dotnet"), "publish", str(SOURCE / "LazyMcp.csproj"),
                      "-c", "Release", "-r", "win-x64", "-o", str(work / "out"),
                      "--artifacts-path", str(work / "artifacts"),
                      "--source", "https://api.nuget.org/v3/index.json", "--nologo"],
                     env=environment)
    if result.returncode:
        lines = (result.stdout + "\n" + result.stderr).splitlines()
        errors = [line.strip() for line in lines if "error" in line.lower()]
        detail = " | ".join(errors[-3:])[:600] or "no error line in the output"
        raise BuildError(f"dotnet publish failed (exit code {result.returncode}): {detail}")
    return work / "out" / EXE.name


def self_test(built):
    result = capture([sys.executable, "-I", str(SELF_TEST), "--exe", str(built)])
    if result.returncode:
        output = (result.stdout + result.stderr)[-1500:]
        raise BuildError(f"the self-test of the new build failed, nothing was installed:\n{output}")


def install(built):
    """Puts the new exe in place. Open sessions keep running the old one.

    Windows does not let a running exe be overwritten, but it can be renamed.
    """
    TARGET.mkdir(parents=True, exist_ok=True)
    for leftover in TARGET.glob(EXE.name + ".*.old"):
        try:
            leftover.unlink()
        except OSError:
            pass  # a session still runs it

    previous = None
    if EXE.exists():
        previous = EXE.with_name(f"{EXE.name}.{datetime.now():%Y%m%d-%H%M%S}.old")
        try:
            EXE.rename(previous)
        except OSError as error:
            raise BuildError(f"could not rename {EXE}, so it is unchanged: {error}") from error
    try:
        shutil.copy2(built, EXE)
    except OSError as error:
        restore(previous, error)


def restore(previous, cause):
    """Undoes a failed copy. Always raises."""
    try:
        if previous is None:
            EXE.unlink(missing_ok=True)
        else:
            os.replace(previous, EXE)
    except OSError as error:
        advice = (f"delete {EXE} by hand" if previous is None
                  else f"rename {previous} to {EXE.name} by hand")
        raise BuildError(f"could not copy the new exe ({cause}) nor undo that ({error}): {advice}") from error
    state = "nothing was installed" if previous is None else "the installed one is unchanged"
    raise BuildError(f"could not copy the new exe, {state}: {cause}") from cause


def build(check, may_install_tools):
    wanted = source_hash()
    if is_current(wanted):
        say(f"OK - lazy-mcp is up to date: {EXE}")
        return
    if check:
        why = "source changed" if EXE.is_file() else "not built yet"
        tools = ("C++ tools found" if has_cpp_tools()
                 else "C++ tools missing (add --install-cpp-tools)")
        say(f"PENDING - {EXE}: {why}, {tools}")
        return
    if os.name != "nt":
        raise BuildError("lazy-mcp runs on Windows only")
    if not shutil.which("dotnet"):
        raise BuildError("dotnet is not on PATH. Install the .NET 10 SDK: "
                         "winget install Microsoft.DotNet.SDK.10")
    if not has_cpp_tools():
        # A build that is not native is no fallback: it would need the .NET runtime and more memory.
        if not may_install_tools:
            raise BuildError("the Visual Studio C++ build tools are missing. Native compilation needs "
                             "Windows' linker from them. Run again with --install-cpp-tools (several GB, "
                             "needs admin), or add 'Desktop development with C++' in the Visual Studio "
                             "Installer.")
        install_cpp_tools()

    say("build - publishing lazy-mcp and testing it")
    with tempfile.TemporaryDirectory(prefix="lazy-mcp-", ignore_cleanup_errors=True) as work:
        built = publish(Path(work))
        self_test(built)
        install(built)
    HASH_FILE.write_text(wanted + "\n", encoding="utf-8", newline="\n")
    say(f"OK - built, tested and installed {EXE}. New sessions use it; "
        "open ones keep the old build until they close.")


def main():
    parser = argparse.ArgumentParser(description="Build, test and install lazy-mcp.")
    parser.add_argument("--check", action="store_true", help="report only, build nothing")
    parser.add_argument("--install-cpp-tools", action="store_true",
                        help="install the Visual Studio C++ build tools when they are missing")
    arguments = parser.parse_args()
    # A character the console cannot show must not hide the real message.
    sys.stdout.reconfigure(errors="replace")
    try:
        build(arguments.check, arguments.install_cpp_tools)
    except (BuildError, OSError) as error:
        say(f"FAIL - {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
