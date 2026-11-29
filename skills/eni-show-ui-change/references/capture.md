# Capture

## Two servers on the same data

- Run each revision from its own detached worktree (`git worktree add --detach <dir> <ref>`). Copy in the gitignored files the app needs to run (`.env.local` and the like) from a checkout that runs.
- Install with lifecycle scripts disabled (`pnpm install --ignore-scripts`, `npm ci --ignore-scripts`): they can rewrite the repository's shared `.git/hooks`. Back the hooks up first (`cp -Rp .git/hooks <work>/hooks-backup`) so you can restore them, not only notice a change. If they changed anyway, compare the mtime with your install time: another session may have installed.
- Give the old server the environment the new one runs with. If the project builds that environment in code (a dev launcher, an e2e harness), read that launcher whole: the environment it builds and the variables it adds when it spawns the server. Run that code rather than copying values; never copy them from a running process, macOS hides another process's environment.
- When a seeded backend is already running, point both servers at it and register yourself the way the project's tooling does (a lease, a lock), so it is not stopped under you. State the backend reads from disk belongs to the checkout that started it: point at that path, not at your worktree's copy.
- If the "after" is uncommitted work, copy it (`git stash create` or a patch) before capturing, so the video can be made again.
- Open the page the way the project's own browser tests do: the cookies they set, their init scripts (a clock that follows a test backend, a readiness helper), their wait conditions. Reuse those files through `initScripts` and `settle`.
- Cleanup: stop your servers by pid, `git worktree remove --force`, compare the hooks with the backup.

## shots.json

```json
{
  "out": ".",
  "viewport": [1440, 900],
  "scale": 4,
  "cookies": [{ "name": "analytics-consent", "value": "rejected", "domain": "localhost", "path": "/" }],
  "initPrefix": "const BACKEND_URL = \"http://127.0.0.1:8545\"",
  "initScripts": ["test-init.js"],
  "hideCss": "nextjs-portal, [data-slot=tailwind-indicator]",
  "settle": "!document.querySelector('[aria-busy=true]')",
  "replay": ["**/api/prices*"],
  "shots": [
    { "name": "old", "url": "http://localhost:5601/", "skeleton": true, "waitFor": "[data-slot=toast]",
      "pieces": { "dashboard": "text:[data-slot=nav-item]|Dashboard", "banner": "has:[data-slot=card]|Rewards", "@chrome": "[data-slot=sidebar]" } },
    { "name": "new", "url": "http://localhost:5602/", "skeleton": true, "pieces": { "dashboard": "text:[data-slot=nav-item]|Dashboard" } },
    { "name": "wallet", "url": "http://localhost:5602/", "clicks": ["[data-slot=account]"],
      "pieces": { "@popover": "[data-slot=popover-popup]", "@trigger": "[data-slot=account]" } }
  ]
}
```

- `viewport`: 1440×900 for a desktop change; the device's size for a mobile one.
- `scale`: at least 2 × the deepest camera zoom. The engine zooms to 2.4 at most, so 4 keeps text sharp.
- `cookies`, `hideCss`, `initScripts`: set before the first navigation, so a server-rendered consent banner never appears and dev overlays stay out of the plates. `initPrefix` is code put before the init scripts, for the constants they read (here a test-init script from the project that expects `BACKEND_URL`).
- `settle`: an expression that is true once the page has loaded its data; prefer the project's own readiness helper when its tests have one (an init script that defines it). Then `waitFor` waits for an element the shot needs (a toast; transient elements can be timing-dependent, check the shot).
- `navTimeout` (ms, default 180000): a cold dev server compiles a route on its first load; request each route once with `curl` before capturing.
- Something present in both revisions that is not a claim (an announcement, a cookie bar) stays as it is, or is dismissed the same way in every shot through `cookies` or `clicks`.
- `replay`: URL patterns whose first answer is stored and served to every later shot. Only data that drifts between captures (prices, clocks), never data the change touches. `replayed.json` lists what was replayed; put it in the report.
- `pieces`: id → selector. A piece the story moves has the same id in both shots. Ids starting with `@` are only measured (camera targets, callout targets, interaction regions), never hidden or cut.
- Selectors: CSS, `text:<scope>|<first line>` (the element's first line of text), `has:<scope>|<substring>`, `deep:<scope>|<substring>` (the smallest element that contains the text). `node scripts/probe.mjs shots.json <shot> [filter]` lists the data attributes, ids, roles and labels the page carries, with rects and text.
- A URL that opens a state directly (`?tab=actions`) is a fine shot. Otherwise an interaction shot lists `clicks` as Playwright locators (`[data-slot=account]`, `text=Actions >> nth=0`), not the piece syntax above. It needs `@trigger` and the region that changes (`@popover`, `@tabs`).

Run it with Playwright reachable: from a folder where `require("playwright")` resolves, or with `PLAYWRIGHT=<path to the playwright package>` (in a pnpm repo, `<repo>/node_modules/.pnpm/playwright@<version>/node_modules/playwright`).

## Plates

Each shot with pieces gives `<name>.png` (the page), `<name>.clean.png` (pieces hidden with `visibility: hidden`), `<name>.piece.<id>.png` (each piece alone, transparent background, so overlapping pieces stay apart) and `<name>.json`. Check the piece images once: a piece whose look comes from an ancestor (a parent's background or `backdrop-filter`, a shadow clipped by the parent) comes out bare; pick the ancestor as the piece instead.
