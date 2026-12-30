import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list'], ['junit', { outputFile: '../.qa-results/e2e.xml' }]],
  outputDir: '../.qa-results/browser',
  use: { headless: true, trace: 'retain-on-failure' },
  webServer: [
    {
      command: `"${process.env.RAL_QA_PYTHON || '../.venv/bin/python'}" ../scripts/e2e_server.py`,
      url: 'http://127.0.0.1:8765/health',
      reuseExistingServer: false,
    },
    {
      command: 'pnpm build && pnpm exec vite preview --host 127.0.0.1 --port 4173 --strictPort',
      url: 'http://127.0.0.1:4173',
      reuseExistingServer: false,
    },
  ],
});
