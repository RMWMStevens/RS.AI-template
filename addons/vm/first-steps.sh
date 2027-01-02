#!/bin/bash
# What you do yourself in the VM, once: sign in, and give the address of your own copy of this setup on GitHub. Then it
# clones the repos with a `Builder checks:` line and installs the SDKs they pin (builder-repos). Run it as `first-steps`;
# it is safe to run again.
set -uo pipefail
PATH="$HOME/.local/bin:$PATH"

echo "1. GitHub. Do not use your normal sign-in here: make a token with only the permissions below."
echo "   github.com > Settings > Developer settings > Fine-grained tokens > Generate new token"
echo "   Repository access: All repositories. Expiration: No expiration."
echo "   Permissions: Contents, Pull requests, Issues and Actions: Read and write. Commit statuses: Read-only. Not Workflows: then no agent can change what runs on GitHub."
if gh auth status >/dev/null 2>&1; then
    echo "   Signed in already."
else
    read -rsp "   Paste the token (it stays hidden): " token; echo
    gh auth login --hostname github.com --git-protocol https --with-token <<<"$token" || exit 1
    unset token
fi
gh auth setup-git
if [ -z "$(git config --global user.name)" ]; then
    read -rp "   Your name for commits: " name; git config --global user.name "$name"
    read -rp "   Your email for commits: " email; git config --global user.email "$email"
fi

echo "2. Vibe: a page opens or a code shows. Follow it, then come back here."
if [ -s ~/.vibe/auth_mechanism.json ]; then
    echo "   Signed in already."
else
    vibe --setup
    [ -s ~/.vibe/auth_mechanism.json ] || { echo "   STOPPED: Vibe is not signed in. Run first-steps again."; exit 1; }
fi

if command -v claude >/dev/null; then
    echo "3. Claude: open the link it shows on your PC, and paste the code back here."
    if claude auth status >/dev/null 2>&1; then
        echo "   Signed in already."
    else
        claude auth login || { echo "   STOPPED: Claude is not signed in. Run first-steps again."; exit 1; }
    fi
    echo "4. RS.AI"
    if [ ! -d ~/dev/RS.AI ]; then
        echo "   Which repository on GitHub is your own copy of this setup? Give it as {owner}/{repo}."
        read -rp "   Repository: " repository
        [[ "$repository" =~ ^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$ ]] || { echo "   STOPPED: that is no {owner}/{repo}. Run first-steps again."; exit 1; }
        gh repo clone "$repository" ~/dev/RS.AI || { echo "   STOPPED: $repository could not be cloned. Check the name, and that your token may read it. Run first-steps again."; exit 1; }
    fi
    owner=$(gh api user --jq .login)
    branch=$(git -C ~/dev/RS.AI branch --show-current)
    [ "$branch" = main ] || { echo "   STOPPED: ~/dev/RS.AI is on '${branch:-no branch}'. Put it on main first."; exit 1; }
    # What comes in runs here (setup.py, builder-repos), so main is taken only as far as scripts/main_check.py allows
    git -C ~/dev/RS.AI fetch -q origin || exit 1
    target=$(python ~/dev/RS.AI/scripts/main_check.py ~/dev/RS.AI) ||
        { echo "   STOPPED: RS.AI was not updated. Do what the line above says, then run first-steps again."; exit 1; }
    git -C ~/dev/RS.AI rebase --autostash "$target" || exit 1
    # Optional private picture and reference repos: named after this setup's repository on GitHub, and cloned beside
    # ~/dev/RS.AI under the folder's own name, which is where scripts/gallery.py looks
    name=$(basename -s .git "$(git -C ~/dev/RS.AI remote get-url origin)")
    for kind in Gallery Ref; do
        if [ ! -d "$HOME/dev/RS.AI.$kind" ]; then
            gh repo clone "$owner/$name.$kind" "$HOME/dev/RS.AI.$kind" ||
                echo "   No $name.$kind: create it, or give the token access to it, to turn on this optional copy."
        fi
    done
    # The name of this computer in RS.AI's history files: the same as its SSH name on the PC
    [ -f ~/.rs-ai/inbox.md ] || { mkdir -p ~/.rs-ai && printf 'Last run: never\nLast full run: never\nPC: %s\n' "$(hostname)" >~/.rs-ai/inbox.md; }
    cd ~/dev/RS.AI && python setup.py --vibe || exit 1
    # The delete check gets a command as text: nothing runs it
    if [ -f hooks/check-deletes.py ]; then
        printf '{"tool_name":"Bash","cwd":"%s","tool_input":{"command":"rm -rf ~/Documents"}}' "$PWD" |
            python -I hooks/check-write-edit.py shell >/dev/null 2>&1
        [ $? -eq 2 ] && echo "   The delete check works." || { echo "   STOPPED: the delete check does not block. Start no agent."; exit 1; }
    else
        echo "   STOPPED: this RS.AI has no delete check yet. Start no agent."; exit 1
    fi
    # The repos the autopilot builds in and the SDKs they pin (addons/vm/builder-repos.sh)
    builder-repos || { echo "   STOPPED: the repos could not be prepared. Run first-steps again."; exit 1; }
fi
echo "Done. Your projects go in ~/dev: gh repo clone {owner}/{repo} ~/dev/{repo}"
