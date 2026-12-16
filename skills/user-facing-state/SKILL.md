---
name: user-facing-state
description: "Decide which system states, errors, and loading or empty states reach the user, what each promises, and where recovery belongs. Stops backend enums, raw error strings, contradictory booleans, premature lies, and defensive leaf branches from leaking into UI. Use when mapping API/SDK statuses or errors to UI, designing async or empty states, choosing error surfaces, or auditing over-branched screens."
---

# User-Facing State

Model what is true of the user's goal, how certain that is, and what the **current viewer** can do next — never what the system is doing to achieve it.

`unslop-ui-copy` owns wording. This skill owns **which distinctions reach the interface, what they promise, and where recovery lives**.

**The Rewrite Test:** A concept is internal if the user has to learn it only because of how the product was built. Ask: *would swapping the vendor, protocol, or SDK rename or remove this state?* If yes, hide the mechanism and expose only the user-facing consequence. (In a developer tool, a build log is the user's domain; in a consumer app, it is internal.)

*Why:* Agents default to 1:1 maps because backend enums are in context. Every exposed state is an interface commitment; mirroring internal steps leaks machinery the user cannot influence.

---

## 1. Use What the Codebase Already Has

Map once at the boundary the codebase already has: a query `select`, an API client's error mapper, or a small function beside the component. **Never add a layer, folder, or wrapper type for the mapping.** Extract a shared helper only when two real callers need the same decision.

- **No raw system strings on screen.** Components never render `error.message`, raw status enums, or internal error codes. Only an opaque support reference—or a field explicitly designated as end-user copy by the API contract—may pass through.
- **No contradictory boolean bags.** Use the data library's status or a single discriminated union for mutually exclusive states; keep independent facts (like freshness or selection) separate instead of multiplying them.
- **Handle unknown runtime enum values safely.** Map unrecognized values to a safe non-terminal state with unsupported actions withheld — never raw enum text, success, or failure. *Why:* Servers ship new enum values before clients update.
- **One eligibility decision per rule.** Where badges, totals, and buttons must agree on whether this viewer can act, read one derived decision (preferring server capability flags).

---

## 2. Admit Distinctions by Consequence

Walk this tree for every candidate state, status badge, or step:

```md
Does this distinction change what happened to the user's thing, how certain
that is, what this viewer can do next, or a material consequence?
├── No  → Hide it. Logs and telemetry only.
└── Yes
    ├── Can it be stated in the user's nouns with no mechanism named?
    │   ├── No  → Wrong distinction. Expose the consequence, not the mechanism.
    │   └── Yes
    │       ├── Same outcome, certainty, consequences, and remedy as an existing state?
    │       │   └── Yes → Merge.
    │       └── No  → Admit.
```

> Example: `queued`, `assigned_worker`, and `processing` merge into one waiting state if the viewer's options are identical. Keep `waiting_for_approval` separate because someone must act, and `ready` separate because download is now possible. A lost connection does not mean the job failed.

- **Automate user chores.** If the system can safely resolve a step without changing user consequences, fold or automate it rather than exposing a manual step.
- **Never hide:** cost, irreversibility, partial completion, unexpected waits and leave-safety, ownership/access/visibility changes, or staleness/unsynced local edits. Never show success without authoritative evidence (an HTTP 200 carrying rejection or pending work is not completion).
- **Never disclose:** causes that leak private existence, fraud heuristics, or compliance reviews. Fold **not-found** and **no-access** into one state wherever existence is private; keep them separate only when the viewer can request access.

---

## 3. Reads: Evidence, Continuity, and Waits

### Empty vs. unavailable
Never infer emptiness from zero rendered rows. Walk in order:

```md
Has an authorized read established the result?
├── No  → Loading, failure, stale, or access-gated. NEVER empty.
└── Yes
    ├── Prerequisite / setup missing? → Unconfigured + setup control.
    ├── Active filter, search, or date range? → No matches + clear control (keep filters visible).
    └── Otherwise → Truly empty + create control (if viewer can create).
```

*Why:* Showing "No transactions" over a failed fetch is the most damaging lie in an operational UI.

### Continuity, waits, and optimistic UI
- **Keep authorized cached data during refresh or failed refresh.** Mark it stale (with `"as of T"` when the viewer commits against the value) and revalidate at commit time. If access is revoked, remove unauthorized cached data immediately. *Why:* A failed refresh does not erase the last observation, but stale data does not prove current eligibility.
- **Be honest about offline state.** Distinguish cached read-only views from queued local edits, and disable unqueueable writes before submission rather than failing a completed form.
- **Match loading indicators to wait length:** `< 0.1s` no indicator; `0.1–1s` busy control without flashing a full skeleton; `1–10s` in-place skeleton/spinner while keeping unrelated actions usable; `> 10s` or known long-running work (apply immediately) → durable `In progress` that survives reload, states leave-safety, counts user-relevant units (items, not phases), and offers `Cancel` only if cancellation is real.
- **Optimistic UI:** Show a tentative local result only when rollback restores prior state without destroying newer edits, there is zero external or financial effect, and nobody else acts on it before confirmation. Never present tentative state as confirmed remote completion; on rollback, mark failed in place, keep user input, and surface the remedy.

---

## 4. Writes: Outcome First, Then Remedy

Establish authoritative **outcome** before classifying **remedy**:

```md
A write did not return confirmed success — what does evidence establish?
├── Unknown (timeout / dropped connection after possible dispatch)
│   ├── Safe idempotent replay exists? → Replay ("In progress").
│   └── Otherwise → Reconcile where supported. Until confirmed: Unresolved.
│                   NO blind retry control.
├── Partial (batch / multi-item)
│   └── Preserve confirmed successes. Isolate remaining items; retry only eligible failures.
├── Applied (follow-up read/refresh failed)
│   └── Show confirmed result. Surface the read failure separately as stale data.
└── Confirmed not applied (or read failed) — who can fix it?
    ├── System (safe bounded retry, token refresh, fallback) → Recover silently; surface wait if material.
    ├── This user, knowable before acting → Constraint. Move before the action with limit + fix.
    ├── This user, knowable only after → State what is needed at its scope, keep input, attach fix.
    ├── Another person (approval, admin, owner) → Name the dependency and next step.
    ├── Time (rate limit, outage, settlement) → State verified wait and current status; disable retry until then.
    └── Nobody here (bug, unrecoverable, undisclosable) → State status of their thing, who can help, and opaque ref.
```

*Why:* Losing the response is not losing the write. Retrying an unconfirmed non-idempotent write causes duplicate charges or actions.

- **Every failure answers three questions:** did my action happen, is my thing safe, what now?
- **Only render a control for a real, reachable action.** Never render `Try again` on `wait`, `blocked`, or unconfirmed non-idempotent writes. Never instruct an action without routing there or verifying the target shows what is promised.
- **Keep pending state out of ephemeral component state** (use the query/mutation cache) so closing and reopening a screen cannot turn pending work into a duplicate submit, and ignore stale out-of-order responses.

---

## 5. Where Recovery Lives (Surface & Gates)

Surface follows the **scope of what the state concerns**, never which layer caught it:

```md
What does the state concern?
├── Action not yet taken (constraint) → At the control: disabled with visible reason + fix
│     beside it (never tooltip-only). Hide only if nobody can enable it or existence is private.
├── One input → Inline at the field (+ form summary with focus links if >1 error or off-screen).
├── One submission (no single field) → Persistent notice beside submit; keep user input.
├── One item in a list or batch → On the item, plus one summary count.
├── One region's data → In that region only; sibling regions and navigation stay usable.
├── Page's primary thing (gone, no access, failed first load) → Page body replacement; navigation stays.
└── Session or app (offline, signed out, outage) → One persistent bar, or a gate preserving drafts.
```

Three strict overrides:
1. **Modal** *only* when the viewer must decide before safely continuing (irreversible confirm, re-auth, step-up auth, merge conflict) — never merely to report an error.
2. **Toast** *only* for low-stakes completed confirmations where missing it loses nothing (`Undo` excepted) — **never** the sole record of a failure or unresolved write.
3. **Persistence:** a status or error stays visible until it stops being true.

### One gate, no defensive leaves
- **Handle a shared prerequisite once** (auth, onboarding, required entity) at the smallest boundary where recovery lives, and pass narrowed data down instead of repeating defensive `if (!user)` checks in leaves. Unreachable violations are bugs — contain them at the nearest recoverable boundary.
- **Invalidate the gate on mid-session drift** (expired session, changed terms/permissions) while preserving unsaved drafts, rather than duplicating recovery UI on leaf screens.
- **Degrade secondary reads only when safe.** Show a non-blocking refresh notice only when missing data cannot change correctness, authorization, or informed consent.

---

## 6. Trace Before Shipping

For the affected flow, trace only the unhappy paths that apply:
1. **Timeout after dispatch** — does it avoid claiming failure or offering a blind retry?
2. **Double submit / reopen during pending work** — is the logical operation preserved?
3. **Failed first load vs. failed refresh over cached data** — never empty on failure; never wipe valid cache.
4. **Partial batch failure** — are successes preserved and only eligible failures retried?
5. **Mid-session access loss or stale response** — is unauthorized data removed and newer state protected?
6. **Unknown upstream enum value** — does it avoid raw text, fake completion, and unsupported actions?
