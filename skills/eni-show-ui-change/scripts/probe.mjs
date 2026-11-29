#!/usr/bin/env node
// List what a page already names, to pick piece selectors from.
//
//   node probe.mjs <shots.json> <shot-name> [filter]
//
// Opens the shot's URL with the shot's setup (cookies, init scripts, settle, clicks) and prints every
// visible element that carries a data-* attribute, an id, a role or an aria-label: its selector
// candidates, its rect and its first line of text. [filter] keeps lines containing that text.
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { dirname, resolve, join } from "node:path";

const require = createRequire(join(process.cwd(), "package.json"));
let playwright;
try { playwright = process.env.PLAYWRIGHT ? require(resolve(process.env.PLAYWRIGHT)) : require("playwright"); }
catch { console.error("Playwright not found: run from a folder that has it, or set PLAYWRIGHT to the playwright package folder."); process.exit(1); }

const [configPath, name, filter] = process.argv.slice(2);
if (!configPath || !name) { console.error("usage: probe.mjs <shots.json> <shot-name> [filter]"); process.exit(1); }
const config = JSON.parse(readFileSync(configPath, "utf8"));
const base = dirname(resolve(configPath));
const shot = config.shots.find((s) => s.name === name);
if (!shot) { console.error(`no shot ${name} in ${configPath}`); process.exit(1); }
const [vw, vh] = config.viewport ?? [1440, 900];
const init = [config.initPrefix ?? "", ...(config.initScripts ?? []).map((p) => readFileSync(resolve(base, p), "utf8"))].join("\n");

const browser = await playwright.chromium.launch();
try {
  const ctx = await browser.newContext({ viewport: { width: vw, height: vh } });
  if (config.cookies?.length) await ctx.addCookies(config.cookies);
  if (init.trim()) await ctx.addInitScript(init);
  const page = await ctx.newPage();
  await page.goto(shot.url, { waitUntil: "networkidle" });
  if (config.settle) await page.waitForFunction(config.settle, null, { timeout: 60000 }).catch(() => console.log("(never settled)"));
  if (shot.waitFor) await page.locator(shot.waitFor).first().waitFor({ timeout: 30000 }).catch(() => console.log(`(no ${shot.waitFor})`));
  await page.waitForTimeout(1000);
  for (const click of shot.clicks ?? []) { await page.locator(click).first().click(); await page.waitForTimeout(1000); }
  const rows = await page.evaluate(() => {
    const out = [];
    for (const el of document.querySelectorAll("body *")) {
      const r = el.getBoundingClientRect();
      if (r.width < 8 || r.height < 8 || r.bottom < 0 || r.top > innerHeight) continue;
      const names = [];
      for (const a of el.attributes) if (a.name.startsWith("data-") && a.value.length < 40) names.push(`[${a.name}=${a.value}]`);
      if (el.id && el.id.length < 40) names.push(`#${el.id}`);
      if (el.getAttribute("role")) names.push(`[role=${el.getAttribute("role")}]`);
      if (el.getAttribute("aria-label")) names.push(`[aria-label="${el.getAttribute("aria-label")}"]`);
      if (!names.length) continue;
      const text = (el.innerText ?? "").trim().split("\n")[0].slice(0, 40);
      out.push(`${el.tagName.toLowerCase().padEnd(8)} ${names.join(" ")}  @${[r.x, r.y, r.width, r.height].map(Math.round).join(",")}${text ? `  "${text}"` : ""}`);
    }
    return out;
  });
  for (const row of rows) if (!filter || row.toLowerCase().includes(filter.toLowerCase())) console.log(row);
} finally {
  await Promise.race([browser.close(), new Promise((done) => setTimeout(done, 20000))]);
  process.exit(0);
}
