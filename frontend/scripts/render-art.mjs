// Render the README's pictures: each job is an HTML page, captured in Chromium at twice its size.
//
//   node scripts/render-art.mjs jobs.json
//
// A job is { html, out, width } for a still, or { html, dir, width, frames } for an animation: the
// page defines window.frame(i), and each frame is captured as dir/00000.png and onwards.
// scripts/generate/readme_art.py writes the jobs and joins an animation's frames with ffmpeg.
/* global document, window */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { chromium } from "@playwright/test";

const jobs = JSON.parse(readFileSync(process.argv[2], "utf8"));
const browser = await chromium.launch();
try {
  for (const job of jobs) {
    const page = await browser.newPage({
      viewport: { width: job.width, height: 400 },
      deviceScaleFactor: job.scale ?? 2,
    });
    await page.goto(pathToFileURL(job.html).href);
    await page.evaluate(() => document.fonts.ready);
    const canvas = page.locator("#canvas");
    if (job.frames) {
      for (let i = 0; i < job.frames; i += 1) {
        await page.evaluate((n) => window.frame(n), i);
        await canvas.screenshot({
          path: join(job.dir, `${String(i).padStart(5, "0")}.png`),
        });
      }
    } else {
      await canvas.screenshot({
        path: job.out,
        omitBackground: Boolean(job.transparent),
      });
    }
    await page.close();
  }
} finally {
  await browser.close();
}
