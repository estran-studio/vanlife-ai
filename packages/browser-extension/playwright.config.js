const { defineConfig } = require('@playwright/test');
const path = require('path');

module.exports = defineConfig({
  testDir: './tests',
  timeout: 30_000,
  use: {
    // Extension tests always use headed Chromium via launchPersistentContext
    headless: false,
  },
  projects: [
    {
      name: 'extension',
      use: {
        // Each test file controls its own context via the shared fixture
        browserName: 'chromium',
      },
    },
  ],
});
