/*
 * 先记后补（黄总 12/1 反馈，PR-G）：手机视口一条。只传一张图、不填金额 → 账本里有「待补」→ 结算页提示并要确认 →
 * 点进去补金额 → 提示消失。
 */
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { createAdmin } from './cli'
import { fillRow } from './helpers'

const PASSWORD = 'e2e-password-1'
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==', 'base64')
const W = { 'X-Requested-With': 'baoxiao' }

function shanghaiToday(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date())
}

test('不填金额存为待补，结算页提示、确认后生成，补上金额后提示消失', async ({ page }, info) => {
  test.skip(!info.project.name.startsWith('mobile'), '手机视口一条就够')
  const link = createAdmin('13800001201', '测试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: '你好，测试员' })).toBeVisible()
  const today = shanghaiToday()
  const month = today.slice(0, 7)
  // 另有一笔正常的，结算有内容可生成
  await page.request.post('/api/entries', { headers: W, data: { id: randomUUID(), mode: 'local', client: '正常公司', date: today, amt_entertain: '50' } })

  // 1. 只传一张图、不填金额：按钮「先存为待补」
  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('待补公司')
  await page.getByTestId('pick-album').setInputFiles({ name: 'IMG_0001.jpg', mimeType: 'image/jpeg', buffer: PNG })
  await expect(page.getByTestId('save-entry')).toHaveText('先存为待补')
  await page.getByTestId('save-entry').click()
  await expect(page.getByText('已存为待补，记得补金额')).toBeVisible()

  // 2. 账本：这一笔标「待补」，页头「有 1 笔待补」
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  await expect(page.getByTestId('pending-line')).toContainText('待补金额')
  await expect(page.getByTestId('ledger-pending')).toHaveText('有 1 笔待补 ›')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-pending-ledger.png`, fullPage: true })

  // 3. 结算页：黄色提示逐条列出；点生成先确认
  await page.goto(`/settle/${month}`)
  const note = page.getByTestId('pending-note')
  await expect(note).toContainText('还有 1 笔没填金额（待补），不会算进这次报销单，发票也不打包')
  await expect(note).toContainText('待补公司')
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-pending-settle.png`, fullPage: true })
  await page.getByTestId('generate').click()
  await expect(page.getByRole('dialog')).toContainText('还有 1 笔待补，确定先不算它们？')
  await page.getByTestId('pending-confirm').click()
  await expect(page).toHaveURL(/\/settlements\//)

  // 4. 回结算页点进去补金额：提示消失
  await page.goto(`/settle/${month}`)
  await page.getByTestId('pending-note').getByRole('link', { name: /待补公司/ }).click()
  await expect(page.getByRole('heading', { name: '改一笔' })).toBeVisible()
  // 金额记在那张照片上（PR-N）：填了类别和金额就计入
  await fillRow(page.getByTestId('att-row'), '办公费', '20')
  await expect(page.getByTestId('save-entry')).toHaveText('保存 · 共 ¥20.00')
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()
  await page.goto(`/settle/${month}`)
  await expect(page.getByTestId('settle-total')).toHaveText('¥70.00')
  await expect(page.getByTestId('pending-note')).toHaveCount(0)
})

test('选 PDF 电子发票：金额和类别写到这张发票上；同一张再传提示「已经传过」', async ({ page }, info) => {
  test.skip(!info.project.name.startsWith('mobile'), '手机视口一条就够')
  const link = createAdmin('13800001202', '测试员')
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ''))
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: '你好，测试员' })).toBeVisible()
  // 合成发票（虚构数据）：住宿费、价税合计 285.15、开票日期 2026-11-23，二维码对得上
  const pdf = { name: '电子发票.pdf', mimeType: 'application/pdf', buffer: readFileSync(new URL('../../server/tests/fixtures/invoice_synthetic.pdf', import.meta.url)) }

  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('发票测试公司')
  await page.getByTestId('pick-pdf').setInputFiles(pdf)
  await expect(page.getByTestId('invoice-filled')).toContainText('住宿 ¥285.15')
  await expect(page.getByTestId('sum-amt_lodging')).toHaveText('285.15')
  await expect(page.getByTestId('att-row').getByLabel('类别')).toHaveValue('amt_lodging')
  await expect(page.locator('#entry-date')).toHaveValue('2026-11-23')
  await expect(page.getByTestId('invoice-mismatch')).toHaveCount(0)
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}-invoice-autofill.png`, fullPage: true })
  await page.getByTestId('save-entry').click()
  await expect(page.getByRole('heading', { name: '账本' })).toBeVisible()

  await page.goto('/new?mode=local')
  await page.getByLabel('客户').fill('发票测试公司')
  await page.getByTestId('pick-pdf').setInputFiles(pdf)
  await expect(page.getByTestId('invoice-duplicate')).toContainText('这张发票已经传过（11月23日那笔）')
})
