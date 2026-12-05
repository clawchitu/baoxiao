/*
 * 「办公费」改名入口前置（PR-Q，黄总 12/5「就在办公费上加个角标，让我随便改，最后以改完的出表格就行」）：
 * 记一笔页点铅笔改名 → 下拉、金额框、账本、账目明细、首页、结算预览一起变 → 导出的报销单表头是新名字。手机和电脑各跑一遍。
 */
import { expect, test, type Page } from '@playwright/test'
import { createAdmin, runServer } from './cli'
import { PNG, fillRow } from './helpers'

const PASSWORD = 'e2e-password-1'

function shanghaiToday(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date())
}

async function login(page: Page, phone: string) {
  const link = createAdmin(phone, '测试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: '你好，测试员' })).toBeVisible()
}

/** 报销单 sheet1 的 H3（「办公费」那一列的表头），用服务端的 Python 标准库读 */
function xlsxH3(path: string): string {
  const script =
    "import sys,zipfile,html\ns=zipfile.ZipFile(sys.argv[1]).read('xl/worksheets/sheet1.xml').decode()\ni=s.index('<c r=\"H3\"')\nprint(html.unescape(s[i:s.index('</c>',i)]))"
  return runServer(['-c', script, path]).trim().split('\n').at(-1)!
}

test('记一笔页点「办公费」旁边的铅笔改名：下拉、账本、账目明细、首页、结算预览一起变，导出表头是新名字（PR-Q）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await login(page, isMobile ? '13800001701' : '13800001801')
  const month = shanghaiToday().slice(0, 7)
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('改名公司')
  await page.getByTestId(isMobile ? 'pick-album' : 'pick-desk').setInputFiles({ name: '快递单.png', mimeType: 'image/png', buffer: PNG })
  const row = page.getByTestId('att-row')
  await expect(row.getByLabel('类别').locator('option', { hasText: '办公费' })).toHaveCount(1)

  // 点铅笔改名（回车保存，不会把这一笔也提交了）
  await page.getByTestId('office-pencil').first().click()
  await page.getByTestId('office-label-input').fill('快递费')
  await page.getByTestId('office-label-input').press('Enter')
  await expect(page.getByTestId('office-label-input')).toHaveCount(0)
  await expect(page.getByRole('heading', { name: '记一笔' })).toBeVisible()
  await expect(page.getByLabel('快递费', { exact: true })).toBeVisible() // 汇总框
  await expect(row.getByLabel('类别').locator('option', { hasText: '办公费' })).toHaveCount(0)
  await fillRow(row, '快递费', '23')
  // 选了这一类：类别下拉旁边也有铅笔
  await expect(row.getByTestId('office-pencil')).toBeVisible()
  await expect(page.getByTestId('sum-amt_office')).toHaveText('23.00')
  // 保存还没回来时：页面上的铅笔都不能点
  let releaseSave!: () => void
  const held = new Promise<void>((r) => (releaseSave = r))
  await page.route('**/api/entries', async (route) => {
    if (route.request().method() === 'POST') await held
    await route.continue()
  })
  await page.getByTestId('save-entry').click()
  await expect(page.getByTestId('save-entry')).toBeDisabled()
  for (const pencil of await page.getByTestId('office-pencil').all()) await expect(pencil).toBeDisabled()
  releaseSave()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()

  // 账本那一行、账目明细的表头、首页最近记的那一笔：都是新名字（只显示，不放铅笔）
  await page.goto(`/ledger?tab=local&month=${month}`)
  await expect(page.getByText('快递费', { exact: true })).toBeVisible()
  await expect(page.getByTestId('office-pencil')).toHaveCount(0)
  await page.goto(`/entries?month=${month}`)
  await expect(page.getByRole('columnheader', { name: '快递费' })).toBeVisible()
  await expect(page.getByTestId('office-pencil')).toHaveCount(0)
  await page.goto('/')
  await expect(page.getByText('改名公司 · 快递费')).toBeVisible()
  await expect(page.getByTestId('office-pencil')).toHaveCount(0)

  // 结算预览：列头、名字都是新的；生成后导出的报销单表头（H3）是新名字
  await page.goto('/settle')
  await expect(page.getByTestId('office-label')).toHaveText('快递费')
  await expect(page.getByTestId(isMobile ? 'office-head-mobile' : 'office-head-wide')).toHaveText('快递费')
  await page.getByTestId('generate').click()
  await expect(page).toHaveURL(/\/settlements\/[0-9a-f-]{36}$/)
  const [dx] = await Promise.all([page.waitForEvent('download'), page.getByTestId('download-xlsx').click()])
  const xlsx = test.info().outputPath('renamed.xlsx')
  await dx.saveAs(xlsx)
  expect(xlsxH3(xlsx)).toContain('快递费')
  expect(xlsxH3(xlsx)).not.toContain('办公费')
})
