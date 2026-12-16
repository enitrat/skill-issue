---
name: artifact-house-style
description: The user's default look for HTML artifacts (claude.ai Artifacts, published pages, explainers, guides, reports, write-ups). A yellow masthead with Telegraf type, black 1px rules, zero radius, black code blocks, and a sticky table of contents. Use whenever you write a page to publish as an artifact, unless the user asks for a different look or the page is a game or a one-screen app.
---

# Artifact house style

`template.html`, next to this file, is the user's chosen look for artifacts. When you write an artifact, start from it. It overrides the `artifact-design` skill's advice to invent a palette and type pairing for each subject. The rest of `artifact-design` still applies: the page contract, both themes, responsive layout, copy, and the publish check.

## How to start a page

1. Copy the template to the new page's path: `cp <skill-dir>/template.html <scratchpad>/<name>.html`. Never write the `@font-face` lines yourself. They hold the Telegraf font as base64, about 70 KB, and the font only renders from that embedded data.
2. Edit the copy. Keep the whole `<style>` block. Replace the placeholder content between `<header class="hero">` and the end of `</main>`.
3. Set `<title>` to the page's real name.
4. Publish it with `claude-artifacts publish <file>`.

## What the template gives you

- **Tokens** on `:root`, with a light and a dark set. Take every new color from them. `--accent` (#FFD208) is the only brand color. `--bad` and `--good` are for status only.
- **Type**: Telegraf (display and body, weights 400 and 600) and JetBrains Mono for labels, numbers, and code.
- **Shell**: a yellow `.hero` (eyebrow, h1 with a mono `<em>` keyword, audience row), then `.shell` with a sticky `.rail` contents list on the left (scrollspy and a progress percentage) and `main.prose` on the right. Below 980px the rail becomes the `.mobile-toc` disclosure.
- **Components**: `section.chapter` with `.chapter-head`/`.chapter-num`, `h3 .idx`, `.lede`, `.callout`, `figure.code` (caption bar, language tag, Copy button, Prism highlighting), `.compare` before/after tabs, `.primer` box, `.principles` grid, `.table-wrap` table, `.rule` numbered steps, `.refs` list, `.diagram` frame with `.diagram-head` and `.btn`/`.seg`/`.chip` controls, and `footer.end`.

## Adapting it

- Use only the components the content needs. Delete the CSS for components you don't use only if the page gets large. Keep the CSS for any component you do use.
- When the page has no chapters (a short memo), drop the `.rail`, `.mobile-toc`, and `.progress` elements and their script. Then set `.shell` to a single column.
- When you add a new component, build it in the same vocabulary: 1px `var(--rule)` borders, no border radius, no shadows, mono uppercase labels with letter-spacing, and yellow only for the active or highlighted state.
- Chapter numbers (`01`, `02`) appear only when the chapters are an ordered sequence. For unordered sections, remove `.chapter-num`.
- To highlight another language, add its Prism component script after `prism-typescript`, pinned to version 1.29.0 (for example `prism-rust.min.js`).
