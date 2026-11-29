#!/usr/bin/env node
// Capture the shots a UI-change video is built from.
//
//   node capture.mjs <shots.json> [shot-name ...]
//
// For every shot, in one page pass: the full screenshot (<name>.png), a clean plate with the
// moving pieces hidden (<name>.clean.png), each moving piece alone on transparent (<name>.piece.<id>.png),
// and <name>.json with each piece's rect, its first text line, and (with "skeleton") the rects
// of every text line, image and surface. Replayed requests are listed in replayed.json.
// The shots.json format is in references/capture.md.
import { createRequire } from "node:module";
import { readFileSync, writeFileSync, existsSync, mkdirSync } from "node:fs";
import { dirname, resolve, join } from "node:path";

function loadPlaywright() {
  const require = createRequire(join(process.cwd(), "package.json"));
  try { return process.env.PLAYWRIGHT ? require(resolve(process.env.PLAYWRIGHT)) : require("playwright"); } catch {}
  console.error("Playwright not found. Run from a folder that has it installed, or set PLAYWRIGHT to a playwright package folder (in a pnpm repo: <repo>/node_modules/.pnpm/playwright@<version>/node_modules/playwright).");
  process.exit(1);
}
const { chromium } = loadPlaywright();

const [configPath, ...only] = process.argv.slice(2);
if (!configPath) { console.error("usage: capture.mjs <shots.json> [shot ...]"); process.exit(1); }
const config = JSON.parse(readFileSync(configPath, "utf8"));
const base = dirname(resolve(configPath));
const out = resolve(base, config.out ?? ".");
mkdirSync(out, { recursive: true });
const [vw, vh] = config.viewport ?? [1440, 900];
const init = [config.initPrefix ?? "", ...(config.initScripts ?? []).map((p) => readFileSync(resolve(base, p), "utf8"))].join("\n");
const replayDir = join(out, "replay");
mkdirSync(replayDir, { recursive: true });
const replayed = existsSync(join(out, "replayed.json")) ? JSON.parse(readFileSync(join(out, "replayed.json"), "utf8")) : {};

const browser = await chromium.launch();
for (const shot of config.shots.filter((s) => !only.length || only.includes(s.name))) {
  const ctx = await browser.newContext({ viewport: { width: vw, height: vh }, deviceScaleFactor: config.scale ?? 4, reducedMotion: "reduce" });
  if (config.cookies?.length) await ctx.addCookies(config.cookies);
  if (init.trim()) await ctx.addInitScript(init);
  // Data that drifts between captures answers every shot with its first response.
  for (const pattern of config.replay ?? []) {
    const file = join(replayDir, pattern.replace(/[^a-z0-9]+/gi, "_") + ".json");
    await ctx.route(pattern, async (route) => {
      if (existsSync(file)) return route.fulfill({ status: 200, contentType: "application/json", body: readFileSync(file, "utf8") });
      const response = await route.fetch();
      const body = await response.text();
      writeFileSync(file, body);
      replayed[pattern] = { url: route.request().url(), capturedAt: new Date().toISOString(), firstShot: shot.name };
      return route.fulfill({ response, body });
    });
  }
  const page = await ctx.newPage();
  // a cold dev server can take minutes to compile a route on first load
  await page.goto(shot.url, { waitUntil: "networkidle", timeout: config.navTimeout ?? 180000 });
  if (config.hideCss) await page.addStyleTag({ content: `${config.hideCss} { display: none !important }` });
  if (config.settle) await page.waitForFunction(config.settle, null, { timeout: 60000 }).catch(() => console.log(shot.name, "never settled"));
  if (shot.waitFor) await page.locator(shot.waitFor).first().waitFor({ timeout: config.navTimeout ?? 180000 });
  await page.waitForTimeout(1500);
  for (const click of shot.clicks ?? []) { await page.locator(click).first().click(); await page.waitForTimeout(1200); }
  await page.evaluate(() => { document.activeElement?.blur?.(); window.scrollTo(0, 0); });
  await page.mouse.move(vw / 2, vh - 4);
  await page.waitForTimeout(500);

  const data = await page.evaluate(({ pieces, skeleton }) => {
    const R = (r) => ({ x: r.x, y: r.y, w: r.width, h: r.height });
    const visible = (r) => r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;
    const area = (n) => { const r = n.getBoundingClientRect(); return r.width * r.height; };
    // Selectors: css | text:<scope>|<first line> | has:<scope>|<substring> | deep:<scope>|<substring> (smallest match)
    const find = (sel) => {
      const [mode, rest] = sel.includes(":") && /^(text|has|deep):/.test(sel) ? [sel.slice(0, sel.indexOf(":")), sel.slice(sel.indexOf(":") + 1)] : ["css", sel];
      if (mode === "css") return document.querySelector(sel);
      const [scope, label] = rest.split("|");
      const all = [...document.querySelectorAll(scope)];
      if (mode === "text") return all.find((n) => n.innerText?.trim().split("\n")[0].trim() === label);
      if (mode === "has") return all.find((n) => n.innerText?.includes(label));
      return all.filter((n) => n.innerText?.includes(label)).sort((a, b) => area(a) - area(b))[0];
    };
    const firstText = (el) => {
      const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      while (w.nextNode()) {
        if (!w.currentNode.textContent.trim()) continue;
        const range = document.createRange(); range.selectNodeContents(w.currentNode);
        const r = range.getClientRects()[0];
        if (r && r.width > 0) return R(r);
      }
      return null;
    };
    const out = { viewport: { w: innerWidth, h: innerHeight }, pieces: {}, text: [], media: [], surfaces: [] };
    const moving = [];
    for (const [id, sel] of Object.entries(pieces ?? {})) {
      const el = find(sel);
      if (!el) { out.pieces[id] = null; continue; }
      if (!id.startsWith("@")) { moving.push(el); el.setAttribute("data-uivid-piece", id); }
      out.pieces[id] = { ...R(el.getBoundingClientRect()), text: firstText(el) };
    }
    // paint order: pieces stack on the stage as they do on the page (an indicator under its item)
    const domOrder = [...document.querySelectorAll("[data-uivid-piece]")];
    for (const n of domOrder) out.pieces[n.getAttribute("data-uivid-piece")].order = domOrder.indexOf(n);
    if (skeleton) {
      const inPiece = (n) => moving.some((p) => p.contains(n));
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      const seen = {};
      while (walker.nextNode()) {
        const t = walker.currentNode, s = t.textContent.replace(/\s+/g, " ").trim();
        if (!s || inPiece(t)) continue;
        const st = getComputedStyle(t.parentElement);
        if (st.visibility === "hidden" || st.opacity === "0") continue;
        const range = document.createRange(); range.selectNodeContents(t);
        const lines = [...range.getClientRects()].filter(visible);
        if (!lines.length) continue;
        const key = s.slice(0, 60); seen[key] = (seen[key] ?? 0) + 1;
        lines.forEach((r, i) => out.text.push({ key: `${key}#${seen[key]}#${i}`, ...R(r) }));
      }
      for (const el of document.querySelectorAll("img, svg, canvas, video")) {
        if (inPiece(el) || (el.tagName.toLowerCase() === "svg" && el.parentElement.closest("svg"))) continue;
        const r = el.getBoundingClientRect();
        if (!visible(r) || r.width < 6) continue;
        out.media.push({ key: (el.getAttribute("src") || el.getAttribute("aria-label") || "icon") + `@${Math.round(r.width)}`, ...R(r), round: Math.abs(r.width - r.height) < 1 && r.width >= 24 });
      }
      for (const el of document.querySelectorAll("body *")) {
        if (inPiece(el)) continue;
        const st = getComputedStyle(el), r = el.getBoundingClientRect();
        if (!visible(r) || r.width < 60 || r.height < 30 || (r.width >= innerWidth - 1 && r.height >= innerHeight - 1)) continue;
        const bg = st.backgroundColor !== "rgba(0, 0, 0, 0)";
        const line = (parseFloat(st.borderTopWidth) > 0 && st.borderTopStyle !== "none") || (parseFloat(st.borderLeftWidth) > 0 && st.borderLeftStyle !== "none");
        if (!bg && !line) continue;
        out.surfaces.push({ slot: el.dataset.slot || el.tagName.toLowerCase(), ...R(r), radius: parseFloat(st.borderTopLeftRadius) || 0 });
      }
    }
    return out;
  }, { pieces: shot.pieces, skeleton: shot.skeleton });

  await page.screenshot({ path: join(out, `${shot.name}.png`) });
  const hasPieces = Object.keys(shot.pieces ?? {}).some((k) => !k.startsWith("@"));
  if (hasPieces) {
    // Clean plate: the layout without its moving pieces, so nothing old shows behind a moving piece.
    const hide = await page.addStyleTag({ content: "[data-uivid-piece] { visibility: hidden !important }" });
    await page.screenshot({ path: join(out, `${shot.name}.clean.png`) });
    await hide.evaluate((n) => n.remove());
    // Each moving piece alone on transparent, clipped to its rect: pieces may overlap (an indicator under its tab).
    await page.addStyleTag({ content: "html, body { background: transparent !important } * { visibility: hidden !important; }" });
    for (const [id, r] of Object.entries(data.pieces)) {
      if (id.startsWith("@") || !r || r.w < 1 || r.h < 1) continue;
      // a piece nested inside this one (a badge inside a pill) is its own piece: leave it out of this image
      const only = await page.addStyleTag({ content: `[data-uivid-piece="${id}"], [data-uivid-piece="${id}"] * { visibility: visible !important } [data-uivid-piece="${id}"] [data-uivid-piece], [data-uivid-piece="${id}"] [data-uivid-piece] * { visibility: hidden !important }` });
      await page.screenshot({ path: join(out, `${shot.name}.piece.${id}.png`), omitBackground: true, clip: { x: r.x, y: r.y, width: r.w, height: r.h } });
      await only.evaluate((n) => n.remove());
    }
  }
  writeFileSync(join(out, `${shot.name}.json`), JSON.stringify(data));
  const missing = Object.entries(data.pieces).filter(([, v]) => !v).map(([k]) => k);
  console.log(`${shot.name}: ${Object.keys(data.pieces).length} pieces${missing.length ? `, MISSING ${missing.join(", ")}` : ""}, ${data.text.length} text lines, ${data.surfaces.length} surfaces`);
  await ctx.close();
}
writeFileSync(join(out, "replayed.json"), JSON.stringify(replayed, null, 2));
if (Object.keys(replayed).length) console.log("replayed:", Object.keys(replayed).join(", "));
await Promise.race([browser.close(), new Promise((done) => setTimeout(done, 20000))]);
process.exit(0);
