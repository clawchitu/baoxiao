/*
 * 一行（一笔）挂多张发票、金额按发票汇总（PR-N，黄总 12/1 15:06 / 15:18）：
 * 一次多选的发票全部进同一笔；每张发票自己的类别和金额，四个框 = 各类之和；认不出金额的标红、这一笔算待补。
 * 真票已脱敏（server/tests/fixtures/invoice_real_*.pdf）；其余是合成的（server/tests/invoice_fixtures.py，虚构数据）。
 */
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'
import { createAdmin } from './cli'
import { addVoucher, fillRow, PNG } from './helpers'

const PASSWORD = 'e2e-password-1'

function pdf(file: string, name: string) {
  return { name, mimeType: 'application/pdf', buffer: readFileSync(new URL(`../../server/tests/fixtures/${file}`, import.meta.url)) }
}
const AIRLINE = pdf('invoice_real_airline.pdf', '机票行程单.pdf') // 交通 780.00，11-04
const CTRIP = pdf('invoice_real_ctrip.pdf', '携程机票.pdf') // 代订机票，交通 777.00，11-18
const REAL_LODGING = pdf('invoice_real_lodging.pdf', '酒店.pdf') // 住宿 285.15，11-23
const LODGING = pdf('invoice_synthetic.pdf', '住宿发票.pdf') // 住宿 285.15，11-23
const NO_AMOUNT = pdf('invoice_synth_noamount.pdf', '认不出.pdf') // 只有小写、没大写没二维码：不填
const MULTI = pdf('invoice_synth_multi.pdf', '两张合一.pdf')

async function login(page: Page, phone: string) {
  const link = createAdmin(phone, '测试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: '你好，测试员' })).toBeVisible()
}

type Row = {
  id: string
  client: string
  date: string
  amt_transport: string
  amt_lodging: string
  amt_entertain: string
  amt_office: string
  total: string
  pending: boolean
  invoice_count: number
}
async function localEntries(page: Page, client: string): Promise<Row[]> {
  const js = (await (await page.request.get('/api/entries?month=2026-11')).json()) as { local_groups: { entries: Row[] }[] }
  return js.local_groups.flatMap((g) => g.entries).filter((e) => e.client === client)
}
const brief = (e: Row) => [e.amt_transport, e.amt_lodging, e.amt_entertain, e.amt_office, e.total, e.invoice_count].join(' ')
const ACCEPT = '1557.00 285.15 0.00 0.00 1842.15 3'

async function expectSums(page: Page, transport: string, lodging: string, total: string) {
  await expect(page.getByTestId('sum-amt_transport')).toHaveText(transport)
  await expect(page.getByTestId('sum-amt_lodging')).toHaveText(lodging)
  await expect(page.getByTestId('sum-total')).toHaveText(total)
}

const phone = (project: string, n: number) => `${project.startsWith('mobile') ? '138000013' : '138000014'}${String(n).padStart(2, '0')}`

test('验收：一次多选 2 张机票 + 1 张住宿进同一笔 → 交通 1557.00、住宿 285.15、合计 1842.15；改类别两列跟着变；结算单据 3 张', async ({ page }, info) => {
  await login(page, phone(info.project.name, 1))
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('验收公司')
  await page.getByTestId('pick-pdf').setInputFiles([AIRLINE, CTRIP, REAL_LODGING])
  const rows = page.getByTestId('att-row')
  await expect(rows).toHaveCount(3)
  await expect(page.getByTestId('save-entry')).not.toHaveText('正在识别发票…')
  await expect(rows.nth(0).getByLabel('金额', { exact: true })).toHaveValue('780.00')
  await expect(rows.nth(0).getByLabel('类别')).toHaveValue('amt_transport')
  await expect(rows.nth(1).getByLabel('金额', { exact: true })).toHaveValue('777.00')
  await expect(rows.nth(2).getByLabel('类别')).toHaveValue('amt_lodging')
  await expectSums(page, '1557.00', '285.15', '¥1,842.15')
  // 没有「单独记一笔」、没有逐笔确认
  await expect(page.getByText('单独记一笔')).toHaveCount(0)
  await expect(page.getByTestId('invoice-batch')).toHaveCount(0)
  // 日期取第一张发票的
  await expect(page.locator('#entry-date')).toHaveValue('2026-11-04')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-invoices-one-entry.png`, fullPage: true })
  await expect(page.getByTestId('save-entry')).toHaveText('保存 · 共 ¥1,842.15')
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const [saved] = await localEntries(page, '验收公司')
  expect(brief(saved)).toBe(ACCEPT)
  expect(saved.pending).toBe(false)

  // 结算预览：单据张数 = 3
  const preview = (await (await page.request.get('/api/settle/2026-11/preview')).json()) as { totals: { invoice_count: number; expense: string } }
  expect(preview.totals).toMatchObject({ invoice_count: 3, expense: '1842.15' })

  // 改一笔：住宿那张改成办公费 → 住宿列清零、办公列 285.15，合计不变（服务端重算）
  await page.goto(`/entries/${saved.id}`)
  await expect(rows).toHaveCount(3)
  await rows.filter({ hasText: '酒店' }).getByLabel('类别').selectOption({ label: '办公费' })
  await expect(page.getByTestId('sum-amt_office')).toHaveText('285.15')
  await expectSums(page, '1557.00', '0.00', '¥1,842.15')
  await expect.poll(async () => brief((await localEntries(page, '验收公司'))[0])).toBe('1557.00 0.00 0.00 285.15 1842.15 3')
  // 改一张的金额（回车存这一张）：交通列跟着变
  await fillRow(rows.filter({ hasText: '携程' }), '交通费', '700')
  await expect.poll(async () => brief((await localEntries(page, '验收公司'))[0])).toBe('1480.00 0.00 0.00 285.15 1765.15 3')
  await expect(page.getByTestId('sum-amt_transport')).toHaveText('1480.00')
})

test('分几次传结果相同：先存一张，改一笔时再加两张', async ({ page }, info) => {
  await login(page, phone(info.project.name, 2))
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('分次公司')
  await page.getByTestId('pick-pdf').setInputFiles(AIRLINE)
  await expectSums(page, '780.00', '0.00', '¥780.00')
  await page.getByTestId('pick-pdf').setInputFiles(CTRIP)
  await expectSums(page, '1557.00', '0.00', '¥1,557.00')
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const [first] = await localEntries(page, '分次公司')
  // 改一笔时选了就识别、就传（识别出的金额随上传一起交）
  await page.goto(`/entries/${first.id}`)
  await page.getByTestId('pick-pdf').setInputFiles(REAL_LODGING)
  await expect(page.getByTestId('thumb-pending')).toHaveCount(0)
  await expectSums(page, '1557.00', '285.15', '¥1,842.15')
  await expect.poll(async () => brief((await localEntries(page, '分次公司'))[0])).toBe(ACCEPT)
  // 同一张再选一次：这一笔里已经有了，不再加
  await page.getByTestId('pick-pdf').setInputFiles({ ...REAL_LODGING, name: '酒店(1).pdf' })
  await expect(page.getByTestId('invoice-dup-same')).toContainText('酒店(1).pdf和这一笔里已有的一张是同一张发票，没再加')
  await expect(page.getByTestId('att-row')).toHaveCount(3)
  expect(brief((await localEntries(page, '分次公司'))[0])).toBe(ACCEPT)
})

test('认不出金额的发票标红、这一笔存成待补；补上金额后不再待补；凭证不填金额不计入、不标红', async ({ page }, info) => {
  await login(page, phone(info.project.name, 3))
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('待补公司')
  await page.getByTestId('pick-pdf').setInputFiles([LODGING, NO_AMOUNT])
  const rows = page.getByTestId('att-row')
  await expect(rows).toHaveCount(2)
  const red = rows.filter({ hasText: '认不出' })
  await expect(red.getByTestId('att-no-amount')).toBeVisible()
  await expect(red).toHaveAttribute('data-missing', 'true')
  await expect(page.getByTestId('unpriced-hint')).toContainText('有 1 张发票没有金额')
  // 一张照片当凭证、不填金额：不标红、不计入
  await page.getByTestId('pick-desk').setInputFiles({ name: '付款截图.png', mimeType: 'image/png', buffer: PNG })
  await expect(rows).toHaveCount(3)
  await expect(rows.nth(2).getByTestId('att-no-amount')).toHaveCount(0)
  await expectSums(page, '0.00', '285.15', '¥285.15')
  await expect(page.getByTestId('save-entry')).toHaveText('先存为待补')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-invoice-no-amount.png`, fullPage: true })
  await page.getByTestId('save-entry').click()
  await expect(page.getByText('已存为待补：有 1 张发票没填金额，记得补')).toBeVisible()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const [e] = await localEntries(page, '待补公司')
  expect([e.pending, e.total, e.invoice_count]).toEqual([true, '285.15', 2])

  // 结算前提示（沿用待补）
  await page.goto('/settle/2026-11')
  await expect(page.getByTestId('pending-note')).toContainText('待补公司')

  // 点进去补金额：不再标红、不再待补
  await page.getByTestId('pending-note').getByRole('link', { name: /待补公司/ }).click()
  await expect(page.getByRole('heading', { name: '改一笔' })).toBeVisible()
  await fillRow(rows.filter({ hasText: '认不出' }), '交通费', '50')
  await expect(page.getByTestId('att-no-amount')).toHaveCount(0)
  await expectSums(page, '50.00', '285.15', '¥335.15')
  await expect.poll(async () => (await localEntries(page, '待补公司'))[0].pending).toBe(false)
  // 凭证填了金额也计入
  await addVoucher(page, '招待费', '20', { saved: true })
  await expect(page.getByTestId('sum-total')).toHaveText('¥355.15')
  await expect.poll(async () => (await localEntries(page, '待补公司'))[0].total).toBe('355.15')
})

test('一个 PDF 里多张票、识别失败：明说、标红，能自己填；去掉一张合计跟着变', async ({ page }, info) => {
  test.skip(info.project.name.startsWith('mobile'), '电脑视口一条就够')
  await login(page, phone(info.project.name, 4))
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('杂项公司')
  await page.getByTestId('pick-desk').setInputFiles(MULTI)
  await expect(page.getByTestId('invoice-multi')).toHaveText('这个 PDF 里有多张票，请拆开再传')
  await expect(page.getByTestId('att-no-amount')).toBeVisible()
  await page.getByRole('button', { name: '删除 两张合一.pdf' }).click()
  await expect(page.getByTestId('att-row')).toHaveCount(0)

  await page.route('**/api/invoices/parse?*', (route) => route.fulfill({ status: 500, body: '' }))
  await page.getByTestId('pick-desk').setInputFiles({ ...LODGING, name: '坏.pdf' })
  await expect(page.getByTestId('invoice-failed')).toContainText('没识别出来')
  await page.unroute('**/api/invoices/parse?*')
  const row = page.getByTestId('att-row')
  await expect(row.getByTestId('att-no-amount')).toBeVisible()
  await fillRow(row, '住宿费', '285.15')
  await page.getByTestId('pick-desk').setInputFiles(AIRLINE)
  await expectSums(page, '780.00', '285.15', '¥1,065.15')
  await page.getByRole('button', { name: '删除 机票行程单.pdf' }).click()
  await expectSums(page, '0.00', '285.15', '¥285.15')
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  expect(brief((await localEntries(page, '杂项公司'))[0])).toBe('0.00 285.15 0.00 0.00 285.15 1')
})

test('金额填错（12.345）拦住保存；已传那张的改动存不上就停在页面；行程页合计不算待补那笔、另提示', async ({ page }, info) => {
  test.skip(info.project.name.startsWith('mobile'), '电脑视口一条就够')
  await login(page, phone(info.project.name, 5))
  const W = { 'X-Requested-With': 'baoxiao' }
  const trip = (await (
    await page.request.post('/api/trips', { headers: W, data: { id: randomUUID(), region: '核对地', start_date: '2026-11-02', end_date: '2026-11-03' } })
  ).json()) as { id: string }

  // 1. 待传的凭证金额填错：不能当成没填悄悄存掉
  await page.goto(`/new?mode=trip&trip=${trip.id}&date=2026-11-02`)
  const row = await addVoucher(page, '交通费', '12.345')
  await expect(row).toContainText('金额最多两位小数')
  await page.getByTestId('save-entry').click()
  await expect(page.getByText('有附件的金额填得不对（最多两位小数），改好再保存')).toBeVisible()
  await expect(page.getByRole('heading', { name: '记一笔' })).toBeVisible()
  await fillRow(row, '交通费', '12.34')
  await page.getByTestId('save-entry').click()
  await expect(page).toHaveURL(new RegExp(`/trips/${trip.id}$`))

  // 2. 改一笔：已传那张填错拦住；改动存不上（PATCH 失败）提示、留在页面，好了再点保存才存上
  await page.getByRole('link', { name: /改这笔/ }).first().click()
  await expect(page.getByRole('heading', { name: '改一笔' })).toBeVisible()
  const saved = page.getByTestId('att-row')
  await fillRow(saved, '交通费', '5.678')
  await page.getByTestId('save-entry').click()
  await expect(page.getByText('有附件的金额填得不对（最多两位小数），改好再保存')).toBeVisible()
  await page.route('**/api/attachments/*', (route) => (route.request().method() === 'PATCH' ? route.fulfill({ status: 500, body: '' }) : route.continue()))
  await saved.getByLabel('金额', { exact: true }).fill('20')
  await page.getByTestId('save-entry').click()
  await expect(page.getByText(/有 1 张的类别或金额没存上/)).toBeVisible()
  await expect(page.getByRole('heading', { name: '改一笔' })).toBeVisible()
  await page.unroute('**/api/attachments/*')
  await page.getByTestId('save-entry').click()
  await expect(page).toHaveURL(new RegExp(`/trips/${trip.id}$`))

  // 3. 再记一笔：一张凭证 50 + 一张认不出金额的发票 → 待补；行程页合计只算 20，另提示 1 笔待补
  await page.goto(`/new?mode=trip&trip=${trip.id}&date=2026-11-03`)
  await addVoucher(page, '住宿费', '50')
  await page.getByTestId('pick-desk').setInputFiles(NO_AMOUNT)
  await expect(page.getByTestId('att-no-amount')).toBeVisible()
  await page.getByTestId('save-entry').click()
  await expect(page).toHaveURL(new RegExp(`/trips/${trip.id}$`))
  await expect(page.getByTestId('pending-count').first()).toHaveText('另有 1 笔待补（不算进合计）')
  const t = (await (await page.request.get(`/api/trips/${trip.id}`)).json()) as { totals: { expense: string; pending_count: number; invoice_count: number } }
  expect([t.totals.expense, t.totals.pending_count, t.totals.invoice_count]).toEqual(['20.00', 1, 0])
})

test('保存被拒（422）明说：一次超过 50 张显示在附件下面；某一列加起来太大显示在金额下面（Opus 第 3 轮建议 1）', async ({ page }, info) => {
  test.skip(info.project.name.startsWith('mobile'), '电脑视口一条就够')
  await login(page, phone(info.project.name, 6))
  await page.goto('/new?mode=local&date=2026-11-20')
  await page.getByLabel('客户').fill('超量公司')
  const files = Array.from({ length: 51 }, (_, i) => ({ name: `p${i}.png`, mimeType: 'image/png', buffer: Buffer.concat([PNG, Buffer.from(String(i))]) }))
  await page.getByTestId('pick-desk').setInputFiles(files)
  await expect(page.getByTestId('att-row')).toHaveCount(51)
  await page.getByTestId('save-entry').click()
  await expect(page.getByText('一次最多 50 张')).toBeVisible()
  await expect(page.getByRole('heading', { name: '记一笔' })).toBeVisible()
  // 去掉一张，再让两张凭证的交通费加起来超过上限
  await page.getByRole('button', { name: '删除 p50.png' }).click()
  await expect(page.getByTestId('att-row')).toHaveCount(50)
  await fillRow(page.getByTestId('att-row').nth(0), '交通费', '99999999')
  await fillRow(page.getByTestId('att-row').nth(1), '交通费', '99999999')
  await page.getByTestId('save-entry').click()
  await expect(page.getByText('这一笔的交通费加起来太大了')).toBeVisible()
  // 两次都被拒、整个事务没做：这一笔没建出来，附件也没登记；表单还在，能接着改
  expect(await localEntries(page, '超量公司')).toEqual([])
  await expect(page.getByTestId('att-row').nth(1).getByLabel('金额', { exact: true })).toBeEnabled()
})

test('改一笔时选了文件、登记请求还在路上：这一行不能改金额类别、不能切换、不能删；登记回来后照常（Codex 第 3 轮）', async ({ page }, info) => {
  test.skip(info.project.name.startsWith('mobile'), '电脑视口一条就够')
  await login(page, phone(info.project.name, 7))
  const W = { 'X-Requested-With': 'baoxiao' }
  const r = await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'local', client: '登记中公司', date: '2026-11-20', amount_mode: 'attachments' } })
  const { id } = (await r.json()) as { id: string }
  let release!: () => void
  const held = new Promise<void>((res) => (release = res))
  await page.route('**/planned-attachments', async (route) => {
    await held
    await route.continue()
  })
  await page.goto(`/entries/${id}`)
  await expect(page.getByRole('heading', { name: '改一笔' })).toBeVisible()
  await page.getByTestId('pick-desk').setInputFiles({ name: '凭证.png', mimeType: 'image/png', buffer: PNG })
  const row = page.getByTestId('att-row')
  await expect(row).toHaveCount(1)
  await expect(row.getByLabel('金额', { exact: true })).toBeDisabled()
  await expect(row.getByLabel('类别')).toBeDisabled()
  await expect(row.getByRole('button', { name: /点一下改成发票/ })).toBeDisabled()
  await expect(row.getByRole('button', { name: /^删除/ })).toHaveCount(0)
  release()
  await expect(page.getByTestId('thumb-pending')).toHaveCount(0) // 传上了
  await fillRow(row, '招待费', '20')
  await expect(page.getByTestId('sum-total')).toHaveText('¥20.00')
  await expect.poll(async () => (await localEntries(page, '登记中公司'))[0]?.total).toBe('20.00')
  await expect(row.getByRole('button', { name: /^删除/ })).toHaveCount(1)
})
