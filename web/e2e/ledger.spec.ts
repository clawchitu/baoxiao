/*
 * 记账主流程（plan.md PR7、PR8 验收）：新建出差 → 记两笔（一笔多类别，带一张图和一个 PDF）→ 行程详情按天列账 →
 * 改返回日、补贴实时变 → 本地记一笔 → 首页合计正确 → 切换附件类型后发票张数变 → 电脑视口看账目明细宽表（缺发票筛选）。
 * 「今天」用真实时间（上海），期望值按日期算出来，月初月末都能跑。截图存 e2e-screenshots/（CI artifact）。
 */
import { expect, test, type Page } from '@playwright/test'
import { createAdmin } from './cli'
import { addVoucher, fillRow } from './helpers'

const PASSWORD = 'e2e-password-1'

// 1×1 透明 PNG（压缩时透明底转白；小于 400 KB 不压，原样传）
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==', 'base64')
const PDF = Buffer.from('%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n')

function shanghaiToday(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date())
}
function addDays(d: string, n: number): string {
  const t = new Date(`${d}T00:00:00Z`)
  t.setUTCDate(t.getUTCDate() + n)
  return t.toISOString().slice(0, 10)
}
/** 分 → ¥1,234.50 */
function yuan(cents: number): string {
  const s = `${Math.floor(cents / 100)}`.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `¥${s}.${String(cents % 100).padStart(2, '0')}`
}

async function signUp(page: Page, phone: string) {
  const link = createAdmin(phone, '测试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await expect(page.getByLabel('新密码')).toBeVisible()
  // 令牌读到后从地址栏拿掉了；刷新一下仍能设密码（本标签页里记着）
  await page.reload()
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: '你好，测试员' })).toBeVisible()
}

test('新建出差 → 记两笔（带附件）→ 按天列账 → 改返回日 → 本地记一笔 → 首页合计 → 切换附件类型', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  const shots = `e2e-screenshots/${info.project.name}`
  await signUp(page, isMobile ? '13800000501' : '13800000601')
  const today = shanghaiToday()
  const month = today.slice(0, 7)
  const start = addDays(today, -1)
  const newEnd = addDays(today, 1)

  // 1. 新建出差：返回日默认等于出发日；补贴卡只读、由接口算
  await page.goto('/trips/new')
  await page.getByLabel('出差地点').fill('  南京江宁 ')
  await page.getByLabel('出发日期').fill(start)
  await expect(page.getByLabel('返回日期')).toHaveValue(start)
  await expect(page.getByTestId('subsidy-card')).toContainText('过夜 0 晚 × 80 元 = 0.00 元')
  await page.getByLabel('返回日期').fill(today)
  await expect(page.getByTestId('subsidy-amount')).toHaveText('¥80.00')
  await expect(page.getByTestId('subsidy-card')).toContainText('过夜 1 晚 × 80 元 = 80.00 元')
  await expect(page.getByText('当天往返')).toHaveCount(0) // 没有「当天往返 / 要过夜」开关
  await page.screenshot({ path: `${shots}-trip-new.png`, fullPage: true })
  await page.getByRole('button', { name: '保存行程，开始记账' }).click()

  // 2. 记第一笔：多类别 + 一张图 + 一个 PDF（行程已选好，日期默认今天）
  await expect(page.getByRole('heading', { name: '记一笔' })).toBeVisible()
  await expect(page.getByLabel('记到哪个行程')).toHaveValue(/.+/)
  await expect(page.getByLabel('日期')).toHaveValue(today)
  // 金额记在每张发票 / 凭证上，四个框只读 = 各类之和（PR-N）
  if (isMobile) {
    await page.getByTestId('pick-album').setInputFiles({ name: '出租车发票.png', mimeType: 'image/png', buffer: PNG })
    await page.getByTestId('pick-pdf').setInputFiles({ name: '电子发票.pdf', mimeType: 'application/pdf', buffer: PDF })
  } else {
    await page.getByTestId('pick-desk').setInputFiles([
      { name: '出租车发票.png', mimeType: 'image/png', buffer: PNG },
      { name: '电子发票.pdf', mimeType: 'application/pdf', buffer: PDF },
    ])
  }
  await expect(page.getByTestId('thumb-pending')).toHaveCount(2)
  // PDF 默认算发票；图片默认算其他凭证，拍的是纸质发票就点「这是发票」
  await expect(page.getByTestId('thumb-pending').filter({ hasText: 'PDF' }).getByRole('button', { name: /发票，点一下改成凭证/ })).toHaveText('改回其他凭证')
  const photo = page.getByTestId('thumb-pending').filter({ hasNotText: 'PDF' }).getByRole('button', { name: /凭证，点一下改成发票/ })
  await expect(photo).toHaveText('这是发票')
  await photo.click()
  const rows = page.getByTestId('att-row')
  const photoRow = rows.filter({ hasNotText: 'PDF' })
  const pdfRow = rows.filter({ hasText: 'PDF' })
  // 这个 PDF 认不出金额：标红，按钮「先存为待补」
  await expect(pdfRow.getByTestId('att-no-amount')).toBeVisible()
  await expect(photoRow.getByTestId('att-no-amount')).toBeVisible()
  await expect(page.getByTestId('save-entry')).toHaveText('先存为待补')
  await fillRow(photoRow, '交通费', '128.5')
  await page.getByLabel('摘要（可不填）').fill('售后')
  await pdfRow.getByLabel('类别').selectOption({ label: '住宿费' })
  await pdfRow.getByLabel('金额', { exact: true }).fill('1.005')
  await expect(pdfRow.getByText('金额最多两位小数')).toBeVisible()
  await expect(page.getByTestId('save-entry')).toHaveText('先存为待补')
  await pdfRow.getByLabel('金额', { exact: true }).fill('３６０') // 全角也认
  await expect(page.getByTestId('att-no-amount')).toHaveCount(0)
  await expect(page.getByTestId('sum-amt_transport')).toHaveText('128.50')
  await expect(page.getByTestId('sum-amt_lodging')).toHaveText('360.00')
  await expect(page.getByTestId('save-entry')).toHaveText('保存 · 共 ¥488.50')
  await page.screenshot({ path: `${shots}-entry-new.png`, fullPage: true })
  await page.getByTestId('save-entry').click()

  // 存完、传完回到行程详情
  await expect(page.getByRole('heading', { name: '南京江宁' })).toBeVisible()
  await expect(page.getByTestId('trip-day')).toHaveCount(1)
  await expect(page.getByTestId('trip-day').first()).toContainText('发票 2 张')

  // 3. 记第二笔（出发那天，招待）
  await page.getByRole('link', { name: '给这个行程记一笔' }).first().click()
  await page.getByLabel('日期').fill(start)
  await addVoucher(page, '招待费', '86')
  await page.getByLabel('摘要（可不填）').fill('客户餐')
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '南京江宁' })).toBeVisible()

  // 行程详情：按天列账，两天，各自小计；含补贴合计
  const days = page.getByTestId('trip-day')
  await expect(days).toHaveCount(2)
  await expect(days.nth(0)).toContainText('¥86.00')
  await expect(days.nth(1)).toContainText('¥488.50')
  await expect(days.nth(1)).toContainText('交通')
  await expect(days.nth(1)).toContainText('住宿')
  await expect(page.getByTestId('trip-summary')).toContainText('¥654.50')
  await page.screenshot({ path: `${shots}-trip-detail.png`, fullPage: true })

  // 4. 改返回日：补贴实时变（保存前对话框里就变），保存后详情跟着变
  await page.getByRole('button', { name: '改行程' }).click()
  const dlg = page.getByRole('dialog')
  await dlg.getByLabel('返回日期').fill(newEnd)
  await expect(dlg.getByTestId('subsidy-amount')).toHaveText('¥160.00')
  await expect(dlg.getByTestId('subsidy-card')).toContainText('过夜 2 晚')
  // 选填的行程摘要（PR-U）：填了在详情里显示
  await dlg.getByLabel('摘要').fill(' 设备安装调试 ')
  await dlg.getByRole('button', { name: '保存' }).click()
  await expect(page.getByTestId('trip-subsidy')).toContainText('补贴 ¥160.00')
  await expect(page.getByTestId('trip-summary-text')).toHaveText('摘要：设备安装调试')
  await expect(page.getByTestId('trip-summary')).toContainText('¥734.50')

  // 5. 本地记一笔，带一张凭证；第一次上传断网（L6-11）：记账已存上，提示「1 张没传上」，点重试后只有一张
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('无锡测试公司')
  const receipt = { name: '付款截图.png', mimeType: 'image/png', buffer: PNG }
  if (isMobile) await page.getByTestId('pick-camera').setInputFiles(receipt)
  else await page.getByTestId('pick-desk').setInputFiles(receipt)
  await fillRow(page.getByTestId('att-row'), '办公费', '12.3')
  let failOnce = true
  // 第一次：请求到了服务端、文件其实存上了，但手机没收到响应（最难缠的断网时机）；重试用同一个附件 id，不会多一张
  await page.route('**/api/entries/*/attachments?*', async (route) => {
    if (failOnce) {
      failOnce = false
      // 由测试把同一个请求（同一个附件 id）发到服务端再让浏览器那次失败；WebKit 拦截 XHR 拿不到 Blob 请求体，不能用 route.fetch()
      const r = await page.request.post(route.request().url(), { data: PNG, headers: { 'X-Requested-With': 'baoxiao', 'Content-Type': 'image/png' } })
      expect(r.status()).toBe(201)
      return route.abort('internetdisconnected')
    }
    return route.continue()
  })
  await page.getByTestId('save-entry').click()
  await expect(page.getByTestId('upload-failed')).toContainText('1 张没传上')
  await page.screenshot({ path: `${shots}-upload-retry.png`, fullPage: true })
  await page.getByRole('button', { name: '重试上传' }).click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  await page.unroute('**/api/entries/*/attachments?*')
  await expect(page.getByTestId('local-group')).toContainText('无锡测试公司')
  await expect(page.getByTestId('local-group')).toContainText('¥12.30')
  await expect(page.getByTestId('local-group')).toContainText('凭证 1 份')

  // 6. 首页：合计 = 本月记账 + 本月归属的补贴（全部来自接口，这里按规则独立算一遍核对）
  const expenseCents = 48850 + 1230 + (start.startsWith(month) ? 8600 : 0)
  const subsidyCents = newEnd.startsWith(month) ? 16000 : 0
  await page.goto('/')
  await expect(page.getByTestId('month-total')).toHaveText(yuan(expenseCents + subsidyCents))
  await expect(page.getByTestId('overview')).toContainText('2 张')
  // 没有车补：那一格写 0，不出「报销单多少、车补单多少」那句
  await expect(page.getByTestId('home-car')).toHaveText(/^车补0$/)
  await expect(page.getByTestId('home-split')).toHaveCount(0)
  await expect(page.getByTestId('ongoing-trip')).toContainText('南京江宁')
  await page.screenshot({ path: `${shots}-home.png`, fullPage: true })

  // 7. 进那一笔，把 PDF 切成凭证：首页发票张数立即变 1
  await page.getByRole('link', { name: /南京江宁 · 交通、住宿/ }).click()
  await expect(page.getByRole('heading', { name: '改一笔' })).toBeVisible()
  await expect(page.getByTestId('thumb')).toHaveCount(2)
  const pdfThumb = page.getByTestId('thumb').filter({ hasText: 'PDF' })
  await pdfThumb.getByRole('button', { name: /发票，点一下改成凭证/ }).click()
  await expect(pdfThumb.getByRole('button', { name: /凭证，点一下改成发票/ })).toBeVisible()
  // 图片能经过鉴权接口看到
  const img = page.getByTestId('thumb').locator('img')
  await expect(img).toHaveJSProperty('complete', true)
  expect(await img.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBe(1)
  if (!isMobile) {
    // 电脑：在这一笔的编辑框里拖进来一张图（默认算其他凭证），马上传上去（不做全局拖拽区）
    const b64 = PNG.toString('base64')
    await page.getByTestId('drop-zone').evaluate((el, data) => {
      const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0))
      const dt = new DataTransfer()
      dt.items.add(new File([bytes], '付款截图.png', { type: 'image/png' }))
      el.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: dt }))
      el.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }))
    }, b64)
    await expect(page.getByTestId('thumb')).toHaveCount(3)
    await expect(page.getByTestId('thumb-pending')).toHaveCount(0)
    await expect(page.getByTestId('thumb').getByRole('button', { name: /凭证，点一下改成发票/ })).toHaveCount(2)
  }
  await page.screenshot({ path: `${shots}-entry-edit.png`, fullPage: true })
  await page.goto('/')
  await expect(page.getByTestId('overview')).toContainText('1 张')

  // 8. 电脑视口：账目明细宽表、缺发票筛选
  if (!isMobile) {
    await page.goto(`/entries?month=${month}`)
    const table = page.getByTestId('entries-table')
    await expect(table).toContainText('南京江宁')
    await expect(table).toContainText('本地费用')
    await expect(page.getByTestId('entries-sum')).toContainText(`本月费用合计 ${yuan(expenseCents)}`)
    await page.screenshot({ path: `${shots}-entries-table.png`, fullPage: true })
    await page.getByRole('button', { name: '缺发票' }).click()
    // 有发票的那笔（488.50）不在了，剩下的都是 0 张发票
    await expect(table).not.toContainText('488.50')
    await expect(page.getByTestId('entry-row')).toHaveCount(start.startsWith(month) ? 2 : 1)
    await page.screenshot({ path: `${shots}-entries-missing.png`, fullPage: true })
  }
})
