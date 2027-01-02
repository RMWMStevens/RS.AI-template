# May agents work unattended on this computer?

For a chat that got `ask` from `python "{RS}/scripts/unattended.py" state`, or a refusal that names this file. Unattended work is what runs with nobody watching: the autopilot, Vibe runs and automated reviews. The answer is stored per computer, so I am asked once. With a stored answer, bring these choices up only when I ask to choose again.

1. Read each `{RS}/addons/*/ask.md`, when there is one: it adds a choice, which goes first.
2. Ask me one question with `AskUserQuestion` (where that popup is not allowed: a numbered list in the chat). The choices, after the ones step 1 added:
   - `I: keep unattended work off here`: chats, rules, guards and commands work as usual. Recommended when step 1 added nothing.
   - `I: allow it on this computer, after a warning`: agents work here with nobody watching.
3. When I choose to allow it here, first show me this warning, all of it, and ask for a clear yes:

   > Agents then work with nobody watching and with your own rights. Vibe runs with its approvals off. RS.AI's guards do not see a delete by a script, a test or a build. Files on this computer and on its connected drives can be lost: have a backup that is not connected.

4. Store the answer: `python "{RS}/scripts/unattended.py" answer own-pc` only after that clear yes, `answer no` for no. A choice from step 1 says its own command. Store nothing when my answer is unclear.
5. Tell me the line the command printed, then go on with what I asked for.

I can change the answer later: README.md → Unattended work.
