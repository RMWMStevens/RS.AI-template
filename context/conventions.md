# Conventions

## Files

- Start the name of each new note, report and data file with the date: `yyyyMMdd-{slug}.{ext}`. They then sort by date.
- A project's roadmap is `roadmap.md`, without a date.
- Create only what I asked for, plus what my rules and preferences require (such as the work note).
- Put nothing loose in a project root or directly in `notes/`. Each report, data set or script kit gets its own named subfolder.
- Keep read-only reference files in `projects/{project}/{yyyyMMdd}-{slug}/ref/`. Add a `README.md` with their description, source link, licence and fetch script, if any. Never add secrets, real bank data or files over 100 MB. Git ignores this folder: only the autopilot's Ref run copies it, so without that the files stay on this computer. Review binary files yourself: the run scans only text.
