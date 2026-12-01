/*
 * 多张发票，逐笔确认（PR-M，黄总 12/1 10:57「都要」）：一张发票 = 一笔，两张票的金额绝不混在一起。
 * - 一次选了 ≥2 张 PDF / OFD，或者一笔里已有发票、又加的那张点了「单独记一笔」，都进这个列表。
 * - 每张逐个识别（parseInvoiceQueued 排队，不把服务端打满），可改金额、日期、类别，可预览。
 * - 「保存这一笔」：用客户端 id 新记一笔（重试不会记两笔）、再把这张传上去；客户 / 行程沿用上面的表单。
 *   从当前这一笔挪过来的（moveFrom），新的一笔存好、传好之后才从原来那笔删掉，中途失败不丢。
 * - 「全部保存」只存识别完整、没有对不上、没重复的；其余要逐张确认。没认出金额的明确提示「没认出金额，请填写」。
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AMOUNT_FIELDS, AMOUNT_LABELS, type AmountField } from '@/api/ledger'
import { Button } from '@/components/ui/button'
import { Card, CardHint, CardTitle } from '@/components/ui/card'
import { isOfd } from '@/lib/defaultKind'
import { cleanParse, duplicateKeys, type BatchRow, type Common, type InvoiceBatch, reasonText } from '@/lib/invoiceBatch'
import { formatMoney, parseAmount } from '@/lib/money'
import { cn } from '@/lib/utils'
import { FullViewer, type ViewerSource } from './FullViewer'

function monthDay(d: string): string {
  return `${Number(d.slice(5, 7))}月${Number(d.slice(8, 10))}日`
}

export function InvoiceBatchList({
  batch,
  common,
  disabled,
  mainNos = [],
}: {
  batch: InvoiceBatch
  common: () => Common | string
  disabled?: boolean
  /** 上面这一笔里的发票号码：列表里同号的算重复 */
  mainNos?: (string | null)[]
}) {
  const [viewing, setViewing] = useState<ViewerSource | null>(null)
  if (!batch.rows.length) return null
  const dup = duplicateKeys(batch.rows, mainNos)
  const ready = batch.rows.filter((x) => x.status === 'ready')
  const clean = ready.filter((x) => cleanParse(x.r) && !dup.has(x.key)).length
  return (
    <Card className="mt-4 border-2 border-primary/40" data-testid="invoice-batch">
      {viewing && <FullViewer source={viewing} onClose={() => setViewing(null)} />}
      <CardTitle>多张发票，逐笔确认</CardTitle>
      <CardHint className="mb-3">一张发票记一笔，客户 / 行程用上面表单里的。核对好金额再保存。</CardHint>
      <div className="space-y-3">
        {batch.rows.map((row) => (
          <BatchRowView key={row.key} row={row} dupOf={dup.get(row.key)} batch={batch} common={common} disabled={disabled} onView={setViewing} />
        ))}
      </div>
      {ready.length > 0 && (
        <div className="mt-3">
          <Button block disabled={disabled || clean === 0} onClick={() => void batch.saveAll(common(), mainNos)} data-testid="batch-save-all">
            全部保存（{clean} 笔）
          </Button>
          {ready.length > clean && <CardHint className="mt-1.5">另有 {ready.length - clean} 张要核对，请逐张点「保存这一笔」。</CardHint>}
        </div>
      )}
    </Card>
  )
}

function BatchRowView({
  row,
  dupOf,
  batch,
  common,
  disabled,
  onView,
}: {
  row: BatchRow
  /** 和谁是同一张发票（号码相同） */
  dupOf?: string
  batch: InvoiceBatch
  common: () => Common | string
  disabled?: boolean
  onView: (s: ViewerSource) => void
}) {
  const r = row.r
  const amountReview = !!r?.mismatch.includes('amount')
  const why = reasonText(r)
  const noAmount = row.status !== 'parsing' && !r?.multi && !why && !r?.amount
  if (row.status === 'saved') {
    const a = parseAmount(row.amount)
    return (
      <div className="rounded-lg bg-[#f2faf7] px-3 py-2.5 text-[14.5px] text-primary-dark" data-testid="batch-saved">
        已记好一笔：{AMOUNT_LABELS[row.category]} {formatMoney(a.ok ? a.value : row.amount)}，{monthDay(row.date)}
        <Link to={`/entries/${row.entryId}`} className="ml-1.5 underline">
          去看看 ›
        </Link>
        {row.warn && <span className="mt-1 block font-semibold text-[#b45309]">{row.warn}</span>}
      </div>
    )
  }
  const locked = disabled || row.status !== 'ready'
  return (
    <div className="rounded-lg border border-border p-3" data-testid="batch-row">
      <button
        type="button"
        className="mb-2 block max-w-full truncate text-left text-[14px] font-semibold text-primary underline"
        onClick={() => onView({ file: row.file, name: row.file.name, doc: true, ofd: isOfd(row.file), unsaved: true })}
      >
        {row.file.name || '发票'}（点开看）
      </button>
      {row.status === 'parsing' && <p className="text-[14px] text-muted-foreground">正在识别…</p>}
      {r?.multi && (
        <p role="alert" className="mb-2 rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]" data-testid="batch-multi">
          这个 PDF 里有多张票，请拆开再传
        </p>
      )}
      {noAmount && !r?.multi && !amountReview && (
        <p role="alert" className="mb-2 rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]" data-testid="batch-no-amount">
          没认出金额，请填写
        </p>
      )}
      {amountReview && (
        <p role="alert" className="mb-2 rounded-lg border-2 border-[#dc2626] bg-[#fef2f2] px-3 py-2 font-bold text-[#991b1b]">
          ⚠ 发票上几处金额对不上，{r?.amount ? '请对着发票仔细核对金额' : '没自动填，请对着发票填写'}
        </p>
      )}
      {dupOf && (
        <p role="alert" className="mb-2 rounded-lg border-2 border-[#dc2626] bg-[#fef2f2] px-3 py-2 font-bold text-[#991b1b]" data-testid="batch-dup">
          ⚠ 和{dupOf}号码相同，是同一张发票，别记两次
        </p>
      )}
      {why && (
        <p role="alert" className="mb-2 rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]" data-testid="batch-reason">
          {why}
        </p>
      )}
      {row.status !== 'parsing' && !r?.multi && !why && !r?.date && (
        <p role="alert" className="mb-2 rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]" data-testid="batch-no-date">
          没认出日期，请选日期
        </p>
      )}
      {row.created && (
        <p role="alert" className="mb-2 rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]" data-testid="batch-created">
          这笔已经记上了，发票还没传上：点「保存这一笔」重传；点「不要」会把这笔删掉
        </p>
      )}
      {r?.duplicate && (
        <p role="alert" className="mb-2 rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]">
          这张发票已经传过（{monthDay(r.duplicate.date)}那笔）
        </p>
      )}
      <div className="grid grid-cols-2 gap-2">
        <label className={cn('block rounded-lg border border-border px-2.5 py-1.5', amountReview && 'border-2 border-[#dc2626] bg-[#fef2f2]', noAmount && 'border-[#f59e0b]')}>
          <span className="block text-[13px] font-semibold text-muted-foreground">金额</span>
          <input
            inputMode="decimal"
            aria-label="金额"
            disabled={locked}
            value={row.amount}
            placeholder="0.00"
            onChange={(ev) => batch.patch(row.key, { amount: ev.target.value, error: undefined })}
            className="w-full bg-transparent text-[20px] font-bold tabular-nums outline-none"
          />
        </label>
        <label className="block rounded-lg border border-border px-2.5 py-1.5">
          <span className="block text-[13px] font-semibold text-muted-foreground">类别</span>
          <select
            aria-label="类别"
            disabled={locked}
            value={row.category}
            onChange={(ev) => batch.patch(row.key, { category: ev.target.value as AmountField })}
            className="w-full bg-transparent py-1 text-[16px] outline-none"
          >
            {AMOUNT_FIELDS.map((f) => (
              <option key={f} value={f}>
                {AMOUNT_LABELS[f]}
              </option>
            ))}
          </select>
        </label>
        <label className="col-span-2 block rounded-lg border border-border px-2.5 py-1.5">
          <span className="block text-[13px] font-semibold text-muted-foreground">日期</span>
          <input
            type="date"
            aria-label="日期"
            disabled={locked}
            value={row.date}
            onChange={(ev) => batch.patch(row.key, { date: ev.target.value, error: undefined })}
            className="w-full bg-transparent py-1 text-[16px] outline-none"
          />
        </label>
      </div>
      {r?.invoice_no && <p className="mt-1.5 text-[12.5px] text-muted-foreground">发票号码 {r.invoice_no}</p>}
      {row.error && (
        <p role="alert" className="mt-1.5 text-sm text-destructive">
          {row.error}
        </p>
      )}
      <div className="mt-2.5 grid grid-cols-2 gap-2">
        <Button variant="ghost" size="sm" disabled={locked} onClick={() => void batch.drop(row.key)} data-testid="batch-drop">
          {row.moveFrom ? '放回这一笔' : '不要'}
        </Button>
        <Button size="sm" disabled={locked} onClick={() => void batch.save(row.key, common())} data-testid="batch-save">
          {row.status === 'saving' ? '保存中…' : '保存这一笔'}
        </Button>
      </div>
    </div>
  )
}
