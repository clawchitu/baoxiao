/*
 * 电子发票识别结果的小工具（PR-N）：一张发票的识别结果写到这张附件自己的类别和金额上，不再填进表单。
 */
import type { InvoiceParse } from '@/api/ledger'

/** 服务端没读完整个文件、什么都没填的原因 */
export function reasonText(r: InvoiceParse | null | undefined): string | null {
  if (r?.reason === 'pages') return '这个文件超过 20 页，没法确认里面只有一张票，没自动填，请对着发票填写'
  if (r?.reason === 'unreadable') return '这个文件没能完整读出来（可能是扫描件或文件太大），没自动填，请对着发票填写'
  // 铁路客票的退票、改签手续费票：票面上的原票价不是这张票的钱，金额不自动填（PR-R）
  if (r?.reason === 'rail_fee') return '这是退票/改签手续费，请按票上的手续费填写'
  return null
}

/** 这一笔里已经有同号的发票（已传的、或别的待传的）：同一笔里不让重复（服务端也拦，409 duplicate_invoice） */
export function duplicateInEntry(no: string | null | undefined, others: (string | null | undefined)[]): boolean {
  return !!no && others.some((x) => x === no)
}

export function monthDay(d: string): string {
  return `${Number(d.slice(5, 7))}月${Number(d.slice(8, 10))}日`
}
