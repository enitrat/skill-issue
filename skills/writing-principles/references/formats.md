# Document formats

How `writing-principles` applies to common non-PR formats. Use these to check a draft, never to pad empty sections.

## Report or HTML artifact

- Use `artifact-house-style` for HTML artifacts.
- Keep it under a 7-minute read.
- Lead with the verdict if the reader asked for the report; otherwise open with the problem, then the verdict.
- Number any decisions so the reader can reply by number.
- Ground bugs and findings in concrete scenarios, and link primary sources (Slack threads, Notion pages, tickets, files) inline.

## Decisions for the user

Never present a bare "Decisions for you" list — without context, the reader cannot tell what the choice is about. For each decision, state in a few lines:
- the context and constraint creating the choice,
- the question, your recommendation, and any realistic alternative,
- the impact of the choice, and
- which product requirement it answers (or say explicitly that it does not answer one).

Number them when there are several so the user can reply by number.

## Slack or forwarded message

- Write in the user's own voice (mine past messages when available).
- Include only what the recipient needs to know or do.
- Copy to the clipboard (`pbcopy`); never post directly unless explicitly asked.

## TLDR or daily recap

- 1 line when possible, 15 lines at most.
- One bullet per item, outcome first, zero jargon.

## Bug report for a vendor

Three parts: (1) context — what you are integrating and trying to do, (2) what happens with the working setup, (3) what happens with theirs. No code dumps; state exact inputs and observed behaviour plainly.

## ADR or architecture docs

- Current state only, written from a blank slate — never diff or migration history.
- Cover architecture, load-bearing decisions (with rejected alternatives and consequences), and required setup. Do not restate what the code does.

## Design or API proposal

For peers who did not ask for the change and may be skeptical:
1. **Problem** (stated so it survives the proposal being rejected) and **actors** (introduced before their needs).
2. **Proposal in use** — a minimal example as if it already existed, compared against today on the same task.
3. **Load-bearing decisions** (the longest part) — for each, the constraint, the rejected alternative, and why it loses.
4. **Specification, drawbacks ("why not do this?"), rollout, and open questions.**

## UI copy

Sparse, neutral, fintech tone. No filler subtitles or cheerleading. Use the vendor's exact terms.
