#!/bin/bash
# Installs the .NET SDK that a repo's global.json pins into ~/.dotnet (Microsoft's dotnet-install.sh, no administrator
# rights), with the workloads the repo names at that SDK's workload set. Runs as the agent: from builder-repos after
# first-steps cloned the repos, and from the autopilot's detached Vibe runs before a repo's checks. Claude builds use
# what first-steps installed. Does nothing on a VM without -DotNet (the mark /var/lib/rs-vm/dotnet) and for a repo without a pin. Safe to run again: a complete SDK and its workloads are
# left alone; a new install is staged beside ~/.dotnet and copied over only after it succeeds, so a partial install gets no success mark.
# Usage: ensure-dotnet {repo folder} [workload ...]
set -uo pipefail

[ -f /var/lib/rs-vm/dotnet ] || exit 0                 # no -DotNet: no .NET on this VM
repo=$1; shift
[ -f "$repo/global.json" ] || exit 0                   # no global.json: the SDK that is there serves
cd "$repo" || { echo "ensure-dotnet: cannot enter $repo" >&2; exit 1; }
repo=$PWD  # absolute, and the folder the workload commands run in: dotnet picks its SDK from the global.json there
version=$(python3 - "$repo/global.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as f:
    data = json.load(f)
sdk = data.get("sdk", {})
if not isinstance(sdk, dict):
    raise ValueError("sdk is not an object")
if "version" in sdk:
    version = sdk["version"]
    if not isinstance(version, str):
        raise ValueError("sdk.version is not a string")
    print(version)
PY
) || { echo "ensure-dotnet: cannot read sdk.version from $repo/global.json" >&2; exit 1; }
case "$version" in
    "") exit 0 ;;                                      # no sdk.version: not pinned
    *..*|*/*|*\\*)
        echo "ensure-dotnet: unsafe sdk.version '$version' in $repo/global.json" >&2
        exit 1 ;;
esac
export DOTNET_ROOT="$HOME/.dotnet"
sdk_root=$(realpath -m -- "$HOME/.dotnet/sdk") || { echo "ensure-dotnet: cannot resolve ~/.dotnet/sdk" >&2; exit 1; }
sdk=$(realpath -m -- "$sdk_root/$version") || { echo "ensure-dotnet: cannot resolve the SDK path for $version" >&2; exit 1; }
if [ "$sdk" = "$sdk_root" ] || [ "$(dirname -- "$sdk")" != "$sdk_root" ]; then
    echo "ensure-dotnet: sdk.version '$version' does not name a direct child of ~/.dotnet/sdk" >&2
    exit 1
fi
cache="$HOME/.cache/rs-vm"
mkdir -p "$cache" || { echo "ensure-dotnet: cannot create $cache" >&2; exit 1; }
exec 9>"$cache/ensure-dotnet.lock" || { echo "ensure-dotnet: cannot open the install lock" >&2; exit 1; }
flock 9 || { echo "ensure-dotnet: cannot take the install lock" >&2; exit 1; }
staging="$HOME/.dotnet-staging"
temporary=
# The lock serializes installers, so one fixed staging path is enough. A killed installer cannot run its EXIT trap;
# the next run removes stale paths first.
rm -rf -- "$staging" "$HOME"/.dotnet-staging.* \
    || { echo "ensure-dotnet: cannot remove stale staging folders" >&2; exit 1; }
rm -f -- "$cache"/dotnet-install.tmp.* \
    || { echo "ensure-dotnet: cannot remove stale temporary installer files" >&2; exit 1; }
trap '[ -z "${temporary:-}" ] || rm -f -- "$temporary"; [ -z "${staging:-}" ] || rm -rf -- "$staging"' EXIT
mark="$sdk/.rs-installed"
if [ ! -f "$mark" ]; then
    if [ -d "$sdk" ]; then
        # An interrupted copy can leave an unmarked SDK folder; the next successful copy replaces it.
        rm -rf -- "$sdk" || { echo "ensure-dotnet: cannot remove the incomplete SDK $version" >&2; exit 1; }
    fi
    installer="$cache/dotnet-install.sh"
    # Downloaded each time an SDK is missing: a cached copy can be a partial download, and it never picks up a newer script.
    # A unique temporary file and an atomic rename keep other readers from seeing a partial download.
    temporary=$(mktemp "$cache/dotnet-install.tmp.XXXXXX") \
        || { echo "ensure-dotnet: cannot make a temporary installer file" >&2; exit 1; }
    curl -fsSL https://dot.net/v1/dotnet-install.sh -o "$temporary" \
        || { echo "ensure-dotnet: the download of dotnet-install.sh failed" >&2; exit 1; }
    mv -f -- "$temporary" "$installer" \
        || { echo "ensure-dotnet: cannot store the downloaded dotnet-install.sh" >&2; exit 1; }
    temporary=
    mkdir -m 700 -- "$staging" \
        || { echo "ensure-dotnet: cannot make a staging folder beside ~/.dotnet" >&2; exit 1; }
    echo "ensure-dotnet: installing the SDK $version of ${repo##*/} into ~/.dotnet"
    # Microsoft's installer skips versioned folders that already exist, also outside sdk/. Stage every part in an empty
    # folder, and copy it over only after the install succeeds; an interrupted copy has no mark and is copied again.
    bash "$installer" --jsonfile "$repo/global.json" --install-dir "$staging" \
        || { echo "ensure-dotnet: the install of the SDK $version failed" >&2; exit 1; }
    mkdir -p "$HOME/.dotnet" || { echo "ensure-dotnet: cannot create ~/.dotnet" >&2; exit 1; }
    cp -a --remove-destination "$staging/." "$HOME/.dotnet/" \
        || { echo "ensure-dotnet: cannot copy the staged SDK $version into ~/.dotnet" >&2; exit 1; }
    rm -rf -- "$staging" || { echo "ensure-dotnet: cannot remove the staging folder" >&2; exit 1; }
    staging=
    touch "$mark" || { echo "ensure-dotnet: cannot write the success mark for the SDK $version" >&2; exit 1; }
fi
if [ "$#" -gt 0 ]; then
    workload_list=$("$HOME/.dotnet/dotnet" workload list 2>/dev/null) \
        || { echo "ensure-dotnet: dotnet workload list failed" >&2; exit 1; }
    workload_version=$("$HOME/.dotnet/dotnet" workload --version 2>/dev/null) \
        || { echo "ensure-dotnet: dotnet workload --version failed" >&2; exit 1; }
    [ -n "$workload_version" ] \
        || { echo "ensure-dotnet: dotnet workload --version returned no version" >&2; exit 1; }
fi
for workload in "$@"; do
    # Workloads are recorded per feature band: the same name at an older SDK's set is not enough for this pin
    if ! grep -qE "^$workload[[:space:]]" <<<"$workload_list" || [ "$workload_version" != "$version" ]; then
        echo "ensure-dotnet: installing the workload $workload at the set of the SDK $version"
        "$HOME/.dotnet/dotnet" workload install "$workload" --version "$version" \
            || { echo "ensure-dotnet: the install of the workload $workload failed" >&2; exit 1; }
    fi
done
