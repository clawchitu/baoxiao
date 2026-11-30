/*
 * 车补表单的输入解析（和服务端 app/car.py 一致）。前端不算钱：金额一律来自 /api/rules/car-amount 或车补接口。
 */

export const WORK_MAX = 20 // plan.md L6-2：车补单「工作内容」列窄，限 20 字
export const REMARK_MAX = 50
export const PLACE_MAX = 50
export const KM_MAX = 99999.9

export type KmParse = { ok: true; value: string } | { ok: false; error: string }

function toHalfWidth(s: string): string {
  return s.replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0)).replace(/[．。]/g, '.')
}

/**
 * 公里数：最多一位小数、大于 0、不超过 99999.9。全角数字、首尾空格、末尾的「公里」「km」都能认。
 * 返回规范写法（去掉前导 0 和多余的「.0」）：「279」「139.5」。手填的按填的算，不翻倍。
 */
export function parseKm(raw: string): KmParse {
  const s = toHalfWidth(raw)
    .trim()
    .replace(/\s*(公里|km|KM|Km)$/, '')
  if (s === '') return { ok: false, error: '请填公里数' }
  if (s.startsWith('-') || s.startsWith('−')) return { ok: false, error: '公里数要大于 0' }
  const m = /^(\d+)(?:\.(\d*))?$/.exec(s.startsWith('.') ? `0${s}` : s)
  if (!m) return { ok: false, error: '公里数要填数字' }
  const [, int, frac = ''] = m
  if (frac.length > 1) return { ok: false, error: '公里数最多一位小数' }
  const intPart = int.replace(/^0+(?=\d)/, '')
  if (intPart.length > 5) return { ok: false, error: '公里数太大了' }
  if (Number(intPart) === 0 && Number(frac || '0') === 0) return { ok: false, error: '公里数要大于 0' }
  return { ok: true, value: frac && frac !== '0' ? `${intPart}.${frac}` : intPart }
}

/** 字数（按 Unicode 字符数，和服务端 Python 的 len 一致） */
export function charCount(s: string): number {
  return Array.from(s.trim()).length
}

export function workContentError(raw: string): string | undefined {
  const n = charCount(raw)
  if (n === 0) return '请填工作内容'
  if (n > WORK_MAX) return `工作内容最多 ${WORK_MAX} 个字（现在 ${n} 个）`
  return undefined
}

/** 「无锡-上海（往返）」 */
export function placeText(origin: string, destination: string, roundTrip: boolean): string {
  return `${origin}-${destination}（${roundTrip ? '往返' : '单程'}）`
}
