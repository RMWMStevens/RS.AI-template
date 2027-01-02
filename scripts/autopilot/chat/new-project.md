# A project without a repo (part of /rs:autopilot, step 2)

Part of `commands/autopilot.md`: read that command first, `{RS}` means what it says there. This is for work on a project with a folder in `{RS}/projects/` that has no repo yet, mostly the `work on {project}` line `/rs:plan` gives. This chat does it, not a stage chat: `add` refuses a folder that is no git repo.

A line that names a `{yyyyMMdd}-prototype.md` asks for a throwaway prototype: do steps 1 to 5 (in step 1 ask only for the name and public or private, never how much to start), skip 6 and 7, and hand that file over as the note of a designed feature (step 2 of the command).

1. **The choices:** the project's `README.md` holds ``New repo: `{name}`, {private|public}. Start: {the first version|all of Want}.`` Without it, ask me the name, public or private, and how much to start. `{owner}` is the account in `{RS}/settings/github-owner.txt`, the only one whose repos the autopilot merges; when that file is missing or empty, stop and ask me. The clone belongs next to RS.AI: `{parent}` is the folder that holds `{RS}`.
2. **Look first:** `gh repo view {owner}/{name} --json url`, and the folder `{parent}/{name}`. Only an answer that the repository could not be resolved means there is none: after any other error, stop and say it. A repo or folder that exists is this project's only when the project's `README.md` names it: a link to the repo, or a `Lokale map:` line. Else stop and ask me. This project's repo without its folder: clone it as in step 3.
3. **Without a repo**, make it with a README as its first commit, then clone it:

   ```bash
   gh repo create {owner}/{name} --private --add-readme
   gh repo clone {owner}/{name} "{parent}/{name}"
   ```

   `--public` instead of `--private` when I chose public.
4. Follow `{RS}/context/new-repo.md`. A step GitHub refuses: say which in one line, and go on.
5. Add what is missing to the project's `README.md`, with Edit (a line that is there stays as it is):
   - `` Lokale map: `{name}` ``
   - the lines step 1 of the command names (Every project gets the same rules)
   - and this part, which says that a merge deploys nothing yet:

     ```markdown
     ## After a merge

     - Deploys: nothing yet.
     - Restore: revert the PR.
     ```
6. **Pick the features to start**, in the order of the roadmap's `## Build order`, by `Start:`:
   - `the first version`: the build order from the top up to and including the number on its `First version:` line;
   - `all of Want`: the whole build order, which holds the Want features only.

   No other feature starts, and never an Unsure or Never one: it gets no open step.
7. **Hand over the first picked feature**, as step 2 of the command says for a feature that is not started, with the paths of the roadmap and of that feature's part of the plan in its `--brief`. For the other picked features, keep one line in an `## Open steps` part of the roadmap (make it when missing): `- waits for the merge of {feature} · autopilot chat: hand over {the next picked one} as a feature that is not started (/rs:autopilot step 2), not as a part of a plan (after it: {the picked features still to come, in order})`. They are not the parts of a plan (`PR {m} of …`, step 6 of the command): none is designed yet, so each gets a design first, unless step 2 calls it small work.
