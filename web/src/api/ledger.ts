/** 记账相关接口（server/app/routes/trips.py、entries.py、attachments.py、suggest.py、summary.py）和 TanStack Query 钩子。
 *  金额全部是字符串（"450.50"），补贴、合计、发票张数都由服务端算好。 */
import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import type { CarTrip } from './car'
import { api, ApiError, NETWORK_MESSAGE } from './client'

export type AmountField = 'amt_transport' | 'amt_lodging' | 'amt_entertain' | 'amt_office'
export const AMOUNT_FIELDS: AmountField[] = ['amt_transport', 'amt_lodging', 'amt_entertain', 'amt_office']
export const AMOUNT_LABELS: Record<AmountField, string> = {
  amt_transport: '交通费',
  amt_lodging: '住宿费',
  amt_entertain: '招待费',
  amt_office: '办公费',
}
export const CATEGORY_SHORT: Record<AmountField, string> = {
  amt_transport: '交通',
  amt_lodging: '住宿',
  amt_entertain: '招待',
  amt_office: '办公',
}

export interface SubsidyInfo {
  nights: number
  subsidy: string
  subsidy_month: string
  cross_month: boolean
}

export interface Trip extends SubsidyInfo {
  id: string
  region: string
  start_date: string
  end_date: string
  /** 选填的行程摘要（PR-U），没填是空字符串 */
  summary: string
  created_at: string
  updated_at: string
}

export interface Totals {
  amt_transport: string
  amt_lodging: string
  amt_entertain: string
  amt_office: string
  expense: string
  invoice_count: number
  other_count: number
  /** 待补的笔数：它们不算进上面的金额和张数（和结算同一口径） */
  pending_count: number
}

export interface TripTotals extends Totals {
  subsidy: string
  total: string
}

export interface TripListItem extends Trip {
  entry_count: number
  totals: TripTotals
}

export interface TripBrief {
  id: string
  region: string
  start_date: string
  end_date: string
}

export interface Entry {
  id: string
  mode: 'trip' | 'local'
  trip_id: string | null
  trip: TripBrief | null
  client: string | null
  date: string
  amt_transport: string
  amt_lodging: string
  amt_entertain: string
  amt_office: string
  total: string
  /** 待补：四项金额都是 0（先记后补），或有发票没填金额（PR-N），不进结算和统计 */
  pending: boolean
  /** manual：四项手填（旧记账、过路费）；attachments：四项由服务端按附件金额汇总（PR-N，新记一笔都是这种） */
  amount_mode: AmountMode
  /** 没填金额的发票张数（> 0 即待补） */
  unpriced_count: number
  /** 还没传完文件的附件张数（服务端按附件行算的）：> 0 即待补「附件没传完」 */
  uploading_count: number
  /** 待补的原因（不是待补为 null） */
  pending_reason: PendingReason | null
  description: string
  car_trip_id: string | null
  invoice_count: number
  other_count: number
  created_at: string
  updated_at: string
}

export type AttachmentKind = 'invoice' | 'other'
export type AmountMode = 'manual' | 'attachments'
export type AmountSource = 'parsed' | 'manual'

export interface Attachment {
  id: string
  entry_id: string | null
  car_trip_id: string | null
  /** nav：车补的导航截图（不计单据张数、不能切换） */
  kind: AttachmentKind | 'nav'
  /** 还没传完（uploading）时没有文件：mime、size 是 null */
  mime: string | null
  size: number | null
  orig_name: string
  created_at: string
  /** PDF / OFD 读出的发票号码（读不出是 null） */
  invoice_no: string | null
  /** 这张计入哪一列、多少钱（只在按附件汇总的记账上有；发票没金额 = 标红、整笔待补；凭证没金额不计入） */
  category: AmountField | null
  amount: string | null
  amount_source: AmountSource | null
  /** uploading：保存时登记了、文件还没传上（类别和金额已经在服务端这一行上，改它走 PATCH）；stored：文件已存好 */
  status: 'uploading' | 'stored'
}

/** 保存记账时（或改一笔选了新文件、开始传之前）登记要传的附件：服务端先建 uploading 行，传完之前这一笔是待补 */
export interface PlannedAttachment {
  id: string
  kind: AttachmentKind
  orig_name: string
  category?: AmountField
  amount?: string
  amount_source?: AmountSource
}

/** PATCH /api/attachments/{id}：带了才改；amount 传 '' 是清空 */
export interface AttachmentPatch {
  kind?: AttachmentKind
  category?: AmountField
  amount?: string
  amount_source?: AmountSource
}

export interface EntryDetail extends Entry {
  attachments: Attachment[]
}

export interface TripDetail {
  trip: Trip
  days: { date: string; in_trip: boolean; totals: Totals; entries: Entry[] }[]
  totals: TripTotals
}

export interface EntryList {
  month: string | null
  trip_groups: { trip: Trip; totals: Totals; entries: Entry[] }[]
  local_groups: { client: string; date: string; totals: Totals; entries: Entry[] }[]
  totals: Totals
}

export interface OngoingTrip extends Trip {
  day_index: number
  expense_total: string
}

export interface Summary {
  month: string
  today: string
  /** 首页大数：报销单合计 + 车补金额（服务端加好） */
  grand_total: string
  /** 报销单那张的合计（费用 + 补贴，不含车补） */
  total: string
  expense: string
  subsidy: string
  invoice_count: number
  row_count: number
  /** 本月待补（没填金额）的笔数 */
  pending_count: number
  /** 待补的原因（去重） */
  pending_reasons: PendingReason[]
  car_km: string
  car_amount: string
  car_rate: string
  ongoing: OngoingTrip[]
  recent: Entry[]
  recent_cars: CarTrip[]
}

export interface DeletePreview {
  entries: number
  attachments: number
  car_trips: number
}

export interface TripInput {
  region: string
  start_date: string
  end_date: string | null
  /** 不带 = 不变（改行程时）；新建时不带 = 空 */
  summary?: string
}

export interface EntryInput {
  mode: 'trip' | 'local'
  trip_id: string | null
  client: string | null
  date: string
  amt_transport: string
  amt_lodging: string
  amt_entertain: string
  amt_office: string
  description: string
  /** 新建时不带是 manual；改的时候带了就切换（「自动计算」开关，PR-P） */
  amount_mode?: AmountMode
  /**
   * 改的时候：这个页面打开（或上次存好）时看到的模式（PR #20 Codex 第 2 轮）。
   * 服务端锁住后和库里的不一样就 409 mode_changed、什么都不写：别处刚切成手填的金额不会被这边的空框清零
   */
  base_mode?: AmountMode
  /** 这次要传的附件：和记账同一个事务登记（PR-N Codex 第 2 轮） */
  planned_attachments?: PlannedAttachment[]
}

/** 客户端生成的 id（记账、附件）：重试时用同一个，服务端不会记两次 */
export function newId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  // 老 iOS（< 15.4）没有 randomUUID：按 RFC 4122 v4 自己拼
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 0x0f) | 0x40
  b[8] = (b[8] & 0x3f) | 0x80
  const h = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}

export const keys = {
  summary: (month?: string) => ['summary', month ?? 'current'] as const,
  trips: ['trips'] as const,
  trip: (id: string) => ['trip', id] as const,
  entries: (month: string) => ['entries', month] as const,
  entry: (id: string) => ['entry', id] as const,
}

/** 记账、行程、车补、附件有变化后，首页、账本、明细全部重新拉（发票张数、合计、过路费都跟着变） */
/** 刷新账本相关的数据；返回的 promise 在正在显示的那些重新取完后才完成（改附件那一行要锁到新数据到了，PR-N Opus 必须修 1） */
export function invalidateLedger(qc: QueryClient): Promise<unknown> {
  return Promise.all(
    ['summary', 'trips', 'trip', 'entries', 'entry', 'car-trips', 'car-trip', 'stats-year', 'stats-month'].map((k) => qc.invalidateQueries({ queryKey: [k] })),
  )
}

export function useSummary(month?: string) {
  return useQuery({
    queryKey: keys.summary(month),
    queryFn: ({ signal }) => api<Summary>(`/summary${month ? `?month=${month}` : ''}`, { signal }),
    placeholderData: keepPreviousData,
  })
}

export function useTrips() {
  return useQuery({ queryKey: keys.trips, queryFn: ({ signal }) => api<{ trips: TripListItem[] }>('/trips', { signal }) })
}

export function useTrip(id: string) {
  return useQuery({
    queryKey: keys.trip(id),
    queryFn: ({ signal }) => api<TripDetail>(`/trips/${encodeURIComponent(id)}`, { signal }),
    meta: { inline: true },
  })
}

export function useEntries(month: string) {
  return useQuery({
    queryKey: keys.entries(month),
    queryFn: ({ signal }) => api<EntryList>(`/entries?month=${month}`, { signal }),
    placeholderData: keepPreviousData,
  })
}

export function useEntry(id: string | undefined) {
  return useQuery({
    queryKey: keys.entry(id ?? ''),
    queryFn: ({ signal }) => api<EntryDetail>(`/entries/${encodeURIComponent(id!)}`, { signal }),
    enabled: !!id,
    meta: { inline: true },
  })
}

export function useSubsidyPreview(start: string, end: string, enabled: boolean) {
  return useQuery({
    queryKey: ['subsidy', start, end],
    queryFn: ({ signal }) => api<SubsidyInfo>(`/rules/subsidy?start_date=${start}&end_date=${end}`, { signal }),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: Infinity,
    meta: { inline: true },
  })
}

export function useSuggest(kind: 'clients' | 'regions', q: string) {
  return useQuery({
    queryKey: ['suggest', kind, q],
    queryFn: ({ signal }) => api<{ items: string[] }>(`/suggest/${kind}?q=${encodeURIComponent(q)}`, { signal }),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
    meta: { inline: true },
  })
}

export function useDeletePreview(id: string, enabled: boolean) {
  return useQuery({
    queryKey: ['trip-delete-preview', id],
    queryFn: ({ signal }) => api<DeletePreview>(`/trips/${encodeURIComponent(id)}/delete-preview`, { signal }),
    enabled,
    staleTime: 0,
  })
}

/** 服务端返回的行程和要存的内容是否一样 */
export function sameTrip(t: Pick<Trip, 'region' | 'start_date' | 'end_date' | 'summary'>, body: TripInput): boolean {
  return (
    t.region === body.region.trim() &&
    t.start_date === body.start_date &&
    t.end_date === (body.end_date || body.start_date) &&
    (body.summary === undefined || t.summary === body.summary.trim())
  )
}

/**
 * 存行程。新建（existing=false）用客户端 id：响应丢了再点「保存」不会多出一个行程（同月过夜的行程会多算一份补贴）；
 * POST 拿回的是之前存下的旧内容时，再 PUT 一次存成现在的。
 */
export function useSaveTrip(id: string, existing = true) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: TripInput) => {
      const put = () => api<Trip>(`/trips/${encodeURIComponent(id)}`, { method: 'PUT', body })
      if (existing) return put()
      const created = await api<Trip>('/trips', { method: 'POST', body: { ...body, id } })
      return sameTrip(created, body) ? created : put()
    },
    onSuccess: () => invalidateLedger(qc),
    meta: { inline: true },
  })
}

export function useDeleteTrip(id: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api<{ deleted: DeletePreview }>(`/trips/${encodeURIComponent(id)}`, { method: 'DELETE' }),
    onSuccess: () => {
      qc.removeQueries({ queryKey: keys.trip(id) })
      invalidateLedger(qc)
    },
  })
}

/** 两份要存的内容是否一样（保存后又改过没有） */
export function sameInputs(a: EntryInput, b: EntryInput): boolean {
  const norm = (x: EntryInput) => ({
    mode: x.mode,
    trip_id: x.mode === 'trip' ? x.trip_id : null,
    client: x.mode === 'local' ? (x.client ?? '').trim() : null,
    date: x.date,
    ...Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, x.amount_mode === 'attachments' || x[f] === '' ? '0.00' : x[f]])),
    description: x.description.trim(),
    // 「自动计算」开关（PR-P）也算改过
    amount_mode: x.amount_mode ?? 'manual',
  })
  return JSON.stringify(norm(a)) === JSON.stringify(norm(b))
}

/** 服务端返回的这一笔和要存的内容是否一样（金额按两位小数比） */
export function sameAsInput(e: Entry, body: EntryInput): boolean {
  const amt = (v: string) => (v === '' ? '0.00' : v)
  return (
    e.mode === body.mode &&
    (e.trip_id ?? null) === (body.mode === 'trip' ? body.trip_id : null) &&
    (e.client ?? null) === (body.mode === 'local' ? (body.client ?? '').trim() : null) &&
    e.date === body.date &&
    // 按附件汇总的记账：金额由附件来，请求体里的金额服务端不看
    (body.amount_mode === 'attachments' || AMOUNT_FIELDS.every((f) => e[f] === amt(body[f]))) &&
    // 上次其实存上了、之后又切了「自动计算」开关（PR-P）：要再 PUT 一次
    e.amount_mode === (body.amount_mode ?? 'manual') &&
    e.description === body.description.trim()
  )
}

/**
 * 新增用客户端 id：失败后重试用同一个 id，服务端不会记两笔。
 * 上一次其实存上了（只是没收到响应）、用户又改了内容再点保存时，POST 会返回旧的那条：这时再 PUT 一次，存成现在的内容。
 */
export async function saveEntry(id: string, existing: boolean, body: EntryInput): Promise<Entry> {
  // 409 mode_changed（别处刚切过「自动计算」）照常往上报、提示刷新：服务端什么都没写，这次带的附件也没登记
  const put = (b: EntryInput) => api<Entry>(`/entries/${encodeURIComponent(id)}`, { method: 'PUT', body: b })
  if (existing) return put(body)
  const created = await api<Entry>('/entries', { method: 'POST', body: { ...body, id } })
  // 已经有这一笔（上次其实存上了）：按刚拿到的那份的模式改
  return sameAsInput(created, body) ? created : put({ ...body, base_mode: created.amount_mode })
}

export function useSaveEntry(id: string, existing: boolean) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: EntryInput) => saveEntry(id, existing, body),
    onSuccess: () => invalidateLedger(qc),
    meta: { inline: true },
  })
}

export function deleteEntry(id: string): Promise<void> {
  return api<void>(`/entries/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

export function useDeleteEntry(id: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => deleteEntry(id),
    onSuccess: () => {
      qc.removeQueries({ queryKey: keys.entry(id) })
      invalidateLedger(qc)
    },
  })
}

export function patchAttachment(id: string, body: AttachmentPatch): Promise<Attachment> {
  return api<Attachment>(`/attachments/${encodeURIComponent(id)}`, { method: 'PATCH', body })
}

/** 改一笔时选了新文件：开始传之前先登记（重试安全，已登记的不重复） */
export function planAttachments(entryId: string, items: PlannedAttachment[]): Promise<Entry> {
  return api<Entry>(`/entries/${encodeURIComponent(entryId)}/planned-attachments`, { method: 'POST', body: { items } })
}

/** 「先不传了」：去掉这些附件（传没传上都去掉；不给 ids = 这一笔所有还没传完的），一个请求 */
export function abandonUploads(entryId: string, ids?: string[]): Promise<Entry> {
  return api<Entry>(`/entries/${encodeURIComponent(entryId)}/abandon-uploads`, { method: 'POST', body: ids ? { ids } : {} })
}

export type PendingReason = 'uploading' | 'unpriced' | 'no_amount'
/** 待补原因的说法 */
export function pendingReasonText(reason: PendingReason | null | undefined, unpriced = 0): string {
  if (reason === 'uploading') return '附件没传完'
  if (reason === 'unpriced') return unpriced > 0 ? `${unpriced} 张发票没金额` : '有发票没金额'
  return '没填金额'
}

/** 改附件的类型、类别、金额（服务端在同一个事务里重算这笔的四项金额） */
export function usePatchAttachment() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, ...body }: AttachmentPatch & { id: string }) => patchAttachment(id, body),
    // 返回刷新的 promise：这一行一直锁到新数据到了，不会在旧数据回来之前又让人输入
    onSuccess: () => invalidateLedger(qc),
  })
}

export function useDeleteAttachment() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api<void>(`/attachments/${encodeURIComponent(id)}`, { method: 'DELETE' }),
    onSuccess: () => invalidateLedger(qc),
  })
}

/** 删一个附件；本来就不在（404）也算删掉了 */
export async function deleteAttachment(id: string): Promise<void> {
  try {
    await api<void>(`/attachments/${encodeURIComponent(id)}`, { method: 'DELETE' })
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 404)) throw e
  }
}

export function fileUrl(id: string): string {
  return `/api/attachments/${encodeURIComponent(id)}/file`
}

/** 附件挂在哪：记账（发票、其他凭证）或车补（导航截图） */
export type AttachmentOwner = 'entry' | 'car_trip'

/** 上传时一起提交的类别和金额（按附件汇总的记账才带；金额空 = 没金额） */
export interface UploadAmount {
  category?: AmountField
  amount?: string
  amountSource?: AmountSource
}

export function uploadPath(
  owner: AttachmentOwner,
  ownerId: string,
  params: { id: string; kind: AttachmentKind; name: string } & UploadAmount,
): string {
  if (owner === 'car_trip') {
    const qs = new URLSearchParams({ id: params.id, name: params.name })
    return `/api/car-trips/${encodeURIComponent(ownerId)}/attachments?${qs}`
  }
  const qs = new URLSearchParams({ id: params.id, kind: params.kind, name: params.name })
  if (params.category) qs.set('category', params.category)
  if (params.amount) {
    qs.set('amount', params.amount)
    qs.set('amount_source', params.amountSource ?? 'manual')
  }
  return `/api/entries/${encodeURIComponent(ownerId)}/attachments?${qs}`
}

/**
 * 上传一个附件（请求体就是文件本身）。用 XHR 是为了拿上传进度。
 * 附件 id 由调用方生成并在重试时复用：上一次其实传成功了只是没收到响应，重试不会多一张。
 */
/** 电子发票识别结果（服务端 app/invoice.py；文件不留） */
export interface InvoiceParse {
  invoice_no: string | null
  date: string | null
  amount: string | null
  item: string | null
  category: AmountField | null
  /** ok：二维码和票面对上；mismatch：有对不上的（mismatch 里列出）；none：没有可核对的二维码 */
  check: 'ok' | 'mismatch' | 'none'
  mismatch: ('invoice_no' | 'amount' | 'date')[]
  /** 一个文件里有多张票（或文字和二维码的发票号码不同）：其余都是空的，提示拆开再传 */
  multi: boolean
  /** 没读完整个文件、没法排除多张票，什么都没填：pages 超过 20 页；unreadable 读不全（扫描件、太大、坏文件） */
  reason: 'pages' | 'unreadable' | 'rail_fee' | null
  /** 自己已传过同一个发票号码的发票（最早那张挂的记账） */
  duplicate: { entry_id: string; date: string; client: string | null; region: string | null } | null
}

/** 选了 PDF / OFD 马上识别；exclude 是这张文件自己的附件 id（编辑时选了就传，别把自己当重复） */
export const PARSE_TIMEOUT_MS = 40_000

export async function parseInvoice(file: Blob & { name: string }, exclude?: string): Promise<InvoiceParse> {
  const q = new URLSearchParams({ name: file.name })
  if (exclude) q.set('exclude', exclude)
  let res: Response
  try {
    res = await fetch(`/api/invoices/parse?${q}`, {
      method: 'POST',
      body: file,
      credentials: 'same-origin',
      headers: { 'X-Requested-With': 'baoxiao', Accept: 'application/json', 'Content-Type': file.type || 'application/octet-stream' },
      // 识别期间保存按钮是锁着的：网络卡住也最多等 40 秒，超时当作没识别出来、放开保存（PR #11 Opus 第 2 轮建议 1）
      signal: AbortSignal.timeout(PARSE_TIMEOUT_MS),
    })
  } catch {
    throw new ApiError(0, 'network', NETWORK_MESSAGE)
  }
  if (!res.ok) throw new ApiError(res.status, 'http', `识别失败（${res.status}）`)
  return (await res.json()) as InvoiceParse
}

/** 排队逐张识别（服务端同时最多 2 个识别，一次选很多张时别把它打满）：前一张回来（或失败）再发下一张 */
let parseChain: Promise<unknown> = Promise.resolve()
/** 排队里每一张最多等这么久：请求本身卡住（超时信号没生效）也不会让后面的一直「正在识别」（PR-M Opus 老问题 1） */
export const PARSE_QUEUE_TIMEOUT_MS = PARSE_TIMEOUT_MS + 5_000
function withTimeout<T>(p: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const t = setTimeout(() => reject(new ApiError(0, 'timeout', '识别超时')), ms)
    p.then(
      (v) => {
        clearTimeout(t)
        resolve(v)
      },
      (e) => {
        clearTimeout(t)
        reject(e)
      },
    )
  })
}
export function parseInvoiceQueued(file: Blob & { name: string }, exclude?: string): Promise<InvoiceParse> {
  const p = parseChain.then(() => withTimeout(parseInvoice(file, exclude), PARSE_QUEUE_TIMEOUT_MS))
  parseChain = p.catch(() => undefined)
  return p
}

export function uploadAttachment(
  ownerId: string,
  file: Blob,
  opts: { id: string; kind: AttachmentKind; name: string; owner?: AttachmentOwner; onProgress?: (ratio: number) => void; signal?: AbortSignal } & UploadAmount,
): Promise<Attachment> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open(
      'POST',
      uploadPath(opts.owner ?? 'entry', ownerId, { id: opts.id, kind: opts.kind, name: opts.name, category: opts.category, amount: opts.amount, amountSource: opts.amountSource }),
    )
    xhr.withCredentials = true
    xhr.setRequestHeader('X-Requested-With', 'baoxiao')
    xhr.setRequestHeader('Accept', 'application/json')
    xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream')
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && opts.onProgress) opts.onProgress(ev.loaded / ev.total)
    }
    xhr.onload = () => {
      let data: Record<string, unknown> = {}
      try {
        data = JSON.parse(xhr.responseText || '{}')
      } catch {
        data = {}
      }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(data as unknown as Attachment)
      const message =
        typeof data.message === 'string' && data.message
          ? data.message
          : xhr.status === 413
            ? '文件太大了，单个不能超过 15 MB'
            : `上传失败（${xhr.status}）`
      reject(new ApiError(xhr.status, typeof data.error === 'string' ? data.error : 'http', message, data))
    }
    xhr.onerror = () => reject(new ApiError(0, 'network', NETWORK_MESSAGE))
    xhr.onabort = () => reject(new DOMException('aborted', 'AbortError'))
    opts.signal?.addEventListener('abort', () => xhr.abort())
    xhr.send(file)
  })
}
