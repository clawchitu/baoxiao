/*
 * 电脑端账目明细（设计稿 12）：按行程 / 本地分组的宽表，4 个金额各一列，发票数、凭证数单独成列；
 * 月份切换（网址带 ?month=）、筛选「全部 / 出差 / 本地费用 / 缺发票」。合计行来自接口。
 * 手机上也能打开（横向滚动），日常在手机上用「账本」。
 */
import { Fragment } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { AMOUNT_FIELDS, useEntries, type Entry } from '@/api/ledger'
import { useOfficeLabelOf } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { Chip, MonthPicker } from '@/components/ledger/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { dateRange, isMonth, monthLabel, monthOf, monthShort, shortDate, todayShanghai } from '@/lib/dates'
import { formatCell, formatMoney } from '@/lib/money'
import { cn } from '@/lib/utils'

type Filter = 'all' | 'trip' | 'local' | 'missing'
const FILTERS: { value: Filter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'trip', label: '出差' },
  { value: 'local', label: '本地费用' },
  { value: 'missing', label: '缺发票' },
]

export function EntriesTablePage() {
  const [params, setParams] = useSearchParams()
  const m = params.get('month')
  const month = isMonth(m) ? m : monthOf(todayShanghai())
  const filter = (FILTERS.some((f) => f.value === params.get('filter')) ? params.get('filter') : 'all') as Filter
  const set = (patch: Record<string, string>) => setParams({ ...Object.fromEntries(params), ...patch }, { replace: true })
  const q = useEntries(month)
  // 「办公费」那一列按这个月改过的名字（PR-Q，这里只显示，不放铅笔）
  const officeLabel = useOfficeLabelOf(month)
  const keep = (e: Entry) => filter !== 'missing' || e.invoice_count === 0
  const today = todayShanghai()

  return (
    <>
      <PageHeader
        title={`账目明细 · ${monthLabel(month)}`}
        right={
          <Button asChild size="sm" className="hidden lg:inline-flex">
            <Link to="/new">
              <Icon name="plus" size={18} />
              记一笔
            </Link>
          </Button>
        }
      />
      <div className="flex flex-wrap items-center gap-3">
        <MonthPicker month={month} onChange={(v) => set({ month: v })} className="w-full max-w-[360px]" />
        <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="筛选">
          {FILTERS.map((f) => (
            <Chip key={f.value} on={filter === f.value} onClick={() => set({ filter: f.value })}>
              {f.label}
            </Chip>
          ))}
        </div>
      </div>
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorCard error={q.error} onRetry={() => q.refetch()} />
      ) : (
        (() => {
          const tripGroups = filter === 'local' ? [] : q.data.trip_groups.map((g) => ({ ...g, entries: g.entries.filter(keep) })).filter((g) => g.entries.length)
          const local = filter === 'trip' ? [] : q.data.local_groups.flatMap((g) => g.entries).filter(keep).sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0))
          if (!tripGroups.length && !local.length)
            return <Card className="text-center text-[15px] text-muted-foreground">{filter === 'missing' ? '这个月的账都有发票了。' : '这个月还没有记账。'}</Card>
          const t = q.data.totals
          return (
            <div className="overflow-x-auto rounded-xl border border-border">
              <table className="w-full min-w-[860px] border-collapse bg-card text-[15px]" data-testid="entries-table">
                <thead>
                  <tr className="bg-muted text-[13.5px] text-muted-foreground">
                    <Th left>日期</Th>
                    <Th left>摘要</Th>
                    <Th>交通费</Th>
                    <Th>住宿费</Th>
                    <Th>招待费</Th>
                    <Th>{officeLabel}</Th>
                    <Th>发票</Th>
                    <Th>凭证</Th>
                    <Th />
                  </tr>
                </thead>
                <tbody>
                  {tripGroups.map((g) => {
                    const ongoing = g.trip.start_date <= today && today <= g.trip.end_date
                    return (
                      <Fragment key={g.trip.id}>
                        <GroupRow icon="plane">
                          <Link to={`/trips/${g.trip.id}`} className="hover:underline">
                            {g.trip.region} · {dateRange(g.trip.start_date, g.trip.end_date)} · {g.trip.nights} 晚 · 补贴 {formatMoney(g.trip.subsidy)}
                            {g.trip.cross_month || g.trip.subsidy_month !== month ? ` 计入 ${monthShort(g.trip.subsidy_month)}` : ''}
                            {ongoing ? ' · 出差中' : ''}
                          </Link>
                        </GroupRow>
                        {g.entries.map((e) => (
                          <Row key={e.id} e={e} />
                        ))}
                      </Fragment>
                    )
                  })}
                  {local.length > 0 && (
                    <>
                      <GroupRow icon="shop">本地费用</GroupRow>
                      {local.map((e) => (
                        <Row key={e.id} e={e} local />
                      ))}
                    </>
                  )}
                  {filter === 'all' && (
                    <tr className="bg-muted font-bold" data-testid="entries-sum">
                      <td className="px-2.5 py-3 text-left" colSpan={2}>
                        本月费用合计 {formatMoney(t.expense)}
                      </td>
                      {AMOUNT_FIELDS.map((f) => (
                        <Td key={f}>{formatCell(t[f])}</Td>
                      ))}
                      <Td>{t.invoice_count}</Td>
                      <Td>{t.other_count}</Td>
                      <Td />
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          )
        })()
      )}
      <p className="mt-3 text-[13.5px] text-muted-foreground">费用合计不含补贴和车补；补贴和报销单合计以「月度结算」为准。</p>
    </>
  )
}

function Th({ children, left }: { children?: React.ReactNode; left?: boolean }) {
  return <th className={cn('whitespace-nowrap border-b border-border px-2.5 py-[11px] font-semibold', left ? 'text-left' : 'text-right')}>{children}</th>
}

function Td({ children, left, className }: { children?: React.ReactNode; left?: boolean; className?: string }) {
  return <td className={cn('whitespace-nowrap border-b border-[#f0f1f3] px-2.5 py-3 tabular-nums', left ? 'text-left' : 'text-right', className)}>{children}</td>
}

function GroupRow({ icon, children }: { icon: 'plane' | 'shop'; children: React.ReactNode }) {
  return (
    <tr className="bg-[#fbfcfc]">
      <td colSpan={9} className="border-b border-[#f0f1f3] px-2.5 py-3 text-left font-bold text-[#111827]">
        <span className="inline-flex items-center gap-1.5">
          <Icon name={icon} size={18} />
          {children}
        </span>
      </td>
    </tr>
  )
}

function Row({ e, local }: { e: Entry; local?: boolean }) {
  const desc = [local ? e.client : '', e.description].filter(Boolean).join(' · ')
  return (
    <tr data-testid="entry-row">
      <Td left>{shortDate(e.date)}</Td>
      <Td left className="min-w-[150px] whitespace-normal text-[#4b5563]">
        {desc || '—'}
        {e.car_trip_id && <span className="ml-1.5 rounded-md bg-[#fef3c7] px-1.5 text-xs font-semibold text-[#b45309]">来自车补</span>}
      </Td>
      {AMOUNT_FIELDS.map((f) => (
        <Td key={f}>{formatCell(e[f])}</Td>
      ))}
      <Td className={e.invoice_count === 0 ? 'text-[#b45309]' : undefined}>{e.invoice_count}</Td>
      <Td>{e.other_count}</Td>
      <Td>
        <Link to={`/entries/${e.id}`} className="text-[13px] font-semibold text-primary">
          编辑
        </Link>
      </Td>
    </tr>
  )
}
