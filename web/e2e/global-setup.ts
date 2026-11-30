import { runServer } from './cli'

/** 迁移到最新并清空 e2e 库（只认库名带 e2e/test 的库） */
export default function globalSetup() {
  process.stdout.write(runServer(['-m', 'tests.tools.e2e_reset_db']))
}
