/*
 * 弱网下的重试（PR #6 第 1 轮两路评审的复现，留作回归测试）：服务端其实存上了、手机没收到响应（route.fetch() 后 abort）。
 * 1. 附件没传上后：把缩略图从发票切成凭证、改了金额，再点「重试上传」→ 库里是凭证、金额是改后的。
 * 2. 同样情况点「先不传了」要确认：没传上的那张从这一笔里去掉（服务端其实存上的也删），改过的摘要存上（PR-N Codex 第 1 轮必须修 1）。
 * 3. 去掉那张「没传上」的缩略图 → 服务端那张也删掉（不再计入单据张数）。
 * 4. 新建行程的响应丢了，再点一次保存 → 只有一个行程。
 */
import { expect, test, type Page } from '@playwright/test'
import { createAdmin } from './cli'
import { addVoucher, fillRow } from './helpers'

const PASSWORD = 'e2e-password-1'
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==', 'base64')
/**
 * 「服务端存上了、手机没收到响应」：把同一个请求（同一个附件 id）由测试自己发到服务端，再让浏览器那次失败。
 * 不用 route.fetch()：WebKit 拦截 XHR 时拿不到 Blob 请求体，转发过去是空的。
 */
async function deliverThenDrop(page: Page, url: string, body: Buffer) {
  const r = await page.request.post(url, { data: body, headers: { 'X-Requested-With': 'baoxiao', 'Content-Type': 'image/png' } })
  expect(r.status()).toBe(201)
}

async function signUp(page: Page, project: string, n: number) {
  const phone = `${project.startsWith('mobile') ? '138000007' : '138000008'}${String(n).padStart(2, '0')}`
  const link = createAdmin(phone, '重试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: /你好/ })).toBeVisible()
}

/** 本地记一笔、带一张发票，第一次上传「存上了但响应丢了」；返回这笔的 id */
async function saveWithLostUpload(page: Page, isMobile: boolean): Promise<string> {
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('探针公司')
  const file = { name: 'fp.png', mimeType: 'image/png', buffer: PNG }
  if (isMobile) await page.getByTestId('pick-album').setInputFiles(file)
  else await page.getByTestId('pick-desk').setInputFiles(file)
  // 图片默认算其他凭证；拍的是纸质发票，点「这是发票」；金额记在这张上（PR-N）
  await page.getByTestId('thumb-pending').getByRole('button', { name: /凭证，点一下改成发票/ }).click()
  await fillRow(page.getByTestId('att-row'), '办公费', '12.30')
  let failOnce = true
  let entryId = ''
  await page.route('**/api/entries/*/attachments?*', async (route) => {
    entryId = new URL(route.request().url()).pathname.split('/')[3]
    if (failOnce) {
      failOnce = false
      await deliverThenDrop(page, route.request().url(), file.buffer)
      return route.abort('internetdisconnected')
    }
    return route.continue()
  })
  await page.getByTestId('save-entry').click()
  await expect(page.getByTestId('upload-failed')).toContainText('1 张没传上')
  expect(entryId).not.toBe('')
  return entryId
}

async function entry(page: Page, id: string) {
  return (await (await page.request.get(`/api/entries/${id}`)).json()) as { amt_office: string; invoice_count: number; attachments: { kind: string }[] }
}

test('没传上后切成凭证、改金额，再点重试：库里是凭证、金额是改后的', async ({ page }, info) => {
  await signUp(page, info.project.name, 1)
  const id = await saveWithLostUpload(page, info.project.name.startsWith('mobile'))
  await page.getByTestId('thumb-pending').getByRole('button', { name: /发票，点一下改成凭证/ }).click()
  await fillRow(page.getByTestId('att-row'), '办公费', '99')
  await page.getByRole('button', { name: '重试上传' }).click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const e = await entry(page, id)
  expect(e.attachments.map((a) => a.kind)).toEqual(['other'])
  expect(e.amt_office).toBe('99.00')
  expect(e.invoice_count).toBe(0)
})

test('没传上后点「先不传了」要确认：那张从这一笔里去掉（服务端其实存上的也删），改过的摘要存上，不再算「附件没传完」', async ({ page }, info) => {
  await signUp(page, info.project.name, 2)
  const id = await saveWithLostUpload(page, info.project.name.startsWith('mobile'))
  await page.getByLabel('摘要（可不填）').fill('改过的摘要')
  await page.getByRole('button', { name: '先不传了' }).click()
  await expect(page.getByTestId('abandon-text')).toContainText('金额也不算了（其中 1 张是发票或带金额的凭证）')
  await page.getByTestId('abandon-confirm').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const e = (await (await page.request.get(`/api/entries/${id}`)).json()) as { description: string; amt_office: string; uploading_count: number; invoice_count: number; attachments: unknown[] }
  expect([e.description, e.amt_office, e.uploading_count, e.invoice_count, e.attachments.length]).toEqual(['改过的摘要', '0.00', 0, 0, 0])
})

test('附件没传完就离开：保存时登记过的那张还在，这一笔是待补「附件没传完」，不按传上的一部分结算；点进去能确认不传了', async ({ page }, info) => {
  await signUp(page, info.project.name, 7)
  await page.goto('/new?mode=local&date=2026-11-20')
  await page.getByLabel('客户').fill('半截公司')
  const files = ['a.png', 'b.png'].map((name) => ({ name, mimeType: 'image/png', buffer: Buffer.concat([PNG, Buffer.from(name)]) }))
  await page.getByTestId(info.project.name.startsWith('mobile') ? 'pick-album' : 'pick-desk').setInputFiles(files)
  const rows = page.getByTestId('att-row')
  await fillRow(rows.nth(0), '办公费', '100')
  await fillRow(rows.nth(1), '办公费', '200')
  let n = 0
  await page.route('**/api/entries/*/attachments?*', (route) => (++n === 2 ? route.abort('internetdisconnected') : route.continue()))
  await page.getByTestId('save-entry').click()
  await expect(page.getByTestId('upload-failed')).toContainText('1 张没传上')
  // 另一个标签页这时去结算：这一笔是待补（附件没传完），不按 100 算
  const p = (await (await page.request.get('/api/settle/2026-11/preview')).json()) as { pending_entries: { client: string; reason: string }[]; rows: unknown[] }
  expect(p.pending_entries.map((x) => [x.client, x.reason])).toEqual([['半截公司', 'uploading']])
  expect(p.rows).toEqual([])
  // 直接离开（关页面也一样）：服务端还记着 1 张没传完
  page.on('dialog', (d) => void d.accept()) // 「离开此页？」点离开
  await page.goto('/ledger')
  const id = await (async () => {
    const js = (await (await page.request.get('/api/summary')).json()) as { recent: { id: string; client: string; uploading_count: number; pending_reason: string }[] }
    const e = js.recent.find((x) => x.client === '半截公司')!
    expect([e.uploading_count, e.pending_reason]).toEqual([1, 'uploading'])
    return e.id
  })()
  await page.goto(`/entries/${id}`)
  await expect(page.getByTestId('uploads-stale')).toContainText('有 1 张附件没传完')
  await expect(page.getByTestId('thumb-unfinished')).toHaveCount(1)
  await page.getByTestId('uploads-stale-clear').click()
  await expect(page.getByTestId('uploads-stale')).toHaveCount(0)
  const e = (await (await page.request.get(`/api/entries/${id}`)).json()) as { uploading_count: number; pending: boolean; total: string }
  expect([e.uploading_count, e.pending, e.total]).toEqual([0, false, '100.00'])
})

test('去掉「没传上」的那张：服务端其实存上的那张也删掉', async ({ page }, info) => {
  await signUp(page, info.project.name, 3)
  const id = await saveWithLostUpload(page, info.project.name.startsWith('mobile'))
  expect((await entry(page, id)).attachments).toHaveLength(1) // 确实已经存上了
  await page.getByTestId('thumb-pending').getByRole('button', { name: /^删除/ }).click()
  await expect(page.getByTestId('thumb-pending')).toHaveCount(0)
  const e = await entry(page, id)
  expect(e.attachments).toHaveLength(0)
  expect(e.invoice_count).toBe(0)
})

test('新建行程响应丢了再点保存：只有一个行程', async ({ page }, info) => {
  await signUp(page, info.project.name, 4)
  await page.goto('/trips/new')
  await page.getByLabel('出差地点').fill('常州')
  let failOnce = true
  await page.route('**/api/trips', async (route) => {
    if (route.request().method() === 'POST' && failOnce) {
      failOnce = false
      await route.fetch()
      return route.abort('internetdisconnected')
    }
    return route.continue()
  })
  await page.getByRole('button', { name: '保存行程，开始记账' }).click()
  await expect(page.getByText('网络不通，请检查网络后再试')).toBeVisible()
  await page.getByRole('button', { name: '保存行程，开始记账' }).click()
  await expect(page.getByRole('heading', { name: '记一笔' })).toBeVisible()
  const trips = (await (await page.request.get('/api/trips')).json()).trips as unknown[]
  expect(trips).toHaveLength(1)
})

/** 把匹配的请求扣住，直到 release()；arrived 在请求到了时完成 */
async function hold(page: Page, pattern: string, method?: string) {
  let release!: () => void
  let arrived!: () => void
  const held = new Promise<void>((r) => (release = r))
  const came = new Promise<void>((r) => (arrived = r))
  await page.route(pattern, async (route) => {
    if (method && route.request().method() !== method) return route.continue()
    arrived()
    await held
    await route.continue()
  })
  return { release, arrived: came }
}

test('重试上传进行中：表单锁住，改不了也就丢不了（PR #6 Codex 第 2 轮）', async ({ page }, info) => {
  await signUp(page, info.project.name, 5)
  const id = await saveWithLostUpload(page, info.project.name.startsWith('mobile'))
  await page.unrouteAll({ behavior: 'wait' })
  const h = await hold(page, '**/api/entries/*/attachments?*')
  await page.getByRole('button', { name: '重试上传' }).click()
  await h.arrived
  await expect(page.getByTestId('att-row').getByLabel('金额', { exact: true })).toBeDisabled()
  await expect(page.getByLabel('客户')).toBeDisabled()
  await expect(page.getByRole('button', { name: '完成' })).toBeDisabled()
  h.release()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  expect((await entry(page, id)).amt_office).toBe('12.30')
})

test('第一次保存的请求还没回来：表单锁住', async ({ page }, info) => {
  await signUp(page, info.project.name, 6)
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('探针公司')
  await addVoucher(page, '办公费', '12.30')
  const h = await hold(page, '**/api/entries', 'POST')
  await page.getByTestId('save-entry').click()
  await h.arrived
  await expect(page.getByLabel('摘要（可不填）')).toBeDisabled()
  await expect(page.getByTestId('save-entry')).toBeDisabled()
  h.release()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  await expect(page.getByTestId('local-group')).toContainText('¥12.30')
})
