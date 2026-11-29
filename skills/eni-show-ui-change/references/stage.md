# The story

`story.js` sits next to the shots and writes the timeline. Every call starts where the previous one ended; `v.together` runs calls from the same moment. Refs name a rect: `"new:dashboard"`, `"old:banner"`, `"wallet:@popover"`, a bare id (looked up in the after shot), an array (their union) or `{ x, y, w, h }`.

```js
story({ before: "old", after: "new" }, (v) => {
  v.hold(1.2)                                   // the real old UI
  v.xray()                                      // scan line: old page → skeleton

  v.act(() => {                                 // claim 1
    v.camera(["old:@chrome", "new:@chrome"])    // zoom on the region before it moves
    v.together((at) => {
      at(() => v.reshape("old:@chrome", "new:@chrome"))
      at(() => v.move([
        { id: "logo", anchor: "tl" },
        { id: "dashboard" },
        { id: "activity", kind: "fold", into: "dashboard" },
        { group: ["help", "legal"], into: "logo" },
      ]))
    })
    v.reveal("new:@chrome")                     // the top bar in real color as soon as it lands
    v.callout("Pages → top bar", ["new:dashboard", "new:swap"])
    v.hold(1.2)
  })

  v.act(() => {                                 // claim 2
    v.camera("full")
    v.problem("Easy to miss", "old:toast")
    v.together((at) => {
      at(() => v.reflow())                      // the page skeleton moves to its new layout
      at(() => v.move([{ id: "toast", kind: "fold", into: "bell" }, { id: "bell", kind: "enter" }]))
    })
  })

  v.reveal()                                    // the whole new page in real color
  v.hold(1.2)
  v.act(() => {                                 // claim 3: an interaction
    v.camera(["new:pill", "wallet:@popover"])
    v.click("wallet")                           // cursor, click, popover opens from its trigger
    v.callout("Wallet in a popover", "wallet:@popover", { side: "left" })
    v.hold(1.2)                                 // the popover closes when the act ends
  })
  v.camera("full")
  v.hold(2)
})
```

## Calls

| Call | Does | Options |
|---|---|---|
| `hold(s)` | waits | |
| `together(fn)` | `fn(at)`; each `at(() => …)` starts at the same moment | |
| `act(fn)` | groups a claim; its callouts fade and its clicked states close when it ends; pieces it moves wake from dimmed when it starts | `n`: the claim's key or number; callouts show it, keys are numbered in order of first appearance |
| `camera(ref \| "full")` | frames the rect with a margin; a change of zoom is a zoom about the point both framings share; a move to where the camera already is costs no time | `dur` 0.9, `margin` 0.1, `maxZoom` 2.4 |
| `xray()` | scan line turns the old page into its skeleton | `dur` 0.9 |
| `reveal(ref?)` | scan line shows the new page in real color, in the rect or everywhere; a full reveal first brings the camera back to the full frame | `dur` 0.9 |
| `reflow()` | skeleton bars move to the new layout as a wave; bars inside a matched surface move with it | `dur` 0.7, `wave` 0.3 |
| `reshape(from, to)` | one skeleton surface becomes another (sidebar → top bar) | `dur` 0.6 |
| `move(rows)` | morphs, folds, enters (step 3 of the skill) | `dur` 0.6, `stagger` 0.05 |
| `callout(text, ref)` | numbered pill with a dashed box and leader; by default the pill goes on the side where it covers the least content, inside the frame | `n` (the claim's number), `side` auto/below/above/left/right, `dx`, `dy`, `gap` 0.45 |
| `problem(text, ref)` | red pill: the copy says what is wrong | same |
| `click(shot)` | cursor clicks the shot's `@trigger`; the region (default: every `@` rect of the shot) opens from it and stays until the act ends | `trigger`, `region`, `close` true (false keeps it, for a tab switch that stays), `grow` true (false for a tab switch), `hold` 1.6 (only outside an act) |
| `clear()` | fades the callouts on screen | |

Move rows: `{ id }` morphs the piece with the same id in both shots (`into` for a different new id; `anchor`: `text` default, `tl`, `center`). `{ id, kind: "fold", into }` flies an old piece into a new one, keeping its size until it lands; if nothing shows the target yet, it appears as the piece lands. `{ group: [ids], into }` merges several old pieces into the first, then folds it. `{ id, kind: "enter" }` shows a new piece once the row before it has landed.

Pieces no move touches still show: old ones leave with the x-ray, new ones arrive with a reveal that covers them whole. A new piece that no reveal covers (it sits outside a partial reveal) needs an `enter` row, or it never shows. A piece that sits in the page flow (a banner, a tab row) stays put in color while `reflow()` moves the bars around it: move it in the same `together` as the reflow.

## Render

```
node scripts/render.mjs <dir> --timeline           # when each act, move, callout and click starts, and WARNING lines (a callout on a wide shot)
node scripts/render.mjs <dir> --stills auto --sheet review # one still per beat, tiled into stills/review.png
node scripts/render.mjs <dir> --stills 1.5,4,7.5           # chosen moments
node scripts/render.mjs <dir> --clip 3-7 act1.mp4  # one act at full speed
node scripts/render.mjs <dir> video.mp4            # the whole video; minutes, run it in the background
```

The frame is 1440×1080 (4:3) rendered at 2× to 2880×2160, 60fps, h264 yuv420p. A stage error (a missing shot or piece) stops the render with its message.
