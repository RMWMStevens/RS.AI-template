# The VM add-on's part of scripts/unattended.py, which runs it in its own names at its end (no imports of their own here).
# The autopilot's VM may always work unattended. A PC with a VM never may: its unattended work goes there.

SWITCH = "/etc/rs-ai/autopilot-allowed"  # guest-setup.sh makes it as root
PRODUCT = "/sys/class/dmi/id/product_name"  # `Virtual Machine` in Hyper-V
VMS = os.path.join(os.path.expanduser("~"), ".rs-ai", "vms.txt")  # setup-vm.ps1 keeps it
GUIDE = os.path.join(RS, "addons", "vm", "guide.md").replace(os.sep, "/")  # the chat's step-by-step route

_core_problem, _core_should_ask, _core_answer, _core_always_on = problem, should_ask, answer, always_on
ANSWERS.insert(0, "vm")
SAVED["vm"] = f"Saved: unattended work runs in a VM, never on this computer. To set it up, follow {GUIDE}"


def in_vm():
    """True in the autopilot's VM: Linux, a Hyper-V virtual machine (not WSL) and the switch file, which only root can make. So a
    new or reinstalled PC is not one by itself, and a file made by mistake on a real PC does not change that."""
    if not sys.platform.startswith("linux") or is_wsl() or not os.path.isfile(SWITCH):
        return False
    try:
        with open(PRODUCT, encoding="utf-8") as f:
            return f.read().strip() == "Virtual Machine"
    except OSError:
        return False


def always_on():
    """True in the VM: it stays on while the autopilot chat is open, as idle-off.sh counts that as use."""
    return in_vm() or _core_always_on()


def vms():
    """The names of this PC's VMs. Each line counts, also one that is no good name: it only ever refuses."""
    try:
        with open(VMS, encoding="utf-8-sig", errors="replace") as f:
            return [line.strip() for line in f if line.strip()]
    except FileNotFoundError:
        return []
    except OSError as e:
        return [f"(unknown: {VMS} cannot be read, {e})"]


def _has_vm():
    names = ", ".join(f"`{name}`" for name in vms())
    return f"this computer has the VM {names}, so unattended work goes there and this computer is interactive only."


def problem():
    if in_vm():
        return None
    if not is_wsl():
        if vms():
            return f"{_has_vm()} When its setup is not finished yet: {GUIDE}"
        if stored()[0] == "vm":
            return f"unattended work runs in a VM, so this computer is interactive only. To set it up or go on with that, follow {GUIDE}"
    return _core_problem()


def should_ask():
    return not in_vm() and not vms() and _core_should_ask()


def answer(value):
    if value == "own-pc" and vms():
        sys.exit(f"Refused: {_has_vm()}")
    _core_answer(value)
