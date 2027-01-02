"""Stands in for pc.py in the loop's tests: plenty of memory, nothing to close and no real priority change, unless a
test sets otherwise."""

GB = 2**30


class FakePC:
    def __init__(self):
        self.ram, self.commit, self.idle, self.full = 16 * GB, 16 * GB, 0, False
        self.windows, self.closed = [], []
        self.lowered, self.higher, self.priority_error = [], set(), None
        self.temp, self.temp_entries = None, []  # None: /tmp is no file system of its own
        self.numbers = None  # for the memory log; None: this computer saves none

    def memory_numbers(self, folder):
        return self.numbers and dict(self.numbers)

    def temp_space(self):
        return self.temp

    def temp_sizes(self):
        return list(self.temp_entries)

    def lower_priority(self, pid):
        if self.priority_error:
            raise self.priority_error
        self.lowered.append(pid)

    def runs_higher(self, pid):
        return pid in self.higher

    def memory(self):
        return self.ram, self.commit

    def idle_seconds(self):
        return self.idle

    def full_screen(self):
        return self.full

    def firefox_windows(self):
        return list(self.windows)

    def close_window(self, window):
        self.closed.append(window)
