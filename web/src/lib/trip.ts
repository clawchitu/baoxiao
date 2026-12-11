/** 行程表单的校验（和服务端 app/routes/trips.py 一致）。 */
import type { TripInput } from '@/api/ledger'
import { isDate } from '@/lib/dates'

export interface TripDraft {
  region: string
  start_date: string
  end_date: string
  /** 选填的行程摘要（PR-U）：导出时写在这个行程第一行的摘要格 */
  summary: string
}

export function validateTrip(d: TripDraft): { input?: TripInput; errors: Partial<Record<keyof TripDraft, string>> } {
  const errors: Partial<Record<keyof TripDraft, string>> = {}
  const region = d.region.trim()
  if (!region) errors.region = '请填出差地点'
  else if (region.length > 50) errors.region = '出差地点最多 50 个字'
  if (!isDate(d.start_date)) errors.start_date = '请选出发日期'
  if (d.end_date && !isDate(d.end_date)) errors.end_date = '返回日期不对'
  else if (d.end_date && isDate(d.start_date) && d.end_date < d.start_date) errors.end_date = '返回日期不能早于出发日期'
  const summary = d.summary.trim()
  if (summary.length > 100) errors.summary = '摘要最多 100 个字'
  if (Object.keys(errors).length) return { errors }
  return { input: { region, start_date: d.start_date, end_date: d.end_date || d.start_date, summary }, errors }
}
