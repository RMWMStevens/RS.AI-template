# The Windows test's part of setup.py (addons/windows-test/README.md): the task that runs runner.py every 5 minutes, on
# a Windows PC where Windows Sandbox is on. setup.py runs this file inside its own namespace, after everything it
# defines: the names used here are setup.py's, and a function defined here again replaces the one there.
# No docstring: it would replace setup.py's in `__doc__`.

WINDOWS_TEST_TASK = "RS.AI Windows test"


def windows_test_start(git: str) -> str:
    """The code the task gives Python. It runs runner.py as git holds it in the commit of main that passed
    scripts/main_check.py, so another branch, a local change or an unchecked commit has no effect. The check itself comes
    from the last commit that passed. Its one argument is the RS.AI folder. `git` is a full path: under `pythonw` a start
    that fails shows nothing."""
    return (
        "import subprocess,sys;"
        f"g=lambda *a:subprocess.run([{git!r},'-C',sys.argv[1],*a],capture_output=True,check=True,"
        "creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).stdout;"
        f"r=lambda a,t,d,**o:subprocess.run([{git!r},*a[1:]],input=d,capture_output=True,timeout=t,**o);"
        "m={'__name__':'main_check'};"
        "b=g('merge-base','refs/heads/main','refs/remotes/origin/main').decode().strip();"
        "exec(compile(g('show',b+':scripts/main_check.py'),'main_check.py','exec'),m);"
        "s=m['newest_or_last'](sys.argv[1],r);"
        "exec(compile(g('show',s+':addons/windows-test/runner.py'),'runner.py','exec'),{'__name__':'__main__','CHECKED':s})")


def windows_sandbox_on() -> bool:
    return os.path.isfile(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsSandbox.exe"))


def windows_test_off() -> bool:
    """Whether the test is switched off: settings/windows-test.off is in RS.AI."""
    return (Path(RS) / "settings" / "windows-test.off").exists()


def windows_test_task_xml(user: str, rs: str, pythonw: str, git: str) -> str:
    """Task Scheduler XML: every 5 minutes while `user` is logged on, without administrator rights, one run at a time.
    `Queue` holds a start that comes while a run goes on and starts it when that run ends, so a waiting PR does not wait
    for the next 5 minutes. The time limit ends a run that hangs."""
    who = f"<UserId>{escape(user)}</UserId>"
    arguments = subprocess.list2cmdline(["-I", "-c", windows_test_start(git), rs])
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><TimeTrigger><Repetition><Interval>PT5M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition><StartBoundary>2020-01-01T00:00:00</StartBoundary><Enabled>true</Enabled></TimeTrigger></Triggers>
  <Principals><Principal id="Author">{who}<LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>Queue</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(pythonw)}</Command><Arguments>{escape(arguments, {'"': "&quot;"})}</Arguments></Exec></Actions>
</Task>
"""


def register_windows_test(windows: bool = os.name == "nt") -> None:
    """Makes the task where Windows Sandbox is on and the test is not switched off, and removes it otherwise. Outside
    Windows nothing happens."""
    if not windows:
        return
    off = windows_test_off()
    if off or not windows_sandbox_on():
        if subprocess.run(["schtasks", "/query", "/tn", WINDOWS_TEST_TASK], capture_output=True).returncode == 0:
            result = subprocess.run(["schtasks", "/delete", "/tn", WINDOWS_TEST_TASK, "/f"], capture_output=True, text=True)
            if result.returncode:
                fail(f"schtasks could not remove '{WINDOWS_TEST_TASK}': {result.stderr.strip() or result.stdout.strip()}. "
                     "Remove it in Task Scheduler, then run this again.")
            print(f"task    removed {WINDOWS_TEST_TASK}: "
                  f"{'settings/windows-test.off is there' if off else 'Windows Sandbox is off'}")
        return
    pythonw, git = pythonw_path(WINDOWS_TEST_TASK), shutil.which("git")
    if git is None:
        fail(f"`git` is not on PATH; the '{WINDOWS_TEST_TASK}' task runs it. Run setup.ps1 (it installs Git for "
             "Windows), open a new terminal and run this again.")
    user = f"{os.environ['USERDOMAIN']}\\{os.environ['USERNAME']}"
    with tempfile.TemporaryDirectory() as folder:
        xml = Path(folder) / "task.xml"
        xml.write_text(windows_test_task_xml(user, str(RS), pythonw, git), encoding="utf-16")
        result = subprocess.run(["schtasks", "/create", "/tn", WINDOWS_TEST_TASK, "/xml", str(xml), "/f"],
                                capture_output=True, text=True)
    if result.returncode:
        fail(f"schtasks could not register '{WINDOWS_TEST_TASK}': {result.stderr.strip() or result.stdout.strip()}. "
             "Check in Task Scheduler that no policy blocks new tasks, then run this again.")
    print(f"task    {WINDOWS_TEST_TASK}")


_extra_setup_without_windows_test = extra_setup


def extra_setup() -> None:
    _extra_setup_without_windows_test()
    register_windows_test()
