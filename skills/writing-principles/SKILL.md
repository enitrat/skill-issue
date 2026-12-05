---
name: writing-principles
description: First principles for writing anything another person reads to understand or decide — reports, artifacts, proposals, ADRs, docs, Slack messages, recaps, vendor bug reports, UI copy, and PR descriptions. Use whenever drafting, rewriting, or reviewing prose for someone else, or turning research into a write-up.
---

# Writing principles

Writing is not assembling bricks; it is running a SAT solver over what you think you know. Talking lets you skirt three questions: *What specifically is your claim? Why exactly do you believe it? How do the individual points logically connect?* On the page, every forced link breaks the argument.

Your job is to untangle a knot of context into a single unbroken thread for an intelligent reader with no context and limited time. When a connection feels forced, unwind and fix the reasoning — never paper over a faulty link with phrasing.

## 1. Untangle the logic first

Before headings or layout, state the thesis and logical chain in 2–3 plain sentences. If you cannot, the thinking is unfinished.

- **Defend a claim, not a topic.** "Move vault logic into the SDK because every host rebuilds it wrong" is a thesis; "Vault API redesign" is a category. Cut anything that does not pull on the thread.
- **Give the real why.** State the concrete benefit or product requirement — not your implementation reason.
- **Connect every step.** Each section answers the question the previous one raised. Read only the headings: if they do not form a complete argument, fix the structure. Use prose with causal links (`because`, `so`, `which means`) when ideas depend on each other; use lists only for parallel items.

## 2. Describe the current state, not the journey

Write as if from a blank slate: how the system or decision stands *now*. The order you discovered things is the tangled knot; the reader needs the untangled thread. Drop intermediate attempts and diff narration. Compare before and after only when the reader must judge a change, showing the same task on both sides.

## 3. Match the opening to what the reader already holds

- **Reader does not hold the question yet** (PRs, proposals, unfamiliar topics, skeptical peers): open with **context → problem → answer**. Anchor on what they know (including how an external system works when it matters) so the answer lands on a question they now care about.
- **Reader already holds the question** (requested report, status update, daily recap): **lead with the verdict**, then the reasoning.
- **Disclose progressively, broad to detailed.** Known before new: never use a term on line 1 that only makes sense on line 12. Introduce actors before their needs, usage before specification, and causes before fixes.

## 4. Show, verify, and cut

- **Show rather than explain.** A concrete scenario, before/after table, or `mermaid` diagram beats a paragraph. Keep code snippets minimal with all noise cut out.
- **Verify every claim against the source at `HEAD`.** Mark assumptions explicitly. Exact numbers beat adjectives ("41 accounts", not "many"). State bad news at the top. If another model drafted the prose, verify every claim against `HEAD` before posting.
- **Cut everything that doesn't earn its reading time.** Delete decorative subtitles, provenance badges, throat-clearing ("note that", "in order to"), and empty-section notes. Keep writing as short as the argument allows (a PR under 1 minute, a report under 7 minutes — never pad to fill space).

## 5. Use the reader's words

- **Never coin jargon.** Use the vendor's or field's own terms ("MFA", not "prove"; never leak internal type names like `HolderIdentity` or invented labels like `leaves` or `Stranded`). If a domain term is unavoidable, define it in one clause where it first appears.
- **English by default**, even when prompted in French (unless explicitly asked for another language).
- **Direct prose.** Say who does what; use present tense for how the system works now.

## Format notes

For specific document types — **reports/artifacts, decisions for the user, Slack messages, TLDRs, vendor bug reports, ADRs/docs, proposals, and UI copy** — read [references/formats.md](references/formats.md). For pull requests and branch summaries, use `change-description`.
