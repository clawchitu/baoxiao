/*
 * 账本（设计稿 07）：[出差行程] 行程列表 → 行程详情；[本地费用] 按「客户 + 日期」成组（一组 = 报销单一行）；
 * [车补] 先占位（PR9）。标签和月份记在网址里（?tab=local&month=2026-11）。
 */
import { Link, useSearchParams } from 'react-router-dom'
import { useEntries, useTrips } from '@/api/ledger'
import { Icon } from '@/components/Icons'
import { AttachCounts, EntryLines, MonthPicker, Seg } from '@/components/ledger/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { dateRange, dayLabel, isMonth, monthOf, monthShort, todayShanghai } from '@/lib/dates'
import { formatMoney } from '@/lib/money'

type Tab = 'trips' | 'local' | 'car'

export function LedgerPage() {
  const [params, setParams] = useSearchParams()
  const tab = (['trips', 'local', 'car'].includes(params.get('tab') ?? '') ? params.get('tab') : 'trips') as Tab
  const monthParam = params.get('month')
  const month = isMonth(monthParam) ? monthParam : monthOf(todayShanghai())
  const set = (patch: Record<string, string>) => setParams({ ...Object.fromEntries(params), ...patch }, { replace: true })
  return (
    <>
      <PageHeader title="账本" />
      <Seg
        label="账本分类"
        className="mb-3 lg:max-w-[480px]"
        value={tab}
        onChange={(v) => set({ tab: v })}
        options={[
          { value: 'trips', label: '出差行程' },
          { value: 'local', label: '本地费用' },
          { value: 'car', label: '车补' },
        ]}
      />
      {tab === 'trips' && <TripList />}
      {tab === 'local' && <LocalList month={month} onMonth={(m) => set({ month: m })} />}
      {tab === 'car' && (
        <Card className="text-center">
          <p className="text-lg font-semibold">车补正在建设中</p>
          <CardHint className="mt-1.5">下一个版本加上「记车补」。</CardHint>
        </Card>
      )}
    </>
  )
}

function TripList() {
  const q = useTrips()
  const today = todayShanghai()
  if (q.isPending) return <Loading />
  if (q.isError) return <ErrorCard error={q.error} onRetry={() => q.refetch()} />
  const trips = q.data.trips
  return (
    <>
      {trips.length === 0 && <Card className="mb-3 text-center text-[15px] text-muted-foreground">还没有出差行程。出差先建行程，再记账。</Card>}
      <div className="lg:grid lg:grid-cols-2 lg:gap-3">
        {trips.map((t) => {
          const ongoing = t.start_date <= today && today <= t.end_date
          return (
            <Link key={t.id} to={`/trips/${t.id}`} className="mb-3 block lg:mb-0" data-testid="trip-card">
              <Card className={ongoing ? 'border-primary' : undefined}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <b className="block truncate text-[17px]">{t.region}</b>
                    <span className="text-sm text-muted-foreground">
                      {dateRange(t.start_date, t.end_date)} · {t.nights} 晚 · {t.entry_count} 笔
                    </span>
                  </div>
                  <b className="flex-none text-lg tabular-nums">{formatMoney(t.totals.total)}</b>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
                  {ongoing && <Badge>出差中</Badge>}
                  <Badge variant="gray">
                    补贴 {formatMoney(t.subsidy)} · 计入 {monthShort(t.subsidy_month)}
                  </Badge>
                  <AttachCounts invoices={t.totals.invoice_count} others={t.totals.other_count} />
                </div>
              </Card>
            </Link>
          )
        })}
      </div>
      <Button asChild block className="mt-3 lg:max-w-[360px]">
        <Link to="/trips/new">
          <Icon name="plus" size={18} />
          新建出差行程
        </Link>
      </Button>
    </>
  )
}

function LocalList({ month, onMonth }: { month: string; onMonth: (m: string) => void }) {
  const q = useEntries(month)
  return (
    <>
      <MonthPicker month={month} onChange={onMonth} className="lg:max-w-[480px]" />
      <CardHint className="mx-1 -mt-0.5 mb-3">同一客户、同一天 = 报销单上的一行；本地费用没有补贴。</CardHint>
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorCard error={q.error} onRetry={() => q.refetch()} />
      ) : (
        <div className="lg:grid lg:grid-cols-2 lg:gap-3">
          {q.data.local_groups.length === 0 && (
            <Card className="mb-3 text-center text-[15px] text-muted-foreground lg:col-span-2">这个月还没有本地费用。</Card>
          )}
          {q.data.local_groups.map((g) => (
            <Card key={`${g.client}-${g.date}`} className="mb-3 px-0 pb-2 lg:mb-0" data-testid="local-group">
              <div className="flex items-start justify-between px-4 pb-2">
                <div>
                  <b className="text-[17px]">{g.client}</b>
                  <div className="text-sm text-muted-foreground">{dayLabel(g.date)}</div>
                </div>
                <b className="text-lg tabular-nums">{formatMoney(g.totals.expense)}</b>
              </div>
              {g.entries.map((e) => (
                <EntryLines key={e.id} entry={e} />
              ))}
              <div className="flex items-center gap-2 border-t border-[#f3f4f6] px-4 pt-2.5 text-[13px] text-muted-foreground">
                <Icon name="clip" size={18} />
                <AttachCounts invoices={g.totals.invoice_count} others={g.totals.other_count} />
              </div>
            </Card>
          ))}
        </div>
      )}
      <Card className="mb-3 mt-3 border-dashed bg-muted shadow-none">
        <b>记本地费用怎么选类别</b>
        <CardHint className="mt-1">
          吃饭、娱乐 → 招待费；给客户安排住宿 → 住宿费。客户名请点联想里的，避免同一个客户写法不同被分成两行。
        </CardHint>
      </Card>
      <Button asChild block className="lg:max-w-[360px]">
        <Link to="/new?mode=local">
          <Icon name="plus" size={18} />
          记一笔本地费用
        </Link>
      </Button>
    </>
  )
}
