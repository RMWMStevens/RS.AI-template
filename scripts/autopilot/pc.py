"""What the autopilot loop reads and does on this PC (docs/autopilot.md → Memory, Priority): free memory, idle time, a
full-screen program, the programs that run, closing Firefox the normal way, and the priority of a process. Windows only,
through ctypes; no shell call and no package."""
import contextlib
import ctypes
import os
import subprocess
from ctypes import wintypes

WM_CLOSE = 0x0010
# QUERY_USER_NOTIFICATION_STATE: busy (a full-screen program or presentation settings), Direct3D full screen, presentation mode
FULL_SCREEN = (2, 3, 4)
FIREFOX_CLASS = "MozillaWindowClass"
HIGHER = (subprocess.NORMAL_PRIORITY_CLASS, subprocess.ABOVE_NORMAL_PRIORITY_CLASS, subprocess.HIGH_PRIORITY_CLASS,
          subprocess.REALTIME_PRIORITY_CLASS)


class PerformanceInformation(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD),
                *[(name, ctypes.c_size_t) for name in ("CommitTotal", "CommitLimit", "CommitPeak", "PhysicalTotal",
                                                       "PhysicalAvailable", "SystemCache", "KernelTotal", "KernelPaged",
                                                       "KernelNonpaged", "PageSize")],
                *[(name, wintypes.DWORD) for name in ("HandleCount", "ProcessCount", "ThreadCount")]]


class LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _dll(name, function, restype, *argtypes):
    f = getattr(ctypes.WinDLL(name, use_last_error=True), function)
    f.restype, f.argtypes = restype, argtypes
    return f


class JobLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION; the empty names are fields not used here
    _fields_ = [("_a", ctypes.c_int64), ("_b", ctypes.c_int64), ("flags", wintypes.DWORD), ("_c", ctypes.c_size_t),
                ("_d", ctypes.c_size_t), ("_e", wintypes.DWORD), ("_f", ctypes.c_size_t), ("_g", wintypes.DWORD),
                ("_h", wintypes.DWORD), ("_io", ctypes.c_uint64 * 6), ("_i", ctypes.c_size_t), ("_j", ctypes.c_size_t),
                ("_k", ctypes.c_size_t), ("peak", ctypes.c_size_t)]


def peak_meter():
    """Puts this process in a job object of its own, and returns a function that gives the most memory (committed bytes)
    this process and everything started from now on held at one time, also a child's child that lives on."""
    job = _dll("kernel32", "CreateJobObjectW", wintypes.HANDLE, ctypes.c_void_p, wintypes.LPCWSTR)(None, None)
    limits = JobLimits(flags=0x800)  # BREAKAWAY_OK: a program that asks to leave the job may, as without it
    kind, size = 9, ctypes.sizeof(JobLimits)
    configure = _dll("kernel32", "SetInformationJobObject", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                     wintypes.DWORD)
    assign = _dll("kernel32", "AssignProcessToJobObject", wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE)
    current = _dll("kernel32", "GetCurrentProcess", wintypes.HANDLE)
    if not (job and configure(job, kind, ctypes.byref(limits), size) and assign(job, current())):
        raise ctypes.WinError(ctypes.get_last_error())
    query = _dll("kernel32", "QueryInformationJobObject", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                 wintypes.DWORD, ctypes.c_void_p)

    def peak():
        if not query(job, kind, ctypes.byref(limits), size, None):
            raise ctypes.WinError(ctypes.get_last_error())
        return limits.peak

    return peak


@contextlib.contextmanager
def _opened(access, pid):
    """A handle to a process with that access, closed at the end; None when it cannot be opened."""
    handle = _dll("kernel32", "OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)(
        access, False, pid)
    try:
        yield handle
    finally:
        if handle:
            _dll("kernel32", "CloseHandle", wintypes.BOOL, wintypes.HANDLE)(handle)


def lower_priority(pid):
    """Sets a process to below-normal priority. Windows gives what it starts from now on the same class, unless the
    starter asks for another one. Raises OSError."""
    with _opened(0x0200, pid) as handle:  # PROCESS_SET_INFORMATION
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        set_class = _dll("kernel32", "SetPriorityClass", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD)
        if not set_class(handle, subprocess.BELOW_NORMAL_PRIORITY_CLASS):
            raise ctypes.WinError(ctypes.get_last_error())


def runs_higher(pid):
    """True for a running process at normal priority or higher; False also when it is gone or cannot be read."""
    with _opened(0x1000, pid) as handle:  # PROCESS_QUERY_LIMITED_INFORMATION
        return bool(handle) and _dll("kernel32", "GetPriorityClass", wintypes.DWORD, wintypes.HANDLE)(handle) in HIGHER


def memory():
    """(free RAM, free commit) in bytes, for the whole PC. Free commit is what Windows can still promise to programs."""
    info = PerformanceInformation(cb=ctypes.sizeof(PerformanceInformation))
    read = _dll("psapi", "GetPerformanceInfo", wintypes.BOOL, ctypes.POINTER(PerformanceInformation), wintypes.DWORD)
    if not read(ctypes.byref(info), info.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return info.PhysicalAvailable * info.PageSize, (info.CommitLimit - info.CommitTotal) * info.PageSize


def temp_space():
    """None: Windows keeps temp files on a disk with everything else, so there is no /tmp that fills by itself."""
    return None


def memory_numbers(folder):
    """None: the memory log (memory_log.py) is for the computer whose memory is set by hand, which runs Linux."""
    return None


def idle_seconds():
    """Seconds since the last keyboard or mouse input in this Windows session."""
    info = LastInputInfo(cbSize=ctypes.sizeof(LastInputInfo))
    if not _dll("user32", "GetLastInputInfo", wintypes.BOOL, ctypes.POINTER(LastInputInfo))(ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    now = _dll("kernel32", "GetTickCount", wintypes.DWORD)()
    return ((now - info.dwTime) & 0xFFFFFFFF) / 1000  # both counters wrap after 49 days


def notification_state():
    """Windows' QUERY_USER_NOTIFICATION_STATE, by its number."""
    state = ctypes.c_int()
    read = _dll("shell32", "SHQueryUserNotificationState", ctypes.c_long, ctypes.POINTER(ctypes.c_int))
    result = read(ctypes.byref(state))
    if result:
        raise ctypes.WinError(result)
    return state.value


def full_screen():
    """True while a full-screen program (a film, a game, a presentation) is in front."""
    return notification_state() in FULL_SCREEN


def _image_path(pid):
    """The path of a process's program; "" when it cannot be read."""
    with _opened(0x1000, pid) as handle:  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        query = _dll("kernel32", "QueryFullProcessImageNameW", wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD,
                     wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return path.value if query(handle, 0, path, ctypes.byref(size)) else ""


def process_images():
    """The path of the program of every running process that this account may read."""
    pids, used = (wintypes.DWORD * 16384)(), wintypes.DWORD()
    read = _dll("psapi", "EnumProcesses", wintypes.BOOL, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD))
    if not read(pids, ctypes.sizeof(pids), ctypes.byref(used)):
        raise ctypes.WinError(ctypes.get_last_error())
    return [path for pid in pids[:used.value // ctypes.sizeof(wintypes.DWORD)] if (path := _image_path(pid))]


def firefox_windows():
    """[(window, title)] of each visible Firefox browser window on this desktop."""
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    visible = _dll("user32", "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
    class_name = _dll("user32", "GetClassNameW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    title = _dll("user32", "GetWindowTextW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    owner = _dll("user32", "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    found = []

    def look(window, _):
        name = ctypes.create_unicode_buffer(256)
        class_name(window, name, 256)
        if name.value == FIREFOX_CLASS and visible(window):
            pid = wintypes.DWORD()
            owner(window, ctypes.byref(pid))
            if os.path.basename(_image_path(pid.value)).lower() == "firefox.exe":
                text = ctypes.create_unicode_buffer(512)
                title(window, text, 512)
                found.append((window, text.value))
        return True

    _dll("user32", "EnumWindows", wintypes.BOOL, enum_proc, wintypes.LPARAM)(enum_proc(look), 0)
    return found


def close_window(window):
    """Asks a window to close, as its close button does. It may stay open, for example while it asks about a download."""
    _dll("user32", "PostMessageW", wintypes.BOOL, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)(
        window, WM_CLOSE, 0, 0)
