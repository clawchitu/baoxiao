/** 记账页面共用的小块：分段切换、快捷选项、月份切换、统计小格、一笔记账的类别行。 */
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { AMOUNT_FIELDS, type Entry } from '@/api/ledger'
import { useOfficeLabelOf } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { CardHint } from '@/components/ui/card'
import { addMonths, monthLabel, monthOf, monthShort } from '@/lib/dates'
import { formatMoney } from '@/lib/money'
import { categoryShort, officeLabelOver } from '@/lib/officeLabel'
import { cn } from '@/lib/utils'

/** 分段切换（设计稿 .seg） */
export function Seg<T extends string>({
  value,
  options,
  onChange,
  label,
  className,
}: {
  value: T
  options: { value: T; label: string; disabled?: boolean }[]
  onChange: (v: T) => void
  label: string
  className?: string
}) {
  return (
    <div role="tablist" aria-label={label} className={cn('flex rounded-[10px] bg-muted p-1', className)}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="tab"
          aria-selected={o.value === value}
          disabled={o.disabled}
          onClick={() => onChange(o.value)}
          className={cn(
            'flex h-11 flex-1 items-center justify-center rounded-[7px] text-base font-semibold text-muted-foreground disabled:opacity-50',
            o.value === value && 'bg-card text-foreground shadow-[0_1px_3px_rgba(0,0,0,.1)]',
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

/** 快捷选项（设计稿 .chip） */
export function Chip({ on, children, onClick, className }: { on?: boolean; children: ReactNode; onClick?: () => void; className?: string }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        'flex h-9 items-center rounded-lg border border-border bg-card px-3.5 text-[15px]',
        on && 'border-primary bg-[#f2faf7] font-semibold text-primary-dark',
        className,
      )}
    >
      {children}
    </button>
  )
}

/** 月份切换（设计稿 .month-pick） */
export function MonthPicker({ month, onChange, className }: { month: string; onChange: (m: string) => void; className?: string }) {
  return (
    <div className={cn('mb-3 flex h-14 items-center justify-between rounded-[10px] border border-border bg-card px-2.5', className)}>
      <button type="button" aria-label="上个月" className="flex size-11 items-center justify-center rounded-xl bg-muted" onClick={() => onChange(addMonths(month, -1))}>
        <Icon name="left" size={18} />
      </button>
      <b className="text-[19px] tabular-nums">{monthLabel(month)}</b>
      <button type="button" aria-label="下个月" className="flex size-11 items-center justify-center rounded-xl bg-muted" onClick={() => onChange(addMonths(month, 1))}>
        <Icon name="right" size={18} />
      </button>
    </div>
  )
}

export function Stat({ label, value, className, testId }: { label: string; value: ReactNode; className?: string; testId?: string }) {
  return (
    <div className={cn('min-w-0 rounded-xl bg-muted p-2.5', className)} data-testid={testId}>
      {/* 名字可能是自己改的（最多 8 个字，几个月不一样时更长）：放不下就换行，最多两行；金额自己占一行，不换行不截断 */}
      <span className="line-clamp-2 text-sm leading-6 break-words text-muted-foreground" title={label}>
        {label}
      </span>
      <b className="mt-0.5 block text-lg whitespace-nowrap tabular-nums">{value}</b>
    </div>
  )
}

/** 合计跨几个月、各月名字不一样时，在下面写清每个月叫什么（小格里放不下会省略，PR-V） */
export function OfficeNames({ months, className, testId }: { months: { month: string; label: string }[]; className?: string; testId?: string }) {
  if (new Set(months.map((m) => m.label)).size < 2) return null
  return (
    <CardHint className={className} data-testid={testId}>
      「{officeLabelOver(months)}」是报销单上的同一列，各月名字不一样：{months.map((m) => `${monthShort(m.month)}${m.label}`).join('，')}。
    </CardHint>
  )
}

/** 一笔记账按类别拆成几行（设计稿 .line）：「交通 售后 · 去程机票  680.00」，点进去改 */
export function EntryLines({ entry, className }: { entry: Entry; className?: string }) {
  const cats = AMOUNT_FIELDS.filter((f) => !/^0+(\.0+)?$/.test(entry[f]))
  // 「办公」按这一笔的结算月（日期所在的月）显示改过的名字（PR-Q，账本、行程详情只显示不放铅笔）
  const short = categoryShort(useOfficeLabelOf(monthOf(entry.date)))
  return (
    <Link to={`/entries/${entry.id}`} className={cn('block hover:bg-muted/60', className)} aria-label={`改这笔：${entry.description || (entry.pending ? '待补' : entry.total)}`}>
      {entry.pending && (
        <div className="flex items-center justify-between gap-2 border-t border-[#f3f4f6] px-4 py-2.5 text-[15.5px]" data-testid="pending-line">
          <span className="flex min-w-0 items-center gap-2">
            <PendingTag />
            <span className="truncate">{entry.description || <span className="text-muted-foreground">（无摘要）</span>}</span>
          </span>
          <b className="flex-none text-[#b45309]">{entry.pending_reason === 'uploading' ? '附件没传完' : entry.unpriced_count > 0 ? `${entry.unpriced_count} 张发票没金额` : '待补金额'}</b>
        </div>
      )}
      {cats.map((f) => (
        <div key={f} className="flex items-center justify-between gap-2 border-t border-[#f3f4f6] px-4 py-2.5 text-[15.5px]">
          <span className="flex min-w-0 items-center gap-2">
            <span className="flex-none rounded-md bg-[#f1f2f4] px-2 py-0.5 text-[12.5px] font-bold text-[#374151]">{short[f]}</span>
            <span className="truncate">{entry.description || <span className="text-muted-foreground">（无摘要）</span>}</span>
            {entry.car_trip_id && <span className="flex-none rounded-md bg-[#fef3c7] px-1.5 text-xs font-semibold text-[#b45309]">来自车补</span>}
          </span>
          {/* 待补的那笔还没算进合计：已填的金额灰着显示 */}
          <b className={cn('flex-none tabular-nums', entry.pending && 'font-medium text-muted-foreground')}>{formatMoney(entry[f], { symbol: false })}</b>
        </div>
      ))}
    </Link>
  )
}

/** 合计旁边的「另有 N 笔待补」：待补的不算进合计和张数（和结算同一口径，PR-N），这里提醒一下 */
export function PendingCount({ n, className }: { n: number; className?: string }) {
  if (!n) return null
  return (
    <span className={cn('font-semibold text-[#b45309]', className)} data-testid="pending-count">
      另有 {n} 笔待补（不算进合计）
    </span>
  )
}

/** 待补（先记后补，还没填金额）的醒目标签 */
export function PendingTag({ className }: { className?: string }) {
  return <span className={cn('flex-none rounded-md bg-[#fbbf24] px-2 py-0.5 text-[12.5px] font-bold text-[#78350f]', className)}>待补</span>
}

export function AttachCounts({ invoices, others, className }: { invoices: number; others: number; className?: string }) {
  if (!invoices && !others) return <span className={cn('text-[#b45309]', className)}>还没有发票</span>
  const parts = [invoices ? `发票 ${invoices} 张` : '', others ? `凭证 ${others} 份` : ''].filter(Boolean)
  return <span className={className}>{parts.join(' · ')}</span>
}
