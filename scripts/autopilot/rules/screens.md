# Screens: built as the mockup shows

For a change to a screen in a repo with a folder in RS.AI's `projects/`. The RS Autopilot refuses to publish or merge a PR that changes a screen file without this.

## Which PRs
- A screen file: `.axaml`, `.xaml`, `.razor`, `.cshtml`, `.html`, `.css`, `.scss`, `.jsx`, `.tsx`, `.svg` or an Android `res/` file under `layout`, `drawable` or `values`, outside test folders, plus what the `Screen files:` line of the project's notes README adds. `Screen files: none` there turns this off.
- Pictures are needed when someone can see a change in layout, order, parts, colours or sizes. Only other words, or nothing visible: give the reason as `noChange`. The reviewer checks it.

## Before the build (design)
A design note has `Screens:` under `## Feature`: `Screens: none`, or a line per screen with its requirement and the picture of its mockup, a path from the note's folder or a full path:

```
Screens:
- Import: R3, mockup `20261225-mockups/import.webp`
```

A build from a note without `Screens:` adds it before it changes code.

## Which mockup
- A new screen or a new layout first gets a mockup, which the user approves through the questions file.
- A small change to a screen that exists: the reference is a picture of that screen on `main`, with a requirement that says what changes. No question.
- The mockup counts together with the note's `## Decisions`: a difference the user chose is no finding.
- A mockup is saved as WebP at quality 85 (Playwright: pass `quality: 85`; its default 100 is lossless), not PNG: about half the bytes. It goes in the note's folder, at most 1,000,000 bytes (above that it does not sync, and neither does a new PNG over 50,000 bytes). A project's notes may name another folder.
- Before you write a screen, open each of its mockup pictures with your file reading tool, not only when you compare at the end.

## The pictures
One built picture per mockup picture, saved as WebP like the mockup, at its width and theme, in the autopilot's folder for the feature (never in git). The project's notes say how to make one. For a web page on Linux: `chromium-headless-shell --window-size={w},{h} --blink-settings=preferredColorScheme=1 --screenshot={file} {url}` (`1` is the light theme, `0` the dark one; plain `chromium --headless` makes no page under 500 wide). Then write `screens.json` in that folder:

```json
{"head": "{sha of the commit the pictures were made at}",
 "screens": [{"name": "Import", "mockup": "{path}", "built": "{path}", "verdict": "matches", "differences": "{what differs, or none}"}]}
```

or `{"head": "{sha}", "noChange": "{why nobody sees a difference}"}`. Each path is a full path, or one from the autopilot's folder for the feature.

- `verdict` is `matches` only when layout, order and parts are the same. Spacing, a shade or a few pixels may differ: say so in `differences`. So may a difference that the mockup itself explains, such as two notices in one picture that the app shows one at a time: say so in `differences` and the PR text, and ask nothing. Ask only when the look itself differs and you cannot match it. Else fix the screen.
- A built picture with the same bytes as its mockup is refused: it looks copied. Two real screenshots can come out equal, such as a mockup made from the running app with injected changes. Only then add `"identical": "{why they are equal}"` to that entry. The reviewer checks it. Never for a copied file. The same file as both is always refused.
- Two pictures of different screens or states must differ: compare the batch (`md5sum`), because equal files show one stale screen. Never hide the errors of the command that changes the screen (`adb`): a mistyped name fails without a word.
- A picture of a phone or tablet never holds the wallpaper, which can be a private photo: take the app's own screens, or draw a solid colour behind a home-screen widget first (it can be see-through) and cut the picture to the widget in memory. No model and no file gets a whole home screen.
- A screen file committed after `head` voids the pictures: make them again and write `head` anew.

## A new app
While the notes README has no `First screen:` line, build one screen only, then ask the user once with both pictures (`needsUser`), write `First screen: {screen}, seen (user, {date})` in the README, and only then build the others. Changes asked for then come first.

## A device the user must unlock
Do everything else first, then release the phone lock and ask: a question with `"needsUser": true` and `"needsDevice": true`. While it waits it takes no place in any queue. After the answer, go on with the pictures; still locked: ask again.
