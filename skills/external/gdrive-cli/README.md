# gdrive-cli

**Visibility: public.**

Terminal access to Google Drive, Docs, Sheets and Chat using a desktop OAuth
token. Search (including raw Drive v3 `q=`, `fullText`, `modifiedTime`, shared
drives), read docs, download files, rename, extract PDFs, read/write Sheets, and
read and post to Google Chat spaces, including the chats of Google Meet calls.

The tool is exposed both as a standalone CLI and as a
[Claude Code](https://claude.com/claude-code) skill (see
[`SKILL.md`](SKILL.md)).

**This CLI is the only Drive access path.** Do not use a Google Drive MCP
connector, a copied `drive_search.py`, or a bare `python3` that imports
`google` / `googleapiclient` against the token.

## Prerequisites

[`uv`](https://docs.astral.sh/uv/) runs the script and resolves its Python
dependencies on demand:

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# or via Homebrew
brew install uv
```

The `npx skills` install path additionally requires Node.js (for `npx`).

## Install as a Claude Code skill

Recommended path. Uses [`npx skills`](https://github.com/vercel-labs/skills)
to drop the skill into `~/.claude/skills/gdrive-cli/`:

```bash
npx skills add ClementWalter/gdrive-cli
```

After install, Claude Code picks it up automatically — see
[`SKILL.md`](SKILL.md) for what the skill exposes.

To use it from any directory, put the launcher on `$PATH` — the symlink points
at the checkout, so a `git pull` is all an upgrade takes:

```bash
ln -sfn ~/.claude/skills/gdrive-cli/bin/gdrive ~/.local/bin/gdrive
```

## Install as a standalone CLI

The CLI is a single-file Python script with
[PEP 723](https://peps.python.org/pep-0723/) inline metadata, so
[`uv`](https://docs.astral.sh/uv/) handles dependencies on the fly:

```bash
gdrive --help
```

To use it from any directory, put the launcher on `$PATH` — the symlink points
at the checkout, so a `git pull` is all an upgrade takes:

```bash
ln -sfn /path/to/gdrive-cli/bin/gdrive ~/.local/bin/gdrive
```

## Authentication

OAuth2 desktop flow. Per-account tokens live under `~/.config/gdrive-cli/`
(same shape as `notion-cli` / `slack-user-cli`). The first run copies any
existing `~/.config/gdrive/` accounts into that directory.

```bash
# First-time setup: opens browser for Google OAuth consent
gdrive auth login
gdrive auth login --account foo --login-hint foo@example.com

gdrive auth list
gdrive whoami
gdrive --account foo whoami --json
gdrive --account foo auth status
gdrive --account foo --non-interactive auth status
gdrive --account bar drive search "quarterly report"
```

Bare `gdrive auth login` always writes the `default` slot, even if
`auth set-default` points at another account. A lapsed token on any other
command fails naming the command to run.

Without a terminal, `gdrive google-setup` prints the Google Cloud Console steps
(own project, Drive / Sheets / Gmail APIs, Google Auth Platform, a Desktop app
client) for Claude in Chrome to walk through, and `gdrive connect` runs the
sign-in from a detached local helper and returns at once. `accounts`,
`set-default` and `disconnect` manage accounts outside the `auth` group.

## Claude Desktop extension

`mcp-bridge pack gdrive-cli --version X.Y.Z` builds `gdrive-cli-X.Y.Z.mcpb`
from [`mcpb.json`](mcpb.json): each command is a tool, and the settings take an
optional OAuth client file or client ID / secret.

## Usage

```bash
# Name search. Shared drives included by default.
gdrive --account foo drive search budget
gdrive --account foo drive search "tax 2024" --type spreadsheet --json

# Raw Drive v3 q= / fullText / modifiedTime
gdrive --account foo drive search --q "(name contains 'foo' or name contains 'bar') and modifiedTime > '2026-01-01T00:00:00Z' and trashed = false" --json --limit 0
gdrive --account foo drive search --full-text foo --type doc --modified-after 2026-01-01T00:00:00Z --json --limit 0

# Read / metadata / comments / rename
gdrive --account foo docs read --url "https://docs.google.com/document/d/ID/edit" --format markdown
gdrive --account foo drive get ID --json --permissions
gdrive --account foo drive comments ID --json
gdrive --account foo drive rename ID "New title" --json

# Google Chat: Meet chats are spaces named "<meeting title> - <date>"
gdrive --account foo chat spaces --meet --limit 20
gdrive --account foo chat read 'Weekly Sync' --latest --json
gdrive --account foo chat send 'Weekly Sync' 'Back in 5' --latest --yes
```

## Credential synchronization

The `claudine-secret` broker is the credential authority. Google OAuth
tokens remain private (0600), atomic SDK working copies. Credentials load from
the broker before Google API use; login and token refresh save back through it.
An unavailable broker preserves the working copy and marks unsynced refreshes
so a stale vault value cannot replace them. Existing local credentials continue
to work and can be imported explicitly.

`auth-status --account default --json` reports metadata without credentials.
`auth-sync --account default --json` imports an existing account or retries
pending synchronization; exit 3 means unavailable or still pending. Both commands
also exist as `auth status` and `auth sync`. Source `local` means the SDK copy
exists but vault synchronization is unverified. Connect an account with
`gdrive auth login --account <name>`.

## Privacy Policy

The Claude Desktop extension built from this repository keeps your data on your
Mac and talks only to the service it connects to. Full policy:
<https://clementwalter.github.io/claude-extensions/privacy/>
