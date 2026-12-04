---
name: own-it
description: Review or redesign code as its owner, from the product need and first principles, hunting accidental complexity and compensating code. Use for /own-it, "this codebase is yours", architecture reviews, model or API-shape reviews, pre-merge design passes, cleanup after a big refactor, or whenever asked to find compensating code or propose redesigns from first principles. Combines with poteto-mode, thermos, emil-prep-for-prod and similar review skills.
---

# Own it

The argument names the scope: a PR, a branch, a package, a feature or a whole
repo. Anything after it is extra context or a deliverable; follow it.

## Stance

This codebase is yours: what it's for and how it's built are your call, and you'll
keep building on it. What exists now is a rough indicator of what must be built, not
a constraint. Challenge its shape when the product need says so.

Don't assume code answers a real need because it exists. Take a Cartesian approach:
doubt each piece until the product need justifies it.

## Method

1. **Product need first.** Find out what the scope is for: the product and business
   requirements, the users, the external systems it talks to. Read the Linear issue,
   PR body, specs and docs the scope references before reading the code. State the
   need in a few plain sentences.
2. **Read Parnas.** Read [references/parnas-1972.md](references/parnas-1972.md).
   Decompose by the design decisions most likely to change, not by processing steps.
   Each module hides one decision.
3. **Split the complexity.** Essential complexity is what the product need demands.
   Accidental complexity is what our design choices created. Name each piece as one
   or the other.
4. **Find compensating code**: code that exists to patch an earlier bad design
   (adapters between our own formats, guards against states the model should make
   impossible, duplicated or near-duplicated types, conversions, flags that
   special-case a leaky abstraction, docs explaining a workaround). For each piece,
   propose the redesign under which it would never have been written.
5. **Shrink the model.** Reduce the number of types, concepts and notions. Align on
   one strong core type model and remove conversions between formats.

## Rules

- No compensating code survives. A full rewrite is fine if it removes it.
- Don't add defensive programming or guards to cover a weak model; fix the model.
- Use plain words from the product domain, not invented jargon or implementation names.
- Optimize for a <1 minute read: state the target design, not a file-by-file walkthrough or diff history.
- Show, don't explain: use a minimal before/after snippet, type signature, or diagram when it beats a paragraph.

## Report

Write for an owner deciding on direction, not reading an audit log:

1. **Verdict (2–3 sentences).** What the product actually needs (essential complexity), whether the current shape fits it, and the main source of accidental complexity.
2. **Proposed redesigns.** Only the structural changes that matter (typically 1–3, ordered by impact). For each:
   - **The accidental complexity** (what's leaking, duplicated, or compensating—in plain words).
   - **The redesign** (the target shape, shown minimally if helpful).
   - **Why** (which changing decision it isolates per Parnas, or which product requirement it simplifies).
3. **Decisions for you** (only if there is a real judgment call). Context, the question, and the tradeoff/impact.

Skip inventories: no module tables, no "what I'd keep", no separate "delete" or "public API" lists (if an API changes, it's already in the redesign).

When the user asked for changes, not a report, apply the redesign and give the same concise summary of what the system looks like now and why.
