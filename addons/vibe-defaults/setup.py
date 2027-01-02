"""What `setup.py --vibe` sets for the Vibe chats you open yourself: Auto-approve as the start mode, Mistral 5 Flash with
High effort as the model, and the steps of a turn folded. A value config.toml already holds stays, and so does the
mode when it names one, names an agent or limits them.

With Auto-approve Vibe asks nothing before it acts. The guard hooks of this setup still run, but they cannot see a
delete that a script or a program does. To be asked before commands, set `default_approval_policy = "accept-edits"` in
~/.vibe/config.toml: a value that is there stays.

This file runs inside setup.py's own namespace (which runs each addons/*/setup.py that way) and replaces its
write_vibe_config.
"""

vibe_config_without_defaults = write_vibe_config

VIBE_FLASH = {"name": "mistral-5-0-flash", "provider": "mistral", "alias": "mistral-5-0-flash", "thinking": "high"}
# Any of these already says what mode a chat starts in, or which ones it may use
VIBE_MODE_KEYS = {"default_approval_policy", "default_agent", "enable_auto_approve", "enabled_agents", "disabled_agents"}


def vibe_defaults_for(config: dict) -> dict:
    """The top-level settings that `config` does not decide yet."""
    wanted = {}
    if not VIBE_MODE_KEYS & config.keys():
        wanted["default_approval_policy"] = "auto-approve"
    for key, value in (("active_model", VIBE_FLASH["alias"]), ("show_thinking_nodes", False),
                       ("collapse_turn_details", True)):
        if key not in config:
            wanted[key] = value
    return wanted


def write_vibe_config() -> None:
    vibe_config_without_defaults()
    # Only on request: a plain setup run, which can also start by itself, never changes how Vibe starts
    if "--vibe" not in sys.argv[1:]:
        return
    import tomllib  # here, as in setup.py: an old Python still gets the message of check_tools()
    path = VIBE_HOME / "config.toml"
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    newline = "\r\n" if "\r\n" in old else "\n"
    try:
        config = tomllib.loads(old)
        added = vibe_defaults_for(config)
        if not added:
            return
        # Above the file's own lines: after a [table] line a key would belong to that table
        new = "".join(f"{key} = {json.dumps(value)}{newline}" for key, value in added.items()) + old
        models = config.get("models", [])
        if "active_model" in added and not any(model.get("alias") == VIBE_FLASH["alias"] for model in models):
            lines = ["", "[[models]]", *(f"{key} = {json.dumps(value)}" for key, value in VIBE_FLASH.items())]
            new += ("" if new.endswith("\n") else newline) + newline.join(lines) + newline
            config["models"] = [*models, VIBE_FLASH]
        readable = tomllib.loads(new) == {**config, **added}
    except (tomllib.TOMLDecodeError, TypeError, AttributeError):
        readable = False
    if not readable:
        fail(f"{path} could not be changed safely. Fix: in Vibe, pick the start mode and the model yourself, or take "
             f"out its `models = ...` line, then run `python setup.py --vibe` again.")
    if path.exists():
        back_up(path)
    write_whole(path, new.encode("utf-8"), keep_mode=True)
    print(f"wrote   {path}: added {', '.join(added)}")
    if added.get("default_approval_policy") == "auto-approve":
        print("note    the Vibe chats you open now start in Auto-approve: Vibe asks nothing, and the guards cannot see "
              "a delete by a script or program (README -> Vibe)")
