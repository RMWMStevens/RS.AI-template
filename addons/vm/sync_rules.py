# The VM add-on's part of hooks/sync-rules.py, which runs it in its own names at its end. One rule more for a chat in the VM,
# or on a PC that has one, or that chose one and has not set it up yet. Every other computer gets none.

_core_rules_files = rules_files
PHONE_LIST = "/etc/rs-ai/phones"  # guest-phones.sh writes it
ANDROID_LICENCES = "~/Android/Sdk/licenses"  # guest-setup.sh makes it with -Android


def _vm_lines(text):
    """The rule of the VM without the lines for what it does not have. Such a line starts with the name of the thing."""
    has = {"{phones}": Path(PHONE_LIST).is_file(), "{android}": Path(ANDROID_LICENCES).expanduser().is_dir()}
    for mark, there in has.items():
        lines = text.split("\n")
        text = "\n".join(line.removeprefix(mark) for line in lines if there or not line.startswith(mark))
    return text


def _vm_rule():
    """The text of the rule for this computer, or None."""
    spec = importlib.util.spec_from_file_location("unattended_for_rules", RS / "scripts" / "unattended.py")
    switch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(switch)
    if switch.in_vm():
        import socket  # setup-vm.ps1 gives the VM the same hostname as its SSH name on the PC
        name, names = "rule-vm.md", socket.gethostname()
    elif switch.vms():
        name, names = "rule-pc.md", ", ".join(switch.vms())
    elif switch.stored()[0] == "vm":
        name, names = "rule-setup.md", ""
    else:
        return None
    text = _vm_lines((RS / "addons" / "vm" / name).read_text(encoding="utf-8"))
    return text.replace("{vm}", names).replace("{rs}", RS.as_posix())


def rules_files():
    files = _core_rules_files()
    if rule := _vm_rule():
        files[Path("vm.md")] = rule.encode("utf-8")
    return files
