import { defineConfig } from '@playwright/test';

const baseURL = process.env.DUXIQ_WEB_BASE_URL || 'http://127.0.0.1:19006';

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  fullyParallel: false,
  reporter: [
    ['list'],
    ['json', { outputFile: '../../output/playwright/ui-raw-results.json' }],
  ],
  use: {
    baseURL,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    video: 'retain-on-failure',
  },
  outputDir: '../../output/playwright/test-results',
  webServer: process.env.PLAYWRIGHT_SKIP_WEBSERVER
    ? undefined
    : {
        command: 'npm run web -- --port 19006',
        url: baseURL,
        cwd: __dirname,
        reuseExistingServer: !process.env.CI,
        timeout: 180_000,
      },
});
