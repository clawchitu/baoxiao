/*
 * 每一笔的「自动计算」开关（PR-P，黄总 12/5）：关掉 = 四个框手填，票只当附件（照样计张数），认不出金额的票不标红、
 * 不让这一笔待补；切回自动要确认，服务端按每张票重算。手机和电脑各跑一遍。
 */
import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'
import { createAdmin } from './cli'

const PASSWORD = 'e2e-password-1'
function pdf(file: string, name: string) {
  return { name, mimeType: 'application/pdf', buffer: readFileSync(new URL(`../../server/tests/fixtures/${file}`, import.meta.url)) }
}
const LODGING = pdf('invoice_synthetic.pdf', '住宿发票.pdf') // 住宿 285.15，11-23
const NO_AMOUNT = pdf('invoice_synth_noamount.pdf', '认不出.pdf')

async function login(page: Page, phone: string) {
  const link = createAdmin(phone, '测试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: '你好，测试员' })).toBeVisible()
}

type Row = { id: string; client: string; amount_mode: string; amt_transport: string; amt_lodging: string; total: string; pending: boolean; pending_reason: string | null; invoice_count: number }
async function entryOf(page: Page, client: string): Promise<Row> {
  const js = (await (await page.request.get('/api/entries?month=2026-11')).json()) as { local_groups: { entries: Row[] }[] }
  return js.local_groups.flatMap((g) => g.entries).find((e) => e.client === client)!
}

test('关掉「自动计算」手填 → 保存 → 结算预览金额对；再切回自动 → 确认 → 按票重算', async ({ page }, info) => {
  await login(page, info.project.name.startsWith('mobile') ? '13800001501' : '13800001601')
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('手填公司')
  await page.getByTestId('pick-pdf').setInputFiles([LODGING, NO_AMOUNT])
  await expect(page.getByTestId('att-row')).toHaveCount(2)
  await expect(page.getByTestId('save-entry')).not.toHaveText('正在识别发票…')
  await expect(page.getByTestId('unpriced-hint')).toBeVisible()
  const toggle = page.getByTestId('auto-calc')
  await expect(toggle).toHaveAttribute('aria-checked', 'true')

  // 关掉：四个框先填上按票加总的数，可以改；每张票的类别、金额不显示，认不出的那张不标红
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByLabel('住宿费', { exact: true })).toHaveValue('285.15')
  await expect(page.getByLabel('交通费', { exact: true })).toHaveValue('')
  await page.getByLabel('交通费', { exact: true }).fill('50')
  await expect(page.getByTestId('att-row')).toHaveCount(0)
  await expect(page.getByTestId('unpriced-hint')).toHaveCount(0)
  await expect(page.getByTestId('save-entry')).toHaveText('保存 · 共 ¥335.15')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-auto-calc-off.png`, fullPage: true })
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const saved = await entryOf(page, '手填公司')
  expect([saved.amount_mode, saved.amt_transport, saved.amt_lodging, saved.total, saved.pending, saved.invoice_count]).toEqual(['manual', '50.00', '285.15', '335.15', false, 2])
  const preview = (await (await page.request.get('/api/settle/2026-11/preview')).json()) as { totals: { expense: string; invoice_count: number } }
  expect(preview.totals).toMatchObject({ expense: '335.15', invoice_count: 2 })

  // 改一笔：开关是关着的；打开要确认，确认后按每张票算（认不出的那张标红、这一笔待补）
  await page.goto(`/entries/${saved.id}`)
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByLabel('交通费', { exact: true })).toHaveValue('50.00')
  await toggle.click()
  await expect(page.getByTestId('auto-calc-text')).toHaveText('切回自动后，四项金额会按每张票重新计算，手填的数会被替换。没有金额的票会标红，这一笔会先算待补。')
  await page.getByTestId('auto-calc-confirm').click()
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByTestId('sum-amt_transport')).toHaveText('0.00')
  await expect(page.getByTestId('sum-amt_lodging')).toHaveText('285.15')
  await expect(page.getByTestId('unpriced-hint')).toContainText('有 1 张发票没有金额')
  await page.getByTestId('save-entry').click()
  await expect(page.getByText('已存为待补：有 1 张发票没填金额，记得补')).toBeVisible()
  const back = await entryOf(page, '手填公司')
  expect([back.amount_mode, back.amt_transport, back.amt_lodging, back.total, back.pending, back.pending_reason]).toEqual(['attachments', '0.00', '285.15', '285.15', true, 'unpriced'])
})

test('票上的金额改动还在路上就关「自动计算」：先等它存好，四个框按存好的数填；存不上就不让关（PR #20 Codex 必须修 1）', async ({ page }, info) => {
  await login(page, info.project.name.startsWith('mobile') ? '13800001502' : '13800001602')
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('在途公司')
  await page.getByTestId('pick-pdf').setInputFiles([LODGING])
  await expect(page.getByTestId('save-entry')).toHaveText('保存 · 共 ¥285.15')
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const saved = await entryOf(page, '在途公司')
  await page.goto(`/entries/${saved.id}`)
  const row = page.getByTestId('att-row')
  const amount = row.getByLabel('金额', { exact: true })
  await expect(amount).toHaveValue('285.15')

  // 存不上（服务端 500）：不让关，提示；那一行还在
  await page.route('**/api/attachments/*', (route) => (route.request().method() === 'PATCH' ? route.fulfill({ status: 500, body: '' }) : route.continue()))
  await amount.fill('300')
  await page.getByTestId('auto-calc').click()
  await expect(page.getByText(/没存上.*存好再关「自动计算」/)).toBeVisible()
  await expect(page.getByTestId('auto-calc')).toHaveAttribute('aria-checked', 'true')
  await expect(row).toHaveCount(1)
  await page.unroute('**/api/attachments/*')

  // 改动在路上（PATCH 慢）时点关：等它存好，四个框是新数
  await page.route('**/api/attachments/*', async (route) => {
    if (route.request().method() === 'PATCH') await new Promise((r) => setTimeout(r, 800))
    await route.continue()
  })
  await amount.fill('310')
  await page.getByTestId('auto-calc').click()
  await expect(page.getByTestId('auto-calc')).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByLabel('住宿费', { exact: true })).toHaveValue('310.00')
  const js = (await (await page.request.get(`/api/entries/${saved.id}`)).json()) as { attachments: { amount: string }[] }
  expect(js.attachments[0].amount).toBe('310.00')
})

/** 把匹配的请求扣住，直到 release()；arrived 在请求到了时完成 */
async function hold(page: Page, pattern: string, method: string) {
  let release!: () => void
  let arrived!: () => void
  const held = new Promise<void>((r) => (release = r))
  const came = new Promise<void>((r) => (arrived = r))
  await page.route(pattern, async (route) => {
    if (route.request().method() !== method) return route.continue()
    arrived()
    await held
    await route.continue()
  })
  return { release, arrived: came }
}

test('点「这是发票」/「改回其他凭证」没存上就关「自动计算」：不让关；补存时整个附件面板锁住；拿不到最新的数也不让关（PR #20 Codex 第 2 轮）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await login(page, isMobile ? '13800001503' : '13800001603')
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('类型公司')
  await page.getByTestId('pick-pdf').setInputFiles([LODGING])
  await expect(page.getByTestId('save-entry')).toHaveText('保存 · 共 ¥285.15')
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const saved = await entryOf(page, '类型公司')
  await page.goto(`/entries/${saved.id}`)
  const row = page.getByTestId('att-row')
  const kindBtn = row.getByRole('button', { name: /点一下改成/ })
  const toggle = page.getByTestId('auto-calc')
  await expect(kindBtn).toHaveText('改回其他凭证')
  const kindOnServer = async () => ((await (await page.request.get(`/api/entries/${saved.id}`)).json()) as { attachments: { kind: string }[] }).attachments[0].kind

  // 改成凭证的 PATCH 500：关不掉，提示；服务端还是发票
  await page.route('**/api/attachments/*', (route) => (route.request().method() === 'PATCH' ? route.fulfill({ status: 500, body: '' }) : route.continue()))
  await kindBtn.click()
  await expect(row).toContainText('没存上，请重试')
  await toggle.click()
  await expect(page.getByText(/没存上.*存好再关「自动计算」/)).toBeVisible()
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  expect(await kindOnServer()).toBe('invoice')
  await page.unroute('**/api/attachments/*')

  // 再关：先补存「改成凭证」；补存在路上时金额、类别、类型、删除、加附件、保存、开关都不能点
  const h = await hold(page, '**/api/attachments/*', 'PATCH')
  await toggle.click()
  await h.arrived
  await expect(row.getByLabel('金额', { exact: true })).toBeDisabled()
  await expect(row.getByLabel('类别')).toBeDisabled()
  await expect(kindBtn).toBeDisabled()
  await expect(row.getByRole('button', { name: /^删除 / })).toBeDisabled()
  await expect(page.getByTestId('pick-pdf')).toBeDisabled()
  await expect(page.getByTestId(isMobile ? 'pick-album' : 'pick-desk')).toBeDisabled()
  await expect(page.getByTestId('save-entry')).toBeDisabled()
  await expect(toggle).toBeDisabled()
  h.release()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  expect(await kindOnServer()).toBe('other')
  await page.unroute('**/api/attachments/*')

  // 切回自动，再关：拿最新那份失败（500）就不关、提示，表单还在
  await toggle.click()
  await page.getByTestId('auto-calc-confirm').click()
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  await page.route(`**/api/entries/${saved.id}`, (route) => (route.request().method() === 'GET' ? route.fulfill({ status: 500, body: '' }) : route.continue()))
  await toggle.click()
  await expect(page.getByText(/没拿到最新的金额.*请再关一次「自动计算」/)).toBeVisible()
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByLabel('客户')).toHaveValue('类型公司')
  await page.unroute(`**/api/entries/${saved.id}`)
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByLabel('住宿费', { exact: true })).toHaveValue('285.15')
})
