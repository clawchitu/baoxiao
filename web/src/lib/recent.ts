import type { CarTrip } from '@/api/car'
import type { Entry } from '@/api/ledger'

export type RecentItem = { kind: 'entry'; at: string; entry: Entry } | { kind: 'car'; at: string; car: CarTrip }

/** 首页「最近记的」：记账和车补按建立时间并成一列，新的在前。两份各自已是最近的 limit 条，并完再取前 limit 条不会漏 */
export function mergeRecent(entries: Entry[], cars: CarTrip[], limit = 5): RecentItem[] {
  const all: RecentItem[] = [
    ...entries.map((entry) => ({ kind: 'entry' as const, at: entry.created_at, entry })),
    ...cars.map((car) => ({ kind: 'car' as const, at: car.created_at, car })),
  ]
  // Date.parse 只到毫秒；同一毫秒的再比原文（服务端给的是同一时区、带微秒的 ISO 时间）
  return all.sort((a, b) => Date.parse(b.at) - Date.parse(a.at) || (a.at < b.at ? 1 : a.at > b.at ? -1 : 0)).slice(0, limit)
}
