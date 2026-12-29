"""Status line for Claude Code: the chat's prompt size, in yellow or red when it gets big.

Claude Code sends JSON on stdin. context_window.total_input_tokens is the size of the latest
prompt: the tokens in the context window after the latest reply (input, cache write and cache
read). prompt_cache says whether the cached chat is still warm, and Claude Code runs this script
again when the cache expires, so the "cache gone" text shows while the chat sits idle.
The size part says nothing else: no advice on what to do, because the user wants none; the colour
carries it. Why these sizes: docs/performance.md, Chat size.

Claude Code also sends rate_limits (the 5-hour and weekly usage, for claude.ai subscribers). This script shows them before
the size, as `34%/51% (22:10/3d) · 256K context`, and when the autopilot's folder exists it saves them there, for
the autopilot to read (docs/autopilot.md, Usage gate).
Vibe's plan usage comes last, until the reset its last reading names (scripts/vibe_plan.py):
`34%/51% (22:10/3d) · 256K context · Vibe: 42%`
An add-on (addons/*/statusline.py) adds its own part; its docstring says what it does.
"""

import json
import math
import os
import sys
import time
from importlib.machinery import SourceFileLoader

SIZE_WARN, SONNET_SIZE_WARN = 300_000, 215_000  # yellow: from here a take-over can pay back in the middle of a task
SIZE_HIGH, SONNET_SIZE_HIGH = 350_000, 235_000  # red: Claude Code compacts near 367K, a Sonnet chat near 250K (autoCompactWindow in the settings template)
COLD_HIGH = 150_000  # red: a cold chat this big costs more to wake than to take over in a new chat

USAGE_WARN, USAGE_HIGH = 70, 85  # percent of a usage window: yellow from 70, red from 85

YELLOW, RED, RESET = "\033[33m", "\033[91m", "\033[0m"  # bright red: 5.1:1 on Windows Terminal black


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_cold(cache) -> bool:
    if not isinstance(cache, dict) or cache.get("caching_observed") is False:
        return False
    expires_at = cache.get("expires_at")
    expired = is_number(expires_at) and expires_at <= time.time()
    return cache.get("warm") is False or expired


def line(tokens: int, cold: bool = False, one_hour_cache: bool = True, sonnet: bool = False) -> str:
    text = f"{tokens // 1000}K context"
    colour = ""
    if cold:
        text += ", cache gone"
        # The 150K edge comes from the 1-hour cache write price; a 5-minute cache writes cheaper.
        if one_hour_cache and tokens >= COLD_HIGH:
            colour = RED
    elif tokens >= (SONNET_SIZE_HIGH if sonnet else SIZE_HIGH):
        colour = RED
    elif tokens >= (SONNET_SIZE_WARN if sonnet else SIZE_WARN):
        colour = YELLOW
    return f"{colour}{text}{RESET}" if colour else text


def config_folder():
    """The folder `CLAUDE_CONFIG_DIR` names when it is not the default `~/.claude`, else None."""
    folder = os.environ.get("CLAUDE_CONFIG_DIR")
    if not folder:
        return None
    same = os.path.normcase(os.path.abspath(folder)) == os.path.normcase(os.path.join(os.path.expanduser("~"), ".claude"))
    return None if same else folder


def account_email():
    """The email of the Claude account logged in to this chat's folder, from Claude Code's own file (`~/.claude.json`, or
    `.claude.json` inside the folder CLAUDE_CONFIG_DIR names); None when it does not say."""
    folder = config_folder()
    path = os.path.join(folder, ".claude.json") if folder else os.path.join(os.path.expanduser("~"), ".claude.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)["oauthAccount"]["emailAddress"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def usage_file_name():
    """The file in the autopilot's folder that this chat's usage is saved to."""
    return "usage.json"


def reset_text(key: str, resets_at, now: float) -> str:
    """When the window resets: the local clock time for the 5-hour window (`22:10`), the time left for the weekly window,
    rounded up to whole hours (`2d 6h`, `5h`). Empty when the time is missing or already past."""
    if not is_number(resets_at) or not now < resets_at <= now + 8 * 86400:  # also false for NaN, inf and a value too big for localtime
        return ""
    if key == "five_hour":
        return time.strftime("%H:%M", time.localtime(resets_at))
    days, hours = divmod(math.ceil((resets_at - now) / 3600), 24)
    return f"{days}d {hours}h" if days and hours else f"{days}d" if days else f"{hours}h"


def percent_text(percent):
    """A usage percentage, whole (cut, as the autopilot does) and coloured: plain below 70%, yellow from 70%, red from
    85%. None when it is not a finite number."""
    if not is_number(percent) or not -1000 <= percent <= 1000:  # also false for NaN and inf, and safe for a huge integer
        return None
    percent = int(percent)
    colour = RED if percent >= USAGE_HIGH else YELLOW if percent >= USAGE_WARN else ""
    return f"{colour}{percent}%{RESET if colour else ''}"


def usage_text(rate_limits, now=None) -> str:
    """The 5-hour and the weekly usage as `34%/98% (22:10/2d 6h)`: the two percentages (percent_text), then their resets
    (reset_text), with `-` for a window that has none and no brackets when neither has one. A window Claude Code left
    out, or one past its reset, shows `0%` next to a window that has a number: Claude Code drops a window once its reset
    time passes (docs: statusline, Fields that may be absent). A window with no finite number shows `?`. Empty when
    neither window has a finite number: no claude.ai subscription, or both windows closed."""
    now = time.time() if now is None else now
    shown, resets, has_number = [], [], False
    for key in ("five_hour", "seven_day"):
        window = rate_limits.get(key) if isinstance(rate_limits, dict) else None
        resets_at = window.get("resets_at") if isinstance(window, dict) else None
        if window is None or (is_number(resets_at) and resets_at <= now):
            shown.append("0%")
            resets.append("")
            continue
        percent = percent_text(window.get("used_percentage") if isinstance(window, dict) else None)
        has_number = has_number or percent is not None
        shown.append("?" if percent is None else percent)
        resets.append("" if percent is None else reset_text(key, resets_at, now))
    if not has_number:
        return ""
    text = "/".join(shown)
    return f"{text} ({'/'.join(reset or '-' for reset in resets)})" if any(resets) else text


def autopilot_folder() -> str:
    return os.environ.get("RS_AUTOPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".rs-autopilot")


def extra_text() -> str:
    """What an add-on shows between the size and Vibe's usage: nothing here."""
    return ""


def vibe_text(now=None) -> str:
    """Vibe's plan usage as `Vibe: 42%`, or `Vibe: {week}%/{month}%` when the reading has a week, from the file that
    scripts/vibe_plan.py saved. The last reading stays until the reset it names: a window past
    its reset, or with no reset named, is left out.
    Empty when there is no month to show."""
    now = time.time() if now is None else now
    try:
        with open(os.path.join(autopilot_folder(), "usage.vibe.json"), encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return ""
    if not isinstance(saved, dict):
        return ""

    def text(window):
        reset = window.get("resets") if isinstance(window, dict) else None
        if not is_number(reset) or not reset > now:  # with no reset, nothing says when the number is out of date
            return None
        return percent_text(window.get("percent"))

    week, month = text(saved.get("week")), text(saved.get("month"))
    if month is None:
        return ""
    return f"Vibe: {month}" if week is None else f"Vibe: {week}/{month}"


def remove_stale_temp_files(folder) -> None:
    """Deletes `usage.*.tmp` files older than a day: a status line stopped between the write and the rename leaves one."""
    cutoff = time.time() - 86400
    try:
        with os.scandir(folder) as entries:
            temps = [e.path for e in entries if e.name.startswith("usage.") and e.name.endswith(".tmp")]
    except OSError:
        return  # the folder cannot be read: the next save tries again
    for path in temps:
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass  # another status line removed it first


def save_usage(rate_limits) -> None:
    """Saves the 5-hour and weekly usage in the autopilot's folder, when that folder exists. Never fails the status line."""
    folder = autopilot_folder()
    usage = {}
    for name, key in (("fiveHour", "five_hour"), ("sevenDay", "seven_day")):
        window = rate_limits.get(key) if isinstance(rate_limits, dict) else None
        if isinstance(window, dict) and is_number(window.get("used_percentage")) and is_number(window.get("resets_at")):
            usage[name] = {"percent": window["used_percentage"], "resetsAt": window["resets_at"]}
    if not usage or not os.path.isdir(folder):
        return
    remove_stale_temp_files(folder)
    temp = os.path.join(folder, f"usage.{os.getpid()}.tmp")
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump({"at": time.time(), "account": account_email(), **usage}, f)
        os.replace(temp, os.path.join(folder, usage_file_name()))
    except OSError:
        try:
            os.remove(temp)
        except OSError:
            pass


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # the dot between usage and size: Windows would write it in the console code page
    try:
        data = json.loads(sys.stdin.buffer.read())
        raw = data["context_window"]["total_input_tokens"]
        if isinstance(raw, bool):
            raise ValueError("not a token count")
        tokens = int(raw)
        if not 0 <= tokens <= 10**9:
            raise ValueError("not a token count")
    except (ValueError, KeyError, TypeError, OverflowError):
        print("? context")
        return
    cache = data.get("prompt_cache")
    if not is_cold(cache):  # a cold chat's rate limits are from its last request, and would replace newer ones
        save_usage(data.get("rate_limits"))
    one_hour_cache = isinstance(cache, dict) and cache.get("ttl") == "1h"
    usage = usage_text(data.get("rate_limits"))
    model = data.get("model")
    sonnet = isinstance(model, dict) and "sonnet" in str(model.get("id"))
    size = line(tokens, is_cold(cache), one_hour_cache, sonnet)
    try:
        extra = extra_text()
    except Exception:  # the status line never fails because of an add-on's reading
        extra = ""
    try:
        vibe = vibe_text()
    except Exception:  # nor because of Vibe's
        vibe = ""
    print(" \u00b7 ".join(part for part in (usage, size, extra, vibe) if part))


_addons = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "addons")
for _name in sorted(os.listdir(_addons)) if os.path.isdir(_addons) else []:
    _addon = os.path.join(_addons, _name, "statusline.py")
    if os.path.isfile(_addon):  # the loader keeps the compiled file, and this runs after every reply
        exec(SourceFileLoader("statusline_addon", _addon).get_code("statusline_addon"), globals())


if __name__ == "__main__":
    main()
