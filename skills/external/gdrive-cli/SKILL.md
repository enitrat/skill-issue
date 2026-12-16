---
name: gdrive-cli
description: >
  Google Drive gateway. Use when the user wants to read Google Docs, find/search
  files in Google Drive, read spreadsheets, read PDFs, extract data, or
  fill/compute Google Sheets formulas, or read Google Chat spaces and the chat of
  a Google Meet call. Triggers: "read google doc", "find spreadsheet", "search
  drive", "fill sheet from PDF", "compute sheet", "extract PDF to sheets",
  "gdrive", "read sheet", "update sheet", "google docs", "google drive", "meet
  chat", "what was said in the meeting chat", "google chat".
allowed-tools:
  - Bash
  - Read
  - Write
  - Grep
  - Glob
---

# Google Drive Gateway

Read Google Docs, search Drive, extract PDFs, read/write Google Sheets, and
read Google Chat (including Google Meet chats). Supports multiple Google
accounts.

**This CLI is the only Drive access path.** Do not use a Google Drive MCP
connector, a copied `drive_search.py`, or a bare `python3` that imports `google`
/ `googleapiclient` against the token. Search (including raw Drive v3 `q=`,
`fullText`, `modifiedTime`, shared drives), metadata, comments, reads,
downloads, renames, and Sheets all go through this CLI.

## How to invoke

Invoke it as **`gdrive`**. `uv run claudine/scripts/link_clis.py` links this
repo's `bin/gdrive` into `~/.local/bin`, so it always runs the current checkout:
a `git pull`, or even an uncommitted edit, takes effect immediately. If `gdrive`
is not on `$PATH`, run `<skill-dir>/bin/gdrive` (PEP 723: `uv` resolves the
pinned dependencies on first run).

```bash
gdrive --account foo --non-interactive auth status
```

## Authentication

Uses OAuth2 with a desktop app flow. Supports multiple Google accounts.

```bash
# First-time setup: opens browser for Google OAuth consent.
# Bare login always writes the `default` slot (not auth set-default).
gdrive auth login

# Login with a named account (pre-selects Google account in browser)
gdrive auth login --account foo --login-hint foo@example.com

# List all authenticated accounts
gdrive auth list

# Google identity for the current (or --account) token
gdrive whoami
gdrive --account foo whoami --json

# Check auth status (default or specific account)
gdrive auth status
gdrive --account foo auth status

# Set default account
gdrive auth set-default foo

# Remove credentials for an account
gdrive --account foo auth logout
```

Without a terminal (Claude Desktop extension, every name is a tool):

```bash
gdrive google-setup                 # Cloud Console steps for Claude in Chrome, from the current state
gdrive connect                      # opens Google's sign-in page, returns at once; check with whoami
gdrive connect --account work --login-hint me@company.com --wait 120
gdrive accounts --json              # connected accounts and the default
gdrive set-default work
gdrive disconnect --account work --yes
```

`connect` takes the OAuth client from `--client-file`, then `GOOGLE_CLIENT_ID` /
`GOOGLE_CLIENT_SECRET` or `GOOGLE_CLIENT_FILE` (extension settings), then the
stored client, then email-cli's, then the newest `~/Downloads/client_secret_*.json`,
and stores it as `~/.config/gdrive-cli/client_secret.json` (chmod 600), where
email-cli finds it too. One Google Cloud project and one Desktop app client
serve both CLIs.

Credentials live in `~/.config/gdrive-cli/accounts/<name>/token.json`. The
first run copies any existing `~/.config/gdrive/` accounts into that directory.

### Multi-Account Usage

The `--account` flag goes on the top-level command (before the subcommand):

```bash
gdrive --account foo docs read --url "https://..."
gdrive --account foo drive search "budget"
gdrive --account bar sheets read --spreadsheet-id ID --range 'A1:D10'
```

Use a named account per Google identity. Tokens are not interchangeable
across Cloud projects or consent screens. Accounts are not interchangeable
either: a work account sees work files, while a personal account is a separate
project that cannot touch them. Pick the account that owns the files, not the
default.

An OAuth app left in "Testing" status gets refresh tokens Google expires after
7 days; `google-setup` has the user publish it to "In production" to avoid that. `auth status` reporting `token expired (will auto-refresh)` is
fine; `token invalid` or not authenticated means re-login in a real terminal:

```bash
gdrive auth login --account work --login-hint <email>
```

### Required OAuth Scopes

- `https://www.googleapis.com/auth/drive`
- `https://www.googleapis.com/auth/spreadsheets`
- `https://www.googleapis.com/auth/chat.spaces.readonly`
- `https://www.googleapis.com/auth/chat.messages.readonly`
- `https://www.googleapis.com/auth/chat.messages.create`

A token connected before the Chat scopes existed keeps working for Drive and
Sheets; `chat` commands (and `chat send --yes` on a token without the
create scope) then fail naming `gdrive --account <name> connect`.

### Setting Up Google Cloud Credentials

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create or select a project
3. Enable **Google Drive API**, **Google Sheets API** and **Google Chat API**
4. Create **OAuth 2.0 Client ID** (Desktop application)
5. Download the JSON and save it under the per-user config dir — **never inside
   the skill directory, which is a git repo**:
   - default account: `~/.config/gdrive-cli/accounts/default/client_secret.json`
   - named account `<name>`:
     `~/.config/gdrive-cli/accounts/<name>/client_secret.json`

   The resolver also accepts `~/.config/gdrive-cli/client_secret.json` (shared)
   or `~/.config/gdrive-cli/client_secret_<name>.json`. Keeping secrets in
   `~/.config/gdrive-cli/` guarantees they can never be committed.

## Output conventions

- Default output is human-readable text (rich tables for lists); diagnostics and
  errors go to stderr.
- `--json` on `whoami`, `auth status|sync`, `drive search|ls|get|comments|rename`
  and `sheets read` emits JSON on stdout only. `search` / `ls` emit
  `{q, n, files}` and are empty-safe (`n: 0`); `sheets read --json` is a list of
  rows (`[]` on an empty range).
- `--limit 0` on `drive search` pages until empty.
- Big reads (long docs, folder dumps) go to a file and are read from there:
  `gdrive docs read --doc-id ID --format markdown > doc.md`.
- `--debug` turns on DEBUG logging (stderr).

## Commands

### Docs Operations

```bash
# Read a Google Doc by URL (most common)
gdrive docs read --url "https://docs.google.com/document/d/ID/edit"

# Read by ID with specific format
gdrive docs read --doc-id ID --format text
gdrive docs read --doc-id ID --format markdown
gdrive docs read --doc-id ID --format html

# Large docs (meeting transcripts, specs): markdown, redirected to a file, then
# read the file rather than paging the whole body through the terminal.
gdrive docs read --url "https://docs.google.com/document/d/ID/edit" --format markdown > doc_ID.md
```

### Drive Operations

```bash
# Name search (case-insensitive). Shared drives included by default.
gdrive drive search budget
gdrive drive search "tax 2024" --type spreadsheet
gdrive drive search invoices --type pdf

# Raw Drive v3 q=
gdrive drive search --q "(name contains 'foo' or name contains 'bar') and modifiedTime > '2026-01-01T00:00:00Z' and trashed = false" --json --limit 0

# fullText + modifiedTime + type flags
gdrive drive search --full-text foo --type doc --modified-after 2026-01-01T00:00:00Z --json --limit 0
gdrive drive search --full-text bar --type doc --modified-after 2026-01-01T00:00:00Z --json --limit 0

# Metadata / ACL / comments (ID or URL)
gdrive drive get 1AbC... --json
gdrive drive get "https://docs.google.com/document/d/1AbC.../edit" --permissions --json
gdrive drive comments 1AbC... --json

# List files in a folder
gdrive drive ls --folder-id <FOLDER_ID>
gdrive drive ls --folder-id <FOLDER_ID> --mime-type application/pdf --json

# Download a file (binary) to local path
gdrive drive download --file-id <FILE_ID> --output /tmp/file.pdf

# Rename in place (same file ID / share URL)
gdrive drive rename <FILE_ID> "New title" --json

# Extract text from a PDF on Drive (downloads + extracts)
gdrive drive extract-pdf --file-id <FILE_ID>

# Extract text from all PDFs in a folder
gdrive drive extract-pdfs --folder-id <FOLDER_ID>
```

### Sheets Operations

```bash
# Read a range from a spreadsheet (--json: list of rows, [] on an empty range)
gdrive sheets read --spreadsheet-id <ID> --range 'Sheet1!A1:D10'
gdrive sheets read --spreadsheet-id <ID> --range 'Sheet1!A1:D10' --json

# Write values to a range
gdrive sheets write --spreadsheet-id <ID> --range 'Sheet1!A1' \
  --values '[["Name","Amount"],["Alice",100]]'

# Write a formula to a cell
gdrive sheets write-formula --spreadsheet-id <ID> --range 'Sheet1!B2' \
  --formula '=SUM(C2:C10)'

# Batch update multiple ranges
gdrive sheets batch-write --spreadsheet-id <ID> \
  --data '[{"range":"Sheet1!A1","values":[["hello"]]},{"range":"Sheet1!B1","values":[[42]]}]'

# Get spreadsheet metadata (sheet names, grid properties)
gdrive sheets info --spreadsheet-id <ID>

# Formatting: wrapping, vertical alignment, row heights
gdrive sheets format --spreadsheet-id <ID> --range 'Sheet1!G2:G50' --wrap --valign TOP
gdrive sheets format --spreadsheet-id <ID> --range 'Sheet1!A2:G50' --row-height 21
gdrive sheets format --spreadsheet-id <ID> --range 'Sheet1!A7:G7' --row-height 71
```

### Pipeline: PDF -> Sheets

```bash
# Extract data from a PDF and display as structured table
gdrive pipeline pdf-to-table --file-id <PDF_FILE_ID>

# Extract data from all PDFs in a folder, show summary
gdrive pipeline folder-summary --folder-id <FOLDER_ID>
```

### Chat Operations

Google Meet keeps the in-call chat of a calendar meeting in a Chat space named
`<meeting title> - <date>` (e.g. `Team Weekly - Nov 18`, `Sprint Demo - 20 Nov`).
The Gemini recap is posted there too, with the notes and recording as Drive
attachments (`driveFileId`, readable with `docs read --doc-id`).

```bash
# Spaces, most recently active first; --meet keeps Meet chats only
gdrive --account foo chat spaces --meet --limit 20
gdrive --account foo chat spaces --query weekly --since 2026-11-01 --json

# Messages, oldest first. SPACE: spaces/ID, a chat.google.com URL, or part of the name
gdrive --account foo chat read 'Planning Review - Nov 24'
gdrive --account foo chat read 'Weekly Sync' --latest --json
gdrive --account foo chat read spaces/AAAAbCdEfGh --since 2026-11-24T10:00:00Z --limit 50

# Post as you (dry run unless --yes); in a Meet chat it shows in the call's chat panel
gdrive --account foo chat send 'Weekly Sync' 'Slides: https://...' --latest
gdrive --account foo chat send spaces/AAAAbCdEfGh --file msg.md --yes --json
```

## Recipes

```bash
# "Find the doc about X edited since Monday" (verify each hit's modifiedTime)
gdrive --account foo drive search --full-text X --type doc --modified-after 2026-10-26 --json --limit 0

# "Read this Google Doc" (URL as given by the user)
gdrive --account foo docs read --url "https://docs.google.com/document/d/ID/edit" --format markdown > doc.md

# "Who owns this file / is it shared with me?"
gdrive --account foo drive get ID --permissions --json

# "What are the formulas in this sheet?"
gdrive --account foo sheets read --spreadsheet-id ID --range 'Sheet1!A1:H50' --formulas --json

# "Put the PDFs of this folder into a table"
gdrive --account foo pipeline folder-summary --folder-id FOLDER_ID

# "What was said in the chat of today's <meeting>?"
gdrive --account foo chat read '<meeting title>' --latest
```

## Gotchas

- **`modifiedTime >` in a query is not authoritative.** Check each hit's own
  `modifiedTime`. The search index can lag hours behind an edit, so a doc can be
  missed by one search and only surface in a later one; an empty result for a
  window does not prove nothing changed in it.
- **Search is permission-bounded.** A doc not shared with the account is
  invisible to every query (name, `fullText`, metadata) but readable by id when a
  link is known. `drive get <id> --json --permissions` shows the owner and
  `sharedWithMeTime`, which tells you whether a search could ever have found it.
- **Gemini meeting notes.** The auto `### Summary` compresses lossily and can
  invert a status; verify load-bearing facts against `### Details` and the
  `## Transcript` timestamps. Default-titled notes (`Meeting … - Notes by
  Gemini`) can be renamed in place with
  `drive rename <id> "<subject> - <original date/time> - Notes by Gemini"`
  (same file id and links). Keep the original date and the suffix so
  title-pattern searches still match.
- **Patching `gdrive_cli.py`.** Do not apply multi-hunk string replaces to the
  file (truncation risk). Restore it from git and patch one anchored replace at a
  time, asserting each anchor occurs exactly once.
- **Only `gdrive auth login` and `gdrive connect` open a browser.** A lapsed
  token on any other command fails naming `connect` (Claude) and the terminal
  command. `--modified-after` accepts a date, a `YYYY-MM-DD HH:MM:SS`, or a
  full `…Z` ISO timestamp.
- **Sheets row heights.** A `\n` inside a written value only shows up if the cell wraps, so pair
  multi-line writes with `--wrap`. **`--autofit-rows` does not grow rows** —
  Sheets' `autoResizeDimensions` leaves them at the default height and the content
  stays clipped; use an explicit `--row-height` (roughly 21px per line) instead.
  Heights persist, so reset a block to its baseline before growing individual
  rows, or a row that loses content stays tall. `format` prints the resulting
  pixel heights, so the outcome is verified rather than assumed.

- **Meet chat detection is by name.** The Chat API has no meeting marker, so
  `--meet` matches the ` - <date>` suffix Meet gives the space. A recurring
  meeting has one space per occurrence: pick one with the date in the name,
  `--latest`, or the space ID.

## Key Details

- **Auth**: OAuth2 desktop flow with per-account refresh token persistence
- **Config dir**: `~/.config/gdrive-cli/`
- **Multi-account**: Each account stored in `~/.config/gdrive-cli/accounts/<name>/`
- **Migration**: Auto-copies `~/.config/gdrive/` (and the older
  `~/.config/gdrive-sheets-compute/` single-token layout) on first run if the
  new dir has no accounts yet
- **PDF extraction**: Uses `pymupdf` for text extraction
- **Sheets formulas**: Use `write-formula` for single formulas, or include
  formula strings in `write`/`batch-write` values (prefix with `=`)
- **Rate limits**: Google API quotas apply; batch operations preferred over many
  single calls

## Programmatic Access via gspread (Python)

This is **not** a Drive file gateway. It is a sheets compute pipeline
(service-account `gspread`) for creating/populating spreadsheets. Drive file
search, reads, and renames stay on the CLI above.

When writing Python scripts that create/populate Google Sheets (e.g. with
`uv run`), use the `gspread` library with a service account key:

### Auth

```python
import gspread
from pathlib import Path

# Service account key — never inside this repo
gc = gspread.service_account(
    filename=Path.home() / ".config/gdrive-cli/service_account.json"
)
```

- Sheets created by the SA are private — always call
  `spreadsheet.share("", perm_type="anyone", role="writer")` to make them
  accessible.

### CRITICAL: Formulas, Not Hardcoded Values

**NEVER write pre-computed aggregated values to Google Sheets.** The entire
point of a Google Sheet (vs CSV/plot) is that the user wants to do further
computation and trace any number back to raw data.

Architecture for data pipelines:

1. **Raw data sheet**: write values only (the source of truth)
2. **Helper formula columns** in raw data: e.g. `=LEFT(A2,10)` for date
   extraction
3. **Aggregation sheets**: ALL formulas, zero hardcoded values
   - Column A: `=SORT(UNIQUE('Raw Data'!G2:G))` to extract unique periods
   - Other columns: `=SUMIFS(...)` / `=COUNTIFS(...)` referencing raw data
   - Cumulative: running sum `=G2+F3`
   - Guard blanks: `=IFERROR(IF(A2="","", <formula>), "")`
4. **Charts**: reference the formula-driven ranges

```python
# Write formulas with value_input_option="USER_ENTERED" so Sheets evaluates them
ws.update(
    values=[headers, *rows_with_formulas],
    range_name="A1",
    value_input_option="USER_ENTERED",
)
```

### CRITICAL: Cell Formatting (Currency, Dates, etc.)

**ALWAYS set proper number formats via batchUpdate.** Cells containing monetary
values must be formatted as currency. Dates as dates. Counts as integers.

Common format patterns:

- **Currency (USD)**: `{"type": "CURRENCY", "pattern": "$#,##0.00"}`
- **Currency (EUR)**: `{"type": "CURRENCY", "pattern": "\u20ac#,##0.00"}`
- **Integer**: `{"type": "NUMBER", "pattern": "#,##0"}`
- **Percentage**: `{"type": "PERCENT", "pattern": "0.00%"}`
- **Date**: `{"type": "DATE", "pattern": "yyyy-mm-dd"}`

### Pitfalls

- **Grid size**: Chart `anchorCell` must be within the grid. Always allocate
  extra rows/cols.
- **Sharing**: Service account sheets are private by default. Always share after
  creation.
- **value_input_option**: Must be `"USER_ENTERED"` for formulas to be evaluated.
- **Array formula spill**: `SORT(UNIQUE(...))` spills into rows below. Leave
  those cells empty.
