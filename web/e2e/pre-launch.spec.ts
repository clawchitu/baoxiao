/*
 * 上线前收尾（PR-E）：
 * - 我的 → 使用说明：各段都在（截图给真机前对照）；
 * - iOS 加到主屏的独立窗口：结果页的下载按钮链到免登录链接 /d/<令牌>，不登录也能下（PR #8 Opus 建议 2）；
 *   普通浏览器仍是带登录的下载地址；
 * - 生成出错后改了备注再点：换新 id，拿到的是新备注的那版（PR #8 Opus 建议 3）；
 * - 历史页「重新生成」的车补标准提示按现在的数据：存档之后才补记车补也提示（PR #8 Opus 建议 4）。
 */
import { randomUUID } from 'node:crypto'
import { expect, request as pwRequest, test, type Page } from '@playwright/test'
import { createAdmin } from './cli'

const PASSWORD = 'e2e-password-1'
const W = { 'X-Requested-With': 'baoxiao' }

function shanghaiToday(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date())
}

async function signUp(page: Page, phone: string) {
  const link = createAdmin(phone, '测试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: '你好，测试员' })).toBeVisible()
}

async function localEntry(page: Page, date: string, amount = '200') {
  const r = await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'local', client: '示例公司', date, amt_entertain: amount } })
  expect(r.status()).toBe(201)
}

function phoneFor(project: string, n: number): string {
  return `138000${project.startsWith('mobile') ? '009' : '010'}${60 + n}`
}

test('我的 → 使用说明：登录、加到主屏、微信下载、记账、补贴、车补口径都在', async ({ page }, info) => {
  await signUp(page, phoneFor(info.project.name, 1))
  await page.goto('/me')
  await page.getByTestId('help-item').click()
  await expect(page).toHaveURL(/\/me\/help$/)
  await expect(page.getByRole('heading', { name: '使用说明' })).toBeVisible()
  await expect(page.getByTestId('help-login')).toContainText('设置密码')
  await expect(page.getByTestId('help-home-screen')).toContainText('添加到主屏幕')
  await expect(page.getByTestId('help-wechat')).toContainText('文件传输助手')
  await expect(page.getByTestId('help-subsidy')).toContainText('过夜天数 × 80 元')
  await expect(page.getByTestId('help-subsidy')).toContainText('回来的那个月')
  await expect(page.getByTestId('help-car')).toContainText('元/公里')
  await expect(page.getByTestId('help-car')).toContainText('过路费、停车费记到交通费')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-help.png`, fullPage: true })
})

test('加到主屏的独立窗口：下载按钮链到免登录链接，不登录也能下', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  if (isMobile) {
    // 模拟 iOS 主屏独立窗口（navigator.standalone）
    await page.addInitScript(() => Object.defineProperty(Navigator.prototype, 'standalone', { get: () => true, configurable: true }))
  }
  await signUp(page, phoneFor(info.project.name, 2))
  const today = shanghaiToday()
  const month = today.slice(0, 7)
  await localEntry(page, today)
  const gen = await page.request.post(`/api/settle/${month}/generate`, { headers: W, data: { id: randomUUID(), remark: '' } })
  expect(gen.status()).toBe(201)
  const s = await gen.json()
  await page.goto(`/settlements/${s.id}`)
  const zip = page.getByTestId('download-zip')
  const xlsx = page.getByTestId('download-xlsx')
  if (!isMobile) {
    await expect(zip).toHaveAttribute('href', `/api/settlements/${s.id}/download?file=zip`)
    return
  }
  await expect(zip).toHaveAttribute('href', /\/d\/[A-Za-z0-9_-]{20,}$/)
  await expect(zip).toHaveAttribute('target', '_blank')
  await expect(xlsx).toHaveAttribute('href', /\/d\/[A-Za-z0-9_-]{20,}$/)
  const zipHref = (await zip.getAttribute('href'))!
  const xlsxHref = (await xlsx.getAttribute('href'))!
  expect(zipHref).not.toBe(xlsxHref)
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-standalone-result.png`, fullPage: true })
  // Safari 那边没有登录：不带 Cookie 也能下到对的文件
  const anon = await pwRequest.newContext()
  const origin = page.url().match(/^https?:\/\/[^/]+/)![0]
  for (const [href, name] of [
    [zipHref, `报销包_${month}.zip`],
    [xlsxHref, `科希家报销单_${month}.xlsx`],
  ]) {
    const r = await anon.get(href.replace(/^https?:\/\/[^/]+/, origin))
    expect(r.status()).toBe(200)
    expect(r.headers()['content-disposition']).toContain(encodeURIComponent(name))
  }
  await anon.dispose()
})

test('生成出错后改了备注再点：换新 id，拿到新备注的那版', async ({ page }, info) => {
  await signUp(page, phoneFor(info.project.name, 3))
  const today = shanghaiToday()
  const month = today.slice(0, 7)
  await localEntry(page, today)
  const ids: string[] = []
  let first = true
  // 第一次：服务端其实生成成功了，但响应丢了
  await page.route(`**/api/settle/${month}/generate`, async (route) => {
    ids.push(JSON.parse(route.request().postData() ?? '{}').id)
    if (first) {
      first = false
      await route.fetch()
      await route.abort('connectionreset')
    } else {
      await route.continue()
    }
  })
  await page.goto(`/settle/${month}`)
  const remark = page.getByLabel('本月备注（可选，填到报销单「备注」栏）')
  await remark.fill('备注甲')
  await page.getByTestId('generate').click()
  await expect(page.getByRole('alert')).toBeVisible()
  await remark.fill('备注乙')
  await page.getByTestId('generate').click()
  await expect(page).toHaveURL(/\/settlements\/[0-9a-f-]{36}$/)
  await expect(page.getByTestId('result-summary')).toContainText('第 2 版')
  expect(ids).toHaveLength(2)
  expect(ids[1]).not.toBe(ids[0])
  const versions = await (await page.request.get(`/api/settle/${month}/versions`)).json()
  expect(versions.versions.map((v: { version: number; remark: string }) => [v.version, v.remark])).toEqual([
    [2, '备注乙'],
    [1, '备注甲'],
  ])
})

test('历史页「重新生成」：存档之后才补记车补，也提示按现在的标准算', async ({ page }, info) => {
  await signUp(page, phoneFor(info.project.name, 4))
  const today = shanghaiToday()
  const month = today.slice(0, 7)
  await localEntry(page, today)
  const gen = await page.request.post(`/api/settle/${month}/generate`, { headers: W, data: { id: randomUUID(), remark: '' } })
  expect(gen.status()).toBe(201)
  expect((await gen.json()).has_docx).toBe(false)
  // 存档之后补记一条车补（车补单要职务、电话）
  const put = await page.request.put('/api/me/header', { headers: W, data: { name: '测试员', dept: '测试部', title: '工程师', phone_display: '13800000000' } })
  expect(put.status()).toBe(200)
  const car = await page.request.post('/api/car-trips', {
    headers: W,
    data: { id: randomUUID(), start_date: today, end_date: today, origin: '示例市', destination: '另一市', km: '100', work_content: '拜访客户', toll_amount: '' },
  })
  expect(car.status()).toBe(201)
  const rate = (await (await page.request.get('/api/settings/car-rate')).json()).rate
  await page.goto('/settle/history')
  const item = page.getByTestId('history-month').first()
  await expect(item.getByTestId('tag-changed')).toBeVisible()
  await item.getByRole('button', { name: '重新生成' }).click()
  await expect(page.getByTestId('regen-rate')).toHaveText(`车补将按现在的 ${rate} 元/公里计算。`)
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-regen-car-hint.png`, fullPage: true })
  await page.getByTestId('regen-confirm').click()
  await expect(page).toHaveURL(/\/settlements\/[0-9a-f-]{36}$/)
  await expect(page.getByTestId('download-docx')).toBeVisible()
})
