/*
 * 多张发票逐笔确认的数据和动作（PR-M）：界面见 components/ledger/InvoiceBatch.tsx。
 */
import { useCallback, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { errorMessage, isApiError } from '@/api/client'
import {
  AMOUNT_FIELDS,
  deleteAttachment,
  deleteEntry,
  invalidateLedger,
  newId,
  parseInvoiceQueued,
  saveEntry,
  uploadAttachment,
  type AmountField,
  type EntryInput,
  type InvoiceParse,
} from '@/api/ledger'
import { isDate } from '@/lib/dates'
import { parseAmount } from '@/lib/money'

/** 发票类别认不出时先放的那一栏（黄总 12/1：分类由财务核对，别让用户操心） */
export const FALLBACK_CATEGORY: AmountField = 'amt_office'

export interface BatchRow {
  key: string
  file: File
  /** 从当前这一笔挪过来的附件 id：新的一笔存好后从原来那笔删掉（本来就没传上的删时 404，也算删掉） */
  moveFrom?: string
  /** 新记的这一笔和它的附件 id：客户端生成，重试复用 */
  entryId: string
  attId: string
  status: 'parsing' | 'ready' | 'saving' | 'saved'
  /** 记账已经建好（附件还没传上）：提示「已经记上了」 */
  created?: boolean
  /** 发过建记账的请求（结果可能不知道：服务端存上了、响应丢了）：点「不要」时按客户端 id 删一次，404 也算删掉（PR-M Codex 必须修 4） */
  attempted?: boolean
  r: InvoiceParse | null
  amount: string
  date: string
  category: AmountField
  error?: string
  warn?: string
}

export type Common = Pick<EntryInput, 'mode' | 'trip_id' | 'client'>

/** 识别结果是否完整、可以不看就「全部保存」：金额日期都认出来、没对不上、不是多张票、没传过 */
/** 服务端没读完整个文件、什么都没填的原因 */
export function reasonText(r: InvoiceParse | null | undefined): string | null {
  if (r?.reason === 'pages') return '这个文件超过 20 页，没法确认里面只有一张票，没自动填，请对着发票填写'
  if (r?.reason === 'unreadable') return '这个文件没能完整读出来（可能是扫描件或文件太大），没自动填，请对着发票填写'
  return null
}

/**
 * 列表里重复的发票（号码相同）：行 key → 和谁重复。先和上面这一笔里的发票比，再和列表里排在前面的比（PR-M Opus 建议 3）。
 * 重复的不进「全部保存」，并标出来。
 */
export function duplicateKeys(rows: Pick<BatchRow, 'key' | 'r'>[], mainNos: (string | null)[]): Map<string, string> {
  const seen = new Map<string, string>()
  for (const no of mainNos) if (no) seen.set(no, '上面这一笔里的发票')
  const dup = new Map<string, string>()
  rows.forEach((row, i) => {
    const no = row.r?.invoice_no
    if (!no) return
    const first = seen.get(no)
    if (first) dup.set(row.key, first)
    else seen.set(no, `列表里第 ${i + 1} 张`)
  })
  return dup
}

/**
 * 每行正在跑的保存（建记账 + 传发票）：「不要」先等它落定（成功或失败）再按客户端 id 删，
 * 免得删除先到、建记账后到，留下一笔没人要的账（PR-M Opus 第 2 轮细节 3）。
 */
export function inflightTracker() {
  const running = new Map<string, Promise<unknown>>()
  return {
    track<T>(key: string, p: Promise<T>): Promise<T> {
      running.set(key, p)
      const clear = () => {
        if (running.get(key) === p) running.delete(key)
      }
      p.then(clear, clear)
      return p
    },
    settled(key: string): Promise<void> {
      const p = running.get(key)
      return p ? p.then(
        () => undefined,
        () => undefined,
      ) : Promise.resolve()
    },
  }
}

/** 服务端说这个 id 已经取消过（「不要」的删除先到了，记了取消标记）：这一行按已去掉处理 */
export function isCancelled(e: unknown): boolean {
  return isApiError(e, 409) && e.code === 'cancelled'
}

export function cleanParse(r: InvoiceParse | null): boolean {
  return !!r && !!r.amount && !!r.date && !r.multi && r.mismatch.length === 0 && !r.duplicate
}

/** 这一行要存进去的内容；不全返回错误文案 */
export function rowInput(row: Pick<BatchRow, 'amount' | 'date' | 'category'>, common: Common): EntryInput | string {
  const a = parseAmount(row.amount)
  if (!a.ok) return `金额${a.error}`
  if (a.cents <= 0) return '请填金额'
  if (!isDate(row.date)) return '请选日期'
  const amounts = Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, f === row.category ? a.value : ''])) as Record<AmountField, string>
  return { ...common, date: row.date, ...amounts, description: '' }
}

/** onDropped：点了「不要」/「放回这一笔」、从列表里拿掉之后（从这一笔挪过来的要放回去，PR-M Opus 建议 6） */
export function useInvoiceBatch(opts: { onDropped?: (row: BatchRow) => void } = {}) {
  const qc = useQueryClient()
  const ref = useRef<BatchRow[]>([])
  const [rows, setRows] = useState<BatchRow[]>([])
  const update = useCallback((fn: (xs: BatchRow[]) => BatchRow[]) => {
    ref.current = fn(ref.current)
    setRows(ref.current)
  }, [])
  const patch = useCallback((key: string, p: Partial<BatchRow>) => update((xs) => xs.map((x) => (x.key === key ? { ...x, ...p } : x))), [update])

  // 没认出的日期留空让用户选，不拿当前表单的日期顶上（那是另一张发票的日期，PR-M 自审建议 3）
  const fill = (r: InvoiceParse): Partial<BatchRow> => ({
    status: 'ready',
    r,
    amount: r.amount ?? '',
    date: r.date ?? '',
    category: r.category ?? FALLBACK_CATEGORY,
  })

  /** 加进列表；带着识别结果来的（「单独记一笔」）不再识别 */
  const add = (items: { file: File; moveFrom?: string; r?: InvoiceParse }[]) => {
    const added: BatchRow[] = items.map(({ file, moveFrom, r }) => ({
      key: newId(),
      file,
      moveFrom,
      entryId: newId(),
      attId: newId(),
      status: 'parsing',
      r: null,
      amount: '',
      date: '',
      category: FALLBACK_CATEGORY,
      ...(r ? fill(r) : {}),
    }))
    update((xs) => [...xs, ...added])
    for (const row of added.filter((x) => x.status === 'parsing'))
      // 从这一笔挪过来的（改一笔时可能已经传上了）：查重时排除它自己（PR-M Opus 细节 3）
      parseInvoiceQueued(row.file, row.moveFrom)
        .then((r) => patch(row.key, fill(r)))
        .catch((e) => patch(row.key, { status: 'ready', error: `没识别出来（${errorMessage(e)}），请对着发票填写` }))
  }

  const [inflight] = useState(inflightTracker)
  const save = (key: string, common: Common | string): Promise<boolean> => inflight.track(key, saveNow(key, common))
  const saveNow = async (key: string, common: Common | string): Promise<boolean> => {
    const row = ref.current.find((x) => x.key === key)
    if (!row || row.status === 'saving' || row.status === 'saved' || row.status === 'parsing') return false
    if (typeof common === 'string') {
      patch(key, { error: common })
      return false
    }
    const input = rowInput(row, common)
    if (typeof input === 'string') {
      patch(key, { error: input })
      return false
    }
    patch(key, { status: 'saving', error: undefined, attempted: true })
    try {
      // 重试用同一个客户端 id：上次其实存上了的，POST 返回那一笔（内容不同再 PUT），不会记成两笔
      await saveEntry(row.entryId, false, input)
      patch(key, { created: true })
      await uploadAttachment(row.entryId, row.file, { id: row.attId, kind: 'invoice', name: row.file.name })
    } catch (e) {
      if (isCancelled(e)) {
        // 之前点过「不要」、删除已经在服务端生效（响应丢了）：这一笔不会再建，按已去掉处理（PR-M Codex 第 3 轮必须修）
        update((xs) => xs.filter((x) => x.key !== key))
        invalidateLedger(qc)
        opts.onDropped?.(row)
        return false
      }
      patch(key, { status: 'ready', error: `${errorMessage(e)}，点「保存这一笔」重试（不会记成两笔）` })
      invalidateLedger(qc)
      return false
    }
    let warn: string | undefined
    if (row.moveFrom) {
      try {
        await deleteAttachment(row.moveFrom)
      } catch {
        warn = '新的一笔已记好，但这张还挂在原来那笔上，请到原来那笔把它删掉'
      }
    }
    patch(key, { status: 'saved', warn })
    invalidateLedger(qc)
    return true
  }

  const saveAll = async (common: Common | string, mainNos: (string | null)[] = []) => {
    const dup = duplicateKeys(ref.current, mainNos)
    for (const row of ref.current.filter((x) => x.status === 'ready' && cleanParse(x.r) && !dup.has(x.key))) await save(row.key, common)
  }

  /** 「不要」：发过建记账请求的（不管成没成）先按客户端 id 把那笔删掉，没建上的 404 也算删掉 */
  const drop = async (key: string) => {
    await inflight.settled(key)
    const row = ref.current.find((x) => x.key === key)
    if (row?.attempted) {
      patch(key, { status: 'saving', error: undefined })
      try {
        await deleteEntry(row.entryId)
      } catch (e) {
        if (!isApiError(e, 404)) {
          patch(key, { status: 'ready', error: `${errorMessage(e)}，已记上的这笔没删掉，请重试` })
          return
        }
      } finally {
        invalidateLedger(qc)
      }
    }
    update((xs) => xs.filter((x) => x.key !== key))
    if (row) opts.onDropped?.(row)
  }
  const pending = rows.filter((x) => x.status !== 'saved').length
  return { rows, add, patch, save, saveAll, drop, pending }
}

export type InvoiceBatch = ReturnType<typeof useInvoiceBatch>

