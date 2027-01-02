# Agents in a VM

An optional add-on for a Windows PC: a small Linux VM in Hyper-V where agents work unattended. It cannot reach this PC, its drives or the home network, unless a test device you gave it can (Test devices). Without it, RS.AI offers to allow unattended work on the PC itself, or not at all (RS.AI's `README.md` → Unattended work).

It takes Windows Pro, Education or Enterprise, 40 GB of free disk, 4 GB of memory at the start and half the PC's memory at most by default, capped at 16 GB (so a PC with 8 GB or more), and maybe a restart. `-MaxMemoryGB` sets another maximum, and later runs keep it until you give a new one.

## Set it up
A chat takes you through these steps one at a time: ask it to set up the VM ([guide.md](guide.md)). First make your own private copy of this setup on GitHub, with your account in `settings/github-owner.txt`, committed and pushed: the VM clones it. Don't use a fork: a fork of a public repository stays public. The VM runs on UTC: for your own time zone, run `ssh -t root@{vm} "timedatectl set-timezone {Area/City}"` on your PC, with `{vm}` and `{Area/City}` filled in, and again after a Reset.

1. In Windows PowerShell as administrator, in RS.AI's folder: `powershell -ExecutionPolicy Bypass -File addons/vm/setup-vm.ps1 -Claude`. The first lines of the script list the other switches. Without `-Claude` the VM gets no Claude Code and no autopilot.
2. Close every Windows Terminal window, open it again, choose the VM's name under the arrow next to the `+`, and type `first-steps`. It signs in to GitHub, Vibe and Claude (your accounts: those steps stay yours). On a VM with Claude Code it then asks for your own copy of this setup on GitHub, as `{owner}/{repo}`, and clones it into `~/dev/RS.AI`. It clones the repos that a `Builder checks:` line in `projects/` names and installs the .NET SDK each one pins (on a VM with `-DotNet`). A later run of `first-steps` updates that checkout only as far as `scripts/main_check.py` allows ([guards](../../docs/guards.md#what-this-computer-takes-of-rsai)), and stops with its reason otherwise.
3. Open the terminal profile `VM Autopilot`.

A later run of the same command with another switch installs what the VM lacks, and leaves your sign-ins, your work and the clean VM of `Reset {vm}`. It also puts the newest guest scripts in the VM (`guest-setup`, `first-steps`, `idle-off`, `ensure-dotnet`, `builder-repos`), so a re-run updates them too. A re-run raises the VM's maximum memory to that value (What it takes, above), but never lowers it. A Reset takes away what a later run installed and brings back the maximum of the clean VM, and the same command adds it again.

`-Claude` installs two browsers for pictures of screens: Google Chrome stable from Google's `.deb` (`/opt/google/chrome/chrome`), which also adds Google's apt repo, and Debian's Chromium with `chromium-headless-shell` and fonts. Chrome is not updated automatically, because the VM's automatic updates take only Debian's packages. Update it from the PC with `ssh -t root@{vm} "apt-get update && apt-get install --only-upgrade google-chrome-stable"`.

## Temp files
`/tmp` and `/dev/shm` of the VM are in its memory, so what stays there costs memory. `/tmp` holds 4 GB at most and takes memory only for what is in it. Debian's own cleaner (`systemd-tmpfiles`) runs each hour:

- In `/dev/shm` it removes what was not read or changed for 24 hours, also a file that a program still holds open.
- `/tmp` keeps Debian's own rule: what was not used for 10 days goes. It leaves `/tmp/rs-ap` alone: the autopilot's loop removes a feature's folder there when its stage has ended (`docs/autopilot.md` → Temp folders).

To keep a file, put it outside `/tmp` and `/dev/shm`. A VM that turns itself off loses all of both.

## Test devices
`-Adb` gives the VM your Android phones and tablets over a USB cable to the PC.

1. On the PC: `winget install --id Google.PlatformTools --exact`.
2. On each device: Settings, About phone, tap Build number 7 times. Then Developer options, turn on USB debugging. Plug it in.
3. Run `setup-vm.ps1` with `-Adb`, and answer `y` for each device the VM may use.
4. On each device, tick **Always allow from this computer** and tap Allow, and turn on **Disable adb authorization timeout** in Developer options. The VM's key is kept on the PC, so a Reset or a new VM asks nothing.

After a restart of the VM, a device or the PC, and after the cable was out, a device comes back by itself. To add one later, or to take one away, plug it in and run the setup with `-Adb` again.

**The way around the wall.** An agent can run commands on a connected device, so it reaches what the device reaches. A device on your home Wi-Fi gives the VM your home network. The setup tests this and warns. To close it, forget the home network on the device, or put it on a guest Wi-Fi that cannot reach the home network. Turning Wi-Fi off alone does not: adb can turn it on again. The test runs only during the setup, so run it again after you changed a device's Wi-Fi. Without Wi-Fi the device has no internet: `adb reverse` lets it reach an app that runs in the VM.

While the VM is on, a device also listens for adb on its Wi-Fi (port 5555). Another computer still needs your tap on the device. A script on the PC passes each device on to the VM through one port of the PC, and nothing else. It ends when the VM is off, and puts the devices back to USB only. A problem it meets is printed when a terminal profile of the VM opens.

## Android build tools
`-Android` installs JDK 21, `g++`, `make` and an SDK folder. `./gradlew build` works in an Android project: Gradle downloads the SDK parts that the project names, so a new project needs nothing. The switch accepts Google's licence of the Android SDK. Disk, measured on 30 Dec 2026:

| Part | Size |
|---|---|
| JDK | 287 MB |
| `g++` and `make` | 265 MB |
| SDK | 338 MB |
| Gradle and its downloads, one app | 811 MB |
| NDK and CMake, for an app with C++ code | 2,350 MB |
| Gradle downloads of a second app | 144 MB |

That is 1.7 GB after a build of one app, and 4.2 GB after one of an app with C++ code too.

`-Android` also makes the VM's debug builds sign with your key: the setup copies `~/.ssh/rs-vm-debug.keystore` on the PC to the VM's `~/.android/debug.keystore`, replacing the key the VM made itself. Without that setup file the VM keeps its own key, and a debug build cannot update the apps on your devices. When the PC already has its own `~/.android/debug.keystore`, the setup prints a `Copy-Item` command that copies it to the setup path. With neither key, it prints the `scp` line to copy a key from an old VM once, on the PC.

## .NET SDKs and gh

`-DotNet` keeps the apt SDK (from Microsoft's packages) as the base and adds what a repo pins: `first-steps` and the autopilot's Vibe backend run `ensure-dotnet` for a repo with a `global.json`, which installs that SDK into `~/.dotnet` (Microsoft's install script, downloaded each time an SDK is missing so a partial download never runs, no administrator rights), with the workloads of a `Builder workloads:` line in the repo's `projects/` README. A Claude build uses what `first-steps` installed; a pin move gets no automatic install there. The agent's `~/.dotnet` comes first on PATH, so a pin wins over the base. The apt SDK stays the base for a repo without a pin until a pinned SDK is there; from then on such a repo uses the newest SDK in `~/.dotnet`. PowerShell 7.6.11 goes in as a .NET tool of the agent, and an older installed version is updated to it.

`gh` comes from GitHub's own packages, not Debian's older one. The setup checks the keyring against the sha256 of the file cli.github.com serves, and stops loudly when it changed.

## How to work with it
- Whatever Claude is asked to install in the VM also goes into its setup (`addons/vm`) at once, so every new VM has it: the VM is throwaway, and rebuilding it must be quick and easy.
- It sees no file of the PC. Repos reach it through GitHub.
- It turns itself off after 10 minutes in which nothing used it, and on when its terminal profile opens. Its files stay. Connected test devices do not keep it on. A Gradle build leaves a process that ends after 10 minutes without use, so the VM turns off up to 10 minutes later after one.
- The terminal profiles `VM Autopilot`, `VM Claude` and `VM Vibe` open the VM at once. In front of `ssh`, `update_pc.py` (with the full RS.AI setup only) shows what earlier updates kept, each message once and with its time, the command to run `setup-vm.ps1` again as administrator while the VM scripts changed, and a problem with a test device. It waits for Enter only when there is something to read. `tab-start.ps1` runs it with a limit of 20 s, so `ssh` also starts when `python` hangs: it says so and waits for Enter. Behind it, a detached update fetches and rebases `main` with autostash, only while the sync is on (you deleted `settings/me-sync.off`). It runs `setup.py` when a setup file changed, else copies the new rules that came in. It also looks whether AMD Software tracks `python.exe`, which can make starts of Python stall (`docs/performance.md` → AMD Software and Python). What goes wrong shows at the next profile you open. Two profiles opened after each other both work: the second update waits for the first. The update gives the fetch, the sync lock and the messages lock 60 s each. A profile waits 5 s for the messages lock, then says so and still goes on to `ssh`.
- A second autopilot chat takes over from the first, and the work goes on.
- Closing its window ends that chat, not the loop. Questions and merges wait until the autopilot is opened again.
- Turning off the PC turns off the VM. Then open the autopilot again.
- An app that runs in the VM is seen on the PC through `ssh -L {port}:localhost:{port} {vm}`, then `http://localhost:{port}`.
- The agents have no administrator rights. You run an install from the PC: `ssh -t root@{vm} "{command}"`.
- A photo or file gets in with [Remote Control](https://code.claude.com/docs/en/remote-control): type `/remote-control` in the chat, then attach it in the Claude app or on claude.ai/code. On a Team account an Owner turns it on first.
- The shortcut `Reset {vm}` goes back to the clean VM. It first saves and syncs the autopilot's queue and says so, then shows the work that is not on GitHub (the folders of background jobs, caches and `node_modules` are not searched). When that check is incomplete (the VM does not answer, the check ends early, or something could not be checked), it says why and asks `Go on anyway?`: Enter keeps the VM. Then it shows what it copies to this PC (with sizes) and what is lost. After you type the VM's name it copies, then wipes. The autopilot goes on with that queue at its next start (`docs/autopilot.md` → The queue survives a rebuild). That takes the sync: delete `settings/me-sync.off` in your copy and commit that. Without it, it says the queue is not saved.
- To remove the VM for good, run `powershell -ExecutionPolicy Bypass -File addons/vm/setup-vm.ps1 -Remove` as administrator, in RS.AI's folder. It removes the VM and everything the setup made on the PC, and stores that no agent works unattended there. Hyper-V stays on. `-Remove` goes on only after you type the VM's name. **Work in the VM that is not on GitHub is lost**, so look with `Reset {vm}` first: it shows that work. Close it without typing the name. A GitHub token you made for the VM stays valid: delete it on github.com.

## What a wipe keeps
Reset, `setup-vm.ps1 -Rebuild` and `-Remove` first copy the VM's records into one packed file in `~/.rs-ai/vm-copies/` on the PC. It never goes to GitHub: chats can hold private text. `-Rebuild` saves the autopilot's queue before that, as Reset does, and warns when it cannot.

- **In it:** the chat transcripts of Claude (`~/.claude*/projects`) and Vibe (`~/.vibe/logs`), `~/.rs-autopilot` without `vibe/` (Vibe's programs), `~/.rs-ai` with the private word lists, and the Android debug keys (`~/.android/*.keystore`). The end of the run prints the file's path and size, and the commands that put the word lists and keys back.
- **Not in it, so lost:** work that is not on GitHub, sign-ins, SSH and adb keys, the files of background jobs (`~/.claude*/jobs`), caches and installed programs.
- **A copy that fails wipes nothing.** The wipe starts only when both sides have the same checksum. For a VM that is broken, the message gives the command with `-WithoutCopy`, which says what is lost and still asks the VM's name.
- **How long it stays:** until `/rs:improve` on the PC read its chats. That run deletes the copy, except the word lists and debug keys, which stay in the folder of the same name.
- `-Remove` leaves `~/.rs-ai/vm-copies/` in place.

## What is here
- `setup-vm.ps1`: makes the VM with one command. When the VM has Claude Code, Windows Terminal gets the profiles `VM Autopilot`, `VM Claude` and `VM Vibe`, which start that program in the VM's RS.AI folder.
- `idle-off.sh` turns the VM off when nothing uses it, `wake.cmd` on at the next connection. `vm.ps1` is behind the Reset shortcut. `vm_copy.ps1` makes the copy before a wipe, and `vm_copies.py` reads and deletes those copies for `/rs:improve`. `guest-setup.sh` sets up the VM; `first-steps.sh` signs in inside it and clones your copy of this setup; `builder-repos.sh` clones the builder repos; `ensure-dotnet.sh` installs the SDK a repo pins.
- `phones.ps1` (on the PC) and `guest-phones.sh` (in the VM) connect the test devices.
- `everywhere.py`: runs an RS.AI script on this PC and in each of its VMs, with one part of output per computer. By hand: `everywhere.py scripts/autopilot/autopilot.py status` (what runs, what waits for me), `everywhere.py scripts/mine-chats.py {date}` (what I said, to search in), `everywhere.py scripts/unpushed.py` (what is not on GitHub).
- `tab-start.ps1`: what the profiles run before `ssh`: `update_pc.py` with a time limit.
- `update_pc.py`: it shows the kept messages and starts the update behind it (How to work with it). `setup-vm.ps1` writes what it last ran with to `C:\ProgramData\rs-vm\last-run.json`, which this script reads.
- `vm_pictures.py`: copies the autopilot's mockups and screenshots from the VMs to `( local )/VM pictures/` and opens them, behind the shortcut `Pictures {vm}`.
- `guide.md`: how a chat takes you through the setup.
- `unattended.py`, `sync_rules.py`, `rule-pc.md`, `rule-setup.md`, `rule-vm.md`, `ask.md` and `improve.md`: what the add-on adds to RS.AI's question, rules and `/rs:improve`.

⚠️ UNCERTAIN: Hyper-V gives the VM more memory only when it needs it, and the autopilot sees only what the VM has now, so it may read memory as low while there is room (requires human review).
