"""Loads hooks/tests/own_home.py for the tests of this folder: the empty home of a test run, and `unmarked`."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("rs_own_home", Path(__file__).resolve().parents[3] / "hooks" / "tests" / "own_home.py")
_shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_shared)
HOME, MARK, unmarked = _shared.HOME, _shared.MARK, _shared.unmarked
