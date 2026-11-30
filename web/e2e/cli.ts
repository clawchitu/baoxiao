/** 调服务端命令行（和部署时一样：python -m app.cli …），拿到一次性设置密码链接 */
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

export const serverDir = fileURLToPath(new URL('../../server', import.meta.url))

export function dbEnv(): NodeJS.ProcessEnv {
  const url = process.env.E2E_DATABASE_URL
  if (!url) throw new Error('要设 E2E_DATABASE_URL（会被清空，库名里要带 e2e 或 test）')
  const port = process.env.E2E_PORT ?? '8123'
  return { ...process.env, DATABASE_URL: url, PUBLIC_ORIGIN: `http://127.0.0.1:${port}`, TZ: 'Asia/Shanghai' }
}

export function runServer(args: string[]): string {
  return execFileSync('uv', ['run', 'python', ...args], { cwd: serverDir, env: dbEnv(), encoding: 'utf8' })
}

/** create-admin 打印的最后一行就是链接 */
export function createAdmin(phone: string, name: string): string {
  const out = runServer(['-m', 'app.cli', 'create-admin', '--phone', phone, '--name', name]).trim().split('\n')
  const link = out.at(-1) ?? ''
  if (!link.includes('/set-password#')) throw new Error(`create-admin 没有输出链接：${out.join(' / ')}`)
  return link
}
