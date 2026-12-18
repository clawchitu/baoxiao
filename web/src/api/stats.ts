/** 统计（server/app/routes/stats.py）：只看自己的；金额都是服务端算好的字符串，前端不算钱。 */
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api } from './client'

export interface MonthStats {
  month: string
  /** 当月合计 = 主报销单合计（四类 + 补贴）+ 车补 */
  total: string
  main_total: string
  transport: string
  lodging: string
  entertain: string
  office: string
  /** 「办公费」那一列这个月改过的名字（没改是「办公费」） */
  office_label: string
  subsidy: string
  car_amount: string
  car_km: string
  car_rate: string
  /** 返回日在这个月的行程数（当天往返也算一次） */
  trip_count: number
  car_trip_count: number
  invoice_count: number
}

export interface MonthStatsDetail extends MonthStats {
  /** 这个月最新一版存档；没生成过为 null */
  archive: { id: string; version: number } | null
}

export interface YearStats {
  year: number
  car_rate: string
  months: MonthStats[]
  totals: Omit<MonthStats, 'month' | 'car_rate' | 'office_label'>
}

export const statsKeys = {
  year: (year: string) => ['stats-year', year] as const,
  month: (month: string) => ['stats-month', month] as const,
}

export function useYearStats(year: string) {
  return useQuery({
    queryKey: statsKeys.year(year),
    queryFn: ({ signal }) => api<YearStats>(`/stats/year/${year}`, { signal }),
    placeholderData: keepPreviousData,
  })
}

export function useMonthStats(month: string) {
  return useQuery({
    queryKey: statsKeys.month(month),
    queryFn: ({ signal }) => api<MonthStatsDetail>(`/stats/month/${month}`, { signal }),
    placeholderData: keepPreviousData,
  })
}
