/*
 * 年度柱状图的显示小工具（只管显示，不算钱：金额都来自 /api/stats）。
 * 390px 宽下 12 根柱每根约 27px，柱上的数字用简写：不到 1 万写整数元（「8650」），
 * 1 万到 10 万写一位小数的万元（「1.2万」），10 万以上写整数万元（「12万」）。0 不标。
 */

/** "1234.56" → 123456（整数分）；格式不对当 0 */
export function toCents(value: string): number {
  const m = /^(\d+)(?:\.(\d{1,2}))?$/.exec(value.trim())
  if (!m) return 0
  return Number(m[1]) * 100 + Number((m[2] ?? '').padEnd(2, '0'))
}

/** 柱上的简写金额；0 返回空串 */
export function barLabel(value: string): string {
  const cents = toCents(value)
  if (cents === 0) return ''
  if (cents < 100) return '<1'
  const yuan = Math.round(cents / 100)
  if (yuan < 10_000) return String(yuan)
  const wan = Math.round(yuan / 1_000) / 10 // 一位小数
  if (wan < 10) return `${String(wan).replace(/\.0$/, '')}万`
  return `${Math.round(yuan / 10_000)}万`
}

/** 每根柱的高度（占图高的百分比）：按当年最大的月份算；有数的月份至少 4%，看得见 */
export function barHeights(values: string[]): number[] {
  const cents = values.map(toCents)
  const max = Math.max(0, ...cents)
  return cents.map((c) => (c === 0 || max === 0 ? 0 : Math.max(4, Math.round((c / max) * 100))))
}

export function isYear(s: string | null | undefined): s is string {
  return !!s && /^20\d{2}$/.test(s) // 和服务端一致：2000–2099
}
