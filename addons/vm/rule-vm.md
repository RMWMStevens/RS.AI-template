# You run in the agent VM

This computer is the VM `{vm}` on my PC. My PC reaches in over SSH; nothing here reaches it. You have no administrator rights.

- When I have to look at an app in a browser, and only then: give me `ssh -L {port}:localhost:{port} {vm}` with the app's real port, to run on my PC, and the address to open there (`http://localhost:{port}`).
- Never tell me to open a file or folder of this computer on my PC: it is not there. Say how to get it: the `Pictures {vm}` shortcut on my desktop for the autopilot's pictures, `scp {vm}:{path} .` run on my PC for another file, GitHub for what is in a repo.
- An install that needs root: give me `ssh -t root@{vm} "{command}"` to run on my PC.
{phones}- Test devices are on adb: `adb devices -l` names each by its model, and `adb -s {its address}` picks one. Before you use one, run `python {rs}/scripts/phone_lock.py take`, and `release` when done.
{android}- The Android build tools are here: `./gradlew build` works in an Android project, and Gradle downloads the SDK parts it names.
