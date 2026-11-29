---
name: eni-show-ui-change
description: Make a short annotated motion video of a UI change between two revisions of an app that renders in a browser (web app, Storybook, Electron renderer): what moved where, what is new, what got grouped. Built from real captures of both revisions and rendered frame by frame. Use when asked to show a redesign, a before/after, "what changed", a navigation or layout change, or to turn a branch's UI work into a video. Not for launch or promo clips.
---

# Show a UI change as a video

The viewer has never seen the app. After one watch they know what changed and where each thing went. The video is one continuous shot: the real old UI, an x-ray (the page as a grey skeleton) where each change moves, then the real new UI.

## 1. Pin the claims

Write the video as claims: "Pages: sidebar → top bar", "Pending items → one Inbox tab". When the user named the changes, those are the claims; otherwise propose them and confirm.

- Every claim cites evidence in the code: a diff hunk, a test or e2e selector, a code comment, a commit message. A claim without evidence is reworded or dropped. Why: the video shows what the product does, not the story you expect.
- Show only the claims. No measurement unless a claim is about size.

## 2. Find the state that shows the change

```
Does the change only appear with real content (an account, counts, pending items)?
├── Yes → find the state the designer reviewed it in: screenshots they made,
│         a seeded stack or fixture script in the project. Start your own servers
│         on it; never reuse another session's server, it can stop mid-run.
└── No  → the logged-out or empty state is fine.
```

Pick the "after" revision from evidence (what is running, uncommitted work in a worktree), not from a branch name.

## 3. Map the moves

One row per moving piece: old selector, new selector, kind, evidence. Take selectors from what the project already names: e2e page objects, test ids, data attributes, ARIA roles and labels; class names last, they change between revisions. `scripts/probe.mjs` lists what a page names. A piece keeps one id in both shots: the id is what pairs the old element with the new one. A piece inside another piece (a badge in a pill) is captured on its own, so it can enter while its container moves. Add small `@` anchors (a heading, a row) when the camera needs a tighter target than a whole panel. A container that moves to one place is one row; split it only when its children go to different places.

| Kind | When | How it moves |
|---|---|---|
| morph | in both layouts | flies from its old place to its new one, crossfading old pixels to new, aligned on its first line of text |
| fold | collapses into an entry point | small items gather into one stack, then fly into the entry point and shrink; the entry point pops as each one lands |
| enter | new | appears when what it holds has landed |
| state | an interaction | a cursor clicks; the state opens from its trigger |

Nothing in a claim vanishes. A removed piece folds into where it went, or the claim says it was removed.

Selected-state marks (the active nav item's or tab's indicator) are often siblings of the item: add them as pieces too, or they stay behind on the clean plate.

## 4. Capture both revisions on the same data

Both servers get the same backend and the same environment. Capture one shot per state the video shows: old, new, and each interaction (popover open, tab switched). Open `<name>.clean.png` once: anything left where a piece was is a piece you have not mapped. Each shot gives a clean plate (the layout with its moving pieces hidden, so no old pixels show behind a moving piece), the moving pieces alone on transparent, and the rects of every piece and skeleton bar. `references/capture.md` has the setup and `scripts/capture.mjs`.

## 5. Write the story

`story.js` is the timeline: `references/stage.md` has the API and an example, `templates/stage.html` the engine. If you cut pieces any other way than from the plates (crops out of a full screenshot), tell the user before rendering.

## 6. Choreograph

One act per claim. All x-ray acts come first, then the full reveal, then the acts that click: a popover or a tab switch needs the real UI under it.

- Zoom in on the region before it moves. Why: a move in a wide shot is unreadable on a phone. When the move spans the frame, the full frame is the shot; zoom in where it lands before its callout.
- Frame each shot from the rects it shows: for a move, the old and the new rects of what moves; for a result, the controls a viewer needs too (the buttons of a list you present). The engine computes the framing; never hand-tune coordinates.
- Every second of x-ray shows a move or a new callout; a still grey hold lasts under 0.5s. Hold 1.2s on the opening old UI, 1.2s on the full reveal, 2s on the last frame.
- Callouts: numbered pills in one accent (blue, unless the app is blue), numbered by claim in the order claims first appear on screen (`act(fn, { n: "wallet" })`: the engine numbers the keys; a claim split over several acts keeps its number), 5 words at most, one new callout at a time, each act's callouts gone before the next act. Name where things came from ("Was the header banner").
- Red marks only a problem, with copy that says the problem. When a claim fixes a problem the old UI shows (the same information scattered over several places), flag it in red during the opening hold. Why: it is the hook, and the later "Was the …" callouts point back at it.
- A piece moves in its own claim's act. Until that act starts, the engine shows it dimmed so it reads as coming up, not as a leftover; keep the wait short.
- `reflow()` moves the whole page skeleton once: call it in the act of the claim that changes the page layout. Pieces of other claims ride along dimmed until their act.
- Moves 450–700ms with ease-in-out; exits faster than entrances; stagger in reading order.

## 7. Review, render, verify

1. `render.mjs --timeline` prints when each act, move, callout and click starts, and warns about a callout on a wide shot; fix every warning. `--stills auto --sheet` renders one still per beat on one sheet; add a short full-speed clip of each act. Show them to the user and wait for a go. When no one can review, check each still yourself: the move reads as one object going somewhere (no pile of text, nothing vanishing); every callout is in empty space and readable; nothing sits in old colors outside its act; the frame shows what the callout names. Then render. Why: stills cannot show pacing, and a full render takes minutes.
2. Render the video in the background.
3. Check it. `ffprobe`: h264, yuv420p, 2880×2160, 60fps, the duration you planned. Four full-resolution frames: the first (real old UI, nothing cut), the busiest move (no ghost pixels behind moving pieces), the most zoomed callout scaled to 390px wide (its words readable), the last (real new UI, the controls a claim needs in frame).
4. Report: the claims, what was replayed, any fallback, and whether the after revision is uncommitted.

Never print or diff env files (`.env*`): they hold secrets, and anything printed stays in the transcript. Copy them without reading them.

Stop only the processes you started, by their pid. Never kill by name (`pkill -f render.mjs`): another run on the machine may be rendering.
