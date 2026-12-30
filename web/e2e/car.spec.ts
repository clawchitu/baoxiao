/*
 * 车补主流程（plan.md PR9 验收）：记一条往返车补带过路费和导航截图 → 账本「车补」里有这条、金额由服务端算 →
 * 「本地费用」里出现「来自车补」的交通费（只读，能跳回车补页）→ 改过路费，那笔跟着变 → 清空过路费（先确认），那笔消失。
 * e2e 没配 AMAP_KEY：「高德算」按钮不出现。截图存 e2e-screenshots/（CI artifact）。
 */
import { expect, test, type Page } from '@playwright/test'
import { createAdmin } from './cli'

const PASSWORD = 'e2e-password-1'
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==', 'base64')

function shanghaiToday(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date())
}
function addDays(d: string, n: number): string {
  const t = new Date(`${d}T00:00:00Z`)
  t.setUTCDate(t.getUTCDate() + n)
  return t.toISOString().slice(0, 10)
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

test('记往返车补带过路费 → 账本出现「来自车补」的交通费 → 改过路费 → 清空过路费后那笔消失', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  const shots = `e2e-screenshots/${info.project.name}`
  await signUp(page, isMobile ? '13800000901' : '13800001001')
  const today = shanghaiToday()
  const month = today.slice(0, 7)
  const start = addDays(today, -1)

  // 1. 首页「记车补」进来；默认往返；没配高德 Key 时没有「高德算」
  await page.getByRole('link', { name: /记车补/ }).click()
  await expect(page.getByRole('heading', { name: '记车补' })).toBeVisible()
  await expect(page.getByRole('tab', { name: '往返' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByLabel('挂到哪个行程（可不挂）')).toHaveValue('')
  await expect(page.getByTestId('amap-button')).toHaveCount(0)
  await expect(page.getByTestId('toll-hint')).toContainText('过路费、停车费请记到交通费')

  await page.getByLabel('开始日期').fill(start)
  await page.getByLabel('结束日期').fill(today)
  await page.getByLabel('起点').fill('无锡')
  await page.getByLabel('终点').fill('上海')
  // 公里数：最多一位小数；金额由服务端按「公里 × 标准」算
  await page.getByLabel('行驶公里数').fill('279.25')
  await page.getByLabel('工作内容').fill('拜访客户'.repeat(6)) // 24 字，超过 20
  await expect(page.getByText('24 / 20')).toBeVisible()
  await page.getByTestId('save-car').click()
  await expect(page.getByText('公里数最多一位小数')).toBeVisible()
  await expect(page.getByText('工作内容最多 20 个字（现在 24 个）')).toBeVisible()
  await page.getByLabel('行驶公里数').fill('279')
  await page.getByLabel('工作内容').fill('拜访客户')
  await expect(page.getByTestId('car-amount')).toHaveText('¥418.50')
  await expect(page.getByTestId('car-amount-card')).toContainText('279 公里 × 1.5 元/公里')
  await page.getByLabel('过路费（可选）').fill('35')
  await expect(page.getByLabel('过路费记到哪个客户')).toHaveAttribute('placeholder', '上海')
  await page.getByTestId('pick-nav').setInputFiles({ name: '导航.png', mimeType: 'image/png', buffer: PNG })
  await expect(page.getByTestId('thumb-pending')).toHaveCount(1)
  await page.screenshot({ path: `${shots}-car-new.png`, fullPage: true })
  await page.getByTestId('save-car').click()

  // 2. 账本「车补」：这一条、本月合计（服务端算）
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  await expect(page).toHaveURL(new RegExp(`tab=car&month=${month}`))
  const card = page.getByTestId('car-card')
  await expect(card).toHaveCount(1)
  await expect(card).toContainText('无锡-上海（往返）')
  await expect(card).toContainText('¥418.50')
  await expect(card).toContainText('过路费 ¥35.00')
  await expect(card).toContainText('导航截图 1 张')
  await expect(page.getByTestId('car-month-total')).toContainText('公里总计 279 × 1.5 元/公里')
  await page.screenshot({ path: `${shots}-car-list.png`, fullPage: true })

  // 3. 「本地费用」里出现「来自车补」的交通费（没挂行程 → 本地，客户默认终点）
  await page.getByRole('tab', { name: '本地费用' }).click()
  const group = page.getByTestId('local-group').filter({ hasText: '来自车补' })
  await expect(group).toHaveCount(1)
  await expect(group).toContainText('上海')
  await expect(group).toContainText('过路费（车补）')
  await expect(group).toContainText('35.00')
  await page.screenshot({ path: `${shots}-car-toll-in-ledger.png`, fullPage: true })

  // 4. 点进那笔：只读，能跳回车补页；在车补页把过路费改成 42.5
  await group.getByRole('link', { name: /改这笔/ }).click()
  await expect(page.getByRole('heading', { name: '过路费（来自车补）' })).toBeVisible()
  await expect(page.getByTestId('save-entry')).toHaveCount(0)
  await page.getByTestId('goto-car').click()
  await expect(page.getByRole('heading', { name: '改车补' })).toBeVisible()
  await expect(page.getByTestId('nav-thumbs').getByTestId('thumb')).toHaveCount(1)
  await expect(page.getByLabel('过路费（可选）')).toHaveValue('35.00')
  await page.getByLabel('过路费（可选）').fill('42.5')
  await page.getByTestId('save-car').click()
  await expect(page.getByTestId('car-card')).toContainText('过路费 ¥42.50')
  await page.getByRole('tab', { name: '本地费用' }).click()
  await expect(page.getByTestId('local-group').filter({ hasText: '来自车补' })).toContainText('42.50')

  // 5. 清空过路费：先确认，那笔记账消失；车补本身还在
  await page.getByRole('tab', { name: '车补' }).click()
  await page.getByTestId('car-card').click()
  await page.getByLabel('过路费（可选）').fill('')
  await page.getByTestId('save-car').click()
  const dlg = page.getByRole('dialog')
  await expect(dlg).toContainText('会删掉那笔 ¥42.50 的过路费记账')
  await page.screenshot({ path: `${shots}-car-clear-toll.png`, fullPage: true })
  await dlg.getByRole('button', { name: '清空并保存' }).click()
  await expect(page.getByTestId('car-card')).toHaveCount(1)
  await expect(page.getByTestId('car-card')).not.toContainText('过路费')
  await page.getByRole('tab', { name: '本地费用' }).click()
  await expect(page.getByText('这个月还没有本地费用。')).toBeVisible()
  await expect(page.getByText('来自车补')).toHaveCount(0)

  // 6. 首页：大数不含车补，车补单独一格，小字写清另有多少车补；最近记的里有这条车补
  await page.goto('/')
  await expect(page.getByTestId('month-total')).toHaveText('¥0.00')
  await expect(page.getByTestId('home-car')).toContainText('418.50')
  await expect(page.getByTestId('home-car-note')).toHaveText('不含车补 ¥418.50（279 公里），单独出车补单')
  await expect(page.getByTestId('recent-car')).toContainText('279 公里')
  await expect(page.getByTestId('recent-car')).toContainText('¥418.50')
  await page.screenshot({ path: `${shots}-car-home.png`, fullPage: true })
  // 375 宽：四格两行两列，金额不溢出，页面不横向滚动
  if (isMobile) {
    await page.setViewportSize({ width: 375, height: 812 })
    const cells = page.getByTestId('overview').locator('.grid > div')
    await expect(cells).toHaveCount(4)
    const boxes = await cells.evaluateAll((els) => (els as HTMLElement[]).map((el) => ({ x: el.offsetLeft, y: el.offsetTop, fits: el.scrollWidth <= el.clientWidth })))
    expect(new Set(boxes.map((b) => b.x)).size).toBe(2)
    expect(new Set(boxes.map((b) => b.y)).size).toBe(2)
    expect(boxes.every((b) => b.fits)).toBe(true)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(375)
  }

  // 7. 不重载页面：从首页点进这条车补删掉，回首页车补那格、小字、最近记的都跟着变
  await page.getByTestId('recent-car').click()
  await page.getByRole('button', { name: '删除这条车补' }).click()
  await page.getByRole('dialog').getByRole('button', { name: /删除/ }).click()
  await expect(page.getByText('已删除')).toBeVisible()
  await page.getByRole('link', { name: '首页' }).first().click()
  await expect(page.getByTestId('month-total')).toHaveText('¥0.00')
  await expect(page.getByTestId('home-car')).toHaveText(/^车补0$/)
  await expect(page.getByTestId('home-car-note')).toHaveCount(0)
  await expect(page.getByTestId('recent-car')).toHaveCount(0)
})

test('高德算（接口用录好的结果代替）：有候选先点选 → 往返填 279、切单程变 140 → 保存记成 amap', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await signUp(page, isMobile ? '13800000902' : '13800001002')
  // e2e 服务端没配 Key：开关和算距离的接口在浏览器里拦下来，回服务端同样格式的结果（服务端逻辑见 tests/test_amap.py）
  await page.route('**/api/config', (route) => route.fulfill({ json: { amap: true } }))
  const asked: Record<string, unknown>[] = []
  await page.route('**/api/amap/distance', (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>
    asked.push(body)
    if (!body.origin_location)
      return route.fulfill({
        json: {
          status: 'choose',
          origin: {
            query: '中山路',
            candidates: [
              { name: '江苏省无锡市梁溪区中山路', location: '120.30,31.57' },
              { name: '上海市中山路', location: '121.40,31.20' },
            ],
          },
          destination: null,
        },
      })
    return route.fulfill({
      json: {
        status: 'ok',
        origin: { name: '中山路', location: body.origin_location },
        destination: { name: '上海市', location: '121.47,31.23' },
        meters: 139550,
        oneway_km: '139.6',
        km_round_trip: '279',
        km_one_way: '140',
      },
    })
  })
  await page.goto('/car/new')
  const amapBtn = page.getByTestId('amap-button')
  await expect(amapBtn).toBeDisabled() // 起点终点没填
  await page.getByLabel('起点').fill('中山路')
  await page.getByLabel('终点').fill('上海')
  await amapBtn.click()
  await expect(page.getByTestId('amap-choose')).toContainText('起点「中山路」有好几个地方')
  await page.getByRole('button', { name: '江苏省无锡市梁溪区中山路' }).click()
  await expect(page.getByLabel('行驶公里数')).toHaveValue('279')
  expect(asked.at(-1)).toMatchObject({ origin: '中山路', destination: '上海', origin_location: '120.30,31.57' })
  await expect(page.getByText('高德驾车：单程 139.6 公里 × 2（往返）≈ 279 公里')).toBeVisible()
  await page.getByRole('tab', { name: '单程' }).click()
  await expect(page.getByLabel('行驶公里数')).toHaveValue('140')
  await page.getByRole('tab', { name: '往返' }).click()
  await expect(page.getByLabel('行驶公里数')).toHaveValue('279')
  await expect(page.getByTestId('car-amount')).toHaveText('¥418.50')
  await page.getByLabel('工作内容').fill('售后')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-car-amap.png`, fullPage: true })
  await page.getByTestId('save-car').click()
  await expect(page.getByTestId('car-card')).toHaveCount(1)
  const month = shanghaiToday().slice(0, 7)
  const list = await (await page.request.get(`/api/car-trips?month=${month}`)).json()
  expect(list.items[0]).toMatchObject({ km: '279', km_source: 'amap', amap_oneway_km: '139.6' })

  // 手填改过：记成 amap_edited；手填的数不翻倍
  await page.getByTestId('car-card').click()
  // 改车补页：高德算的这条，切单程 / 往返时公里数照样按服务端规则跟着换（PR #7 Opus 建议 3）
  await expect(page.getByLabel('行驶公里数')).toHaveValue('279')
  await page.getByRole('tab', { name: '单程' }).click()
  await expect(page.getByLabel('行驶公里数')).toHaveValue('140')
  await page.getByRole('tab', { name: '往返' }).click()
  await expect(page.getByLabel('行驶公里数')).toHaveValue('279')
  await page.getByLabel('行驶公里数').fill('285')
  await page.getByTestId('save-car').click()
  await expect(page.getByTestId('car-card')).toContainText('285 公里')
  const after = await (await page.request.get(`/api/car-trips?month=${month}`)).json()
  expect(after.items[0]).toMatchObject({ km: '285', km_source: 'amap_edited' })
})

test('导航截图没传上后又改了公里数：点「先不传了」时改动也存上（同记一笔，PR #6 评审的同类位置）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await signUp(page, isMobile ? '13800000903' : '13800001003')
  const today = shanghaiToday()
  await page.goto('/car/new')
  await page.getByLabel('起点').fill('无锡')
  await page.getByLabel('终点').fill('苏州')
  await page.getByLabel('行驶公里数').fill('100')
  await page.getByLabel('工作内容').fill('送样品')
  await page.getByTestId('pick-nav').setInputFiles({ name: '导航.png', mimeType: 'image/png', buffer: PNG })
  await page.route('**/api/car-trips/*/attachments?*', (route) => route.abort('internetdisconnected'))
  await page.getByTestId('save-car').click()
  await expect(page.getByText('1 张没传上')).toBeVisible()
  await expect(page.getByRole('button', { name: '先不传了' })).toBeVisible()
  // 车补已经存上；这时又改了公里数
  await page.getByLabel('行驶公里数').fill('120')
  await page.getByRole('button', { name: '先不传了' }).click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const list = await (await page.request.get(`/api/car-trips?month=${today.slice(0, 7)}`)).json()
  expect(list.items).toHaveLength(1)
  expect(list.items[0]).toMatchObject({ km: '120', nav_count: 0, amount: '180.00' })
})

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

test('保存车补和传导航截图进行中：表单锁住，改不了也就丢不了（同记一笔，PR #6）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await signUp(page, isMobile ? '13800000904' : '13800001004')
  await page.goto('/car/new')
  await page.getByLabel('起点').fill('无锡')
  await page.getByLabel('终点').fill('苏州')
  await page.getByLabel('行驶公里数').fill('100')
  await page.getByLabel('工作内容').fill('送样品')
  await page.getByLabel('过路费（可选）').fill('35')
  await page.getByTestId('pick-nav').setInputFiles({ name: '导航.png', mimeType: 'image/png', buffer: PNG })
  // ① 车补本身的请求还没回来
  const save = await hold(page, '**/api/car-trips', 'POST')
  await page.getByTestId('save-car').click()
  await save.arrived
  await expect(page.getByLabel('过路费（可选）')).toBeDisabled()
  await expect(page.getByLabel('行驶公里数')).toBeDisabled()
  await expect(page.getByLabel('挂到哪个行程（可不挂）')).toBeDisabled()
  // ② 截图上传还没完
  const upload = await hold(page, '**/api/car-trips/*/attachments?*')
  save.release()
  await upload.arrived
  await expect(page.getByLabel('过路费（可选）')).toBeDisabled()
  await expect(page.getByLabel('工作内容')).toBeDisabled()
  upload.release()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const list = await (await page.request.get(`/api/car-trips?month=${shanghaiToday().slice(0, 7)}`)).json()
  expect(list.items[0]).toMatchObject({ km: '100', nav_count: 1, toll: { amount: '35.00' } })
})


/** 高德接口拦下来：起点「中山路」先给候选，带坐标的请求回单程 139.6；给了 gate 时成功响应等它放行 */
async function fakeAmap(page: Page, gate?: Promise<void>) {
  await page.route('**/api/config', (route) => route.fulfill({ json: { amap: true } }))
  const asked: Record<string, unknown>[] = []
  await page.route('**/api/amap/distance', async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>
    asked.push(body)
    if (body.origin === '中山路' && !body.origin_location)
      return route.fulfill({
        json: { status: 'choose', origin: { query: '中山路', candidates: [{ name: '江苏省无锡市梁溪区中山路', location: '120.30,31.57' }] }, destination: null },
      })
    if (gate) await gate
    return route.fulfill({
      json: {
        status: 'ok',
        origin: { name: String(body.origin), location: body.origin_location ?? '120.31,31.49' },
        destination: { name: '上海市', location: '121.47,31.23' },
        meters: 139550,
        oneway_km: '139.6',
        km_round_trip: '279',
        km_one_way: '140',
      },
    })
  })
  return asked
}

test('高德候选出来后改了起点：旧候选作废，不会把「中山路」的坐标配上「无锡」（PR #7 Codex 必须修 2 复现一）', async ({ page }, info) => {
  await signUp(page, info.project.name.startsWith('mobile') ? '13800000905' : '13800001005')
  const asked = await fakeAmap(page)
  await page.goto('/car/new')
  await page.getByLabel('起点').fill('中山路')
  await page.getByLabel('终点').fill('上海')
  await page.getByTestId('amap-button').click()
  await expect(page.getByTestId('amap-choose')).toBeVisible()
  await page.getByLabel('起点').fill('无锡')
  // 候选跟着作废：看不到、点不了，也没有发出「无锡 + 中山路坐标」的请求
  await expect(page.getByTestId('amap-choose')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '江苏省无锡市梁溪区中山路' })).toHaveCount(0)
  expect(asked.filter((b) => b.origin === '无锡' && b.origin_location)).toHaveLength(0)
  expect(await page.getByLabel('行驶公里数').inputValue()).toBe('')
})

test('高德还在算时手填公里数：公里框锁住，结果回来按当时的起点终点填（PR #7 Codex 必须修 2 复现二）', async ({ page }, info) => {
  await signUp(page, info.project.name.startsWith('mobile') ? '13800000906' : '13800001006')
  let release!: () => void
  const gate = new Promise<void>((r) => (release = r))
  await fakeAmap(page, gate)
  await page.goto('/car/new')
  await page.getByLabel('起点').fill('无锡')
  await page.getByLabel('终点').fill('上海')
  await page.getByLabel('行驶公里数').fill('50')
  await page.getByTestId('amap-button').click()
  await expect(page.getByTestId('amap-button')).toHaveText(/算中/)
  await expect(page.getByLabel('行驶公里数')).toBeDisabled()
  release()
  await expect(page.getByLabel('行驶公里数')).toBeEnabled()
  await expect(page.getByLabel('行驶公里数')).toHaveValue('279')

  // 算的过程中改了终点：这次结果作废，公里数不动
  let release2!: () => void
  const gate2 = new Promise<void>((r) => (release2 = r))
  await page.unroute('**/api/amap/distance')
  await fakeAmap(page, gate2)
  await page.getByLabel('行驶公里数').fill('100')
  await page.getByTestId('amap-button').click()
  await expect(page.getByLabel('行驶公里数')).toBeDisabled()
  await page.getByLabel('终点').fill('苏州')
  release2()
  await expect(page.getByLabel('行驶公里数')).toBeEnabled()
  await expect(page.getByLabel('行驶公里数')).toHaveValue('100')
})

test('改车补时保存请求还没回来：不能加导航截图（PR #7 两路必须修 1 复现）', async ({ page }, info) => {
  await signUp(page, info.project.name.startsWith('mobile') ? '13800000907' : '13800001007')
  const created = await page.request.post('/api/car-trips', {
    headers: { 'X-Requested-With': 'baoxiao' },
    data: { id: crypto.randomUUID(), start_date: shanghaiToday(), origin: '无锡', destination: '苏州', km: '100', work_content: '送样品', toll_amount: '' },
  })
  const car = (await created.json()) as { id: string }
  await page.goto(`/car/${car.id}`)
  await expect(page.getByRole('heading', { name: '改车补' })).toBeVisible()
  await page.getByLabel('行驶公里数').fill('120')
  const put = await hold(page, `**/api/car-trips/${car.id}`, 'PUT')
  await page.getByTestId('save-car').click()
  await put.arrived
  await expect(page.getByTestId('add-nav')).toBeDisabled()
  await expect(page.getByTestId('pick-nav')).toBeDisabled()
  put.release()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  const got = (await (await page.request.get(`/api/car-trips/${car.id}`)).json()) as { km: string; nav_count: number }
  expect(got).toMatchObject({ km: '120', nav_count: 0 })
})

test('改记账时保存请求还没回来：不能加附件（PR #7 Opus 老问题 1，共用的上传队列一起修）', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  await signUp(page, isMobile ? '13800000908' : '13800001008')
  const id = crypto.randomUUID()
  await page.request.post('/api/entries', {
    headers: { 'X-Requested-With': 'baoxiao' },
    data: { id, mode: 'local', client: '探针公司', date: shanghaiToday(), amt_office: '12.30' },
  })
  await page.goto(`/entries/${id}`)
  await expect(page.getByRole('heading', { name: '改一笔' })).toBeVisible()
  await page.getByLabel('办公费').fill('15')
  const put = await hold(page, `**/api/entries/${id}`, 'PUT')
  await page.getByTestId('save-entry').click()
  await put.arrived
  if (isMobile) {
    await expect(page.getByRole('button', { name: /从相册选/ })).toBeDisabled()
    await expect(page.getByTestId('pick-album')).toBeDisabled()
  } else {
    await expect(page.getByTestId('drop-zone')).toBeDisabled()
    await expect(page.getByTestId('pick-desk')).toBeDisabled()
  }
  put.release()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
})
