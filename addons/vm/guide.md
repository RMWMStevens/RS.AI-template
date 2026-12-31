# Setting up my VM with me

For a chat on the PC after I answered `vm`, and for every chat that goes on with that setup. `{RS}` is RS.AI's folder.

Give one step per message: what I do, and what I see when it worked. Then end your turn and wait until I say it worked, or paste what it said. Only then give the next step. I do the steps: never sign in to the VM yourself.

## Find the step that is left
- `~/.rs-ai/vms.txt` is missing or empty: step 1.
- It holds a name, `{vm}` below: step 1 is done. You cannot see the rest from the PC. When I did not say it already, ask me which of these worked: `first-steps` ended with `Done.`; a chat opened in the terminal profile `VM Autopilot`. Go on at the first one that did not.

## The steps
Before step 1, check that my own private copy of this setup is on GitHub, with my account in `settings/github-owner.txt`, committed and pushed: step 2 clones it.

The VM runs on UTC. Once it is set up, ask for my time zone and give me `ssh -t root@{vm} "timedatectl set-timezone {Area/City}"` to run, with `{vm}` and `{Area/City}` filled in, and again after a Reset.

1. **Make the VM.** I run this in Windows PowerShell as administrator: `powershell -ExecutionPolicy Bypass -File "{RS}/addons/vm/setup-vm.ps1" -Claude`. Add `-DotNet`, `-Node`, `-Android` or `-Adb` to the command when my projects need the .NET SDK, Node.js, the Android build tools (up to 4.2 GB of disk) or my test devices on USB: ask me when you do not know. Before `-Adb`, tell me what `{RS}/addons/vm/README.md` → Test devices says about the way around the wall. It takes 5 to 15 minutes after a download of 3 GB. It may ask for a restart, and goes on by itself after I sign in again. It worked when it ends with `DONE.` On `STOPPED:` I paste that part, which says what to do.
2. **Sign in, in the VM.** I close every Windows Terminal window, open it again, choose `{vm}` under the arrow next to the `+`, and type `first-steps`. It first asks for a GitHub token with only the permissions it prints (not my usual sign-in), then signs in to Vibe and Claude, asks for the address of my own copy of this setup on GitHub (`{owner}/{repo}`) and clones it, clones the repos that a `Builder checks:` line in `projects/` names and installs the .NET SDK each one pins. It worked when it ends with `Done.`
3. **Start the autopilot.** I open the terminal profile `VM Autopilot`. It worked when a chat opens and runs `/rs:autopilot` by itself.
4. **How to work with it.** Read `{RS}/addons/vm/README.md` → How to work with it, and tell me each point in plain words, with `{vm}` filled in. Then the setup is done.
