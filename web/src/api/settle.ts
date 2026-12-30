/** 月度结算、历史存档、下载和免登录链接（server/app/routes/settle.py）。金额都是服务端算好的字符串。 */
import { keepPreviousData, useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { OFFICE_DEFAULT } from '@/lib/officeLabel'
import { api, isApiError } from './client'
import type { PendingReason } from './ledger'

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
  /** 报销单上这一行实际占的几行的摘要（PR-T：出差行是行程名 + 每条摘要一行）；老存档没有 */
  summary_lines?: string[]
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
  /** 发票打印版（PR-Y）：页数、没排进来的附件；failed = 整份没排出来。没有附件的月份、以前的存档没有 */
  print?: { pages?: number; skipped?: { name: string; label: string; reason: string }[]; unchecked?: number; failed?: boolean; reason?: string } | null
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
  /** office_label：生成时「办公费」那一列用的名字（PR-O 之前的存档没有，就是「办公费」） */
  header: { name: string; dept: string; title: string; phone_display: string; office_label?: string }
  totals: SettleTotals
  files: SettleFile[]
}

export interface Preview {
  month: string
  header: { name: string; dept: string; title: string; phone_display: string }
  /** 「办公费」那一列这个月的名字（PR-O：黄总把它当杂项列，每月按实际改名；没改是「办公费」） */
  office_label: string
  rows: SettleRow[]
  sheets: SheetInfo[]
  subsidies: SubsidyLine[]
  totals: SettleTotals
  overflow: string | null
  car: { rows: CarRow[] } | null
  outputs: { xlsx: boolean; docx: boolean }
  can_generate: boolean
  problems: Problem[]
  /** 没填金额（待补）的记账：不算进这次报销单，生成前要用户确认 */
  pending_entries: PendingEntry[]
  remark_default: string
  latest: SettlementBrief | null
}

export interface PendingEntry {
  id: string
  date: string
  client: string | null
  region: string | null
  attachment_count: number
  reason: PendingReason | null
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
  links: (id: string) => ['settle-links', id] as const,
  history: ['settlements'] as const,
  versions: (month: string) => ['settle-versions', month] as const,
  one: (id: string) => ['settlement', id] as const,
  officeLabel: (month: string) => ['office-label', month] as const,
}

const officeLabelQuery = (month: string | null | undefined) => ({
  queryKey: settleKeys.officeLabel(month ?? ''),
  queryFn: ({ signal }: { signal: AbortSignal }) => api<{ month: string; office_label: string }>(`/settle/${month}/office-label`, { signal }),
  enabled: !!month,
  staleTime: 60_000,
  meta: { inline: true },
})

/** 「办公费」那一列这个月的名字（PR-Q：记一笔页、账本、账目明细按月显示）；没取到之前当「办公费」 */
export function useOfficeLabelOf(month: string | null | undefined): string {
  return useQuery(officeLabelQuery(month)).data?.office_label ?? OFFICE_DEFAULT
}

/** 同上，一次问几个月（行程详情的汇总卡，行程可能跨月，PR-V） */
export function useOfficeLabelsOf(months: string[]): { month: string; label: string }[] {
  const qs = useQueries({ queries: months.map(officeLabelQuery) })
  return months.map((month, i) => ({ month, label: qs[i]?.data?.office_label ?? OFFICE_DEFAULT }))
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
    /** ack：用户已确认先不算待补的记账（有待补时服务端要它，不带返回 409 pending_entries） */
    /** officeLabel：「办公费」那一列的名字（输入框里的值），服务端在生成的事务里存下并用它；不带 = 用已存的 */
    mutationFn: ({ id, remark, ack = false, officeLabel }: { id: string; remark: string; ack?: boolean; officeLabel?: string }) =>
      api<SettlementDetail>(`/settle/${month}/generate`, { method: 'POST', body: { id, remark, include_pending_ack: ack, office_label: officeLabel } }),
    meta: { inline: true },
    onError: (e) => {
      // 待补的笔数变了（别处新记了一笔）：刷新预览，让提示跟上
      if (isApiError(e, 409) && e.code === 'pending_entries') void qc.invalidateQueries({ queryKey: settleKeys.preview(month) })
    },
    onSuccess: (s) => {
      qc.setQueryData(settleKeys.one(s.id), s)
      // 生成的事务里存下了这次的名字：各页按月显示的名字跟上
      if (s.header.office_label !== undefined) qc.setQueryData(settleKeys.officeLabel(month), { month, office_label: s.header.office_label })
      for (const k of [settleKeys.history, settleKeys.versions(month), settleKeys.preview(month), ['stats-month', month], ['stats-year', month.slice(0, 4)]]) void qc.invalidateQueries({ queryKey: k })
    },
  })
}

/** 「办公费」那一列这个月改名（空 = 回到「办公费」）。改完刷新预览（列头、「有改动」）和存档列表 */
export function useOfficeLabel(month: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (label: string) => api<{ month: string; office_label: string }>(`/settle/${month}/office-label`, { method: 'PUT', body: { label } }),
    meta: { inline: true },
    onSuccess: (r) => {
      qc.setQueryData(settleKeys.officeLabel(month), r)
      // 预览里的名字马上换成存好的（PR-Q Codex 建议 1）：不等预览刷新，小框一关立刻点生成，带的也是新名字
      qc.setQueryData<Preview>(settleKeys.preview(month), (p) => (p ? { ...p, office_label: r.office_label } : p))
      // 统计页的名字跟着接口的数据来（PR-V）
      for (const k of [settleKeys.preview(month), settleKeys.versions(month), settleKeys.history, ['stats-month', month], ['stats-year', month.slice(0, 4)]]) void qc.invalidateQueries({ queryKey: k })
    },
  })
}

export function createLink(id: string, file: string): Promise<DownloadLink> {
  return api<DownloadLink>(`/settlements/${encodeURIComponent(id)}/link`, { method: 'POST', body: { file } })
}

/** 免登录链接 24 小时有效；提前 1 小时换新的，页面开着放久了也不会点到过期的 */
export const LINK_REFRESH_MS = 23 * 60 * 60 * 1000

/**
 * iOS 加到主屏的独立窗口：下载要在 Safari 里打开，而 Safari 和独立窗口的 Cookie 是分开的，带登录的下载地址
 * 在那边只会 401（PR #8 Opus 建议 2）。所以结果页一打开就给每个文件先建好免登录链接（/d/<令牌>），
 * 下载按钮直接链到它——点按时不用再等网络，弹窗也不会被拦。返回 文件参数 → 链接；没建好时是 undefined。
 */
export function usePublicLinks(id: string, files: string[], enabled: boolean) {
  return useQuery({
    queryKey: [...settleKeys.links(id), files.join(',')],
    queryFn: async () => {
      const links = await Promise.all(files.map((f) => createLink(id, f)))
      return Object.fromEntries(links.map((l, i) => [files[i], l.url])) as Record<string, string>
    },
    enabled,
    staleTime: LINK_REFRESH_MS,
    refetchInterval: LINK_REFRESH_MS,
    meta: { inline: true },
  })
}

/** 带登录的下载地址：普通链接跳转（Content-Disposition: attachment），不用 Blob（plan.md L3） */
export function downloadUrl(id: string, file: string): string {
  return `/api/settlements/${encodeURIComponent(id)}/download?file=${encodeURIComponent(file)}`
}

/** 单独下载按钮上的叫法 */
export function fileLabel(f: SettleFile): string {
  if (f.file === 'zip') return '报销包.zip'
  if (f.file === 'docx') return '车补单.docx'
  if (f.file === 'pdf') return '发票打印版.pdf'
  const n = f.file.slice(4)
  return n ? `报销单（第 ${n} 张）.xlsx` : '报销单.xlsx'
}
