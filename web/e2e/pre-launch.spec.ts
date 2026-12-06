/*
 * 上线前两处修复（PR-E）：
 * - iOS 加到主屏的独立窗口：结果页的下载按钮链到免登录链接 /d/<令牌>，不登录也能下（PR #8 Opus 建议 2）；
 *   普通浏览器仍是带登录的下载地址。（PR-S 以后：只有不能分享文件的老系统才走这条。）
 * - PR-S：独立窗口能分享文件时，zip 和单独文件的按钮都改成「保存」，点了直接分享预取好的文件，不带 title。
 */
import { randomUUID } from 'node:crypto'
import { deflateSync } from 'node:zlib'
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
  return `138000${project.startsWith('mobile') ? '009' : '010'}${80 + n}`
}


test('加到主屏的独立窗口、不能分享文件的老系统：下载按钮链到免登录链接，不登录也能下', async ({ page }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  if (isMobile) {
    // 模拟 iOS 主屏独立窗口（navigator.standalone），且不能分享文件
    await page.addInitScript(() => {
      Object.defineProperty(Navigator.prototype, 'standalone', { get: () => true, configurable: true })
      Object.defineProperty(Navigator.prototype, 'canShare', { value: () => false, configurable: true })
    })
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


test('加到主屏的独立窗口能分享文件：按钮都是「保存」，分享预取好的文件、不带 title；分享失败提示用复制链接', async ({ page }, info) => {
  test.skip(!info.project.name.startsWith('mobile'), '独立窗口只在 iOS 上有')
  await page.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, 'standalone', { get: () => true, configurable: true })
    const w = window as unknown as { __shared: unknown[]; __shareFail: boolean }
    w.__shared = []
    w.__shareFail = false
    Object.defineProperty(Navigator.prototype, 'canShare', { value: (d: ShareData) => !!d.files?.length, configurable: true })
    Object.defineProperty(Navigator.prototype, 'share', {
      configurable: true,
      value: async (d: ShareData) => {
        if (w.__shareFail) throw new DOMException('no', 'NotAllowedError')
        const files = await Promise.all((d.files ?? []).map(async (f) => ({ name: f.name, type: f.type, size: f.size, head: Array.from(new Uint8Array(await f.slice(0, 2).arrayBuffer())) })))
        w.__shared.push({ keys: Object.keys(d), files })
      },
    })
  })
  await signUp(page, phoneFor(info.project.name, 10))
  const today = shanghaiToday()
  const month = today.slice(0, 7)
  await localEntry(page, today)
  const gen = await page.request.post(`/api/settle/${month}/generate`, { headers: W, data: { id: randomUUID(), remark: '' } })
  expect(gen.status()).toBe(201)
  const s = await gen.json()
  const linkCalls: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url().includes('/link')) linkCalls.push(r.url())
  })
  const popups: string[] = []
  page.on('popup', (p) => popups.push(p.url()))
  await page.goto(`/settlements/${s.id}`)
  const zip = page.getByTestId('download-zip')
  const xlsx = page.getByTestId('download-xlsx')
  await expect(zip).toHaveText('保存报销包 zip')
  await expect(xlsx).toHaveText(/报销单\.xlsx$/)
  await expect(zip).not.toHaveAttribute('href', /.*/)
  await expect(page.getByTestId('save-how')).toContainText('存储到“文件”')
  await expect(page.getByTestId('share')).toHaveCount(0)
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-standalone-save.png`, fullPage: true })

  await zip.click()
  await expect(page.getByTestId('download-hint')).toContainText('打开「文件」App')
  await xlsx.click()
  const shared = (await page.evaluate(() => (window as unknown as { __shared: unknown[] }).__shared)) as { keys: string[]; files: { name: string; type: string; size: number; head: number[] }[] }[]
  expect(shared).toHaveLength(2)
  for (const x of shared) expect(x.keys).toEqual(['files'])
  expect(shared[0].files).toHaveLength(1)
  expect(shared[0].files[0]).toMatchObject({ name: `报销包_${month}.zip`, type: 'application/zip', head: [0x50, 0x4b] })
  expect(shared[1].files[0]).toMatchObject({ name: `科希家报销单_${month}.xlsx`, type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', head: [0x50, 0x4b] })
  expect(shared[0].files[0].size).toBeGreaterThan(100)
  // 独立窗口能分享时不建免登录链接，也不打开新窗口
  expect(linkCalls).toEqual([])

  await page.evaluate(() => ((window as unknown as { __shareFail: boolean }).__shareFail = true))
  await zip.click()
  await expect(page.getByRole('alert').filter({ hasText: '没能打开分享' })).toContainText('复制下载链接')

  // 预取失败（比如网络断了）：点 xlsx 只提示用复制链接，不分享、不开新窗口
  await page.route(/\/api\/settlements\/[^/]+\/download\?file=xlsx/, (r) => r.fulfill({ status: 500, body: 'x' }))
  await page.reload()
  await expect(zip).toHaveText('保存报销包 zip')
  await expect(xlsx).toBeEnabled()
  await xlsx.click()
  await expect(page.getByRole('alert').filter({ hasText: '没取到' })).toContainText('粘贴到 Safari')
  expect(await page.evaluate(() => (window as unknown as { __shared: unknown[] }).__shared.length)).toBe(0)
  expect(popups).toEqual([])
  expect(linkCalls).toEqual([])
})


test('加到主屏的独立窗口：点附件缩略图在窗口内弹窗里看，不新开 Safari 页（Safari 那边没登录）', async ({ page, context }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  test.skip(!isMobile, '独立窗口只在 iOS 上有')
  await page.addInitScript(() => Object.defineProperty(Navigator.prototype, 'standalone', { get: () => true, configurable: true }))
  await signUp(page, phoneFor(info.project.name, 3))
  const id = randomUUID()
  const r = await page.request.post('/api/entries', { headers: W, data: { id, mode: 'local', client: '示例公司', date: shanghaiToday(), amt_office: '10' } })
  expect(r.status()).toBe(201)
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==', 'base64')
  const up = await page.request.post(`/api/entries/${id}/attachments?id=${randomUUID()}&kind=other&name=a.png`, { headers: { ...W, 'Content-Type': 'image/png' }, data: png })
  expect(up.status()).toBe(201)
  await page.goto(`/entries/${id}`)
  const pages = context.pages().length
  await page.getByTestId('thumb-open').first().click()
  await expect(page.getByTestId('full-viewer')).toBeVisible()
  await expect(page.getByTestId('viewer-img')).toBeVisible()
  expect(context.pages().length).toBe(pages)
})


const PNG1 = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==', 'base64')

test('记一笔：刚选还没保存的图片点缩略图全屏预览，能关，表单内容还在；× 和「这是发票」不会打开预览', async ({ page }, info) => {
  await signUp(page, phoneFor(info.project.name, 4))
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('预览测试公司')
  await page.getByLabel('摘要（可不填）').fill('预览摘要')
  const picker = info.project.name.startsWith('mobile') ? 'pick-album' : 'pick-desk'
  await page.getByTestId(picker).setInputFiles({ name: 'shot.png', mimeType: 'image/png', buffer: PNG1 })
  const thumb = page.getByTestId('thumb-pending')
  await expect(thumb).toBeVisible()
  // 「这是发票」切类型、不打开预览
  await thumb.getByRole('button', { name: /这是发票|改成发票/ }).click()
  await expect(page.getByTestId('full-viewer')).toHaveCount(0)
  // 点图片：全屏预览
  await thumb.getByTestId('thumb-open').click()
  await expect(page.getByTestId('full-viewer')).toBeVisible()
  await expect(page.getByTestId('viewer-img')).toBeVisible()
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-viewer-pending.png` })
  await page.getByTestId('viewer-close').click()
  await expect(page.getByTestId('full-viewer')).toHaveCount(0)
  await expect(page.getByLabel('客户')).toHaveValue('预览测试公司')
  await expect(page.getByLabel('摘要（可不填）')).toHaveValue('预览摘要')
  // × 删掉这张、不打开预览
  await thumb.getByRole('button', { name: /删除/ }).click()
  await expect(page.getByTestId('full-viewer')).toHaveCount(0)
})

test('记车补：刚加的导航截图点缩略图全屏预览，能关，表单内容还在', async ({ page }, info) => {
  await signUp(page, phoneFor(info.project.name, 5))
  await page.goto('/car/new')
  await page.getByLabel('起点').fill('无锡')
  await page.getByTestId('pick-nav').setInputFiles({ name: 'nav.png', mimeType: 'image/png', buffer: PNG1 })
  const thumb = page.getByTestId('nav-thumbs').getByTestId('thumb-pending')
  await expect(thumb).toBeVisible()
  await thumb.getByTestId('thumb-open').click()
  await expect(page.getByTestId('viewer-img')).toBeVisible()
  await page.getByTestId('viewer-close').click()
  await expect(page.getByTestId('full-viewer')).toHaveCount(0)
  await expect(page.getByLabel('起点')).toHaveValue('无锡')
})

/** 合成的 n 页 PDF（标准字体 Helvetica，每页写「Page i」和一个金额），xref 偏移照实算 */
function multiPagePdf(n: number, cjk = false): Buffer {
  const objs: string[] = []
  const kids = Array.from({ length: n }, (_, i) => `${4 + 2 * i} 0 R`).join(' ')
  objs[1] = '<< /Type /Catalog /Pages 2 0 R >>'
  objs[2] = `<< /Type /Pages /Kids [${kids}] /Count ${n} >>`
  // cjk：不嵌字体的中文（STSong-Light + UniGB-UCS2-H，老式电子发票常见），要 pdf.js 的内置 CMap 才画得出来
  objs[3] = cjk
    ? '<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H /DescendantFonts [ << /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /DW 1000 >> ] >>'
    : '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'
  for (let i = 0; i < n; i++) {
    const stream = cjk
      ? 'BT /F1 48 Tf 72 700 Td <4EF77A0E54088BA1> Tj ET' // 价税合计
      : `BT /F1 36 Tf 72 700 Td (Page ${i + 1}) Tj ET BT /F1 24 Tf 72 640 Td (Total 128.00) Tj ET`
    objs[4 + 2 * i] = `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents ${5 + 2 * i} 0 R >>`
    objs[5 + 2 * i] = `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`
  }
  let out = '%PDF-1.4\n'
  const offsets: number[] = []
  for (let k = 1; k < objs.length; k++) {
    offsets[k] = out.length
    out += `${k} 0 obj\n${objs[k]}\nendobj\n`
  }
  const xref = out.length
  out += `xref\n0 ${objs.length}\n0000000000 65535 f \n`
  for (let k = 1; k < objs.length; k++) out += `${String(offsets[k]).padStart(10, '0')} 00000 n \n`
  out += `trailer\n<< /Size ${objs.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`
  return Buffer.from(out, 'latin1')
}

/**
 * 记下页面上的 CSP 拦截（pdf.js 的 worker、字体等都不能被拦），以及 pdf.js 退回「假 worker」（在主线程里跑）的警告。
 * 唯一放过的：主 bundle（/assets/index-*.js）里 zod 启动时用 new Function 探测能不能 JIT（自己 catch 住，早就有）。
 * 控制台也只放过来自主 bundle 的那条 eval 拦截；worker 里的拦截不会传到页面的 document，靠控制台这条兜着。
 */
const ZOD_PROBE = /\/assets\/index-[^/]*\.js$/
async function watchCsp(page: Page) {
  const warnings: string[] = []
  page.on('console', (m) => {
    const t = m.text()
    if (!/fake worker|Content Security Policy|unsafe-eval|wasm-unsafe-eval|Refused to/i.test(t)) return
    const zod = /'unsafe-eval'/.test(t) && !/wasm/i.test(t) && ZOD_PROBE.test(m.location().url)
    if (!zod) warnings.push(`${t} @ ${m.location().url}`)
  })
  await page.addInitScript((src) => {
    const re = new RegExp(src)
    const w = window as unknown as { __csp: string[] }
    w.__csp = []
    document.addEventListener('securitypolicyviolation', (e) => {
      if (!(e.blockedURI === 'eval' && re.test(e.sourceFile))) w.__csp.push(`${e.violatedDirective} ${e.blockedURI} ${e.sourceFile}`)
    })
  }, ZOD_PROBE.source)
  return async () => [...(await page.evaluate(() => (window as unknown as { __csp: string[] }).__csp)), ...warnings]
}

async function expectPdfPages(page: Page, n: number) {
  await expect(page.getByTestId('full-viewer')).toBeVisible()
  await expect(page.getByTestId('pdf-page')).toHaveCount(n)
  for (let i = 0; i < n; i++) await expect(page.getByTestId('pdf-page').nth(i)).toHaveAttribute('data-rendered', 'ok')
  await expect(page.getByTestId('pdf-page-count')).toHaveText(`共 ${n} 页`)
}

test('PDF 预览（PR-L）：刚选的两页 PDF 在弹窗里两页都画出来、能滚到最后一页、能放大；关掉表单还在；OFD 只提示', async ({ page }, info) => {
  const csp = await watchCsp(page)
  await signUp(page, phoneFor(info.project.name, 6))
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('PDF 预览公司')
  await page.getByLabel('摘要（可不填）').fill('PDF 摘要')
  const picker = info.project.name.startsWith('mobile') ? 'pick-pdf' : 'pick-desk'
  await page.getByTestId(picker).setInputFiles({ name: '两页.pdf', mimeType: 'application/pdf', buffer: multiPagePdf(2) })
  await page.getByTestId('thumb-pending').getByTestId('thumb-open').click()
  await expectPdfPages(page, 2)
  const last = page.getByTestId('pdf-page').nth(1)
  await last.scrollIntoViewIfNeeded()
  await expect(last).toBeInViewport()
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-pdf-pending-page2.png` })
  await page.getByTestId('pdf-zoom-in').click()
  await expect(page.getByTestId('pdf-scroll')).toHaveAttribute('data-zoom', '1.5')
  await expect(page.getByTestId('pdf-page').first()).toHaveAttribute('data-rendered', 'ok')
  await page.getByTestId('pdf-scroll').evaluate((el) => el.scrollTo(0, 0))
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-pdf-pending-zoom.png` })
  await page.getByTestId('viewer-close').click()
  await expect(page.getByTestId('full-viewer')).toHaveCount(0)
  await expect(page.getByLabel('客户')).toHaveValue('PDF 预览公司')
  await expect(page.getByLabel('摘要（可不填）')).toHaveValue('PDF 摘要')

  await page.getByTestId(picker).setInputFiles({ name: '全电.ofd', mimeType: 'application/ofd', buffer: Buffer.from('PK\x03\x04') })
  await page.getByTestId('thumb-pending').filter({ hasText: 'OFD' }).getByTestId('thumb-open').click()
  await expect(page.getByTestId('viewer-ofd')).toHaveText('OFD 文件暂不支持预览')
  await page.getByTestId('viewer-close').click()
  await expect(page.getByLabel('客户')).toHaveValue('PDF 预览公司')
  expect(await csp()).toEqual([])
})

test('PDF 预览（PR-L）：已存好的两页 PDF 带登录取回，两页都画出来', async ({ page }, info) => {
  const csp = await watchCsp(page)
  await signUp(page, phoneFor(info.project.name, 7))
  const id = randomUUID()
  const r = await page.request.post('/api/entries', { headers: W, data: { id, mode: 'local', client: '示例公司', date: shanghaiToday(), amt_office: '10' } })
  expect(r.status()).toBe(201)
  const up = await page.request.post(`/api/entries/${id}/attachments?id=${randomUUID()}&kind=invoice&name=${encodeURIComponent('两页.pdf')}`, {
    headers: { ...W, 'Content-Type': 'application/pdf' },
    data: multiPagePdf(2),
  })
  expect(up.status()).toBe(201)
  await page.goto(`/entries/${id}`)
  await page.getByTestId('thumb-open').first().click()
  await expectPdfPages(page, 2)
  await page.getByTestId('pdf-page').nth(1).scrollIntoViewIfNeeded()
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-pdf-saved.png` })
  await page.getByTestId('viewer-close').click()
  await expect(page.getByTestId('full-viewer')).toHaveCount(0)
  expect(await csp()).toEqual([])
})

test('PDF 预览（PR-L）：没嵌字体的中文 PDF（要内置 CMap）也画得出字', async ({ page }, info) => {
  const csp = await watchCsp(page)
  await signUp(page, phoneFor(info.project.name, 8))
  await page.goto('/new?mode=local')
  const picker = info.project.name.startsWith('mobile') ? 'pick-pdf' : 'pick-desk'
  await page.getByTestId(picker).setInputFiles({ name: '中文.pdf', mimeType: 'application/pdf', buffer: multiPagePdf(1, true) })
  await page.getByTestId('thumb-pending').getByTestId('thumb-open').click()
  await expectPdfPages(page, 1)
  // 画布上有深色像素（字），不是一张白纸
  const dark = await page.getByTestId('pdf-page').evaluate((c: HTMLCanvasElement) => {
    const d = c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data
    let n = 0
    for (let i = 0; i < d.length; i += 4) if (d[i] < 128 && d[i + 3] > 0) n++
    return n
  })
  expect(dark).toBeGreaterThan(100)
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-pdf-cjk.png` })
  expect(await csp()).toEqual([])
})

/** 一页 PDF：一行字 + 一张 Flate 压缩的 12000×12000 灰度纯色图（文件约 150 KB，解码要 144 MB 以上） */
function hugeImagePdf(): Buffer {
  const side = 12000
  const img = deflateSync(Buffer.alloc(side * side, 0x80), { level: 9 })
  const text = 'BT /F1 24 Tf 72 760 Td (Huge image) Tj ET q 500 0 0 500 50 200 cm /Im1 Do Q'
  const parts: Buffer[] = []
  const offsets: number[] = []
  let len = 0
  const push = (b: Buffer | string) => {
    const buf = typeof b === 'string' ? Buffer.from(b, 'latin1') : b
    parts.push(buf)
    len += buf.length
  }
  const obj = (k: number, body: (Buffer | string)[]) => {
    offsets[k] = len
    push(`${k} 0 obj\n`)
    body.forEach(push)
    push('\nendobj\n')
  }
  push('%PDF-1.4\n')
  obj(1, ['<< /Type /Catalog /Pages 2 0 R >>'])
  obj(2, ['<< /Type /Pages /Kids [4 0 R] /Count 1 >>'])
  obj(3, ['<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'])
  obj(4, ['<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> /XObject << /Im1 6 0 R >> >> /Contents 5 0 R >>'])
  obj(5, [`<< /Length ${text.length} >>\nstream\n${text}\nendstream`])
  obj(6, [`<< /Type /XObject /Subtype /Image /Width ${side} /Height ${side} /ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode /Length ${img.length} >>\nstream\n`, img, '\nendstream'])
  const xref = len
  push(`xref\n0 7\n0000000000 65535 f \n`)
  for (let k = 1; k <= 6; k++) push(`${String(offsets[k]).padStart(10, '0')} 00000 n \n`)
  push(`trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`)
  return Buffer.concat(parts)
}

test('PDF 预览（PR-L）：本机超过 15 MB 的文件不读进内存，提示太大；内嵌超大图片的 PDF 跳过那张图、页面照画', async ({ page }, info) => {
  const csp = await watchCsp(page)
  await signUp(page, phoneFor(info.project.name, 9))
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('大文件公司')
  const picker = info.project.name.startsWith('mobile') ? 'pick-pdf' : 'pick-desk'
  const big = Buffer.alloc(15 * 1024 * 1024 + 1, 0x20)
  big.write('%PDF-1.4\n')
  await page.getByTestId(picker).setInputFiles({ name: '大.pdf', mimeType: 'application/pdf', buffer: big })
  await page.getByTestId('thumb-pending').filter({ hasText: '大.pdf' }).getByTestId('thumb-open').click()
  await expect(page.getByTestId('viewer-pdf-failed')).toContainText('文件太大，不能预览')
  await page.getByTestId('viewer-close').click()

  const huge = hugeImagePdf()
  expect(huge.length).toBeLessThan(1024 * 1024)
  await page.getByTestId(picker).setInputFiles({ name: '大图.pdf', mimeType: 'application/pdf', buffer: huge })
  await page.getByTestId('thumb-pending').filter({ hasText: '大图.pdf' }).getByTestId('thumb-open').click()
  await expectPdfPages(page, 1)
  // 那张图被 maxImageSize 跳过：图所在位置（PDF 坐标 300,450）是白的，不是 0x80 的灰
  const px = await page.getByTestId('pdf-page').evaluate((c: HTMLCanvasElement) => {
    const d = c.getContext('2d')!.getImageData(Math.round((c.width * 300) / 595), Math.round((c.height * (842 - 450)) / 842), 1, 1).data
    return d[0]
  })
  expect(px).toBe(255)
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-pdf-huge-image.png` })
  await page.getByTestId('viewer-close').click()
  await expect(page.getByLabel('客户')).toHaveValue('大文件公司')
  expect(await csp()).toEqual([])
})
