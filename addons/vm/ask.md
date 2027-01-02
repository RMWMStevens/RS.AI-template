# The VM as a choice

`scripts/autopilot/chat/unattended.md` reads this. On Windows only, add this choice first and recommend it:

- `You: set up a VM for it (Recommended)`: agents work in a small Linux computer inside this PC.

Before the question, say in a few plain lines:
- **What it gives:** the agents see no file of this PC, no drive and no home network. Your repos reach the VM through GitHub. A test phone or tablet you give it on a USB cable can be a way into the home network: the setup warns.
- **What it takes:** Windows Pro, Education or Enterprise; 40 GB of free disk; 4 GB of memory at the start and half the PC's memory at most by default, capped at 16 GB, so a PC with 8 GB or more; maybe a restart.

When I choose it: `python "{RS}/scripts/unattended.py" answer vm`, then follow `{RS}/addons/vm/guide.md`.
