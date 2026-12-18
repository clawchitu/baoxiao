/*
 * 「办公费」改名入口前置（PR-Q，黄总 12/5「就在办公费上加个角标，让我随便改，最后以改完的出表格就行」）：
 * 记一笔页点铅笔改名 → 下拉、金额框、账本、账目明细、首页、结算预览一起变 → 导出的报销单表头是新名字。手机和电脑各跑一遍。
 */
import { randomUUID } from 'node:crypto'
import { expect, test, type Locator, type Page } from '@playwright/test'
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

const W = { 'X-Requested-With': 'baoxiao' }

async function post(page: Page, url: string, data: object) {
  const r = await page.request.post(url, { headers: W, data })
  expect(r.status(), `${url} ${await r.text()}`).toBe(201)
  return r.json()
}

async function rename(page: Page, month: string, label: string) {
  const r = await page.request.put(`/api/settle/${month}/office-label`, { headers: W, data: { label } })
  expect(r.status(), await r.text()).toBe(200)
}

/** 小格里的名字和金额都完整显示：没有横向溢出，名字没被省略，金额没出格子 */
async function expectFits(cell: Locator) {
  const r = await cell.evaluate((el) => {
    const label = el.querySelector('span')!
    const value = el.querySelector('b')!
    const range = document.createRange()
    range.selectNodeContents(value)
    const inner = el.getBoundingClientRect().right - parseFloat(getComputedStyle(el).paddingRight)
    return { label: label.scrollHeight - label.clientHeight, labelX: label.scrollWidth - label.clientWidth, over: range.getBoundingClientRect().right - inner }
  })
  expect(r.label).toBeLessThanOrEqual(1)
  expect(r.labelX).toBeLessThanOrEqual(1)
  expect(r.over).toBeLessThanOrEqual(0.5)
}

test('行程汇总卡、统计页也用改过的名字；跨月名字不同时都列出；390 和 320 宽放得下（PR-V，黄总 12/18）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  const shot = (name: string) => page.screenshot({ path: `e2e-screenshots/${info.project.name}-label-${name}.png`, fullPage: true })
  await login(page, isMobile ? '13800001702' : '13800001802')
  await rename(page, '2025-12', '展会开销')
  const nj = await post(page, '/api/trips', { id: randomUUID(), region: '出差南京', start_date: '2025-12-15', end_date: '2025-12-18' })
  await post(page, '/api/entries', { id: randomUUID(), mode: 'trip', trip_id: nj.id, date: '2025-12-15', description: '展会，晚餐', amt_office: '1911.88' })
  const sh = await post(page, '/api/trips', { id: randomUUID(), region: '上海', start_date: '2025-11-29', end_date: '2025-12-02' })
  await post(page, '/api/entries', { id: randomUUID(), mode: 'trip', trip_id: sh.id, date: '2025-12-01', amt_office: '100' })

  const cell = page.getByTestId('trip-amt_office')
  const widths = isMobile ? [390, 320] : [1280]
  const each = async (name: string, check: () => Promise<void>) => {
    for (const width of widths) {
      await page.setViewportSize({ width, height: 800 })
      await check()
      await shot(`${name}-${width}`)
    }
  }

  // 1. 黄总报的那个：每笔标签和汇总卡都是「展会开销」，页面上没有「办公」
  await page.goto(`/trips/${nj.id}`)
  await expect(cell.locator('span')).toHaveText('展会开销')
  await expect(cell.locator('b')).toHaveText('1,911.88')
  await expect(page.getByText('办公')).toHaveCount(0)
  await each('trip', () => expectFits(cell))

  // 2. 跨月行程：钱只记在 12 月，就只写 12 月的名字；11 月也有了就按先后都写上
  await page.goto(`/trips/${sh.id}`)
  await expect(cell.locator('span')).toHaveText('展会开销')
  await post(page, '/api/entries', { id: randomUUID(), mode: 'trip', trip_id: sh.id, date: '2025-11-30', amt_office: '12345.67' })
  await rename(page, '2025-11', '快递费')
  await page.reload()
  await expect(cell.locator('span')).toHaveText('快递费、展会开销')
  await expect(page.getByTestId('trip-office-names')).toContainText('11 月快递费，12 月展会开销')
  await each('trip-cross', () => expectFits(cell))

  // 3. 统计：月度用那个月的名字；年度两个名字都写，并说明各月叫什么
  await page.goto('/stats/2025-12')
  await expect(page.getByTestId('month-office')).toContainText('展会开销')
  await each('stats-month', async () => {})
  await page.goto('/stats/2025')
  await expect(page.getByTestId('year-office').locator('span')).toHaveText('快递费、展会开销')
  await expect(page.getByTestId('year-office-names')).toContainText('11 月快递费，12 月展会开销')
  await expect(page.getByText('办公')).toHaveCount(0)
  await each('stats-year', () => expectFits(page.getByTestId('year-office')))

  // 4. 不刷新页面：年度 → 12 月 → 去结算，用铅笔改名，退回统计，两页都是新名字。改成最长的（8 个字）
  await page.getByTestId('bar').nth(11).click()
  await expect(page.getByTestId('month-office')).toContainText('展会开销')
  await page.getByRole('link', { name: '去结算' }).click()
  await page.getByTestId('office-pencil').click()
  await page.getByTestId('office-label-input').fill('展会搭建布置物料')
  await page.getByTestId('office-label-input').press('Enter')
  await expect(page.getByTestId('office-label')).toHaveText('展会搭建布置物料')
  await page.goBack()
  await expect(page.getByTestId('month-office')).toContainText('展会搭建布置物料')
  await page.goBack()
  await expect(page.getByTestId('year-office').locator('span')).toHaveText('快递费、展会搭建布置物料')
  await expect(page.getByTestId('year-office-names')).toContainText('12 月展会搭建布置物料')

  // 5. 最长的名字也放得下；两个月各一个 8 字的，小格里可能省略，下面那行写全
  await page.goto(`/trips/${nj.id}`)
  await expect(cell.locator('span')).toHaveText('展会搭建布置物料')
  await each('trip-long', () => expectFits(cell))
  await rename(page, '2025-11', '快递文件印刷杂费')
  await page.goto(`/trips/${sh.id}`)
  await expect(page.getByTestId('trip-office-names')).toContainText('11 月快递文件印刷杂费，12 月展会搭建布置物料')
  await each('trip-cross-long', async () => {})
  // 结算预览、账目明细：长名字不把页面撑出横向滚动
  for (const [name, url] of [['settle', '/settle/2025-12'], ['entries', '/entries?month=2025-12']] as const) {
    await page.goto(url)
    await expect(page.getByText('展会搭建布置物料').filter({ visible: true }).first()).toBeVisible()
    await each(name, async () => {
      expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0)
    })
  }
})
