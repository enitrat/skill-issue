# Subagent orchestration

When delegating:

- **Share the vision.** Give agents the same goal, rationale, constraints and
  relevant examples the user approved. For a swarm, use one structured brief
  everyone can read and add a focused assignment for each agent.
- **Divide by outcome.** Give each agent explicit write boundaries and non-goals.
  Establish shared interfaces before parallelizing dependent work, or give one
  agent the interface and its consumers.
- **Make the contract concrete.** Name the relevant skills and primitives. Show
  before/after APIs where useful. Separate required behavior and known failure
  modes from illustrative implementation choices.
- **Invite pushback.** Ask agents to flag conflicts with repository conventions
  and challenge proposals that move complexity elsewhere. For exploratory work,
  keeping the current design with a clear rationale is a valid result.
- **Own integration.** Assign verification before dispatch. Ask for decisions,
  deviations, dependencies and remaining risks at handoff. The orchestrator
  reviews the combined result against the approved plan and runs any deferred
  checks.

# pstack in Codex

Codex installs pstack's Claude Code build, so its skills and its adapter
(`<pstack>/docs/harness/claude-code.md`) name Claude Code tools and paths. When
a pstack skill is active, follow the adapter with these changes:

- `Agent` is `spawn_agent`. Its `effort` is `reasoning_effort`. Read-only work
  (`Explore`) is `agent_type: "explorer"`, and the brief says "do not edit
  files". Everything else (`general-purpose`, `pstack:poteto-agent`,
  `pstack:comment-sicko`) is the default agent: for the last two, tell it to
  read `<pstack>/agents/<name>.md` first and follow it.
- Models. Ignore `~/.claude/rules/pstack-models.md`; its values are Claude
  models. Every pstack role runs on `model: "gpt-6.3-astra"` with
  `reasoning_effort: "medium"`. If Codex rejects that model, say so once and
  omit `model` for the rest of the session.
- `AskUserQuestion` is absent. Ask in plain text.
- When a skill tells the user to type `/pstack:<name>`, write `$pstack:<name>`.
- Transcripts live in `~/.codex/sessions/`, not `~/.claude/projects/`.
- Also follow `~/.claude/rules/pstack-local.md`.
