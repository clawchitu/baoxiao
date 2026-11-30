/*
 * 年度柱状图的显示小工具（只管显示，不算钱：金额都来自 /api/stats）。
 * 手机（390px 宽下 12 根柱每根约 27px）柱上的数字用简写，保留两位有效数字：
 * 不到 1000 写整数元（「865」），1000 起写一位小数的千元（「1.3千」），1 万起一位小数的万元（「1.2万」），
 * 10 万以上整数万元（「12万」）。0 不标。（4 位整数在 27px 里和隔壁挤在一起分不开。）
 * 电脑柱子宽，直接写整数元（「1,319」，barLabelWide）。
 * 原来 1000 起就写一位小数的万元：1000 到 1500 元都显示「0.1万」，误差太大（PR #9 Opus 建议 2）。
 */

/** "1234.56" → 123456（整数分）；格式不对当 0 */
export function toCents(value: string): number {
  const m = /^(\d+)(?:\.(\d{1,2}))?$/.exec(value.trim())
  if (!m) return 0
  return Number(m[1]) * 100 + Number((m[2] ?? '').padEnd(2, '0'))
}

function oneDecimal(x: number, unit: string): string {
  return `${String(x).replace(/\.0$/, '')}${unit}`
}

/** 手机柱上的简写金额；0 返回空串 */
export function barLabel(value: string): string {
  const cents = toCents(value)
  if (cents === 0) return ''
  if (cents < 100) return '<1'
  const yuan = Math.round(cents / 100)
  if (yuan < 1_000) return String(yuan)
  const qian = Math.round(yuan / 100) / 10
  if (qian < 10) return oneDecimal(qian, '千')
  const wan = Math.round(yuan / 1_000) / 10
  if (wan < 10) return oneDecimal(wan, '万')
  return `${Math.round(yuan / 10_000)}万`
}

/** 电脑柱上的金额：整数元，千分位；0 返回空串 */
export function barLabelWide(value: string): string {
  const cents = toCents(value)
  if (cents === 0) return ''
  if (cents < 100) return '<1'
  return Math.round(cents / 100).toLocaleString('en-US')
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
