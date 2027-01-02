# Live Vibe proofs (`vibe-check`)

A proof that needs a live Vibe (a guard, a prompt, one of its tools) runs in a build or change with `vibe-check`. Never start `vibe` yourself.

```
python "{RS.AI folder}/scripts/autopilot/autopilot.py" vibe-check --name {name} --prompt-file {file}
```

- It is one small Vibe run with our guard on. `--folder {folder}` is where it runs: a worktree of the repo (read only) or a folder in the temp folder, `${TMPDIR:-${TEMP:-/tmp}}` (it may write there). Without it, a new temp folder. `--add-dir` takes the same places, read only. `--system-prompt-file` takes a file. None of them may hold a `.vibe` other than the default branch's: the run does not start.
- It prints Vibe's answer, the folder with the full output, the tool calls the guard denied, the time and the cost at list price. It waits: on exit 3, run the `--wait` line it prints. Exit 1 means it was no good run.
- Read the answer yourself: a good run only means that Vibe ran, not that the proof holds.
- A check needs no yes from me and has no count or price limit: run what the proof needs, and don't ask.
- It can only read files, unless you name more tools: `--tools read_file,write_file,bash`. Name only what the proof needs: the guard reads each command, not what a program does. This Vibe has no search tool, so name the files in the prompt.
- Your PR stays a draft, and is not merged, while the last run under a name did not end well. Run it again under the same name.
- A proof that cannot run: ask me in `questions.json` (`needsUser`) whether to leave it out. Never report it as done, and never only name it in `watchOut`.
