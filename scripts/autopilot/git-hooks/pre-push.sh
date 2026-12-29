# Sourced by the `pre-push` of a stage chat (item_hooks.py): refuses a push to main, a forced push and a delete
# (check_push.py), then runs the repo's own pre-push. Both get git's input as it came, also when that is empty.
. "$kit/own-hook.sh"
refs=$(cat; echo .)
refs=${refs%.}
if [ -n "$refs" ]; then
    printf %s "$refs" | python -I "$kit/check_push.py" "$@" || exit 1
fi
if [ -n "$own" ]; then
    printf %s "$refs" | "$own" "$@"
elif [ -d "$common/lfs" ]; then  # Git LFS puts no upload hook of its own next to this one
    printf %s "$refs" | git lfs pre-push "$@"
fi
