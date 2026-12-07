// Record the README's demo video: one gearbox fault, from the live fleet to an approved-for-review
// work order and the audit trail, each part as the role that does it, against the live demo fleet
// and the data `make readme-video` seeds. Each role's browser is recorded whole; this writes which
// stretches of each recording to keep, and scripts/generate/console_video.py cuts and joins them,
// so sign-ins and the wait for the agents are left out.
//
// Like the screenshots, it asserts only what it needs to wait for: `make frontend-check` is the test.
import { writeFileSync } from "node:fs";
import { type Browser, type BrowserContext, expect, type Page, test } from "@playwright/test";
import { openScreen, signIn } from "../e2e/helpers";

const out = process.env.VIDEO_DIR ?? "video-out";
const tenant = process.env.TENANT ?? "north-sea";
const password = process.env.SCREEN_PASSWORD ?? "";
const turbine = process.env.SCREEN_TURBINE ?? "dogger-east-t01";
const title = process.env.SCREEN_INVESTIGATION ?? "";
const workOrder = process.env.SCREEN_WORK_ORDER ?? "";
const AGENTS_DRAFT = "Inspect the gearbox oil cooling on DE-T01";
const SIZE = { width: 1280, height: 720 };

/** One role's browser, recorded from its first frame, with the stretches to keep. */
class Clip {
  readonly keep: [number, number][] = [];
  private from: number | null = null;
  private constructor(
    readonly name: string,
    readonly context: BrowserContext,
    readonly page: Page,
    private readonly t0: number,
  ) {}

  static async signedIn(browser: Browser, role: string): Promise<Clip> {
    const email = process.env[`SCREEN_${role}_EMAIL`] ?? "";
    expect(email && password, `make readme-video passes the ${role.toLowerCase()}`).toBeTruthy();
    const context = await browser.newContext({
      baseURL: process.env.BASE_URL ?? "https://localhost:9443",
      viewport: SIZE,
      recordVideo: { dir: `${out}/raw`, size: SIZE },
    });
    const page = await context.newPage();
    const clip = new Clip(role.toLowerCase(), context, page, Date.now());
    await page.goto(`/?tenant=${tenant}`);
    await signIn(page, email, password);
    return clip;
  }

  private now(): number {
    return (Date.now() - this.t0) / 1000;
  }

  start(): void {
    this.from = this.now();
  }

  stop(): void {
    if (this.from !== null) this.keep.push([this.from, this.now()]);
    this.from = null;
  }

  /** Show `text` and keep `seconds` of the screen as it is. */
  async hold(text: string, seconds: number): Promise<void> {
    await caption(this.page, text);
    await this.page.mouse.move(0, 0);
    this.start();
    await this.page.waitForTimeout(seconds * 1000);
    this.stop();
  }

  async close(): Promise<{ video: string; keep: [number, number][] }> {
    const video = this.page.video();
    await this.context.close();
    return { video: (await video?.path()) ?? "", keep: this.keep };
  }
}

async function caption(page: Page, text: string): Promise<void> {
  await page.evaluate((words) => {
    let shown = document.getElementById("demo-caption");
    if (!shown) {
      shown = document.createElement("div");
      shown.id = "demo-caption";
      Object.assign(shown.style, {
        position: "fixed", left: "50%", bottom: "24px", transform: "translateX(-50%)",
        maxWidth: "86%", padding: "12px 22px", borderRadius: "10px", zIndex: "2147483647",
        background: "rgba(15, 23, 42, 0.9)", color: "#ffffff", textAlign: "center",
        font: "500 19px/1.45 system-ui, -apple-system, 'Segoe UI', sans-serif",
        boxShadow: "0 8px 28px rgba(0, 0, 0, 0.35)", pointerEvents: "none",
      });
      document.body.appendChild(shown);
    }
    shown.textContent = words;
    shown.style.display = words ? "block" : "none";
  }, text);
}

/** A full-screen title card over the console, kept for `seconds`. */
async function card(clip: Clip, heading: string, lines: string[], seconds: number): Promise<void> {
  await caption(clip.page, "");
  await clip.page.evaluate(
    ([words, rest]) => {
      const shown = document.createElement("div");
      shown.id = "demo-card";
      Object.assign(shown.style, {
        position: "fixed", inset: "0", zIndex: "2147483647", display: "flex",
        flexDirection: "column", alignItems: "center", justifyContent: "center", gap: "18px",
        background: "linear-gradient(135deg, #0b1d33 0%, #12395e 100%)", color: "#ffffff",
        font: "400 22px/1.5 system-ui, -apple-system, 'Segoe UI', sans-serif", textAlign: "center",
        padding: "0 120px",
      });
      const big = document.createElement("div");
      big.textContent = words as string;
      Object.assign(big.style, { font: "700 52px/1.2 system-ui, -apple-system, sans-serif" });
      shown.appendChild(big);
      for (const line of rest as string[]) {
        const small = document.createElement("div");
        small.textContent = line;
        small.style.opacity = "0.85";
        shown.appendChild(small);
      }
      document.body.appendChild(shown);
    },
    [heading, lines] as const,
  );
  clip.start();
  await clip.page.waitForTimeout(seconds * 1000);
  clip.stop();
  await clip.page.evaluate(() => document.getElementById("demo-card")?.remove());
}

test("one gearbox fault, from the fleet to the audit trail", async ({ browser }) => {
  expect(title && workOrder, "make readme-video names the investigation and the work order").toBeTruthy();

  // The control room: the fleet, a turbine's live readings, the alarms.
  const planner = await Clip.signedIn(browser, "PLANNER");
  const page = planner.page;
  await openScreen(page, false, "Fleet overview");
  await expect(page.getByTestId(`turbine-${turbine}`)).toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(1500);
  await card(planner, "WindOps AI", [
    "One gearbox fault, from the alarm to a work order waiting for a manager.",
    "Synthetic data from the turbine simulator. The agents run rehearsed: the real team on a scripted model.",
  ], 6);
  await planner.hold("The control room sees every wind farm and turbine, live from the simulator.", 6);
  await page.getByTestId(`turbine-${turbine}`).click();
  await page.waitForTimeout(6000);
  await planner.hold("Each turbine streams its readings through the gateway, checked on the way in.", 7);
  await openScreen(page, false, "Alarm console");
  await expect(page.getByRole("list", { name: "Alarms" }).getByRole("link")).toHaveCount(3, { timeout: 45_000 });
  await planner.hold("DE-T01's controller reports its gearbox oil above the limit.", 6);

  // The engineer asks the agent team to investigate.
  const engineer = await Clip.signedIn(browser, "ENGINEER");
  const desk = engineer.page;
  await openScreen(desk, false, "Investigations");
  await caption(desk, "A reliability engineer asks the agent team to investigate.");
  engineer.start();
  await desk.getByRole("combobox", { name: "Turbine" }).selectOption(turbine);
  await desk.getByRole("textbox", { name: "What to look into" }).pressSequentially(title, { delay: 45 });
  await desk.getByRole("combobox", { name: "Severity" }).selectOption("high");
  await desk.waitForTimeout(800);
  await desk.getByRole("button", { name: "Investigate" }).click();
  await expect(desk.getByRole("heading", { name: title, level: 2 })).toBeVisible();
  await caption(desk, "A Supervisor and five specialist agents work the case, each only through allowlisted tools.");
  await desk.waitForTimeout(4000);
  engineer.stop();

  // Keep a moment each time the progress moves on, and leave out the waits between.
  const progress = desk.getByRole("list", { name: "Progress" }).getByRole("listitem");
  const findings = desk.getByTestId("findings");
  const deadline = Date.now() + 300_000;
  let seen = await progress.count();
  while (!(await findings.isVisible())) {
    expect(Date.now() < deadline, "the investigation finishes within 5 minutes").toBeTruthy();
    const now = await progress.count();
    if (now > seen) {
      seen = now;
      engineer.start();
      await desk.waitForTimeout(1800);
      engineer.stop();
    } else {
      await desk.waitForTimeout(500);
    }
  }
  await findings.scrollIntoViewIfNeeded();
  await engineer.hold("The agents' findings, each citing what a tool returned.", 8);
  await desk.getByRole("link", { name: "Open the evidence" }).click();
  await expect(desk.getByTestId("snapshot")).toContainText("Hashes match", { timeout: 30_000 });
  await engineer.hold("The evidence was frozen when the case opened, and its hashes still match.", 6);

  // The planner agent's draft, which only a person can submit.
  await openScreen(page, false, "Maintenance planner");
  const agents = page.getByRole("list", { name: "Work orders" }).getByRole("link").filter({ hasText: AGENTS_DRAFT });
  await expect(agents).toHaveCount(1, { timeout: 20_000 });
  await agents.click();
  await expect(page.getByTestId("validation")).toBeVisible();
  await planner.hold("The Maintenance Planner agent drafted a work order, checked against policy. Only a person can submit it.", 8);

  // The manager decides.
  const manager = await Clip.signedIn(browser, "MANAGER");
  const office = manager.page;
  await openScreen(office, false, "Approval queue");
  const row = office.getByRole("link", { name: new RegExp(workOrder) });
  await expect(row).toContainText("Pending", { timeout: 30_000 });
  await manager.hold("A submitted work order waits for an eligible manager who had no hand in the work.", 5);
  await row.click();
  await expect(office.getByTestId("validation")).toBeVisible({ timeout: 30_000 });
  await manager.hold("The manager reviews it. The policy checks are deterministic rules, not model output.", 6);

  // The auditor checks the trail.
  const auditor = await Clip.signedIn(browser, "AUDITOR");
  const trail = auditor.page;
  await openScreen(trail, false, "Audit explorer");
  await expect(trail.getByTestId("audit-records")).toBeVisible({ timeout: 30_000 });
  await caption(trail, "Every step, by a person or an agent, is in a hash-chained audit trail.");
  auditor.start();
  await trail.waitForTimeout(2500);
  await trail.getByRole("button", { name: "Check the chain" }).click();
  await expect(trail.getByTestId("chain-check")).toContainText("Intact", { timeout: 60_000 });
  await trail.waitForTimeout(3500);
  auditor.stop();
  await card(auditor, "Agents recommend. People decide.", [
    "23 microservices, six MCP servers and a React console on Kubernetes, locally and on Azure.",
    "github.com/wasif1024/windops-ai",
  ], 5);

  // The order the stretches are shown in, as recorded across the four browsers.
  const clips = {
    planner: await planner.close(), engineer: await engineer.close(),
    manager: await manager.close(), auditor: await auditor.close(),
  };
  const [p, e] = [clips.planner.keep, clips.engineer.keep];
  // The planner's first four stretches come before the engineer's, its last after the evidence.
  const order = [
    ...p.slice(0, 4).map((keep) => ({ video: clips.planner.video, keep })),
    ...e.map((keep) => ({ video: clips.engineer.video, keep })),
    ...p.slice(4).map((keep) => ({ video: clips.planner.video, keep })),
    ...clips.manager.keep.map((keep) => ({ video: clips.manager.video, keep })),
    ...clips.auditor.keep.map((keep) => ({ video: clips.auditor.video, keep })),
  ];
  writeFileSync(`${out}/cuts.json`, JSON.stringify(order, null, 2));
});
