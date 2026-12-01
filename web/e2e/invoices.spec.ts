/*
 * 多张发票（PR-M，黄总 12/1 10:57）：一张发票 = 一笔，两张票的金额绝不混在一起，也不静默不填。
 * 发票都是合成的（server/tests/invoice_fixtures.py，虚构数据）。
 */
import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'
import { createAdmin } from './cli'

const PASSWORD = 'e2e-password-1'
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==', 'base64')

function pdf(file: string, name: string) {
  return { name, mimeType: 'application/pdf', buffer: readFileSync(new URL(`../../server/tests/fixtures/${file}`, import.meta.url)) }
}
const LODGING = pdf('invoice_synthetic.pdf', '住宿发票.pdf') // 住宿 285.15，11-23
const TRANSPORT = pdf('invoice_synth_transport.pdf', '客运发票.pdf') // 交通 128.00，11-24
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

type Row = { id: string; client: string; date: string; amt_transport: string; amt_lodging: string; amt_entertain: string; amt_office: string; invoice_count: number }
async function localEntries(page: Page, client: string): Promise<Row[]> {
  const js = (await (await page.request.get('/api/entries?month=2026-11')).json()) as { local_groups: { entries: Row[] }[] }
  return js.local_groups.flatMap((g) => g.entries).filter((e) => e.client === client)
}
const brief = (e: Row) => [e.date, e.amt_transport, e.amt_lodging, e.amt_entertain, e.amt_office, e.invoice_count].join(' ')

test('同一笔先传一张、再传第二张：问「这张是另一笔」，单独记一笔 / 还放在这一笔', async ({ page }, info) => {
  test.skip(!info.project.name.startsWith('mobile'), '手机视口一条就够')
  await login(page, '13800001301')

  // 1. 第一张填进表单；第二张不碰表单，明确问怎么记
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('甲公司')
  await page.getByTestId('pick-pdf').setInputFiles(LODGING)
  await expect(page.getByTestId('invoice-filled')).toContainText('住宿费 ¥285.15')
  await page.getByTestId('pick-pdf').setInputFiles(TRANSPORT)
  await expect(page.getByTestId('invoice-split-ask')).toContainText('这张是另一笔，要单独记一笔吗？')
  await expect(page.getByTestId('invoice-split-summary')).toHaveText('交通 ¥128.00 · 11月24日')
  await expect(page.getByTestId('save-entry')).toBeDisabled()
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await expect(page.getByLabel('交通费')).toHaveValue('')
  await expect(page.locator('#entry-date')).toHaveValue('2026-11-23')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-invoice-second-ask.png`, fullPage: true })

  // 2. 单独记一笔：挪到逐笔确认里，存成新的一笔；当前表单不变
  await page.getByTestId('split-new').click()
  const row = page.getByTestId('batch-row')
  await expect(row).toHaveCount(1)
  await expect(row.getByLabel('金额', { exact: true })).toHaveValue('128.00')
  await row.getByTestId('batch-save').click()
  await expect(page.getByTestId('batch-saved')).toContainText('交通费 ¥128.00')
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-invoice-split-saved.png`, fullPage: true })
  // 上面这一笔还没存：点新那笔的「去看看」先拦下来，留下后表单还在（PR-M Codex 必须修 6）
  await page.getByLabel('摘要（可不填）').fill('住酒店')
  await page.getByTestId('batch-saved').getByRole('link', { name: /去看看/ }).click()
  await expect(page.getByRole('dialog')).toContainText('这一笔还没保存')
  await page.getByRole('button', { name: '留下' }).click()
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await expect(page.getByLabel('摘要（可不填）')).toHaveValue('住酒店')
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  expect((await localEntries(page, '甲公司')).map(brief).sort()).toEqual(['2026-11-23 0.00 285.15 0.00 0.00 1', '2026-11-24 128.00 0.00 0.00 0.00 1'])

  // 2b. 改一笔时再加一张（选了就传到这一笔上）：单独记一笔，新的一笔存好后才从这一笔挪走，不丢、不重复
  const lodging = (await localEntries(page, '甲公司')).find((e) => e.amt_lodging === '285.15')!
  await page.goto(`/entries/${lodging.id}`)
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await page.getByTestId('pick-pdf').setInputFiles(TRANSPORT)
  await expect(page.getByTestId('invoice-split-summary')).toHaveText('交通 ¥128.00 · 11月24日')
  await page.getByTestId('split-new').click()
  await page.getByTestId('batch-row').getByTestId('batch-save').click()
  await expect(page.getByTestId('batch-saved')).toContainText('交通费 ¥128.00')
  await expect.poll(async () => (await localEntries(page, '甲公司')).map(brief).sort()).toEqual([
    '2026-11-23 0.00 285.15 0.00 0.00 1',
    '2026-11-24 128.00 0.00 0.00 0.00 1',
    '2026-11-24 128.00 0.00 0.00 0.00 1',
  ])

  // 2c. 改一笔时「单独记一笔」后又点「放回这一笔」：恢复成「还放在这一笔」，附件一直在这一笔上（PR-M Opus 建议 6）
  await page.goto(`/entries/${lodging.id}`)
  await page.getByTestId('pick-pdf').setInputFiles(TRANSPORT)
  await page.getByTestId('split-new').click()
  await expect(page.getByTestId('batch-row')).toHaveCount(1)
  // 逐笔确认里还有没存的：不能删这一笔（删了页面就没了，没存的票跟着丢，PR-M Codex 第 2 轮必须修 1）
  await expect(page.getByTestId('delete-entry')).toBeDisabled()
  await page.getByTestId('batch-row').getByTestId('batch-drop').click()
  await expect(page.getByTestId('batch-row')).toHaveCount(0)
  await expect(page.getByTestId('invoice-several')).toHaveText('这一笔有 2 张发票，金额请手动核对')
  await expect.poll(async () => (await localEntries(page, '甲公司')).find((e) => e.id === lodging.id)?.invoice_count).toBe(2)

  // 3. 还放在这一笔：附件留下、金额不累加，提示手动核对；第二张没认出金额也明说
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('乙公司')
  await page.getByTestId('pick-pdf').setInputFiles(LODGING)
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await page.getByTestId('pick-pdf').setInputFiles(NO_AMOUNT)
  await expect(page.getByTestId('invoice-split-summary')).toHaveText('没认出金额 · 11月23日')
  await page.getByTestId('split-keep').click()
  await expect(page.getByTestId('invoice-several')).toHaveText('这一笔有 2 张发票，金额请手动核对')
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-invoice-second-keep.png`, fullPage: true })
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  expect((await localEntries(page, '乙公司')).map(brief)).toEqual(['2026-11-23 0.00 285.15 0.00 0.00 2'])

  // 4. 一个 PDF 里有多张票：不填，提示拆开
  await page.goto('/new?mode=local')
  await page.getByTestId('pick-pdf').setInputFiles(MULTI)
  await expect(page.getByTestId('invoice-multi')).toHaveText('这个 PDF 里有多张票，请拆开再传')
  for (const f of ['交通费', '住宿费', '招待费', '办公费']) await expect(page.getByLabel(f)).toHaveValue('')

  // 5. 第二张识别请求失败：照样先问是不是另一笔，并说明没识别出来（不静默、不引导往这一笔加金额）
  await page.goto('/new?mode=local')
  await page.getByTestId('pick-pdf').setInputFiles(LODGING)
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await page.route('**/api/invoices/parse?*', (route) => route.fulfill({ status: 500, body: '' }))
  await page.getByTestId('pick-pdf').setInputFiles({ ...TRANSPORT, name: '坏.pdf' })
  await expect(page.getByTestId('invoice-split-ask')).toBeVisible()
  await expect(page.getByTestId('invoice-split-note')).toContainText('没识别出来')
  await expect(page.getByLabel('交通费')).toHaveValue('')
  await page.unroute('**/api/invoices/parse?*')

  // 6. 传错了删掉、再传另一张：删掉那张的结果和它填的金额去掉并明说，新传的照常填，不问「另一笔」（PR-M Opus 建议 2）
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('戊公司')
  await page.getByTestId('pick-pdf').setInputFiles(LODGING)
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await page.getByRole('button', { name: '删除 住宿发票.pdf' }).click()
  await expect(page.getByTestId('invoice-removed')).toContainText('住宿费 ¥285.15')
  await expect(page.getByLabel('住宿费')).toHaveValue('')
  await page.getByTestId('pick-pdf').setInputFiles(TRANSPORT)
  await expect(page.getByLabel('交通费')).toHaveValue('128.00')
  await expect(page.locator('#entry-date')).toHaveValue('2026-11-24')
  await expect(page.getByTestId('invoice-split-ask')).toHaveCount(0)
  await expect(page.getByTestId('invoice-several')).toHaveCount(0)
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  expect((await localEntries(page, '戊公司')).map(brief)).toEqual(['2026-11-24 128.00 0.00 0.00 0.00 1'])

  // 7. 逐笔确认里还有没存的票时保存上面这一笔：存好后留在这里，列表和文件都还在；离开要先问（PR-M Codex 第 2 轮必须修 1）
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('己公司')
  await page.getByTestId('pick-pdf').setInputFiles(LODGING)
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await page.getByTestId('pick-pdf').setInputFiles(TRANSPORT)
  await page.getByTestId('split-new').click()
  await page.getByTestId('save-entry').click()
  await expect(page.getByTestId('after-save-done')).toBeVisible()
  await expect(page.getByTestId('batch-row')).toHaveCount(1)
  expect((await localEntries(page, '己公司')).map(brief)).toEqual(['2026-11-23 0.00 285.15 0.00 0.00 1'])
  await page.getByTestId('after-save-done').click()
  await expect(page.getByRole('dialog')).toContainText('还有 1 张发票没记')
  await page.getByRole('button', { name: '留下' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByTestId('batch-row').getByTestId('batch-save').click()
  await expect(page.getByTestId('batch-saved')).toHaveCount(1)
  await page.getByTestId('after-save-done').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  expect((await localEntries(page, '己公司')).map(brief).sort()).toEqual(['2026-11-23 0.00 285.15 0.00 0.00 1', '2026-11-24 128.00 0.00 0.00 0.00 1'])

  // 7b. 上面这一笔的附件没传上、点「先不传了」：逐笔确认里没存的照样先问
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('庚公司')
  await page.getByTestId('pick-pdf').setInputFiles(LODGING)
  await expect(page.getByLabel('住宿费')).toHaveValue('285.15')
  await page.getByTestId('pick-pdf').setInputFiles(TRANSPORT)
  await page.getByTestId('split-new').click()
  const failUpload = (route: import('@playwright/test').Route) => route.fulfill({ status: 500, body: '' })
  await page.route('**/api/entries/*/attachments?*', failUpload)
  await page.getByTestId('save-entry').click()
  await page.getByTestId('after-save-skip').click()
  await expect(page.getByRole('dialog')).toContainText('还有 1 张发票没记')
  await page.getByRole('button', { name: '留下' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.unroute('**/api/entries/*/attachments?*', failUpload)
  await page.getByTestId('batch-row').getByTestId('batch-save').click()
  await expect(page.getByTestId('batch-saved')).toHaveCount(1)
  await page.getByTestId('after-save-retry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  expect((await localEntries(page, '庚公司')).map(brief).sort()).toEqual(['2026-11-23 0.00 285.15 0.00 0.00 1', '2026-11-24 128.00 0.00 0.00 0.00 1'])
})

test('一次选多张发票：一张一笔逐笔确认，金额各归各，认不出的明确提示', async ({ page }, info) => {
  test.skip(info.project.name.startsWith('mobile'), '电脑视口一条就够（手机走同一套逻辑）')
  await login(page, '13800001302')
  // 认不出的那张：识别结果连日期也没有（日期不能拿表单里的顶上）
  await page.route('**/api/invoices/parse?*', async (route) => {
    if (!new URL(route.request().url()).searchParams.get('name')?.startsWith('认不出')) return route.continue()
    const none = { invoice_no: null, date: null, amount: null, item: null, category: null, check: 'none', mismatch: [], multi: false, reason: null, duplicate: null }
    await route.fulfill({ json: none })
  })
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('丙公司')
  // 三张发票 + 一张图片：图片照旧挂在当前这一笔
  await page.getByTestId('pick-desk').setInputFiles([LODGING, TRANSPORT, NO_AMOUNT, { name: 'IMG_1.png', mimeType: 'image/png', buffer: PNG }])
  const rows = page.getByTestId('batch-row')
  await expect(rows).toHaveCount(3)
  await expect(page.getByText('正在识别…')).toHaveCount(0)
  await expect(rows.nth(0).getByLabel('金额', { exact: true })).toHaveValue('285.15')
  await expect(rows.nth(0).getByLabel('类别')).toHaveValue('amt_lodging')
  await expect(rows.nth(1).getByLabel('金额', { exact: true })).toHaveValue('128.00')
  await expect(rows.nth(1).getByLabel('类别')).toHaveValue('amt_transport')
  await expect(rows.nth(1).getByLabel('日期')).toHaveValue('2026-11-24')
  await expect(rows.nth(2).getByTestId('batch-no-amount')).toHaveText('没认出金额，请填写')
  await expect(rows.nth(2).getByLabel('金额', { exact: true })).toHaveValue('')
  await expect(rows.nth(2).getByTestId('batch-no-date')).toHaveText('没认出日期，请选日期')
  await expect(rows.nth(2).getByLabel('日期')).toHaveValue('')
  await expect(page.getByTestId('thumb-pending')).toHaveCount(1)
  for (const f of ['交通费', '住宿费', '招待费', '办公费']) await expect(page.getByLabel(f)).toHaveValue('')
  await expect(page.getByTestId('batch-save-all')).toHaveText('全部保存（2 笔）')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-invoice-batch.png`, fullPage: true })

  // 还有没确认的：离开前提醒
  await page.getByRole('link', { name: /返回/ }).first().click()
  await expect(page.getByRole('dialog')).toContainText('还有 3 张发票没记')
  await page.getByRole('button', { name: '留下' }).click()
  await expect(page.getByTestId('invoice-batch')).toBeVisible()

  // 全部保存只存认全的两张；认不出的那张填了再单独存
  await page.getByTestId('batch-save-all').click()
  await expect(page.getByTestId('batch-saved')).toHaveCount(2)
  const last = page.getByTestId('batch-row')
  await expect(last).toHaveCount(1)
  await last.getByTestId('batch-save').click()
  await expect(last.getByRole('alert').last()).toHaveText('请填金额')
  await last.getByLabel('金额', { exact: true }).fill('50')
  await last.getByTestId('batch-save').click()
  await expect(last.getByRole('alert').last()).toHaveText('请选日期')
  await last.getByLabel('日期').fill('2026-11-25')
  // 记账存上了、发票没传上：明说已经记上；这时点「不要」要把那笔删掉，不留没发票的账
  await page.route('**/api/entries/*/attachments?*', (route) => route.fulfill({ status: 500, body: '' }))
  await last.getByTestId('batch-save').click()
  await expect(last.getByTestId('batch-created')).toBeVisible()
  await page.unroute('**/api/entries/*/attachments?*')
  expect(await localEntries(page, '丙公司')).toHaveLength(3)
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-invoice-batch-saved.png`, fullPage: true })
  await last.getByTestId('batch-drop').click()
  await expect(page.getByTestId('batch-row')).toHaveCount(0)
  expect((await localEntries(page, '丙公司')).map(brief).sort()).toEqual(['2026-11-23 0.00 285.15 0.00 0.00 1', '2026-11-24 128.00 0.00 0.00 0.00 1'])
})

test('逐笔确认：存的结果不知道时「不要」按 id 删掉、重试不重复；全部存完上面这一笔是空的就「完成」，不多记一笔', async ({ page }, info) => {
  test.skip(info.project.name.startsWith('mobile'), '电脑视口一条就够')
  await login(page, '13800001303')
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('丁公司')
  // 同一张住宿发票选了两次（下载目录里的「(1)」）：第二张标重复，不进「全部保存」（PR-M Opus 建议 3）
  await page.getByTestId('pick-desk').setInputFiles([LODGING, TRANSPORT, { ...LODGING, name: '住宿发票(1).pdf' }])
  const rows = page.getByTestId('batch-row')
  await expect(rows).toHaveCount(3)
  await expect(page.getByText('正在识别…')).toHaveCount(0)
  await expect(rows.nth(2).getByTestId('batch-dup')).toContainText('和列表里第 1 张号码相同')
  await expect(rows.nth(0).getByTestId('batch-dup')).toHaveCount(0)
  await expect(page.getByTestId('batch-save-all')).toHaveText('全部保存（2 笔）')
  await rows.nth(2).getByTestId('batch-drop').click()
  await expect(rows).toHaveCount(2)
  // 建记账的请求服务端存上了、响应丢了（PR-M Codex 必须修 4）
  const lose = async (route: import('@playwright/test').Route) => {
    if (route.request().method() !== 'POST') return route.continue()
    await route.fetch()
    await route.abort()
  }
  await page.route('**/api/entries', lose)
  await rows.nth(0).getByTestId('batch-save').click()
  await expect(rows.nth(0).getByRole('alert').last()).toContainText('重试')
  await page.unroute('**/api/entries', lose)
  expect(await localEntries(page, '丁公司')).toHaveLength(1)
  // 「不要」：按客户端 id 删掉那笔。删除的响应也丢了：服务端已经删掉、记了取消标记，这一行还在；
  // 再点「保存这一笔」服务端回「已取消」，这一行按已去掉处理，不会建回来（PR-M Codex 第 3 轮必须修）
  const loseDelete = async (route: import('@playwright/test').Route) => {
    if (route.request().method() !== 'DELETE') return route.continue()
    await route.fetch()
    await route.abort()
  }
  await page.route('**/api/entries/*', loseDelete)
  await rows.nth(0).getByTestId('batch-drop').click()
  await expect(rows.nth(0).getByRole('alert').last()).toContainText('没删掉')
  await page.unroute('**/api/entries/*', loseDelete)
  await expect.poll(async () => (await localEntries(page, '丁公司')).length).toBe(0)
  await rows.nth(0).getByTestId('batch-save').click()
  await expect(rows).toHaveCount(1)
  await expect.poll(async () => (await localEntries(page, '丁公司')).length).toBe(0)
  // 重试：同一个 id，不会记成两笔
  await page.route('**/api/entries', lose)
  await rows.nth(0).getByTestId('batch-save').click()
  await expect(rows.nth(0).getByRole('alert').last()).toContainText('重试')
  await page.unroute('**/api/entries', lose)
  await rows.nth(0).getByTestId('batch-save').click()
  await expect(page.getByTestId('batch-saved')).toHaveCount(1)
  expect((await localEntries(page, '丁公司')).map(brief)).toEqual(['2026-11-24 128.00 0.00 0.00 0.00 1'])
  // 上面这一笔没金额、没附件：不给「先存为待补」，给「完成」，不多记一笔（PR-M Codex 必须修 5）
  await expect(page.getByTestId('save-entry')).toHaveCount(0)
  await expect(page.getByTestId('main-empty-hint')).toBeVisible()
  // 金额填了不合法的数：不算空，马上提示错误，不给「完成」；离开要先问（PR-M Codex 第 2 轮必须修 3）
  await page.getByLabel('交通费').fill('12.345')
  await expect(page.getByText('交通费最多两位小数')).toBeVisible()
  await expect(page.getByTestId('batch-done')).toHaveCount(0)
  await expect(page.getByTestId('save-entry')).toBeVisible()
  await page.getByRole('link', { name: /返回/ }).first().click()
  await expect(page.getByRole('dialog')).toContainText('这一笔还没保存')
  await page.getByRole('button', { name: '留下' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByLabel('交通费')).toHaveValue('12.345')
  await page.getByLabel('交通费').fill('')
  await page.getByTestId('batch-done').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  expect(await localEntries(page, '丁公司')).toHaveLength(1)
})
