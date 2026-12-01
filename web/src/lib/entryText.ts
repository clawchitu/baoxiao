import { AMOUNT_FIELDS, CATEGORY_SHORT, type Entry } from '@/api/ledger'

/** 一笔记账写成一句「南京江宁 · 住宿」的标题 */
export function entryTitle(e: Entry): string {
  const where = e.mode === 'trip' ? (e.trip?.region ?? '出差') : (e.client ?? '本地')
  const cats = AMOUNT_FIELDS.filter((f) => !/^0+(\.0+)?$/.test(e[f])).map((f) => CATEGORY_SHORT[f])
  return `${where} · ${cats.length ? cats.join('、') : '待补'}`
}
