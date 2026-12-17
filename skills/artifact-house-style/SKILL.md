---
name: artifact-house-style
description: The user's default look for HTML artifacts (claude.ai Artifacts, published pages, explainers, guides, reports, write-ups), from Zama's shared artifact style. Neutral near-white ground, near-black ink, Telegraf titles over Figtree text, thin rules, a grey side rail with the Zama mark, and Zama yellow at most once per page. Use whenever you write a page to publish as an artifact, unless the user asks for a different look or the page is a game or a one-screen app.
---

# Artifact house style

`template.html`, next to this file, is the user's chosen look for artifacts. It follows Zama's shared artifact style (https://claude.ai/artifact/ExTZa6qWoLyXagEqYFREz1), which takes its colors from the Super App design system. When you write an artifact, start from the template. It overrides the `artifact-design` skill's advice to invent a palette and type pairing for each subject. The rest of `artifact-design` still applies: the page contract, both themes, responsive layout, copy, and the publish check.

## How to start a page

1. Copy the template to the new page's path: `cp <skill-dir>/template.html <scratchpad>/<name>.html`. Never retype the `@font-face` line or the rail's `<img>`. They hold the Telegraf font and the Zama mark as base64, and only render from that embedded data.
2. Edit the copy. Keep the whole `<style>` block. Replace the placeholder content inside `.wrap`.
3. Set `<title>`, the rail text (`Owner · Page title`, version), and the meta block (owner, status, date). Every artifact carries owner, status and date.
4. Publish it with `claude-artifacts publish <file>`.

## Rules

- **Color.** Take every color from the tokens on `:root`. Neutral ground (`--paper`, `--card`, `--rail`), ink (`--ink`, `--ink2` for labels and secondary text), and `--rule` and `--frame` for lines. Zama yellow (`--y`) appears at most once per page, usually as the `.tag`. `--y-tint` is a highlight surface. `--good`, `--warn`, `--bad` and `--info` only mark states.
- **Type.** Telegraf for titles and figures, 16px and up. Figtree for reading and UI text. JetBrains Mono only for code. Weights stop at 600. A muted `.eye` label sits above each title, in sentence case.
- **Lines and shapes.** Thin 1px rules separate rows and sections. There are no shadows, except on the `.tag`. Framed things (code, figures, screenshots, callouts) use a 1px `--frame` border and 12px radius. Buttons use 8px. Chips are pills.

## What the template gives you

- **Shell**: a 72px `.rail` with the mark, the section name set vertically, and the version. Then `.wrap` holds `.top` (`.tag` or `.stamp` on the left, `.meta` on the right) and a `.hero` (eye, h1, `.lead`, optional `.ask` block). The rail disappears below 560px.
- **Long pages**: `.doc` puts a sticky `nav.toc` ("On this page", with scrollspy) next to `main`. Below 980px it becomes the `.mobile-toc` disclosure.
- **Components**: `section` with `.eye` and `h2`, `.two` columns, `.steps` and `.row` numbered rows, `.list` titled rows, `.cards`, `.step` big-numbered playbook steps, `.callout` (plain, or `good`, `warn`, `bad`, `info`), `.highlight`, `.frame` media frame with `.frame-head`, `.frame-body` and `.frame-foot`, `.btn`, `.chip`, `figure.code` (caption, Copy button, Prism highlighting), `.compare` before/after tabs, `.table-wrap` table, and `footer.end`.

## Adapting it

- Use only the components the content needs. Delete the CSS for components you don't use only if the page gets large.
- A short memo with no sections to navigate drops `nav.toc` and `.mobile-toc`, and uses `main` directly instead of `.doc`.
- Drop `.ask` when the page asks the reader for nothing. Use `.stamp` instead of `.tag` for a status such as "Superseded".
- When you add a component, build it in the same vocabulary: tokens only, thin rules, a muted label above, a 12px radius on anything framed, and no yellow.
- Numbers on rows and steps appear only when the order matters.
- To highlight another language, add its Prism component script after `prism-typescript`, pinned to version 1.29.0 (for example `prism-rust.min.js`).
