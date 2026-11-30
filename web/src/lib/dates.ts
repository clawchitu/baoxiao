/** 日期：一律 YYYY-MM-DD 字符串，「今天」按 Asia/Shanghai（plan.md L6-8），和手机所在时区无关。 */

const TZ = 'Asia/Shanghai'
const WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

export function todayShanghai(now: Date = new Date()): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' }).format(now)
}

export function isDate(s: string): boolean {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s)
  if (!m) return false
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]))
  return d.getUTCFullYear() === +m[1] && d.getUTCMonth() === +m[2] - 1 && d.getUTCDate() === +m[3]
}

function parts(s: string): [number, number, number] {
  const [y, m, d] = s.split('-').map(Number)
  return [y, m, d]
}

/** 2026-11-10 → 11.10 */
export function shortDate(s: string): string {
  const [, m, d] = parts(s)
  return `${m}.${d}`
}

/** 行程起止：11.10–11.13；同一天只写一个 */
export function dateRange(start: string, end: string): string {
  return start === end ? shortDate(start) : `${shortDate(start)}–${shortDate(end)}`
}

/** 2026-11-10 → 11月10日 周二 */
export function dayLabel(s: string): string {
  const [y, m, d] = parts(s)
  const w = new Date(Date.UTC(y, m - 1, d)).getUTCDay()
  return `${m}月${d}日 ${WEEK[w]}`
}

/** 2026-11 → 2026 年 11 月 */
export function monthLabel(month: string): string {
  const [y, m] = month.split('-').map(Number)
  return `${y} 年 ${m} 月`
}

/** 2026-11 → 11 月 */
export function monthShort(month: string): string {
  return `${Number(month.split('-')[1])} 月`
}

export function monthOf(date: string): string {
  return date.slice(0, 7)
}

export function addMonths(month: string, n: number): string {
  const [y, m] = month.split('-').map(Number)
  const idx = y * 12 + (m - 1) + n
  return `${Math.floor(idx / 12)}-${String((idx % 12) + 1).padStart(2, '0')}`
}

export function isMonth(s: string | null | undefined): s is string {
  return !!s && /^20\d{2}-(0[1-9]|1[0-2])$/.test(s) // 和服务端一致：2000–2099
}

/** 起止之间的每一天（含两头）；超过 limit 天返回 null（不出日期快捷按钮） */
export function daysBetween(start: string, end: string, limit = 14): string[] | null {
  const [y1, m1, d1] = parts(start)
  const [y2, m2, d2] = parts(end)
  const a = Date.UTC(y1, m1 - 1, d1)
  const b = Date.UTC(y2, m2 - 1, d2)
  const n = Math.round((b - a) / 86_400_000)
  if (n < 0 || n + 1 > limit) return null
  return Array.from({ length: n + 1 }, (_, i) => new Date(a + i * 86_400_000).toISOString().slice(0, 10))
}

export function inRange(date: string, start: string, end: string): boolean {
  return date >= start && date <= end
}
