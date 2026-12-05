---
name: unslop-ui-copy
description: "Write and audit product UI copy — labels, buttons, empty states, confirmations, permissions, waiting states, errors, and receipts — inside websites and apps. Encodes neutral-vs-direct voice, silence by default, natural-fit restraint (never pitching underlying tech or privacy), and slot-by-slot contracts. Complementary to emil-unslop-writing (long-form prose)."
---

# Unslop UI Copy

UI copy is an operational instrument, not prose and not marketing. Every word inside an interface competes with the numbers, state, and controls the user came to inspect or act on.

The failure modes this skill exists to stop:
- **Filled optional slots:** subtitles, helper text, and empty-state descriptions written only because a component prop exists.
- **Wrong perspective:** chatty `"your"` on viewer-independent state, or passive system-speak when the user is blocked.
- **Selling the plumbing:** pitching the product or its underlying tech (privacy, encryption, security, AI) to someone already using it.
- **Hidden consequences, actors, or state:** errors that skip whether funds or data changed, loaders that hide who is waiting, verbs that hide permanence, and receipts that cannot stand on their own.
- **Unverified claims:** guessed causes, promised off-screen side effects, or invented categories absent from code or spec.

## 1. String Decision Procedure

Walk this tree for every string added or touched:

```md
Is this a commitment preview, destructive confirmation, permission boundary, receipt, or write error?
├── Yes → Follow its slot contract in Section 4. Never strip required facts.
└── No
    ├── Does deleting this string leave the user unable to act or unaware of a real consequence?
    │   └── No → DELETE IT. Omit the prop or pass `null`.
    └── Yes
        ├── Does an adjacent title, badge, icon, or button already state this?
        │   └── Yes → DELETE IT.
        ├── Does it pitch the product or advertise underlying tech/privacy/security
        │   that does not change a decision on this screen?
        │   └── Yes → DELETE IT.
        ├── Does it claim behavior, timing, a cause, or a number not verified in code/spec?
        │   └── Yes → DELETE IT or verify against source.
        └── Otherwise → Apply Perspective (Section 2) and Slot Contract (Section 4).
```

*Why:* Agents treat optional props (`subtitle`, `description`, `footer`) as fields to fill. Redundant text trains users to ignore UI copy altogether — including the rare line that actually warns them.

## 2. Perspective: Neutral State vs. Direct Action

Walk this tree before choosing pronouns or phrasing:

```md
Does the string describe a state that is true regardless of who is looking at it?
(account balance, on-chain operation, label, metric, status, protocol fact)
├── Yes → NEUTRAL (actorless / third-person).
│         "Balance", "Sent 100 USDC", "Network fee", "Pending confirmation".
│         Never "Your balance" or "You sent".
└── No → Is the user blocked, required to act, or is their own setup the cause?
         ├── Yes → DIRECT ("you" / "your" / imperative).
         │         "Not enough ETH to cover network fees",
         │         "Your wallet is on an unsupported network",
         │         "Switch to Ethereum", "Try sending less".
         └── No → NEUTRAL.
```

*Why:* Viewer-independent facts stay accurate whether the user is viewing their own account, a shared workspace, or another address — neutral phrasing avoids viewer-dependent branching and reads as calm state. Reserving `you` / `your` for genuine blockers and actions keeps direct address high-signal.

## 3. Never Sell the Plumbing

Never market the product or advertise underlying mechanisms (privacy, encryption, zero-knowledge, security, AI, speed) inside operational UI.

Surface an underlying guarantee **only** at the exact boundary where it changes what the user must decide or expect — for example, when an item becomes public instead of private, when a limit applies, or what access a permission grants.

*Why:* Users inside an app already chose the product. Repeating `"Private, encrypted transfer"` or `"Bank-grade security"` on routine screens reads as defensive hype and numbs users to real visibility boundaries when they actually matter.

## 4. Slot Contracts

### Labels, headings, tabs, and metrics
- Sentence case (`"View activity"`, not `"View Activity"`). 1–3 concrete words.
- One term per concept across the entire app; never cycle synonyms.
- Neutral phrasing. Never add a subtitle that restates the heading (`"This transaction didn't go through"` under `"Transaction failed"`).

### Buttons and controls
- Imperative verb or verb + object. Never first-person (`"Sign up"`, never `"Sign me up"`).
- **Match verb permanence to reality:** `Delete permanently` (not `Remove`) when irreversible; `Move to trash` or `Archive` when reversible; `Revoke` for permissions; `Disconnect` (not `Log out`) for wallet sessions.
- **On blockers and errors, the primary button is the fix** (`Try sending less`, `Top up ETH`, `Switch to Ethereum`), never a dead-end `OK` or a generic `Retry` when retrying cannot succeed.
- Never write meta-instructions telling the user to click a visible button (`"Tap Delete below"`).

*Why:* Users judge reversibility and next steps from button verbs before reading body copy.

### Empty states
- State the absence neutrally in 2–4 words (`"No transactions"`, `"No deleted items"`).
- Add one short line **only** when one of three things is true:
  1. A filter or date range may be hiding data (`"Try changing the date range"`).
  2. A prerequisite is missing (`"Connect a bank account to view this metric"` + action button).
  3. The view has a non-obvious scope (`"Public dashboards are visible to everyone in the workspace"`).
- Never describe what *would* appear there. Never cheerlead (`"You're all caught up!"`, `"Dive into…"`).

### Commitments, destructive confirmations, and permissions
- State the exact asset/target, amount, fee (show `$0.00` / `Free` explicitly so it is stated, not inferred), and reversibility *before* the click.
- Surface **non-obvious consequences** that change the decision: what *doesn't* stop (`"Deleting this account does not cancel active subscriptions"`), cross-surface blast radius, export-before-delete chances, or exact permission scope (including promotional messages if notifications include them).
- Show conditional warnings only when true (e.g., first interaction with an address). Never warn on every screen.

*Why:* Users skim repetitive boilerplate and miss real risks. Stating only true, non-obvious consequences prevents accidental loss and support escalations.

### Waiting and async states
- Always separate **waiting on the user** from **waiting on the system**. Never collapse both into `"Processing…"` or `"Submitting…"`.
- Name the actor (`"Confirm in wallet"`, `"Pending on Ethereum"`, `"Step 1 of 2: Approve USDC"`).
- Add a constraint line only if violating it breaks the operation (`"Do not close or refresh this tab"`).

*Why:* While money or state is in flight, the user must know immediately whether the app is waiting on them or on the network.

### Errors (write vs. read)
Before writing any error string, verify four facts against code or spec:
1. **What actually happened?** (canceled in wallet, failed pre-broadcast, reverted on-chain, read failed.)
2. **Did user funds or data change?** (unchanged, principal untouched but fee spent, moved.)
3. **Is it reversible?**
4. **What is the one concrete next step?**

- **Write / transaction errors:** state **fund or data status first**, then the verified cause, then the recovery action (`"No funds moved. Signature canceled in wallet."`, `"Transaction failed. Network fee was spent; no tokens were transferred."`).
- **Read errors:** state what failed plainly (`"Failed to load balances"` + `Retry`). Include a reference or debug ID if support can look it up. Never guess causes (`"Check your connection"`) or hedge (`"This may happen…"`).
- **Tone:** never use `"Oops!"`, `"Hmmm…"`, exclamation marks, emojis, or lecturing (`"Make sure you trust…"`). Apologize (`"Sorry"`) only when the product itself broke, once, plainly — never for neutral constraints or user-side blockers.

*Why:* When a write fails, the user's first question is *"Did I lose money or data?"* Answering that before technical causes prevents panic and duplicate retries.

### Receipts and feedback toasts
- Receipts must stand on their own as a screenshot: specific action (`Sent`, never bare `Success`), amount, destination, fee, timestamp, reference/tx hash, and honest finality (`In progress` vs. `Confirmed`).
- Reversible toasts name the affected item (`"Project Alpha moved to trash"`), provide `Undo`, and state the undo window when timed.

## 5. Never Invent, Always Flag

- Never promise off-screen side effects (`"We'll email you when complete"`), invent placeholder values, or split a flat list into invented categories absent from the spec.
- When a PR adds or modifies user-facing strings, summarize them in a single `Location | String` table so a human owner can cut or approve them before merge.

*Why:* Verbose or unverified copy ships to production when it hides scattered across component diffs.

## Final Audit

Before finishing any UI change, extract every string you added or touched and run three checks:
1. **Deletion test:** If this string is deleted, does the user still know what this is, what clicking does, and whether their funds/data are safe? If yes, delete it.
2. **Perspective & plumbing test:** Does any viewer-independent state use `you`/`your`? Does any line pitch the product or its underlying tech/privacy where no decision depends on it? If yes, neutralize or delete.
3. **Verification test:** Is every cause, fund-status claim, side effect, number, and reversibility verb verified against code or spec?
