"""The autopilot's state files, their lock and its log in memory, in place of `autopilot.Disk`: a test writes none of
them to the PC's disk. A test about the files themselves patches `ap.DISK` back to `ap.Disk()`.
"""
import threading


class MemoryDisk:
    def __init__(self, real):
        self.real, self.files, self.stamps, self.locks = real, {}, {}, {}

    def read(self, path):
        return self.files.get(path)

    def write(self, path, text):
        self.files[path] = text
        self.stamps[path] = self.stamps.get(path, 0) + 1

    def append(self, path, text):
        self.write(path, self.files.get(path, "") + text)

    def changed_at(self, path):
        return self.stamps[path] if path in self.files else self.real.changed_at(path)  # the waiter's and the wake file

    def lock(self, path):
        lock = self.locks.setdefault(path, threading.Lock())
        return lock.release if lock.acquire(timeout=180) else None

    def remove(self, path):
        del self.files[path]
