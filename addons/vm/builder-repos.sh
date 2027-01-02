#!/bin/bash
# Clones every repo with a `Builder checks:` line in RS.AI's projects/ into ~/dev (first-steps runs this after it
# cloned RS.AI) and installs the SDK each clone pins (ensure-dotnet). The repo's name is one of the `Lokale map:` names
# of its projects folder. A checks line that is a Windows program is skipped, a clone that is there under any of its
# names is left alone (no clone of another name is tried then), and a repo that cannot be cloned is named with the last
# error and passed over. Safe to run again. Failed clones and SDK installs are named again at the end.
set -uo pipefail

cd "$HOME/dev/RS.AI" || { echo "builder-repos: ~/dev/RS.AI is not there" >&2; exit 1; }
owner=$(gh api user --jq .login) || { echo "builder-repos: gh is not signed in" >&2; exit 1; }
failed=()
handled=()

for readme in projects/*/README.md; do
    [ -f "$readme" ] || continue
    checks=$(grep -iE '^Builder checks:' "$readme" 2>/dev/null | head -1 | sed -e 's/^[^:]*:[ \t]*//' -e 's/^`//' -e 's/`[ \t]*$//')
    [ -n "$checks" ] || continue
    folder=$(basename "$(dirname "$readme")")
    case "$checks" in
        *":/"*|*":\\"*|*.exe*) echo "builder-repos: skip $folder: its checks are a Windows program."; continue ;;
    esac
    names=$(grep -iE '^Lokale map:' "$readme" 2>/dev/null | grep -oE '`[^`]+`' | tr -d '`' | tr '\n' ' ')
    if [ -z "$names" ]; then
        echo "builder-repos: $folder has no name in a \"Lokale map:\" line, so its repo is not known. Add it to $readme."
        failed+=("$folder")
        continue
    fi
    cloned=
    for name in $names; do
        if [ -d "$HOME/dev/$name" ]; then cloned=$name; break; fi
    done
    error=
    if [ -z "$cloned" ]; then
        # Only when no name is there yet: cloning an old name would put a second checkout next to the one
        # under the new name, because GitHub redirects the old name to the new repo
        for name in $names; do
            if error=$(gh repo clone "$owner/$name" "$HOME/dev/$name" 2>&1); then cloned=$name; break; fi
        done
    fi
    if [ -z "$cloned" ]; then
        echo "builder-repos: could not clone $folder (tried:$names). Last error: $error. Clone it by hand when you want its checks to run here."
        failed+=("$folder")
        continue
    fi
    workloads=$(grep -iE '^Builder workloads:' "$readme" 2>/dev/null | head -1 | sed -e 's/^[^:]*:[ \t]*//' -e 's/^`//' -e 's/`[ \t]*$//')
    handled+=("$cloned")
    # shellcheck disable=SC2086
    ensure-dotnet "$HOME/dev/$cloned" $workloads || { echo "builder-repos: ensure-dotnet failed for $cloned."; failed+=("$cloned"); }
done

# A repo cloned by hand, outside projects/: its pinned SDK all the same. The first loop already handled the builder repos.
for pin in "$HOME"/dev/*/global.json; do
    [ -f "$pin" ] || continue
    repo=$(dirname "$pin")
    case " ${handled[*]} " in
        *" $(basename "$repo") "*) continue ;;
    esac
    ensure-dotnet "$repo" || { echo "builder-repos: ensure-dotnet failed for $repo."; failed+=("$(basename "$repo")"); }
done

if [ "${#failed[@]}" -gt 0 ]; then
    printf 'builder-repos: failed: %s\n' "${failed[@]}"
    echo "builder-repos: run first-steps again."
    exit 1
fi
