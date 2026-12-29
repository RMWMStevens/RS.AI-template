# Sourced by the hooks of a stage chat (item_hooks.py). git finds those through `core.hooksPath`, so it skips the repo's own:
# this sets `own` to the repo's hook of the same name, or to nothing, and `common` to the repo's git folder.
own=$(unset GIT_CONFIG_COUNT; git rev-parse --git-common-dir --git-path "hooks/${0##*/}") || exit 1
common=${own%
*}
own=${own#*
}
if [ ! -f "$own" ] || [ "$own" -ef "$0" ]; then
    own=
elif [ ! -x "$own" ]; then  # git for Windows stops here too
    echo "The repo's hook $own cannot run: it has no #! line, or is not executable." >&2
    exit 1
fi
