---
name: change-description
description: Write or rewrite a PR body, changeset, or branch summary for a reviewer who has not read the code. Use when opening a PR, updating or shortening a PR description, or summarising a branch's changes.
---

# Change description

Applies `writing-principles` to pull requests. The reader is a reviewer or operator switching in from other work, with zero context on your branch, who will spend **under a minute** reading this (under 30 seconds for small PRs).

A PR description is not a diff walkthrough and not a history of how you built it. It answers up to four questions in order, omitting any that have nothing important to say (never write "None" or placeholders):

1. **Why does this exist, and what does the system do now?**
2. **What does it look like in practice?**
3. **What non-obvious decisions am I accepting?**
4. **What could break, or what must happen to merge and deploy safely?**

## 1. Orient a zero-context reader

Never open with a bold solution statement, a CLI flag, or an internal symbol — the reader does not know what problem they are looking at yet.

Start directly under the title (no `## Summary` heading needed) with 2–4 plain sentences in **context → problem → new state** order:
- What part of the system or external constraint this touches (explain how an outside system works in a sentence when it matters).
- The concrete problem, incident, or product requirement it solves.
- What the system does now, in plain product or system terms.

Put `Closes <TICKET>` on line 1 when a ticket exists (keep ticket IDs out of the prose). If something breaks on merge or blocks review, put a `> [!IMPORTANT]` callout directly below the opening.

For a **tiny PR** (one fix or rename), stop here — 1–3 plain lines, no headings.

## 2. Show the change in the right medium

Use whatever medium lets the reviewer see the change directly, mixing them when a PR spans layers. Add headings only when the body is long enough to need them:

- **UI / product:** screenshots in a table (`Before | After`, `Desktop | Phone`, or one row per state), plus any subtle UI rule or intentional out-of-scope cut.
- **API:** the new API first, then a minimal usage example with all noise cut out.
- **Refactor:** what kind of refactor and why the new design is better; a `mermaid` diagram only if the boundary changed; note behaviour changes (or state "Production behaviour is unchanged" in the opening and omit the section).
- **Feature / backend:** user- or operator-visible effects (never file walkthroughs or internals), plus a `mermaid` diagram or minimal rename `diff` only if the shape is worth seeing.

## 3. Decisions, side effects, and merge actions (only when present)

Include only what would cause a reviewer to approve something they shouldn't or an operator to break something. Collapse a one-item section into a sentence in the nearest section.

- **Product-visible changes:** small section near the end flagging user-facing effects to watch out for (especially in backend or refactor PRs).
- **Decisions:** only choices a reviewer is likely to question — the choice and the constraint that forced it (name an alternative only if a reviewer would suggest it). Mark merge blockers **Open decision** and say what it waits on.
- **Before you merge:** numbered imperative steps grouped by timing (`Before merge`, `Right after deploy`, `Later`), each with its expected output. Use `> [!WARNING]` only for a real point of no return. Link manual later rollouts to a runbook in one line.
- **Risks:** plausible failures this diff can cause, as a `Risk | What on-call sees` table.
- **How it was tested:** only when it tells the reviewer something the diff does not (e.g., a production dry-run or an important path that did not run).

## Screenshots

- Attach with `gh ... --attach` (or the platform's upload flow) and present in a table.
- Keep or refresh screenshots on every rewrite.
- **Inspect every "After" image before posting** — it must visibly show what changed.

## Restraints

- **No `<details>` blocks.** Hidden text is almost always noise; if it matters, show it, and if it doesn't, cut it.
- **Consequences, not mechanics.** "Merging before `infra-apply` breaks `/api/fund` at boot on mainnet", not "ordering matters".
- **Durable facts only.** Omit CI status, commit SHAs, drifting counts, review scaffolding, non-blocking third-party asks, and future work.

## Workflow

1. **Commit and push first.** Every claim must match `HEAD` against the PR's actual base branch (for a stacked PR, the parent branch — not `main`).
2. Read the diff against base and any context behind key decisions.
3. **Rewrite from scratch** (never patch an existing body; patched bodies accrete stale claims). Rewrite the title too if scope moved. If another model drafts the prose, verify every claim against `HEAD` yourself before posting.
4. **Verify and prune:** cut every claim you cannot point to in the diff, and every line a reviewer or operator wouldn't miss.
5. **Publish directly** (using the PR tool or `gh pr edit --body-file` / `gh pr create`) unless asked for a draft. Report any corrections made to a previous body and any docs or comments in the diff that contradict `HEAD`.

See [references/examples.md](references/examples.md) for tiny, UI, API, refactor, and operational examples.
