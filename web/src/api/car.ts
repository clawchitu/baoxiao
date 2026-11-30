/** 车补、车补标准、高德算公里的接口（server/app/routes/car_trips.py、settings.py、amap.py）和 TanStack Query 钩子。
 *  公里数、金额、标准都是字符串，金额由服务端按「公里 × 标准，对总数四舍五入到分」算好。 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { parseAmount } from '@/lib/money'
import { api } from './client'
import { invalidateLedger, type Attachment, type TripBrief } from './ledger'

export interface CarToll {
  entry_id: string
  amount: string
  mode: 'trip' | 'local'
  client: string | null
  date: string
  invoice_count: number
  other_count: number
}

export interface CarTrip {
  id: string
  trip_id: string | null
  trip: TripBrief | null
  start_date: string
  end_date: string
  month: string
  origin: string
  destination: string
  round_trip: boolean
  km: string
  km_source: 'manual' | 'amap' | 'amap_edited'
  amap_oneway_km: string | null
  /** 高德单程对应的两种填法（服务端按 L6-1 算好） */
  amap_km: { round_trip: string; one_way: string } | null
  work_content: string
  remark: string
  rate: string
  amount: string
  toll: CarToll | null
  nav_count: number
  created_at: string
  updated_at: string
}

export interface CarTripDetail extends CarTrip {
  attachments: Attachment[]
}

export interface CarTripList {
  month: string
  items: CarTrip[]
  km_total: string
  rate: string
  amount: string
}

export interface CarTripInput {
  trip_id: string | null
  start_date: string
  end_date: string
  origin: string
  destination: string
  round_trip: boolean
  km: string
  amap_oneway_km: string | null
  work_content: string
  remark: string
  toll_amount: string
  toll_client: string | null
}

export interface CarAmount {
  km: string | null
  rate: string
  amount: string | null
}

export interface AmapPlace {
  name: string
  location: string
}

export type AmapResult =
  | {
      status: 'ok'
      origin: AmapPlace
      destination: AmapPlace
      meters: number
      oneway_km: string
      km_round_trip: string
      km_one_way: string
    }
  | {
      status: 'choose'
      origin: { query: string; candidates: AmapPlace[] } | null
      destination: { query: string; candidates: AmapPlace[] } | null
    }

export interface AmapQuery {
  origin: string
  destination: string
  origin_location?: string | null
  destination_location?: string | null
}

export const carKeys = {
  list: (month: string) => ['car-trips', month] as const,
  one: (id: string) => ['car-trip', id] as const,
}

export function useCarTrips(month: string) {
  return useQuery({
    queryKey: carKeys.list(month),
    queryFn: ({ signal }) => api<CarTripList>(`/car-trips?month=${month}`, { signal }),
    placeholderData: keepPreviousData,
  })
}

export function useCarTrip(id: string | undefined) {
  return useQuery({
    queryKey: carKeys.one(id ?? ''),
    queryFn: ({ signal }) => api<CarTripDetail>(`/car-trips/${encodeURIComponent(id!)}`, { signal }),
    enabled: !!id,
    meta: { inline: true },
  })
}

/** 「公里 × 标准 = 金额」：标准和金额都由服务端给（标准改了马上用新的，L6-13） */
export function useCarAmount(km: string | null) {
  return useQuery({
    queryKey: ['car-amount', km ?? ''],
    queryFn: ({ signal }) => api<CarAmount>(`/rules/car-amount${km ? `?km=${encodeURIComponent(km)}` : ''}`, { signal }),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
    meta: { inline: true },
  })
}

export function useCarRate() {
  return useQuery({
    queryKey: ['car-rate'],
    queryFn: ({ signal }) => api<{ rate: string; updated_at: string | null }>('/settings/car-rate', { signal }),
  })
}

export function useSaveCarRate() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (rate: string) => api<{ rate: string }>('/settings/car-rate', { method: 'PUT', body: { rate } }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['car-rate'] })
      void qc.invalidateQueries({ queryKey: ['car-amount'] })
      invalidateLedger(qc)
    },
    meta: { inline: true },
  })
}

/** 前端开关：服务端配了高德 Key 才显示「高德算」 */
export function useAppConfig() {
  return useQuery({
    queryKey: ['config'],
    queryFn: ({ signal }) => api<{ amap: boolean }>('/config', { signal }),
    staleTime: Infinity,
    meta: { inline: true },
  })
}

export function useAmapDistance() {
  return useMutation({
    mutationFn: (q: AmapQuery) => api<AmapResult>('/amap/distance', { method: 'POST', body: q }),
    meta: { inline: true },
  })
}

/** 服务端返回的这条车补和要存的内容是否一样（新增重试时用：上一次其实存上了，用户又改了内容） */
export function sameCarTrip(c: CarTrip, body: CarTripInput): boolean {
  const tollCents = (v: string) => {
    const p = parseAmount(v)
    return p.ok ? p.cents : -1
  }
  const toll = c.toll ? tollCents(c.toll.amount) : 0
  return (
    (c.trip_id ?? null) === (body.trip_id || null) &&
    c.start_date === body.start_date &&
    c.end_date === body.end_date &&
    c.origin === body.origin.trim() &&
    c.destination === body.destination.trim() &&
    c.round_trip === body.round_trip &&
    c.km === body.km &&
    (c.amap_oneway_km ?? null) === (body.amap_oneway_km || null) &&
    c.work_content === body.work_content.trim() &&
    c.remark === body.remark.trim() &&
    toll === tollCents(body.toll_amount) &&
    (!c.toll || c.toll.mode === 'trip' || c.toll.client === ((body.toll_client ?? '').trim() || body.destination.trim()))
  )
}

/** 两份要存的内容是否一样（保存后又改过没有）。两边都是表单校验后规范化过的 */
export function sameCarInputs(a: CarTripInput, b: CarTripInput): boolean {
  const norm = (x: CarTripInput) => ({ ...x, trip_id: x.trip_id || null, toll_client: x.trip_id ? null : x.toll_client || null })
  return JSON.stringify(norm(a)) === JSON.stringify(norm(b))
}

/** 新增用客户端 id，重试不会记两条；POST 返回的旧内容和现在的不一样时再 PUT 一次（同 useSaveEntry） */
export function useSaveCarTrip(id: string, existing: boolean) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: CarTripInput) => {
      const put = () => api<CarTrip>(`/car-trips/${encodeURIComponent(id)}`, { method: 'PUT', body })
      if (existing) return put()
      const created = await api<CarTrip>('/car-trips', { method: 'POST', body: { ...body, id } })
      return sameCarTrip(created, body) ? created : put()
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['car-amount'] })
      invalidateLedger(qc)
    },
    meta: { inline: true },
  })
}

export function useDeleteCarTrip(id: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api<{ deleted: { toll_entries: number; attachments: number } }>(`/car-trips/${encodeURIComponent(id)}`, { method: 'DELETE' }),
    onSuccess: () => {
      qc.removeQueries({ queryKey: carKeys.one(id) })
      invalidateLedger(qc)
    },
  })
}
