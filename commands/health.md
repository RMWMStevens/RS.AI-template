---
description: Health check of a whole project (security, speed, cost, dependencies, end dates, outside view, server, backups). Changes nothing; you pick what gets fixed.
argument-hint: "[quick | part ...] [project]"
---

# /rs:health

`/rs:review` reads one PR and `/rs:maintain` the merged ones. This looks at the whole project as it is now, and reports. `{RS}` is the folder on the first line of `~/.claude/rules/rs-ai/core.md`.

## Rules
- **Change nothing:** no file in the project's repo, no setting, no server, no issue, no PR. The only files written are the health file, its details and the link to it (step 2). Fixing comes after the report, from my picks (step 6).
- **Never log in to a server.** Server data comes from blocks I paste (step 4).
- **A live site** gets only plain page requests, certificate and DNS lookups, and a connection test of ports on my own servers. No forms, no sign-in tries, no load, no scanner.
- **A work project** (no folder in `{RS}/projects/`, and no GitHub repo owned by the account `gh api user` names): run nothing at all against its production.
- **No secret value, personal data or log text** in the health file, its details or the report: names, dates and counts only.

## 1. Project and parts
The words: `$ARGUMENTS`.

| Part | Checks | Kind |
|---|---|---|
| `security` | the whole app, and the personal data it keeps | deep |
| `speed` | start, download, pages and API, database, tests, build and CI time | deep |
| `cost` | CI minutes, server, domains, mail, paid APIs against their limits or budget | quick |
| `dependencies` | known vulnerabilities, outdated packages, end of support | quick |
| `expiry` | end dates of certificates, domains, keys and logins | quick |
| `outside` | security headers, redirects, open ports, DNS records against forged mail | quick |
| `server` | errors, uptime, room to grow, whether the alarms work | quick, needs a paste |
| `backups` | age of the newest copy, and the restore test | quick, needs a paste |

- **No part named:** every part. **`quick`:** every part but the deep two. **Part names:** those parts only, deep ones too (`quick` then adds nothing).
- **A project name** is a folder directly in `{RS}/projects/`. Its repo is the folder that its README's `Lokale map:` line names, beside `{RS}`.
- **No project name:** the current folder's repo (from a worktree: its main checkout). Its notes are the `{RS}/projects/` folder whose README's `Lokale map:` line names the repo's folder. In no git repo: ask which project.
- **Any other word, or two project names:** stop. List the parts, `quick` and the project names.
- **A part that does not apply** (no server, no backups) is skipped without a line. A project with no repo has no `security` or `speed`; its `dependencies` is the end of support of the systems in `## Facts`. A part that applies and could not run is reported as `not checked: {why}`, never as fine.

## 2. The health file
- **Where:** the file in `{RS}/projects/{project}/` whose name ends `-health.md` (new: `{yyyyMMdd}-health.md`). A repo with no such folder: `~/.rs-ai/health/{repo}-health.md`. Never in the project's repo: a public repo, or colleagues, would see open holes.
- **Details** (findings in full): `{health file name without .md}/{yyyyMMdd}-details.md` next to it.
- **At most 15,000 bytes** (`wc -c`). Keep the newest 6 check lines, and always the newest `full` one.
- Link it from the project's README, or from a note the README links when that would pass 10,000 bytes.

```text
# {project}: health
## Open steps
- due {yyyy-MM-dd HH:mm} · {what}
## Facts
Domains (with the end date of each `.nl`), live addresses, servers and the blocks that worked, logs, alarms, backups
(place, file name, schedule), paid services with their limits, keys and logins (name, used by, end date, renews by
itself or not, where to renew).
## Settled
- {n} · {yyyy-MM-dd} · {point} · {why it stays}
## Open points
Next number: {n}
- {n} · {✓|?|✗} · {part} · since {yyyy-MM-dd} · {what} · {effect}
## Checks
- {yyyy-MM-dd} · {full sha} · {full, quick or the part names} · {key numbers} · {subagent tokens}
```
A number is given once and never used again. `## Checks` is newest first. `full` means every part, both deep ones included.

**First run** (no health file): fill `## Facts` from the repo, the project's notes (also those its README links elsewhere) and earlier reviews, and take their open and settled points. Then ask, in one round, only what I alone know. An end date I don't know, or whether something renews by itself, becomes an open step such as `- when I decide · give the end date of {name}` and holds nothing.

## 3. Run order
1. Read the health file and the project's `README.md`.
2. **Paste blocks first** (parts `server` and `backups`): show them at once (step 4), so I can paste while the rest runs.
3. **A worktree of its own** for anything that builds, tests or measures: `git -C "{repo}" fetch`, then `git -C "{repo}" worktree add --detach "{parent folder of the checkout}/( local )/worktrees/{repo name}/health-{yyyyMMdd}" origin/main` (beside the checkout, never inside it). Remove it at the end, and stop the processes you started, by PID.
4. **Deep parts:** each a fresh subagent (`general-purpose`, model `opus`, effort `high`), started before the quick checks, with its brief from step 7. Before you report a finding, read its line again at that sha and drop one that does not hold.
5. **Quick parts** in this chat.

### cost
CI, the last 30 days in three periods of 10: `gh run list -R {owner}/{repo} --created "{from}..{to}" --limit 1000 --json startedAt,updatedAt`, run times added up (say it is an estimate, not billed minutes; a public repo pays none). GitHub stops at 1,000 runs without a message: a period that returns 1,000 is cut off, so split it. Then every paid or limited thing in `## Facts` against its limit or budget. Usage that only a web page shows: ask for the number, else `not checked`.

### dependencies
- `gh api "repos/{owner}/{repo}/dependabot/alerts?state=open" --paginate`. Alerts switched off is a finding.
- In the worktree, what the repo uses: `dotnet restore`, then `dotnet list {solution} package --vulnerable --include-transitive` and `--outdated`; `npm audit` and `npm outdated`; the same for other package managers.
- End of support of each runtime, system and framework the repo and `## Facts` name, from the vendor's page or `https://endoflife.date/api/{product}.json`.
- A version the repo holds back on purpose (`ignore` in `.github/dependabot.yml`, a decision record) is not a finding.

### expiry
- Certificate: `echo | openssl s_client -connect {host}:443 -servername {host} 2>/dev/null | openssl x509 -noout -enddate -issuer`.
- Domain: `curl -sL https://rdap.org/domain/{domain}`, the event `expiration`. `.nl` gives no date: take it from `## Facts`.
- Keys and logins: from `## Facts`.
- An end date within 30 days is a finding. A date that nothing renews by itself also gets `- due {end date minus 30 days} 09:00 · renew {name} ({where})` in `## Open steps`, whatever its distance. Its line goes once the date is renewed.

### outside
- `curl -sI` on `http://` and `https://`: the redirect to https, `Strict-Transport-Security`, `Content-Security-Policy`, `X-Content-Type-Options`, framing protection, `Referrer-Policy`, cookie flags.
- Ports, on my own servers only (behind a proxy, use the server's own address from `## Facts`): `powershell.exe -NoProfile -Command "Test-NetConnection {host} -Port {port}"` (Linux: `nc -zw3 {host} {port}`) for 21, 22, 25, 80, 443, 3306, 5432, 8080, 10000 and the ports in `## Facts`. An open port with no reason in `## Facts` is a finding.
- Mail: the TXT record (`Resolve-DnsName -Type TXT {name}`, Linux: `host -t TXT {name}`) of `{domain}` (SPF), `_dmarc.{domain}`, and `{selector}._domainkey.{domain}` for each selector in `## Facts`. A domain that sends no mail needs an SPF and DMARC record that say so.

### server
From the pasted output: errors and uptime over 30 days; disk, memory, database, photo and log size, and when each fills up at the growth since the last check; each alarm switched on, with an active notification and recent data. An alarm that is off, has no notification or gets no data is a finding.

### backups
From the pasted output: a newest copy older than its schedule, a failed check, broken links, a table that is empty in or missing from the copy and not empty live, a copy with no tables, or clearly fewer photo files than live is a finding. Say in the report that the app was not started on the copy.

## 4. Paste blocks
One read-only block per machine, with the machine named above it. Use the block in `## Facts` that worked; else make one from these and store it there once it works. Every block prints one line per item (counts, dates, sizes), no message texts, names of people or addresses, and ends with `echo "--- end"`. A live database is opened only as the user the app runs as, read-only: another user can leave files behind that the app cannot open. Without my output, the part is `not checked` and `## Open steps` gets `- when I decide · paste the {machine} block for /rs:health (in Facts)`.

**App server** (Linux, systemd; the error pattern is the one this app logs an error with: read it in the code):
```bash
systemctl show {unit} -p ActiveState -p NRestarts -p MemoryCurrent -p MemoryPeak
echo "error lines 30d: $(journalctl -u {unit} --since -30d -o cat --no-pager | grep -cE '{error pattern}')"
echo "log starts: $(journalctl -u {unit} -o short-iso --no-pager | head -n 1 | cut -c1-10)"
journalctl --disk-usage
df -h / | tail -n 1
free -m | sed -n 2p
du -sh {database file} {photo folder}
uptime -s
echo "--- end"
```

**Alarms and uptime** (Uptime Kuma 2 with SQLite, as its user; status 1 is up):
```bash
python3 - <<'EOF'
import sqlite3
db = sqlite3.connect("file:{kuma folder}/data/kuma.db?mode=ro", uri=True)
print("name|active|alerts|last_status|last_beat_utc|uptime_30d")
for row in db.execute("""SELECT m.name, m.active,
 (SELECT COUNT(*) FROM monitor_notification l JOIN notification n ON n.id = l.notification_id AND n.active = 1 WHERE l.monitor_id = m.id),
 (SELECT status FROM heartbeat h WHERE h.monitor_id = m.id ORDER BY time DESC LIMIT 1),
 (SELECT MAX(time) FROM heartbeat h WHERE h.monitor_id = m.id),
 (SELECT ROUND(100.0 * SUM(up) / NULLIF(SUM(up) + SUM(down), 0), 2) FROM stat_daily s
   WHERE s.monitor_id = m.id AND s.timestamp >= CAST(strftime('%s', 'now', '-30 days') AS INTEGER))
 FROM monitor m"""):
    print(*row, sep="|")
EOF
echo "--- end"
```

**Restore test** (backup machine). It loads the newest copy in memory, so nothing is written to its disk:
```bash
sudo python3 - <<'EOF'
import glob, os, sqlite3, time
copies = sorted(glob.glob("{copies folder}/{file pattern}"))
print("copies:", len(copies))
if copies:
    newest = copies[-1]
    print("newest:", os.path.basename(newest), "age hours:", round((time.time() - os.path.getmtime(newest)) / 3600))
    memory = sqlite3.connect(":memory:")
    try:
        sqlite3.connect("file:" + newest + "?mode=ro&immutable=1", uri=True).backup(memory)
        print("check:", memory.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
        print("broken links:", len(memory.execute("PRAGMA foreign_key_check").fetchall()))
        for (table,) in memory.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
            print("rows", table, memory.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0])
    except sqlite3.DatabaseError as error:
        print("check: False", type(error).__name__)
print("photo files:", len(glob.glob("{photo copies folder}/*")))
EOF
echo "--- end"
```

**Live counts** (app server, to compare with the copy):
```bash
sudo -u {app user} python3 - <<'EOF'
import sqlite3
live = sqlite3.connect("file:{database file}?mode=ro", uri=True)
for (table,) in live.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall():
    print("rows", table, live.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0])
EOF
echo "photo files: $(sudo ls {photo folder} | wc -l)"
echo "--- end"
```

## 5. Report
Write the health file and the details, then answer with this and stop. It fits one phone screen: the worst 8 points, then `and {k} smaller ones in {details file}`.

- One numbered list, worst first: `{n} {✓|?|✗} {what}: {effect}. {new | worse | open since {date}}`. The mark is your advice: ✓ fix it, ? unsure (with why), ✗ leave it (with why).
- A point keeps its number. A settled point never comes back unless it got worse (then say what changed). A point that is fixed leaves `## Open points`: say so in one line.
- The key numbers that changed since the last check.
- One line per `not checked: {part}: {why}`.
- A clean check is one line: `{project}: nothing found ({parts}, {sha})`.

## 6. My picks
I answer with numbers.
- `{n} ✗` or "leave it": move the point to `## Settled` with my reason.
- A pick becomes normal work. In a repo the RS Autopilot works on (the project's README has a `Merging:` line): give the line I type in its running chat, `work on {title} (point {n} in {health file})`. Otherwise: small ones together on one branch, with a review and a PR (`rules/way-of-working.md`); a major one (needs a design, or changes behaviour, stored data or an interface) through `/rs:design`.

## 7. Briefs for the deep parts
Give each subagent its brief in full, with these filled in: the worktree, the sha, the project's `## Facts`, its settled points and open points (numbers and one line each). Add to both:
> Change nothing outside `{worktree}`. Send nothing to the live site or a production system. Read CLAUDE.md, docs and decision records first. Do not report a settled point unless it got worse, and say for each open point whether it still holds, under its number. No secret values or personal data in your answer. Every claim rests on a line you read or a run you did: say which. End with "Checked and good" and "Not checked".

**Security:**
> Review the security of this whole app. First list every way in (routes, jobs, message handlers, uploads, pages) with a search, and count them; then check each. Sign-in and sessions: cookies, expiry, sign out everywhere, no development sign-in in a production build. Access per way in: who may call it, and can they read or change another user's or group's data; admin parts. Invitations and share links: guessable, expiry, revoke. Input: injection (SQL, commands, paths), output encoding (XSS), request forgery. Uploads: type and size, parsing, where they land, who can fetch them. Outgoing calls: user-given addresses that reach internal hosts, redirects, AI calls with imported text, cost limits. Abuse: rate limits, filling disk, mail or quota. Headers, CORS, CSP. What stays on the device after sign-out. Secrets in the repo, its history, config and logs. Deploy path: CI secrets and permissions, who can push, server user and service limits. GitHub: collaborators, branch protection, allowed actions (`gh api`, read only). Personal data: what is kept, why, how long; does deleting an account remove all of it; is it in logs or backups; does it leave the EU. Do not report vulnerable package versions: another check does. Per finding: severity (high, medium, low), size (small, or major: needs a design or changes behaviour, data or an interface), file:line, how it is abused, evidence, fix. A safe pattern that only looks risky is not a finding.

**Speed:**
> Measure the speed of this whole app, on a local copy. Every number comes from a run you name, or is "not measured". Start (cold and warm), first download size, the slowest pages and API calls, database queries (N+1, missing indexes, large reads), image sizes and caching, test suite time, build and publish time, CI run time. Compare with the budgets in the project's CLAUDE.md and with the last check's numbers: {key numbers}. Per finding: the gain, the risk, the measured cost, the effort, file:line, and whether the code stays easy to follow. Name every speed-up you see.

## The monthly run
For an autopilot ask chat (`scripts/autopilot/chat/empty-queue.md`). Where this differs from the above, this wins.
- Write only in your item folder. The worktree is `{item folder}/worktree`. Instead of the real files, write the whole new health file as `{item folder}/{health file name}` and the details as `{item folder}/{yyyyMMdd}-details.md`; the autopilot chat copies both, so write the details file also when it holds nothing.
- Read the project's health file again just before you write yours, and keep what changed since the start.
- Ask no questions: what only I know becomes an open step. There is no paste, so `server` and `backups` are `not checked`, with their open steps.
- `answer.md` starts with `Health: clean` or `Health: {k} points need you`. A point needs me when it is new or worse, or an end date is within 30 days.
