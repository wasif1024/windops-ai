// The README's demo video, recorded in a real browser by `make readme-video`. Kept apart from the
// browser checks in e2e/ and the screenshots in screens/.
import { defineConfig } from "@playwright/test";

const spki = process.env.GATEWAY_SPKI ?? "";

export default defineConfig({
  testDir: "video",
  timeout: 900_000,
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.BASE_URL ?? "https://localhost:9443",
    launchOptions: { args: spki ? [`--ignore-certificate-errors-spki-list=${spki}`] : [] },
    colorScheme: "light",
    viewport: { width: 1280, height: 720 },
  },
});
