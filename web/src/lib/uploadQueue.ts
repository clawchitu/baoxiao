/*
 * 附件上传队列：待传的文件、逐个压缩上传、失败重试（plan.md L6-11）。附件 id 客户端生成，重试复用，不会多一张。
 * 按附件汇总金额的记账（PR-N）：每个待传的文件带自己的类别和金额，上传时一起提交；传完核对服务端存下的，
 * 不一样（上次其实存上了、之后又改过）就补一次 PATCH。电子发票识别期间是 parsing，不上传（识别出的金额随上传一起交）。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { errorMessage, isApiError } from '@/api/client'
import {
  deleteAttachment,
  invalidateLedger,
  newId,
  planAttachments,
  uploadAttachment,
  type AmountField,
  type AmountSource,
  type Attachment,
  type AttachmentKind,
  type AttachmentOwner,
  type AttachmentPatch,
  type PlannedAttachment,
} from '@/api/ledger'
import { parseAmount } from '@/lib/money'
import { shrinkImage } from '@/lib/shrink'

/** 发票类别认不出、凭证还没选类别时先放的那一栏（黄总 12/1：分类由财务核对，别让用户操心；点一下能改） */
export const FALLBACK_CATEGORY: AmountField = 'amt_office'

/** 服务端拒收、重试也没用的 409：同一笔里重复的发票、已经删掉的附件 id */
const REFUSED = new Set(['duplicate_invoice', 'cancelled'])

export const MAX_UPLOAD_BYTES = 15 * 1024 * 1024

export interface PendingFile {
  key: string
  /** 附件 id：重试时复用 */
  attId: string
  file: File
  /** 压缩后的文件（压一次就留着，重试不再压） */
  prepared?: File
  kind: AttachmentKind
  /** parsing：电子发票还在识别，识别完（或失败）才排进 waiting */
  status: 'parsing' | 'waiting' | 'uploading' | 'failed'
  /** 计入哪一列、金额（用户填的原文，提交前按 parseAmount 规范化）、来源：按附件汇总的记账才用 */
  category: AmountField
  amount: string
  amountSource: AmountSource | null
  progress: number
  error?: string
  /** 换成别的格式也传不了（类型不对、太大），重试没用 */
  fatal?: boolean
  /**
   * 在服务端登记的情况（PR-N Codex 第 2、3 轮）。没有 = 还只在本机，类别、金额、类型在本机改。
   * - planning：登记请求在路上，请求已经带走了这时的值：不能改、不能删，等它落定；
   * - unknown：登记请求没收到明确答复（断网、5xx），服务端可能已经有那一行：照样不能在本机改，删要按附件 id 删，
   *   下次登记（保存、重试）再带上它（服务端已有就什么都不做）；
   * - planned：服务端有那一行（status uploading）：改它走那一行的 PATCH，传的时候服务端只填文件。
   */
  planState?: 'planning' | 'unknown' | 'planned'
  preview?: string
}

/** 用户填的金额规范化成提交用的字符串；空、0、填得不对都算没金额（''） */
export function amountValue(raw: string): string {
  const a = parseAmount(raw)
  return a.ok && a.cents > 0 ? a.value : ''
}

/** 上传时一起提交的类别和金额 */
export function uploadAmount(p: Pick<PendingFile, 'category' | 'amount' | 'amountSource'>) {
  const amount = amountValue(p.amount)
  return { category: p.category, amount, amountSource: amount ? (p.amountSource ?? 'manual') : undefined }
}

/** 页面保存前、离开前要查的、已传的每一行：金额填得对不对；有没有没存的改动（含还在路上的 PATCH）；把它们存掉（失败抛错） */
export type RowHandle = { invalid: () => boolean; dirty: () => boolean; flush: () => Promise<void> }
export type RowSync = Map<string, RowHandle>

/**
 * 已传的那张框里的和服务端存下的不一样时要补的 PATCH，只带变了的字段（不会拿旧类别把刚改的类别改回去，PR-N Opus 建议 2）；
 * 一样（或金额填得不对）返回 null。服务端这张还没有类别、又要记金额时，类别一起带上（有金额就得有类别）。
 * kind：这一行上点过「这是发票」/「改回其他凭证」、想要的类型（没点过不带）；和服务端的不一样也补（PR #20 Codex 第 2 轮）。
 */
export function rowPatch(
  amount: string,
  category: AmountField,
  att: Pick<Attachment, 'amount' | 'category'> & { kind?: Attachment['kind'] },
  kind?: 'invoice' | 'other' | null,
): AttachmentPatch | null {
  if (!parseAmount(amount).ok) return null
  const v = amountValue(amount)
  const p: AttachmentPatch = {}
  if (kind && att.kind !== undefined && kind !== att.kind) p.kind = kind
  if (v !== (att.amount ?? '')) {
    p.amount = v
    if (v) p.amount_source = 'manual'
  }
  if (category !== (att.category ?? FALLBACK_CATEGORY) || (p.amount && !att.category)) p.category = category
  return Object.keys(p).length ? p : null
}

/**
 * 登记这张要传的附件时交给服务端的内容（PR-N Codex 第 2 轮）：类别和金额从此在服务端那一行上，之后只由用户在那一行上
 * PATCH 改；传文件时服务端不再看上传请求带的类别、金额、类型，传完客户端也不再拿本地的去比对、补 PATCH
 * （不会把别的标签页改过的覆盖回去）。priced：按附件汇总的记账才带类别和金额。
 */
export function plannedOf(p: Pick<PendingFile, 'attId' | 'file' | 'kind' | 'category' | 'amount' | 'amountSource'>, priced: boolean): PlannedAttachment {
  const base: PlannedAttachment = { id: p.attId, kind: p.kind, orig_name: p.file.name }
  if (!priced) return base
  const { category, amount, amountSource } = uploadAmount(p)
  return { ...base, category, ...(amount ? { amount, amount_source: amountSource } : {}) }
}

/** 本机这一行的类别、金额、类型还能不能在本机改：在传、已登记（改走服务端那一行的 PATCH）、登记请求在路上都不能 */
export function editable(p: Pick<PendingFile, 'status' | 'planState'>): boolean {
  return p.status !== 'uploading' && !p.planState
}

/** 能不能点 × 去掉：在传、登记请求在路上（登记成不成还不知道，去掉了服务端可能留下一行没人传的）都不能，等它落定 */
export function removable(p: Pick<PendingFile, 'status' | 'planState'>): boolean {
  return p.status !== 'uploading' && p.planState !== 'planning'
}

/** 去掉时要不要按附件 id 在服务端删一次（记取消标记）：服务端可能有那一行（登记过、登记结果不明、没传上但可能其实存上了） */
export function deleteOnServer(p: Pick<PendingFile, 'status' | 'planState' | 'fatal'>): boolean {
  return p.planState === 'planned' || p.planState === 'unknown' || (p.status === 'failed' && !p.fatal)
}

/** 还要登记的（保存时随记账带上、或开始传之前先登记）：没登记过的、上次结果不明的；在路上的不重复发 */
export function needsPlan(p: Pick<PendingFile, 'planState'>): boolean {
  return p.planState === undefined || p.planState === 'unknown'
}

/**
 * 登记失败之后这一行的状态。prev：这次请求发出前它的状态。
 * - 没收到明确答复（断网、5xx）：unknown；
 * - 明确被拒（4xx）：只说明「这一次」没提交。这次之前从没发出过的回到本机；之前就结果不明（unknown）的仍是 unknown——
 *   之前那次可能已经登记上了，服务端再登记同一个 id 是空操作，回到本机改的值就到不了服务端（PR-N Codex 第 4 轮）。
 */
export function stateAfterPlanError(e: unknown, prev: PendingFile['planState']): PendingFile['planState'] {
  if (prev === 'unknown') return 'unknown'
  return isApiError(e) && e.status >= 400 && e.status < 500 ? undefined : 'unknown'
}

/** 一次登记请求失败后，这几行各自的新状态（before：请求发出前各自的状态） */
export function statesAfterPlanError(before: Map<string, PendingFile['planState']>, e: unknown): Map<string, PendingFile['planState']> {
  return new Map([...before].map(([key, prev]) => [key, stateAfterPlanError(e, prev)]))
}

/** 现在能开始传的：在等的、登记请求不在路上的（在路上的等它落定，由发起的那一方接着传） */
export function uploadable(p: Pick<PendingFile, 'status' | 'planState'>): boolean {
  return p.status === 'waiting' && p.planState !== 'planning'
}

/**
 * 登记这几张（PR-N Codex 第 3 轮）：请求发出前标 planning（界面锁住这几行的改和删），成了标 planned，
 * 不成标 failed（没开始传，点重试会重新登记；没收到明确答复的标 unknown，仍锁着）。update 改队列；返回成没成。
 */
export async function planItems(
  todo: Pick<PendingFile, 'key' | 'attId' | 'file' | 'kind' | 'category' | 'amount' | 'amountSource' | 'planState'>[],
  priced: boolean,
  send: (items: PlannedAttachment[]) => Promise<unknown>,
  update: (fn: (xs: PendingFile[]) => PendingFile[]) => void,
): Promise<boolean> {
  if (!todo.length) return true
  const keys = new Set(todo.map((x) => x.key))
  const before = new Map(todo.map((x) => [x.key, x.planState]))
  const payload = todo.map((x) => plannedOf(x, priced))
  update((xs) => xs.map((x) => (keys.has(x.key) ? { ...x, planState: 'planning' } : x)))
  try {
    await send(payload)
  } catch (e) {
    const error = `${errorMessage(e)}，没开始传`
    const after = statesAfterPlanError(before, e)
    update((xs) => xs.map((x) => (after.has(x.key) ? { ...x, planState: after.get(x.key), status: 'failed', error, progress: 0 } : x)))
    return false
  }
  update((xs) => xs.map((x) => (keys.has(x.key) ? { ...x, planState: 'planned' } : x)))
  return true
}

/**
 * 一张没传上：提示什么、是不是重试也没用（fatal：只能删掉）。格式不对、太大，
 * 还有服务端拒收的 409——这一笔里已经有同号的发票、这张已经删过——重试结果一样，不算「没传上、可以重试」。
 */
export function uploadFailure(e: unknown): { error: string; fatal: boolean } {
  const refused = isApiError(e, 409) && REFUSED.has(e.code)
  const fatal = (e as { fatal?: boolean }).fatal === true || isApiError(e, 415) || isApiError(e, 413) || refused
  const error = isApiError(e, 415)
    ? '这个格式传不了（只收 JPEG、PNG、WebP、PDF、OFD；HEIC 请先转成 JPEG）'
    : refused
      ? `${errorMessage(e)}，请删掉这张`
      : e instanceof Error && !isApiError(e)
        ? e.message
        : errorMessage(e)
  return { error, fatal }
}

/**
 * 同一时间只跑一轮上传。另一轮正在跑时，后来的调用先等它跑完，再把这期间新排进来的也传掉，
 * 最后返回真实的失败张数（不能在别人还在传的时候就回「0 张失败」，调用方会据此提示「已保存」并离开）。
 */
export function serialRunner<A>(drain: (arg: A) => Promise<void>, hasWaiting: () => boolean, failedCount: () => number) {
  let inflight: Promise<void> | null = null
  return async function run(arg: A): Promise<number> {
    for (;;) {
      while (inflight) await inflight.catch(() => undefined)
      if (!hasWaiting()) return failedCount()
      // 检查和占位之间没有 await：同时醒来的另一个调用会看到这一轮，接着等
      const p = drain(arg)
      inflight = p
      try {
        await p
      } finally {
        if (inflight === p) inflight = null
      }
    }
  }
}

/** 待传的文件和上传动作。run(ownerId) 逐个传，返回还没传上的张数。owner：传到记账（默认）还是车补（导航截图，没有类型可切）。
 *  priced：按附件汇总金额的记账（每张带类别和金额）。
 *  列表以 ref 为准（异步上传过程中随时读到最新的），每次改动同步一份到 state 触发重绘。 */
export function useUploadQueue(owner: AttachmentOwner = 'entry', priced = false) {
  const qc = useQueryClient()
  const ref = useRef<PendingFile[]>([])
  const [items, setItems] = useState<PendingFile[]>([])

  const update = useCallback((fn: (xs: PendingFile[]) => PendingFile[]) => {
    ref.current = fn(ref.current)
    setItems(ref.current)
  }, [])

  useEffect(
    () => () => {
      for (const it of ref.current) if (it.preview) URL.revokeObjectURL(it.preview)
    },
    [],
  )

  const patch = useCallback(
    (key: string, p: Partial<PendingFile>) => update((xs) => xs.map((x) => (x.key === key ? { ...x, ...p } : x))),
    [update],
  )

  const add = useCallback(
    (files: FileList | File[], kind: AttachmentKind | ((f: File) => AttachmentKind)): PendingFile[] => {
      const added = Array.from(files).map<PendingFile>((file) => ({
        key: newId(),
        attId: newId(),
        file,
        kind: typeof kind === 'function' ? kind(file) : kind,
        status: 'waiting',
        category: FALLBACK_CATEGORY,
        amount: '',
        amountSource: null,
        progress: 0,
        preview: /^image\//.test(file.type) ? URL.createObjectURL(file) : undefined,
      }))
      if (added.length) update((xs) => [...xs, ...added])
      return added
    },
    [update],
  )

  const remove = useCallback(
    (key: string) =>
      update((xs) => {
        const it = xs.find((x) => x.key === key)
        if (it?.preview) URL.revokeObjectURL(it.preview)
        return xs.filter((x) => x.key !== key)
      }),
    [update],
  )

  /** 只改还能在本机改的（editable）：登记请求在路上、已登记的不改本机这份（改了也到不了服务端） */
  const patchEditable = useCallback(
    (key: string, p: Partial<PendingFile>) => update((xs) => xs.map((x) => (x.key === key && editable(x) ? { ...x, ...p } : x))),
    [update],
  )
  const setKind = useCallback((key: string, kind: AttachmentKind) => patchEditable(key, { kind }), [patchEditable])
  /** 改类别 / 金额（用户手改的来源一律 manual） */
  const setFields = useCallback(
    (key: string, p: Partial<Pick<PendingFile, 'category' | 'amount' | 'amountSource'>>) => patchEditable(key, p),
    [patchEditable],
  )

  /**
   * 去掉一张待传的。没传上的那张可能其实已经存到服务端了（响应丢了）：先按它的附件 id 删一次（404 也算删掉），
   * 删成功才从列表里拿掉；网络不通删不掉就留着并提示，免得用户以为去掉了、实际还计在单据张数里。
   */
  const discard = useCallback(
    async (key: string): Promise<boolean> => {
      const it = ref.current.find((x) => x.key === key)
      if (!it || !removable(it)) return false
      // 登记过的（服务端有那一行）、或没传上但可能其实存上了的：按附件 id 删一次（同时记取消标记）
      if (deleteOnServer(it)) {
        patch(key, { error: '正在删除…' })
        try {
          await deleteAttachment(it.attId)
          invalidateLedger(qc)
        } catch (e) {
          patch(key, { error: `删不掉：${errorMessage(e)}` })
          return false
        }
      }
      remove(key)
      return true
    },
    [patch, remove, qc],
  )

  /** 保存记账（随记账一起登记）的请求发出前 / 落定后设这几行的登记状态（见 planState） */
  const setPlanState = useCallback(
    (keys: string[], planState: PendingFile['planState']) => update((xs) => xs.map((x) => (keys.includes(x.key) ? { ...x, planState } : x))),
    [update],
  )
  /** 保存请求失败：各行按发出前的状态落定（statesAfterPlanError） */
  const failPlan = useCallback(
    (before: Map<string, PendingFile['planState']>, e: unknown) => {
      const after = statesAfterPlanError(before, e)
      update((xs) => xs.map((x) => (after.has(x.key) ? { ...x, planState: after.get(x.key) } : x)))
    },
    [update],
  )

  /** 记账的附件：还没登记的（等着传的、上次登记失败的）先登记，登记不上就不传——不然只传上一部分时这一笔会按一部分进结算 */
  const planWaiting = useCallback(
    async (ownerId: string): Promise<boolean> => {
      const todo = ref.current.filter((x) => x.status === 'waiting' && needsPlan(x))
      return planItems(todo, priced, (items) => planAttachments(ownerId, items), update)
    },
    [priced, update],
  )

  /** 逐个传当前还在等的（传的过程中又选了新文件，也一起传掉）；失败的挂着，等用户点重试。
   *  记账的附件每张开始传之前都已登记（planWaiting），服务端那一行在文件传上来之前让这一笔保持待补。 */
  const drain = useCallback(
    async (ownerId: string): Promise<void> => {
      for (let next = ref.current.find(uploadable); next; next = ref.current.find(uploadable)) {
        if (owner === 'entry' && next.planState !== 'planned') {
          await planWaiting(ownerId)
          continue
        }
        const key = next.key
        patch(key, { status: 'uploading', progress: 0, error: undefined })
        try {
          const prepared = next.prepared ?? (await shrinkImage(next.file))
          patch(key, { prepared })
          if (prepared.size > MAX_UPLOAD_BYTES) throw Object.assign(new Error('文件太大了，单个不能超过 15 MB'), { fatal: true })
          const cur = ref.current.find((x) => x.key === key) ?? next
          await uploadAttachment(ownerId, prepared, {
            id: next.attId,
            kind: cur.kind,
            name: prepared.name || next.file.name,
            owner,
            onProgress: (r) => patch(key, { progress: r }),
            ...(priced ? uploadAmount(cur) : {}),
          })
          // 不再拿本地的类型、类别、金额和返回的比对补 PATCH：登记过的那一行上的就是准的（改动由用户在那一行上 PATCH）。
          // 先等刷新回来再从队列里拿掉：这一张一直有地方显示
          await invalidateLedger(qc).catch(() => undefined)
          remove(key)
        } catch (e) {
          patch(key, { status: 'failed', progress: 0, ...uploadFailure(e) })
        }
      }
    },
    [patch, remove, qc, owner, priced, planWaiting],
  )

  /** 传完所有在等的，返回还没传上的张数。已经有一轮在跑时等它跑完再接着传（serialRunner）。drain 不会变，只建一次 */
  const hasWaiting = useCallback(() => ref.current.some(uploadable), [])
  const countFailed = useCallback(() => ref.current.filter((x) => x.status === 'failed').length, [])
  const runner = useRef<((ownerId: string) => Promise<number>) | null>(null)
  const run = useCallback(
    (ownerId: string) => {
      runner.current ??= serialRunner(drain, hasWaiting, countFailed)
      return runner.current(ownerId)
    },
    [drain, hasWaiting, countFailed],
  )

  /** 把失败的（能重试的）重新排进去 */
  const requeueFailed = useCallback(
    () => update((xs) => xs.map((x) => (x.status === 'failed' && !x.fatal ? { ...x, status: 'waiting', error: undefined } : x))),
    [update],
  )

  return { items, add, patch, remove, discard, setKind, setFields, run, requeueFailed, setPlanState, failPlan }
}

export type UploadQueue = ReturnType<typeof useUploadQueue>
