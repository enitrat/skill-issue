# Examples

Five bodies showing the known → problem → new state opening, the right medium per change type, and what gets left out.

## Tiny

````markdown
Closes BIL-212

Invoice runs currently wait 24 hours before regenerating even when underlying usage changes. This PR removes the cooldown so invoices regenerate immediately on usage updates.
````

## UI / product change

````markdown
Closes PAY-408

Users with multiple accounts currently have to open each account page to find pending transfers waiting on their approval. This PR collects all pending approvals into a single Inbox tab.

## What you see

| Before | After |
| --- | --- |
| ![Before: per-account banners](before-banners.png) | ![After: single Inbox tab with count](after-inbox.png) |

| Desktop | Phone |
| --- | --- |
| ![Desktop Inbox](desktop-inbox.png) | ![Phone Inbox](phone-inbox.png) |

## Rule

- **Badge count** includes only items requiring action from the signed-in user, not items waiting on another approver.

## Not included

- Bulk approve (tracked in the next PR).
````

## API change

````markdown
Callers currently parse raw webhook payloads and verify signatures separately in each route, which led to two routes skipping timestamp checks. This PR replaces the helper with a single `verifyWebhook` entry point that verifies the signature, checks the 5-minute window, and returns a typed event.

## API

```ts
const event = await verifyWebhook(req.rawBody, req.headers["x-signature"], {
  secret: env.WEBHOOK_SECRET,
});

if (event.type === "transfer.settled") {
  await creditAccount(event.data.transferId);
}
```

## Product-visible changes

- Webhooks older than 5 minutes now return `401` instead of being processed.
````

## Small refactor

No deploy steps, risks, or test section: nothing important to say in them.

````markdown
Jobs currently construct their own `Database` and `HttpClient` connections internally, so tests have to wire a parallel lookalike setup instead of running the real job layer. This refactor inverts that dependency: jobs declare what they need, and the host (cron route or CLI command) provides it. Production behaviour is unchanged.

## What's new

- **Jobs declare their needs.** `Billing.layer` and `Usage.layer` require `Database` and `HttpClient` in their types.
- **Hosts provide them.** Each route and CLI command provides one `Database` and one `HttpClient`.
- **Lint enforces the boundary.** Importing a connection constructor under `jobs/*/src` fails lint.

## How it works

```mermaid
flowchart LR
  route[cron route / CLI command] -->|provides Database, HttpClient| job[Billing.layer]
  test[test] -->|provides fakes| job
```

1. A job pins which account it acts as; the host supplies vendor edges.
2. Tests and production compose the same layer; only the provided dependencies differ.
````

## Operational

````markdown
Closes BIL-198

The payment provider cannot edit an invoice batch once sent. On 3 March, a currency rounding bug underpaid 41 accounts and had to be fixed with manual refunds per account. To handle corrections without manual per-account work, `issue-batch --revision n` now issues a replacement batch that supersedes the previous one, and `payout` pays only the latest revision.

> [!IMPORTANT]
> Batches are matched by their terms, not by ID. Rerunning `issue-batch` before the provider lists the new batch creates a duplicate.

## What's new

- **Revisions.** `issue-batch --revision n` creates a batch that supersedes revision `n - 1` for the same accounts and period.
- **Latest revision only.** `payout` skips any batch superseded by a later revision.
- **Existence check.** If the provider already lists a batch with the same terms, `issue-batch` reports `Listed` and sends nothing.

## How it works

```mermaid
flowchart LR
  A[issue-batch --revision n] -->|listed with same terms?| L[Listed: send nothing]
  A -->|new| C[Created]
  C --> P[payout]
  P -->|superseded| S[skip]
  P -->|latest| Pay[pay]
```

1. A revision changes only its revision number; accounts, period, and pricing rules stay identical so `payout` recognises it.
2. Superseded batches keep their payout records; history is never deleted.

## Decisions

- **Supersede, don't cancel.** The provider has no cancel endpoint for sent batches, and manual per-account refunds do not scale.
- **Open decision:** whether `payout` should refuse duplicate same-revision batches or only log them. Waits on provider dedupe confirmation.

## Before you merge

Before merge:

1. Run `make infra-plan`. Expect 1 create (`PAYOUT_REVISION_GUARD`) and nothing else.
2. Run `make infra-apply`, then merge.

Right after deploy:

3. Run `payout --dry-run`. Expect every March batch `Superseded` and every April batch `Pay`.

> [!WARNING]
> Once a revision 1 batch exists in production, reverting this PR causes `payout` to pay both revisions. Revert only before issuing the first revision.

## Risks

| Risk | What on-call sees |
| --- | --- |
| `issue-batch` rerun before provider lists batch | Two batches with the same revision, both paid |
| Provider has no exchange rate for a currency | Batch items fail with `RateUnavailable` |
````
