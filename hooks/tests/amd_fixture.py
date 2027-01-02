"""Made-up files of AMD Software for tests, in the form of the real ones: cn.blb with Windows line ends, gmdb.blb without."""
import json
from pathlib import Path


def known_app(number: int, title: str, exe: str) -> dict:
    return {"game_id": number, "title": title, "standalone_path": "%LocalAppData%\\Programs", "standalone_executable": exe,
            "is_ai_app": "FALSE"}


def found_app(title: str, exe: str) -> dict:
    return {"amdId": -1, "colors": ["red"], "exe_path": exe, "settings": {"sharpness": 10}, "title": title}


GAME = known_app(1, "Example Game", "\\game.exe")
OTHER_GAME = known_app(3, "Other Game \u2122", "\\other.exe")
PYTHON = known_app(2, "Python", "\\Python.exe")
FOUND_GAME = found_app("Example Game", "D:\\Games\\game.exe")
FOUND_PYTHON = found_app("Python", "C:\\Program Files\\Python\\python.exe")


def as_file(data: dict, eol: str) -> bytes:
    return json.dumps(data, indent=4, ensure_ascii=False).replace("\n", eol).encode("utf-8")


def make_amd(folder: Path, known=(GAME, PYTHON, OTHER_GAME), found=(FOUND_GAME, FOUND_PYTHON), skipped=("launcher.exe", "dxdiag.exe")) -> tuple:
    """Writes both files under `folder`. Returns the environment that makes scripts/amd_python.py look there, and the
    path of each file."""
    known_file = folder / "programs" / "AMD" / "CNext" / "CNext" / "cn.blb"
    found_file = folder / "local" / "AMD" / "CN" / "gmdb.blb"
    known_file.parent.mkdir(parents=True, exist_ok=True)
    found_file.parent.mkdir(parents=True, exist_ok=True)
    known_file.write_bytes(as_file({"version_number": 2, "games": list(known), "engines": [{"engine_type": 0}],
                                    "blacklisted_executables": [{"exe_name": name} for name in skipped]}, "\r\n"))
    found_file.write_bytes(as_file({"engines": [{"engine_type": 0}], "games": list(found), "lst_rsch_data_release": 2}, "\n"))
    return {"ProgramFiles": str(folder / "programs"), "LOCALAPPDATA": str(folder / "local")}, known_file, found_file
