/** e2e 小工具（PR-N）：新记的一笔金额按附件汇总，四个框只读；金额要记在某张发票 / 凭证上 */
import { expect, type Locator, type Page } from '@playwright/test'

export const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg==', 'base64')

/** 给一张附件那一行填类别和金额（回车 = 存这一张；待传的只记在本地） */
export async function fillRow(row: Locator, label: string, amount: string) {
  await row.getByLabel('类别').selectOption({ label })
  await row.getByLabel('金额', { exact: true }).fill(amount)
  await row.getByLabel('金额', { exact: true }).press('Enter')
}

/**
 * 加一张凭证照片并填类别、金额。saved：这一笔已经存过（选了就传）——等它传上、变成已传的那一行再填。
 */
export async function addVoucher(page: Page, label: string, amount: string, opts: { name?: string; saved?: boolean } = {}) {
  const rows = page.getByTestId('att-row')
  const n = await rows.count()
  await page.getByTestId('pick-desk').setInputFiles({ name: opts.name ?? '凭证.png', mimeType: 'image/png', buffer: PNG })
  await expect(rows).toHaveCount(n + 1)
  if (opts.saved) await expect(page.getByTestId('thumb-pending')).toHaveCount(0)
  const row = rows.nth(n)
  await fillRow(row, label, amount)
  return row
}
