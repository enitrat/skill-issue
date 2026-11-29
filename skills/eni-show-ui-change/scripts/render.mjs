#!/usr/bin/env node
// Render a UI-change video from a work folder (the shots from capture.mjs plus story.js).
//
//   node render.mjs <dir> --timeline              when each act, move, callout and click starts
//   node render.mjs <dir> --stills 1.2,4.5,9      PNG stills into <dir>/stills/ ("auto": one per beat; --sheet [name] tiles them)
//   node render.mjs <dir> --clip 3-7 <out.mp4>    a short full-speed clip of one stretch
//   node render.mjs <dir> <out.mp4>               the whole video, 60fps
//
// The stage is templates/stage.html; story.js in <dir> writes the timeline (references/stage.md).
// A full render takes minutes: run it in the background.
import { createRequire } from "node:module";
import { readFileSync, writeFileSync, readdirSync, mkdirSync, rmSync, existsSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

function loadPlaywright() {
  const require = createRequire(join(process.cwd(), "package.json"));
  try { return process.env.PLAYWRIGHT ? require(resolve(process.env.PLAYWRIGHT)) : require("playwright"); } catch {}
  console.error("Playwright not found. Run from a folder that has it installed, or set PLAYWRIGHT to a playwright package folder.");
  process.exit(1);
}
const { chromium } = loadPlaywright();

const args = process.argv.slice(2);
const dir = resolve(args[0] ?? "");
const flag = (name) => { const i = args.indexOf(name); return i < 0 ? null : args[i + 1]; };
const stillsArg = flag("--stills");
let stills = stillsArg && stillsArg !== "auto" ? stillsArg.split(",").map(Number) : stillsArg ? [] : null;
const sheetName = (() => { const v = flag("--sheet"); return v && !v.startsWith("--") && !v.endsWith(".mp4") ? v : "sheet"; })();
const timeline = args.includes("--timeline");
const clip = flag("--clip")?.split("-").map(Number);
const out = stills || timeline ? null : resolve(args[args.length - 1]);
if (!args[0] || (!stills && !timeline && !out?.endsWith(".mp4"))) { console.error("usage: render.mjs <dir> (--timeline | --stills t,t [--sheet] | [--clip a-b] out.mp4)"); process.exit(1); }
const FPS = 60;

const template = join(dirname(fileURLToPath(import.meta.url)), "../templates/stage.html");
writeFileSync(join(dir, ".stage.html"), readFileSync(template, "utf8"));
// the shots are the ones shots.json names (falls back to every <name>.json next to a <name>.png)
const names = existsSync(join(dir, "shots.json")) ? JSON.parse(readFileSync(join(dir, "shots.json"), "utf8")).shots.map((s) => s.name) : readdirSync(dir).filter((f) => f.endsWith(".json") && existsSync(join(dir, f.slice(0, -5) + ".png"))).map((f) => f.slice(0, -5));
const shots = Object.fromEntries(names.filter((n) => existsSync(join(dir, n + ".json"))).map((n) => [n, JSON.parse(readFileSync(join(dir, n + ".json"), "utf8"))]));

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1080 }, deviceScaleFactor: 2 });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
await page.addInitScript((s) => { window.SHOTS = s; }, shots);
await page.goto("file://" + join(dir, ".stage.html"));
await page.waitForFunction(() => window.STAGE_READY === true || window.STAGE_ERROR, null, { timeout: 60000 });
const stageError = await page.evaluate(() => window.STAGE_ERROR);
if (stageError || errors.length) { console.error("stage error:", stageError ?? errors.join("\n")); process.exit(1); }
const end = await page.evaluate(() => window.STAGE_END);
const frame = page.locator("#frame");
const draw = (t) => page.evaluate((t) => window.render(t), t);

try {
  if (timeline) {
    const marks = await page.evaluate(() => window.STAGE_MARKS ?? []);
    for (const m of marks) console.log(`${m.t.toFixed(2).padStart(6)}s  ${m.what}`);
    console.log(`${end.toFixed(2).padStart(6)}s  end`);
  } else if (stills) {
    if (stillsArg === "auto") {
      // one still just after each act, move, callout and click starts, and one at the end
      const marks = await page.evaluate(() => window.STAGE_MARKS ?? []);
      const ts = [...new Set(marks.filter((m) => /^(act|move|callout|click|reveal)/.test(m.what)).map((m) => +(m.t + 0.5).toFixed(2)))];
      stills = [...ts, +(end - 0.3).toFixed(2)].filter((t, i, a) => i === 0 || t - a[i - 1] > 0.3);
    }
    mkdirSync(join(dir, "stills"), { recursive: true });
    for (const [i, t] of stills.entries()) {
      await draw(t);
      await frame.screenshot({ path: join(dir, "stills", `t${t.toFixed(2)}.png`) });
      if (args.includes("--sheet")) await frame.screenshot({ path: join(dir, "stills", `seq-${String(i).padStart(3, "0")}.png`) });
    }
    if (args.includes("--sheet")) {
      const cols = Math.min(4, stills.length), rows = Math.ceil(stills.length / cols);
      execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-framerate", "1", "-i", join(dir, "stills", "seq-%03d.png"), "-vf", `scale=720:-2,tile=${cols}x${rows}:padding=6:color=white`, "-frames:v", "1", join(dir, "stills", `${sheetName}.png`)]);
      for (const f of readdirSync(join(dir, "stills"))) if (f.startsWith("seq-")) rmSync(join(dir, "stills", f));
    }
    console.log(`${stills.length} stills in ${join(dir, "stills")}${args.includes("--sheet") ? ` (${sheetName}.png, left to right: ${stills.join(", ")})` : ""} (video is ${end.toFixed(1)}s)`);
  } else {
    const [from, to] = clip ?? [0, end];
    const frames = join(dir, ".frames");
    rmSync(frames, { recursive: true, force: true });
    mkdirSync(frames);
    const n = Math.round((to - from) * FPS);
    for (let i = 0; i < n; i++) {
      await draw(from + i / FPS);
      await frame.screenshot({ path: join(frames, `f-${String(i).padStart(5, "0")}.jpg`), type: "jpeg", quality: 92 });
      if (i % 300 === 0) console.log(`frame ${i}/${n}`);
    }
    execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-framerate", String(FPS), "-i", join(frames, "f-%05d.jpg"), "-vf", "scale=in_range=full:out_range=tv,format=yuv420p", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-color_range", "tv", "-crf", "16", "-preset", "slow", "-movflags", "+faststart", out]);
    rmSync(frames, { recursive: true, force: true });
    console.log(`wrote ${out} (${(to - from).toFixed(1)}s)`);
  }
  if (errors.length) console.error("page errors:\n" + errors.join("\n"));
} finally {
  await Promise.race([browser.close(), new Promise((done) => setTimeout(done, 20000))]);
  process.exit(0);
}
