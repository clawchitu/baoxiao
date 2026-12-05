/**
 * 每一笔的「自动计算」开关（PR-P，黄总 12/5）：开着 = 四项金额按每张票加总（amount_mode=attachments），
 * 关掉 = 四个框手填（manual），票只当附件。
 */
import { AMOUNT_FIELDS, type AmountField, type EntryDetail } from '@/api/ledger'
import { parseAmount } from './money'
import { amountValue, type PendingFile } from './uploadQueue'

export type Sums = Record<AmountField, number>

/** 金额字符串 → 整数分（服务端给的 "1557.00"、用户填的都走 parseAmount，不用浮点）；填错、空的算 0 */
export function cents(v: string | null | undefined): number {
  const p = parseAmount(v ?? '')
  return p.ok ? p.cents : 0
}

function zero(): Sums {
  return Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, 0])) as Sums
}

/**
 * 按票加总的四项（整数分）：服务端那一笔已经是按票汇总的，用它重算好的 amt_*（含已登记、没传完的）；
 * 服务端还是手填的（刚打开开关、还没保存），按已在服务端的每张票自己加。再加上还在本机、没登记的那几张。
 */
export function attachmentSums(server: Pick<EntryDetail, 'amount_mode' | 'attachments' | AmountField> | undefined, local: Pick<PendingFile, 'category' | 'amount'>[]): Sums {
  const out = zero()
  if (server?.amount_mode === 'attachments') for (const f of AMOUNT_FIELDS) out[f] = cents(server[f])
  else for (const a of server?.attachments ?? []) if (a.category && a.amount) out[a.category] += cents(a.amount)
  for (const p of local) out[p.category] += cents(amountValue(p.amount))
  return out
}

/** 自动 → 手动：四个框先填上当前按票加总的数（0 留空），用户再改 */
export function manualFromSums(sums: Sums): Record<AmountField, string> {
  return Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, sums[f] > 0 ? centsToPlain(sums[f]) : ''])) as Record<AmountField, string>
}

function centsToPlain(c: number): string {
  return `${Math.floor(c / 100)}.${String(c % 100).padStart(2, '0')}`
}

/** 手动 → 自动之前提示的那句（要确认）；没金额的票会标红、这一笔先算待补（PR #20 Opus 建议） */
export const BACK_TO_AUTO = '切回自动后，四项金额会按每张票重新计算，手填的数会被替换。没有金额的票会标红，这一笔会先算待补。'

/** 手动模式下去掉票时加的一句 */
export const MANUAL_NOTE = '手填的金额不会跟着变，请检查四个框。'
