/** 月度结算、历史存档、下载和免登录链接（server/app/routes/settle.py）。金额都是服务端算好的字符串。 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface SettleRow {
  kind: 'trip' | 'local' | 'subsidy_only'
  region: string
  date_text: string
  summary: string
  transport: string
  lodging: string
  entertain: string
  office: string
  subsidy: string
  subtotal: string
  invoice_count: number
  entry_ids: string[]
  trip_id: string | null
  sheet: number
}

export interface SubsidyLine {
  trip_id: string
  region: string
  start_date: string
  end_date: string
  nights: number
  per_night: string
  amount: string
  cross_month: boolean
  subsidy_only: boolean
}

export interface SheetInfo {
  index: number
  filename: string
  row_count: number
  invoice_count: number
  totals: Record<'D' | 'E' | 'F' | 'G' | 'H' | 'I' | 'J', string>
  total_upper: string
}

export interface SettleTotals {
  transport: string
  lodging: string
  entertain: string
  office: string
  expense: string
  subsidy: string
  total: string
  total_upper: string
  invoice_count: number
  other_count: number
  nav_count: number
  row_count: number
  sheet_count: number
  car_trip_count: number
  km_total: string
  car_rate: string
  car_amount: string
  car_amount_upper: string
}

export interface CarRow {
  id: string
  start_date: string
  end_date: string
  time: string
  place: string
  km: string
  work: string
  note: string
  round_trip: boolean
  nav_count: number
}

export interface Problem {
  code: 'empty' | 'header_main' | 'header_car'
  message: string
  fields: string[]
}

export interface SettlementBrief {
  id: string
  month: string
  version: number
  created_at: string
  remark: string
  total: string
  row_count: number
  invoice_count: number
  sheet_count: number
  has_docx: boolean
  km_total: string
  car_amount: string
  car_rate: string
  overflow: boolean
  changed: boolean | null
}

export interface SettleFile {
  file: string
  name: string
  size: number | null
}

export interface SettlementDetail extends SettlementBrief {
  header: { name: string; dept: string; title: string; phone_display: string }
  totals: SettleTotals
  files: SettleFile[]
}

export interface Preview {
  month: string
  header: { name: string; dept: string; title: string; phone_display: string }
  rows: SettleRow[]
  sheets: SheetInfo[]
  subsidies: SubsidyLine[]
  totals: SettleTotals
  overflow: string | null
  car: { rows: CarRow[] } | null
  outputs: { xlsx: boolean; docx: boolean }
  can_generate: boolean
  problems: Problem[]
  remark_default: string
  latest: SettlementBrief | null
}

export interface HistoryMonth {
  month: string
  version_count: number
  latest: SettlementBrief
}

export interface Versions {
  month: string
  current_rate: string
  versions: SettlementBrief[]
}

export interface DownloadLink {
  url: string
  file: string
  name: string
  expires_at: string
}

export const settleKeys = {
  preview: (month: string) => ['settle-preview', month] as const,
  history: ['settlements'] as const,
  versions: (month: string) => ['settle-versions', month] as const,
  one: (id: string) => ['settlement', id] as const,
}

export function usePreview(month: string) {
  return useQuery({
    queryKey: settleKeys.preview(month),
    queryFn: ({ signal }) => api<Preview>(`/settle/${month}/preview`, { signal }),
    placeholderData: keepPreviousData,
  })
}

export function useHistory() {
  return useQuery({ queryKey: settleKeys.history, queryFn: ({ signal }) => api<{ months: HistoryMonth[]; current_rate: string }>('/settlements', { signal }) })
}

export function useVersions(month: string) {
  return useQuery({ queryKey: settleKeys.versions(month), queryFn: ({ signal }) => api<Versions>(`/settle/${month}/versions`, { signal }) })
}

export function useSettlement(id: string) {
  return useQuery({
    queryKey: settleKeys.one(id),
    queryFn: ({ signal }) => api<SettlementDetail>(`/settlements/${encodeURIComponent(id)}`, { signal }),
    meta: { inline: true },
  })
}

/** 生成一版。id 由调用方生成并在重试时保持不变：响应丢了再点，服务端返回已有那版，不会多出一版 */
export function useGenerate(month: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, remark }: { id: string; remark: string }) =>
      api<SettlementDetail>(`/settle/${month}/generate`, { method: 'POST', body: { id, remark } }),
    meta: { inline: true },
    onSuccess: (s) => {
      qc.setQueryData(settleKeys.one(s.id), s)
      for (const k of [settleKeys.history, settleKeys.versions(month), settleKeys.preview(month), ['stats-month', month]]) void qc.invalidateQueries({ queryKey: k })
    },
  })
}

export function createLink(id: string, file: string): Promise<DownloadLink> {
  return api<DownloadLink>(`/settlements/${encodeURIComponent(id)}/link`, { method: 'POST', body: { file } })
}

/** 带登录的下载地址：普通链接跳转（Content-Disposition: attachment），不用 Blob（plan.md L3） */
export function downloadUrl(id: string, file: string): string {
  return `/api/settlements/${encodeURIComponent(id)}/download?file=${encodeURIComponent(file)}`
}

/** 单独下载按钮上的叫法 */
export function fileLabel(f: SettleFile): string {
  if (f.file === 'zip') return '报销包.zip'
  if (f.file === 'docx') return '车补单.docx'
  const n = f.file.slice(4)
  return n ? `报销单（第 ${n} 张）.xlsx` : '报销单.xlsx'
}
