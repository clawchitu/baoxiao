/*
 * 结算主流程（plan.md PR10、PR11 验收）：录一个行程、两笔账、一张发票 → 结算页预览（服务端算的合计、补贴算式）→
 * 填备注、生成（按钮「正在生成…」禁用）→ 结果页 → 点「下载报销包 zip」拿到文件（Playwright 的 download 事件），
 * 解开校验报销单、发票都在、发票内容和上传的一样 → 历史月份里有这一版 → 改一笔账后变「有改动」。
 * 电脑视口另验：复制下载链接 → 剪贴板里的链接不登录也能下到同一个文件。
 * 截图存 e2e-screenshots/（CI artifact）。
 */
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { expect, request as pwRequest, test, type Page } from '@playwright/test'
import { createAdmin, runServer } from './cli'

const PASSWORD = 'e2e-password-1'
const JPEG = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]), Buffer.from('JFIF\0e2e-settle-invoice'), Buffer.alloc(256, 7)])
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

/** 解开 zip：文件名 → sha256（用服务端的 Python 标准库，和生产无关） */
function zipListing(path: string): Record<string, string> {
  const script =
    'import sys,json,zipfile,hashlib\nz=zipfile.ZipFile(sys.argv[1])\nassert z.testzip() is None\nprint(json.dumps({i.filename: hashlib.sha256(z.read(i)).hexdigest() for i in z.infolist()}))'
  return JSON.parse(runServer(['-c', script, path]).trim().split('\n').at(-1)!)
}

test('结算：预览 → 生成 → 结果页下载 zip 并解开校验 → 历史里有这一版 → 改账后「有改动」', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  const shots = `e2e-screenshots/${info.project.name}`
  await signUp(page, isMobile ? '13800000951' : '13800001051')
  const today = shanghaiToday()
  const month = today.slice(0, 7)

  // 1. 数据：一个当天的行程两笔账（同一行），一张发票；一笔本地费用
  const trip = await (await page.request.post('/api/trips', { headers: W, data: { id: randomUUID(), region: '南京江宁', start_date: today, end_date: today } })).json()
  const e1 = await (
    await page.request.post('/api/entries', {
      headers: W,
      data: { id: randomUUID(), mode: 'trip', trip_id: trip.id, date: today, amt_transport: '128.50', description: '高铁' },
    })
  ).json()
  await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'trip', trip_id: trip.id, date: today, amt_lodging: '360' } })
  const local = await (
    await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'local', client: '无锡测试公司', date: today, amt_entertain: '200' } })
  ).json()
  const up = await page.request.post(`/api/entries/${e1.id}/attachments?id=${randomUUID()}&kind=invoice&name=fp.jpg`, {
    headers: { ...W, 'Content-Type': 'image/jpeg' },
    data: JPEG,
  })
  expect(up.status()).toBe(201)

  // 2. 结算页：/settle 跳到本月；预览来自服务端
  await page.goto('/settle')
  await expect(page).toHaveURL(new RegExp(`/settle/${month}$`))
  await expect(page.getByTestId('settle-total')).toHaveText('¥688.50')
  await expect(page.getByTestId('invoice-count')).toContainText('1 张')
  if (isMobile) await expect(page.getByTestId('preview-row')).toHaveCount(2)
  else {
    await expect(page.getByTestId('preview-wide').locator('tbody tr')).toHaveCount(3)
    // PR-T：出差行的摘要按报销单上的样子分行：第一行（摘要留空，没写摘要的那笔在这行）+ 每条摘要一行
    const [, mm, dd] = today.split('-').map(Number)
    const spans = page.getByTestId('preview-summary').first().locator('span')
    await expect(spans).toHaveCount(2)
    await expect(spans.nth(0)).toHaveText('')
    await expect(spans.nth(1)).toHaveText(`${mm}.${dd} 高铁`)
  }
  await page.getByLabel('本月备注（可选，填到报销单「备注」栏）').fill('e2e 备注')
  await page.screenshot({ path: `${shots}-settle-preview.png`, fullPage: true })

  // 3. 生成：按钮禁用、「正在生成…」，成功后进结果页
  const gen = page.getByTestId('generate')
  const genResp = page.waitForResponse((r) => r.url().includes(`/api/settle/${month}/generate`))
  await gen.click()
  await expect(page).toHaveURL(/\/settlements\/[0-9a-f-]{36}$/)
  expect((await genResp).status()).toBe(201)
  await expect(page.getByTestId('result-summary')).toContainText('第 1 版')
  await expect(page.getByTestId('result-summary')).toContainText('¥688.50')
  if (isMobile) await expect(page.getByTestId('copy-link')).toBeVisible()
  else await expect(page.getByTestId('copy-link')).toHaveCount(0) // 电脑只给下载和单独下载
  await expect(page.getByTestId('download-xlsx')).toBeVisible()
  await expect(page.getByTestId('download-docx')).toHaveCount(0) // 没有车补就没有车补单
  await page.screenshot({ path: `${shots}-settle-result.png`, fullPage: true })

  // 4. 下载 zip（普通链接 + Content-Disposition），解开校验
  const [dl] = await Promise.all([page.waitForEvent('download'), page.getByTestId('download-zip').click()])
  expect(dl.suggestedFilename()).toBe(`报销包_${month}.zip`)
  const saved = test.info().outputPath('package.zip')
  await dl.saveAs(saved)
  const files = zipListing(saved)
  // 文件夹条目照原版（PR-N，对齐黄总 11 月样例）：发票 / 其他凭证总是有
  expect(Object.keys(files)).toEqual([`科希家报销单_${month}.xlsx`, `发票打印版_${month}.pdf`, '发票/', '其他凭证/', `发票/01_南京江宁_${today}_1.jpg`])
  expect(files[`发票/01_南京江宁_${today}_1.jpg`]).toBe(createHash('sha256').update(JPEG).digest('hex'))
  if (isMobile) await expect(page.getByTestId('download-hint')).toContainText('「文件」App')
  // 单独下载的 xlsx 和 zip 里的是同一份
  const [dx] = await Promise.all([page.waitForEvent('download'), page.getByTestId('download-xlsx').click()])
  expect(dx.suggestedFilename()).toBe(`科希家报销单_${month}.xlsx`)
  const xlsxPath = test.info().outputPath('single.xlsx')
  await dx.saveAs(xlsxPath)
  expect(createHash('sha256').update(readFileSync(xlsxPath)).digest('hex')).toBe(files[`科希家报销单_${month}.xlsx`])
  // 发票打印版（PR-Y）：能在页面里预览、能单独下；这张 JPEG 是坏的，要写明是哪一笔
  const card = page.getByTestId('print-card')
  await expect(card).toContainText('共 1 页')
  await expect(page.getByTestId('print-skipped')).toContainText(`南京江宁 ${today} 高铁：图片打不开`)
  await page.getByTestId('print-preview').click()
  await expect(page.getByTestId('full-viewer').locator('canvas').first()).toBeVisible()
  await page.getByTestId('viewer-close').click()
  await expect(page.getByTestId('full-viewer')).toHaveCount(0)
  const [dp] = await Promise.all([page.waitForEvent('download'), page.getByTestId('download-pdf').click()])
  expect(dp.suggestedFilename()).toBe(`发票打印版_${month}.pdf`)
  const pdfPath = test.info().outputPath('print.pdf')
  await dp.saveAs(pdfPath)
  expect(createHash('sha256').update(readFileSync(pdfPath)).digest('hex')).toBe(files[`发票打印版_${month}.pdf`])
  await card.screenshot({ path: `${shots}-print-card.png` })

  // 5. 电脑：复制下载链接 → 不登录也能下
  if (!isMobile) {
    await page.goto(page.url()) // 结果页本身在电脑上不给复制链接；用接口建一条验免登录下载
    const id = page.url().split('/').at(-1)!
    const link = await (await page.request.post(`/api/settlements/${id}/link`, { headers: W, data: { file: 'zip' } })).json()
    const anon = await pwRequest.newContext()
    const r = await anon.get(link.url.replace(/^https?:\/\/[^/]+/, page.url().match(/^https?:\/\/[^/]+/)![0]))
    expect(r.status()).toBe(200)
    expect(createHash('sha256').update(await r.body()).digest('hex')).toBe(createHash('sha256').update(readFileSync(saved)).digest('hex'))
    const bad = await anon.get(page.url().match(/^https?:\/\/[^/]+/)![0] + '/d/' + 'x'.repeat(43))
    expect(bad.status()).toBe(404)
    expect(await bad.text()).toContain('链接已过期，请回到小助手重新生成')
    await anon.dispose()
  } else {
    // 手机（WebKit 没有剪贴板权限）：复制不了时退回可长按选中的文本框，或者复制成功；两种都要给出链接
    await page.getByTestId('copy-link').click()
    await expect(page.getByTestId('link-box').or(page.getByTestId('copied'))).toBeVisible()
  }

  // 6. 历史月份：有这一版、已存档
  await page.goto('/settle/history')
  const item = page.getByTestId('history-month').first()
  await expect(item).toContainText('第 1 版')
  await expect(item).toContainText('已存档')
  await page.screenshot({ path: `${shots}-settle-history.png`, fullPage: true })

  // 7. 改一笔账 → 有改动；重新生成（新一版）
  const put = await page.request.put(`/api/entries/${local.id}`, {
    headers: W,
    data: { mode: 'local', client: '无锡测试公司', date: today, amt_entertain: '210', amt_transport: '', amt_lodging: '', amt_office: '', description: '', amount_mode: 'manual' },
  })
  expect(put.status()).toBe(200)
  await page.reload()
  await expect(item.getByTestId('tag-changed')).toBeVisible()
  await item.getByRole('button', { name: '重新生成' }).click()
  await page.getByTestId('regen-confirm').click()
  await expect(page).toHaveURL(/\/settlements\/[0-9a-f-]{36}$/)
  await expect(page.getByTestId('result-summary')).toContainText('第 2 版')
  await expect(page.getByTestId('result-summary')).toContainText('¥698.50')
  await page.goto(`/settle/history/${month}`)
  await expect(page.getByTestId('version-row')).toHaveCount(2)
  await page.screenshot({ path: `${shots}-settle-versions.png`, fullPage: true })
})

test('结算：表头没填职务、电话时有车补不能生成，提示去「我的」', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await signUp(page, isMobile ? '13800000952' : '13800001052')
  const today = shanghaiToday()
  const r = await page.request.post('/api/car-trips', {
    headers: W,
    data: { id: randomUUID(), start_date: today, end_date: today, origin: '无锡', destination: '上海', km: '279', work_content: '拜访客户', toll_amount: '' },
  })
  expect(r.status()).toBe(201)
  await page.goto('/settle')
  await expect(page.getByTestId('problems')).toContainText('职务、电话没填，不能生成车补单')
  await expect(page.getByTestId('generate')).toBeDisabled()
  await expect(page.getByTestId('car-calc')).toContainText('279')

  // 去「我的」填好职务、电话后就能生成；加一个过夜行程，补贴算式出现
  const put = await page.request.put('/api/me/header', { headers: W, data: { name: '测试员', dept: '测试部', title: '工程师', phone_display: '13800000000' } })
  expect(put.status()).toBe(200)
  const start = `${today.slice(0, 8)}01`
  const trip = await (await page.request.post('/api/trips', { headers: W, data: { id: randomUUID(), region: '贵阳', start_date: start, end_date: start.replace(/01$/, '03') } })).json()
  await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'trip', trip_id: trip.id, date: start, amt_transport: '680' } })
  await page.reload()
  await expect(page.getByTestId('problems')).toHaveCount(0)
  await expect(page.getByTestId('generate')).toBeEnabled()
  await expect(page.getByTestId('subsidy-lines')).toContainText('2 晚 × 80 = 160.00')
  await expect(page.getByTestId('car-calc')).toContainText('¥418.50')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-settle-preview-car.png`, fullPage: true })
})

/** 点「办公费」旁边的铅笔，在小框里改名（PR-Q）。回车 = 保存 */
async function rename(page: Page, label: string) {
  await page.getByTestId('office-pencil').first().click()
  const input = page.getByTestId('office-label-input')
  await input.fill(label)
  await input.press('Enter')
}

test('结算：「办公费」那一列点铅笔按月改名，预览列头跟着变；清空回到「办公费」；生成用的是页面上的名字（PR-O、PR-Q）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await signUp(page, isMobile ? '13800000953' : '13800001053')
  const today = shanghaiToday()
  const r = await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'local', client: '无锡测试公司', date: today, amt_office: '23' } })
  expect(r.status()).toBe(201)
  await page.goto('/settle')
  const head = page.getByTestId(isMobile ? 'office-head-mobile' : 'office-head-wide')
  await expect(head).toHaveText(isMobile ? '办公' : '办公费')
  const shown = page.getByTestId('office-label')
  await expect(shown).toHaveText('办公费')

  // 回车保存（不会提交生成），小框关掉，列头变成新名字
  await rename(page, '快递费')
  await expect(page.getByTestId('office-label-input')).toHaveCount(0)
  await expect(head).toHaveText('快递费')
  await expect(shown).toHaveText('快递费')
  await expect(page).toHaveURL(/\/settle(\/\d{4}-\d{2})?$/)
  await page.reload()
  await expect(shown).toHaveText('快递费')
  await expect(head).toHaveText('快递费')

  // 不合规的名字：小框里提示、不保存、不关
  await rename(page, '交通费')
  await expect(page.locator('#office-label-error')).toContainText('不能和「交通费」那一列同名')
  await expect(page.getByTestId('office-label-input')).toBeVisible()
  await page.getByRole('button', { name: '取消' }).click()
  await expect(head).toHaveText('快递费')

  // 清空：回到默认
  await rename(page, '')
  await expect(head).toHaveText(isMobile ? '办公' : '办公费')
  await expect(shown).toHaveText('办公费')

  // 改名后马上点生成（预览还没刷新回来）：页面上和生成带的都已经是新名字，不会把旧名字写回去（PR-Q Codex 建议 1）
  let releasePreview!: () => void
  const held = new Promise<void>((r) => (releasePreview = r))
  await page.route('**/api/settle/*/preview', async (route) => {
    await held
    await route.continue()
  })
  await rename(page, '运费')
  await expect(shown).toHaveText('运费')
  await page.getByTestId('generate').click()
  releasePreview()
  await expect(page).toHaveURL(/\/settlements\/[0-9a-f-]{36}$/)
  const sid = page.url().split('/').at(-1)!
  const detail = await (await page.request.get(`/api/settlements/${sid}`)).json()
  expect(detail.header.office_label).toBe('运费')
  expect(detail.changed).toBe(false)
})

test('结算：改名的响应丢了（服务端其实存上了）、关掉小框再点生成，存档用的是页面上显示的名字（PR #19 Codex 第 2 轮）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await signUp(page, isMobile ? '13800000954' : '13800001054')
  const today = shanghaiToday()
  const r = await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'local', client: '无锡测试公司', date: today, amt_office: '23' } })
  expect(r.status()).toBe(201)
  await page.goto('/settle')
  const shown = page.getByTestId('office-label')
  await expect(shown).toHaveText('办公费')

  // 第一次 PUT 照常发到服务端、提交了，浏览器这边却收不到响应
  let lost = 0
  await page.route('**/office-label', async (route) => {
    if (route.request().method() === 'PUT' && lost++ === 0) {
      await route.fetch()
      await route.abort('connectionreset')
    } else await route.continue()
  })
  await rename(page, '运费')
  await expect(page.locator('#office-label-error')).toBeVisible()
  const preview = await (await page.request.get(`/api/settle/${today.slice(0, 7)}/preview`)).json()
  expect(preview.office_label).toBe('运费') // 服务端已经是「运费」

  // 不改了、关掉小框：页面上还是「办公费」，生成时带的就是它（生成的事务里一起存下）
  await page.getByRole('button', { name: '取消' }).click()
  await expect(shown).toHaveText('办公费')
  await page.getByTestId('generate').click()
  await expect(page).toHaveURL(/\/settlements\/[0-9a-f-]{36}$/)
  const sid = page.url().split('/').at(-1)!
  const detail = await (await page.request.get(`/api/settlements/${sid}`)).json()
  expect(detail.header.office_label).toBe('办公费')
  expect(detail.changed).toBe(false)
})

test('结算：待补确认框开着时别处改了名，确认生成后存档用的仍是点生成时页面上的名字（PR #19 Codex 第 3 轮）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await signUp(page, isMobile ? '13800000955' : '13800001055')
  const today = shanghaiToday()
  const month = today.slice(0, 7)
  for (const amt of [{ amt_office: '23' }, {}]) {
    // 第二笔没填金额：待补，点生成会先弹确认框
    const r = await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'local', client: '无锡测试公司', date: today, ...amt } })
    expect(r.status()).toBe(201)
  }
  await page.goto('/settle')
  await rename(page, '快递费')
  await expect(page.getByTestId('office-label')).toHaveText('快递费')
  await page.getByTestId('generate').click()
  await expect(page.getByTestId('pending-confirm')).toBeVisible()
  // 确认框开着时，别的页面把这个月的名字改了
  const put = await page.request.put(`/api/settle/${month}/office-label`, { headers: W, data: { label: '杂费' } })
  expect(put.status()).toBe(200)
  await page.getByTestId('pending-confirm').click()
  await expect(page).toHaveURL(/\/settlements\/[0-9a-f-]{36}$/)
  const sid = page.url().split('/').at(-1)!
  const detail = await (await page.request.get(`/api/settlements/${sid}`)).json()
  expect(detail.header.office_label).toBe('快递费')
  expect(detail.changed).toBe(false)
  const preview = await (await page.request.get(`/api/settle/${month}/preview`)).json()
  expect(preview.office_label).toBe('快递费')
})

/** n 页 A4 横向的 PDF，每页写着页码（按需取、滚到哪画哪的预览用） */
function longPdf(n: number): Buffer {
  const objs = ['<< /Type /Catalog /Pages 2 0 R >>', `<< /Type /Pages /Count ${n} /Kids [${Array.from({ length: n }, (_, i) => `${4 + i * 2} 0 R`).join(' ')}] >>`, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
  for (let i = 0; i < n; i++) {
    const s = `BT /F1 200 Tf 200 200 Td (${i + 1}) Tj ET`
    objs.push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 3 0 R >> >> /Contents ${5 + i * 2} 0 R >>`, `<< /Length ${s.length} >>\nstream\n${s}\nendstream`)
  }
  // 后面垫 16 MB：比单个附件预览的上限（15 MB）大
  objs.push(`<< /Length ${16 << 20} >>\nstream\n${' '.repeat(16 << 20)}\nendstream`)
  let out = '%PDF-1.4\n'
  const at = objs.map((o, i) => {
    const p = out.length
    out += `${i + 1} 0 obj\n${o}\nendobj\n`
    return p
  })
  const xref = out.length
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n${at.map((p) => `${String(p).padStart(10, '0')} 00000 n \n`).join('')}trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`
  return Buffer.from(out, 'latin1')
}

/** 录一笔带附件的账，生成一版 */
async function archiveWithPrint(page: Page, phone: string): Promise<string> {
  await signUp(page, phone)
  const today = shanghaiToday()
  const e = await (await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'local', client: '无锡测试公司', date: today, amt_entertain: '200' } })).json()
  await page.request.post(`/api/entries/${e.id}/attachments?id=${randomUUID()}&kind=invoice&name=fp.jpg`, { headers: { ...W, 'Content-Type': 'image/jpeg' }, data: JPEG })
  const g = await page.request.post(`/api/settle/${today.slice(0, 7)}/generate`, { headers: W, data: { id: randomUUID(), remark: '' } })
  expect(g.status()).toBe(201)
  return (await g.json()).id
}

test('发票打印版很长（30 页、16 MB）：按需取，能滚到最后一页，滚远的页放掉画布', async ({ page }, info) => {
  const id = await archiveWithPrint(page, info.project.name.startsWith('mobile') ? '13800000957' : '13800001057')
  const pdf = longPdf(30)
  let sent = 0
  await page.route(/\/download\?file=pdf/, async (r) => {
    const m = /bytes=(\d+)-(\d+)/.exec((await r.request().allHeaders()).range ?? '')
    const head = { 'Accept-Ranges': 'bytes', 'Content-Type': 'application/pdf' }
    if (!m) return r.fulfill({ status: 200, headers: { ...head, 'Content-Length': String(pdf.length) }, body: pdf })
    const body = pdf.subarray(+m[1], +m[2] + 1)
    sent += body.length
    return r.fulfill({ status: 206, headers: { ...head, 'Content-Length': String(body.length), 'Content-Range': `bytes ${m[1]}-${+m[1] + body.length - 1}/${pdf.length}` }, body })
  })
  await page.goto(`/settlements/${id}`)
  await page.getByTestId('print-preview').click()
  await expect(page.getByTestId('pdf-page-count')).toHaveText('共 30 页')
  const pages = page.getByTestId('pdf-page')
  await expect(pages).toHaveCount(30)
  await expect(pages.first()).toHaveAttribute('data-rendered', 'ok')
  expect(await pages.last().getAttribute('data-rendered')).toBe('')
  await pages.last().scrollIntoViewIfNeeded()
  await expect(pages.last()).toHaveAttribute('data-rendered', 'ok')
  await expect.poll(() => pages.first().evaluate((c: HTMLCanvasElement) => c.width)).toBe(0)
  await pages.first().scrollIntoViewIfNeeded() // 滚回来重新画
  await expect(pages.first()).toHaveAttribute('data-rendered', 'ok')
  expect(sent).toBeLessThan(4 << 20)
})

test('加到主屏的独立窗口：「保存 PDF」分享那份 PDF；没取到时提示「复制 PDF 链接」，链接下到的就是这份 PDF', async ({ page }, info) => {
  test.skip(!info.project.name.startsWith('mobile'), '独立窗口只在 iOS 上有')
  await page.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, 'standalone', { get: () => true, configurable: true })
    const w = window as unknown as { __shared: string[] }
    w.__shared = []
    Object.defineProperty(Navigator.prototype, 'canShare', { value: (d: ShareData) => !!d.files?.length, configurable: true })
    Object.defineProperty(Navigator.prototype, 'share', { configurable: true, value: async (d: ShareData) => void w.__shared.push(...(d.files ?? []).map((f) => `${f.name} ${f.type}`)) })
  })
  const id = await archiveWithPrint(page, '13800000958')
  const month = shanghaiToday().slice(0, 7)
  await page.goto(`/settlements/${id}`)
  const save = page.getByTestId('download-pdf')
  await expect(save).toHaveText('保存 PDF')
  await save.click()
  expect(await page.evaluate(() => (window as unknown as { __shared: string[] }).__shared)).toEqual([`发票打印版_${month}.pdf application/pdf`])

  await page.route(/\/download\?file=pdf/, (r) => r.fulfill({ status: 500, body: 'x' }))
  await page.reload()
  await expect(save).toHaveText('保存 PDF')
  await save.click()
  await expect(page.getByRole('alert').filter({ hasText: '没取到' })).toContainText('复制 PDF 链接')
  const made = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/link'))
  await page.getByTestId('copy-link-pdf').click()
  const { url } = await (await made).json()
  const got = await page.request.get(new URL(url).pathname)
  expect(got.headers()['content-type']).toBe('application/pdf')
  expect((await got.body()).subarray(0, 5).toString()).toBe('%PDF-')
  await page.getByTestId('print-card').screenshot({ path: `e2e-screenshots/${info.project.name}-print-standalone.png` })
})
