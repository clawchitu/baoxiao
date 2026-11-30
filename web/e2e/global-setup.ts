import { mkdirSync, rmSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { runServer } from './cli'

/** 迁移到最新并清空 e2e 库（只认库名带 e2e/test 的库）；清空附件目录 */
export default function globalSetup() {
  process.stdout.write(runServer(['-m', 'tests.tools.e2e_reset_db']))
  const files = fileURLToPath(new URL('../test-results/e2e-files', import.meta.url))
  rmSync(files, { recursive: true, force: true })
  mkdirSync(files, { recursive: true })
}
