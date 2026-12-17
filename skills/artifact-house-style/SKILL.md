---
name: artifact-house-style
description: The user's default look for HTML artifacts (claude.ai Artifacts, published pages, explainers, guides, reports, write-ups). A neutral design system: near-white page, Telegraf titles, Figtree text, a sticky top bar with section tabs, owner, status and date at the top, and one yellow element. Use whenever you write a page to publish as an artifact, unless the user asks for a different look or the page is a game or a one-screen app.
---

# Artifact house style

`template.html` holds the design system: tokens, fonts and every piece below.
It replaces `artifact-design`'s step of inventing a palette and type pairing;
the rest of `artifact-design` still applies.

## Start a page

1. `cp <skill-dir>/template.html <scratchpad>/<name>.html`. Never retype the
   Telegraf `@font-face` lines: the fonts exist only as that base64.
2. Keep the whole `<style>` block. Replace the content of `.bar`, `<main>` and
   `<footer>`.
3. Fill the page name in `.brand`, one tab per section, and the `.meta` row.
4. Publish with `claude-artifacts publish <file>`.

## Rules

- **Owner, status and date in `.meta`, always.** A reader decides who to ask
  and whether the page is current before reading it.
- **One yellow element per page:** `.btn.primary` for the main action or `.mark`
  for the one highlight. Yellow is the only accent, so a second use makes the
  reader choose between them.
- **The h1 and `.lead` state the conclusion.** Background goes in later bands.
- **State colors only on `.tag`, always with a word inside:** `ok` done, `warn`
  at risk, `bad` blocked, `info` informational, plain `.tag` neutral. Color alone
  fails for color-blind readers and in print.
- **Mark unfinished work** with a tag: "Draft", "Proposal", "Not validated". An
  untagged claim reads as decided.
- **Colors come from tokens, never hex.** Each token holds its light and dark
  value through `light-dark()`; a hex value breaks one theme.
- **Weights stop at 600; paragraphs stay at 65ch.** Telegraf for titles, Figtree
  for text, Geist Mono for code.
- **Space on a 4px grid (8, 16, 24, 32). Radius 4px on controls, 12px on cards
  and media, full on tags. Depth is `--shadow`, never a border thicker than 1px.**

## Pick the piece

```
New section?                    → section.band, alternating .band.alt, with .head (.kicker "N · Name", h2, optional .lead)
Ordered steps or ranked items?  → ol.list (add h3 + p per item for titled items; .cols for two columns when items are short)
One thing the reader must not miss? → .callout with a state .tag first
A status per row?               → .card.table with a .tag in the status cell
Code or a command?              → .card.code with the Copy button
Screenshot, recording, diagram? → .frame; two to compare → .pair of figures, each figcaption led by a tag
A self-contained unit (option, component, person)? → .card with h3 + p
None of these                   → plain p and ul inside the band
```

Delete the pieces the page does not use. A page with one section drops the
section tabs and keeps `.brand`. A piece not listed here is built from the
tokens, grid and radii above, with no yellow.
