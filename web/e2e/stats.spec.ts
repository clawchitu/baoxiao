/*
 * 统计（PR-F）：结算页 / 侧边栏进「统计」→ 年度页 12 根柱都在可视区内（手机 390 宽）、每根整列可点且 ≥ 44px 高
 * → 点 11 月进月度统计（合计、补贴、出差次数和服务端算的一致）→「查看存档」到历史月份页；没存档的月份给「去结算」。
 * 数据都放在 2025 年（固定日期，和跑测试的日子无关）。截图存 e2e-screenshots/（CI artifact）。
 */
import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'
import { createAdmin } from './cli'

const PASSWORD = 'e2e-password-1'
const W = { 'X-Requested-With': 'baoxiao' }

async function signUp(page: Page, phone: string) {
  const link = createAdmin(phone, '测试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: '你好，测试员' })).toBeVisible()
}

async function post(page: Page, url: string, data: object) {
  const r = await page.request.post(url, { headers: W, data })
  expect(r.status(), `${url} ${await r.text()}`).toBe(201)
  return r.json()
}

/** 2025 年：11 月两个过夜行程（一个跨月从 10 月出发）+ 一个当天往返 + 车补，3 月一笔本地费用；11 月生成存档 */
async function seed(page: Page) {
  const nj = await post(page, '/api/trips', { id: randomUUID(), region: '南京江宁', start_date: '2025-11-10', end_date: '2025-11-13' })
  await post(page, '/api/entries', { id: randomUUID(), mode: 'trip', trip_id: nj.id, date: '2025-11-11', amt_transport: '128.50', amt_lodging: '360' })
  const sz = await post(page, '/api/trips', { id: randomUUID(), region: '苏州', start_date: '2025-10-30', end_date: '2025-11-02' })
  await post(page, '/api/entries', { id: randomUUID(), mode: 'trip', trip_id: sz.id, date: '2025-10-30', amt_transport: '300' })
  const cz = await post(page, '/api/trips', { id: randomUUID(), region: '常州', start_date: '2025-11-20', end_date: '2025-11-20' })
  await post(page, '/api/entries', { id: randomUUID(), mode: 'trip', trip_id: cz.id, date: '2025-11-20', amt_entertain: '200' })
  await post(page, '/api/car-trips', {
    id: randomUUID(),
    start_date: '2025-11-24',
    end_date: '2025-11-25',
    origin: '无锡',
    destination: '上海',
    km: '100',
    work_content: '拜访客户',
    toll_amount: '',
  })
  await post(page, '/api/entries', { id: randomUUID(), mode: 'local', client: '无锡测试公司', date: '2025-03-05', amt_office: '88' })
  const h = await page.request.put('/api/me/header', { headers: W, data: { name: '测试员', dept: '测试部', title: '工程师', phone_display: '13800000000' } })
  expect(h.status()).toBe(200)
  await post(page, '/api/settle/2025-11/generate', { id: randomUUID(), remark: '' })
}

test('统计：年度柱状图（390 宽 12 根都看得见）→ 点 11 月 → 月度统计 →「查看存档」到历史', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  const shots = `e2e-screenshots/${info.project.name}`
  await signUp(page, isMobile ? '13800000961' : '13800001061')
  await seed(page)

  // 1. 入口：手机在「结算」页右上角，电脑在侧边栏
  await page.goto('/settle')
  if (isMobile) await page.getByTestId('stats-entry').click()
  else await page.getByRole('complementary', { name: '侧边栏' }).getByRole('link', { name: '统计' }).click()
  await expect(page).toHaveURL(/\/stats\/20\d{2}$/)
  const thisYear = Number(new URL(page.url()).pathname.split('/').pop())
  for (let y = thisYear; y > 2025; y--) await page.getByRole('button', { name: '上一年' }).click()
  await expect(page).toHaveURL(/\/stats\/2025$/)
  await expect(page.getByTestId('year-label')).toHaveText('2025 年')

  // 2. 年度：全年合计 = 11 月 1318.50 + 10 月 300 + 3 月 88；各类、车补公里、出差次数
  await expect(page.getByTestId('year-total')).toHaveText('¥1,706.50')
  await expect(page.getByTestId('year-subsidy')).toContainText('480.00')
  await expect(page.getByTestId('year-car_amount')).toContainText('150.00')
  await expect(page.getByTestId('year-car')).toContainText('100 公里')
  await expect(page.getByTestId('year-trips')).toContainText('出差 3 次')
  await expect(page.getByTestId('legend')).toBeVisible()

  // 3. 12 根柱都在可视区内（横向不出屏、整列可点 ≥ 44px 高）
  const bars = page.getByTestId('bar')
  await expect(bars).toHaveCount(12)
  await page.getByTestId('year-chart').scrollIntoViewIfNeeded()
  const vp = page.viewportSize()!
  if (isMobile) expect(vp.width).toBe(390)
  for (let i = 0; i < 12; i++) {
    const b = (await bars.nth(i).boundingBox())!
    expect(b.x).toBeGreaterThanOrEqual(0)
    expect(b.x + b.width).toBeLessThanOrEqual(vp.width)
    expect(b.y).toBeGreaterThanOrEqual(0)
    expect(b.y + b.height).toBeLessThanOrEqual(vp.height)
    expect(b.height).toBeGreaterThanOrEqual(44)
    expect(b.width).toBeGreaterThan(20)
  }
  await expect(bars.nth(10)).toHaveAccessibleName('11 月合计 ¥1,318.50，看这个月的统计')
  // 手机柱上写两位有效数字（1,318.50 → 1.3千），电脑写整数元（PR #9 Opus 建议 2）
  await expect(bars.nth(10)).toContainText(isMobile ? '1.3千' : '1,319', { useInnerText: true })
  await expect(bars.nth(10)).not.toContainText(isMobile ? '1,319' : '1.3千', { useInnerText: true })
  await expect(bars.nth(0)).toHaveAccessibleName('1 月合计 ¥0.00，看这个月的统计')
  await page.screenshot({ path: `${shots}-stats-year.png`, fullPage: true })

  // 4. 点 11 月 → 月度统计
  await bars.nth(10).click()
  await expect(page).toHaveURL(/\/stats\/2025-11$/)
  await expect(page.getByTestId('month-total')).toHaveText('¥1,318.50')
  await expect(page.getByTestId('month-subsidy')).toContainText('480.00')
  await expect(page.getByTestId('month-transport')).toContainText('128.50')
  await expect(page.getByTestId('month-car_amount')).toContainText('100 公里 × 1.5 元/公里')
  await expect(page.getByTestId('month-trips')).toContainText('3 次')
  await expect(page.getByTestId('archive')).toContainText('第 1 版')
  await page.screenshot({ path: `${shots}-stats-month.png`, fullPage: true })

  // 5. 「查看存档」→ 历史月份页（那里能重新下载）
  await page.getByRole('link', { name: '查看存档' }).click()
  await expect(page).toHaveURL(/\/settle\/history\/2025-11$/)
  await expect(page.getByTestId('version-row')).toHaveCount(1)
  await page.screenshot({ path: `${shots}-stats-archive.png`, fullPage: true })

  // 6. 没存档的月份：「还没有生成存档」+「去结算」
  await page.goto('/stats/2025-03')
  await expect(page.getByTestId('month-total')).toHaveText('¥88.00')
  await expect(page.getByTestId('archive')).toContainText('还没有生成存档')
  await page.getByRole('link', { name: '去结算' }).click()
  await expect(page).toHaveURL(/\/settle\/2025-03$/)
})
