/*
 * e2e：真起后端（uvicorn，直接提供 vite build 出来的 dist，和生产一样同源）+ 真 Postgres（E2E_DATABASE_URL）。
 * 手机视口（WebKit，iPhone 13）和电脑视口（Chromium，1280×800）各跑一遍。
 * 跑之前先 `npm run build`；`npm run e2e` 会先 build 再跑。CI 见 .github/workflows/web.yml 的 e2e job。
 */
import { fileURLToPath } from 'node:url'
import { defineConfig, devices } from '@playwright/test'

const PORT = Number(process.env.E2E_PORT ?? 8123)
export const BASE_URL = `http://127.0.0.1:${PORT}`
const serverDir = fileURLToPath(new URL('../server', import.meta.url))
const distDir = fileURLToPath(new URL('./dist', import.meta.url))
const dbUrl = process.env.E2E_DATABASE_URL ?? ''
// 附件目录：每次跑前由 global-setup 清空
export const FILES_DIR = fileURLToPath(new URL('./test-results/e2e-files', import.meta.url))

export default defineConfig({
  testDir: 'e2e',
  outputDir: 'test-results',
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 2,
  retries: process.env.CI ? 1 : 0,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  globalSetup: './e2e/global-setup.ts',
  use: { baseURL: BASE_URL, trace: 'retain-on-failure', screenshot: 'only-on-failure', locale: 'zh-CN', timezoneId: 'Asia/Shanghai' },
  projects: [
    { name: 'mobile-webkit', use: { ...devices['iPhone 13'] } },
    {
      name: 'desktop-chromium',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 }, permissions: ['clipboard-read', 'clipboard-write'] },
    },
  ],
  webServer: {
    command: `uv run uvicorn app.main:app --host 127.0.0.1 --port ${PORT}`,
    cwd: serverDir,
    url: `${BASE_URL}/healthz`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    env: { DATABASE_URL: dbUrl, PUBLIC_ORIGIN: BASE_URL, WEB_DIST: distDir, FILES_DIR, TZ: 'Asia/Shanghai' },
  },
})
