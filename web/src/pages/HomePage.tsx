/*
 * 首页（设计稿 02）：本月概览（合计 = 费用 + 补贴，车补另列一格、不算进合计；全部来自 /api/summary，用 PR3 的规则算）、
 * 进行中的行程卡 →「记今天的账」、快捷入口、最近记的 5 笔（记账和车补）。
 */
import { Link } from 'react-router-dom'
import type { Me } from '@/api/account'
import type { CarTrip } from '@/api/car'
import { pendingReasonText, useSummary, type Entry, type OngoingTrip } from '@/api/ledger'
import { useOfficeLabelOf } from '@/api/settle'
import { Icon, type IconName } from '@/components/Icons'
import { PendingTag, Stat } from '@/components/ledger/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardTitle } from '@/components/ui/card'
import { placeText } from '@/lib/car'
import { dateRange, dayLabel, monthOf, monthShort, shortDate } from '@/lib/dates'
import { entryTitle } from '@/lib/entryText'
import { categoryShort } from '@/lib/officeLabel'
import { formatMoney, formatShort } from '@/lib/money'
import { mergeRecent } from '@/lib/recent'
import { cn } from '@/lib/utils'

export function HomePage({ me }: { me: Me }) {
  const greeting = me.name ? `你好，${me.name}` : '你好'
  const q = useSummary()
  const s = q.data
  const recent = s ? mergeRecent(s.recent, s.recent_cars) : []
  return (
    <>
      <PageHeader title={greeting} right={s && <Badge variant="gray">{monthShort(s.month)}</Badge>} />
      {!me.name || !me.dept ? (
        <Card className="mb-3 text-[15px]">先到「我的」里填好姓名和部门，生成报销单要用。</Card>
      ) : null}
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorCard error={q.error} onRetry={() => q.refetch()} />
      ) : (
        <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:items-start lg:gap-4">
          <div>
            <Card className="mb-3" data-testid="overview">
              <div className="text-sm text-muted-foreground">本月可报销合计</div>
              <div className="text-[34px] font-bold tabular-nums tracking-wide" data-testid="month-total">
                {formatMoney(s!.total)}
              </div>
              {s!.car_km !== '0' && (
                <p className="mt-0.5 text-[14px] leading-relaxed text-muted-foreground" data-testid="home-car-note">
                  不含车补 {formatMoney(s!.car_amount)}（{s!.car_km} 公里），<span className="inline-block">单独出车补单</span>
                </p>
              )}
              <div className="mt-3 grid grid-cols-2 gap-2">
                <Stat label="费用" value={formatShort(s!.expense)} />
                <Stat label="出差补贴" value={formatShort(s!.subsidy)} />
                <Stat label="车补" value={formatShort(s!.car_amount)} testId="home-car" />
                <Stat label="发票" value={`${s!.invoice_count} 张`} />
              </div>
              <p className="mt-2 text-[13.5px] leading-relaxed text-muted-foreground">
                报销单共 {s!.row_count} 行（上限 21 行，超了会拆成第二张）
              </p>
              {s!.pending_count > 0 && (
                <Link to={`/settle/${s!.month}`} className="mt-2 block rounded-xl bg-[#fef3c7] px-3 py-2 text-[14px] font-semibold text-[#78350f]" data-testid="home-pending">
                  有 {s!.pending_count} 笔待补（{(s!.pending_reasons ?? []).map((r) => pendingReasonText(r)).join('、') || '没填金额'}，不算进合计），点这里去补 ›
                </Link>
              )}
            </Card>
            {s!.ongoing.map((t) => (
              <OngoingCard key={t.id} trip={t} today={s!.today} />
            ))}
            <div className="mb-3 grid grid-cols-3 gap-2">
              <Quick to="/trips/new" icon="plane" title="新建出差" sub="先建行程" />
              <Quick to="/new?mode=local" icon="shop" title="本地费用" sub="请客、住宿" gray />
              <Quick to="/car/new" icon="car" title="记车补" sub="开私车" gray />
            </div>
          </div>
          <Card className="mb-3 pb-1">
            <div className="mb-1 flex items-center justify-between">
              <CardTitle className="mb-0">最近记的</CardTitle>
              <Link to="/ledger" className="text-sm text-muted-foreground">
                全部 ›
              </Link>
            </div>
            {recent.length === 0 ? (
              <p className="py-4 text-center text-[15px] text-muted-foreground">还没有记过账，点下面的「记一笔」开始。</p>
            ) : (
              <ul data-testid="recent">
                {recent.map((x) => (
                  <li key={x.kind === 'car' ? x.car.id : x.entry.id} className="border-t border-[#f0f1f3] first:border-t-0">
                    {x.kind === 'car' ? <CarRow c={x.car} /> : <EntryRow e={x.entry} />}
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
    </>
  )
}

function OngoingCard({ trip, today }: { trip: OngoingTrip; today: string }) {
  const days = trip.nights + 1
  const pct = Math.min(100, Math.round((trip.day_index / days) * 100))
  return (
    <Card className="mb-3 border-primary" data-testid="ongoing-trip">
      <div className="flex items-center justify-between gap-2">
        <Badge>
          <span className="inline-block size-2 rounded-full bg-primary" />
          出差中 · 第 {trip.day_index} 天
        </Badge>
        <span className="text-sm text-muted-foreground">
          {trip.nights} 晚 · 补贴 {formatMoney(trip.subsidy)}
        </span>
      </div>
      <div className="mt-2.5 text-xl font-bold">{trip.region}</div>
      <div className="text-sm text-muted-foreground">
        {dayLabel(trip.start_date).split(' ')[0]} – {dayLabel(trip.end_date).split(' ')[0]} · 已记 {formatMoney(trip.expense_total)}
      </div>
      <div className="mt-2.5 h-2 overflow-hidden rounded-md bg-[#eef0f3]">
        <div className="h-full rounded-md bg-primary" style={{ width: `${pct}%` }} />
      </div>
      <div className="mt-3.5 grid grid-cols-2 gap-2.5">
        <Button asChild size="sm">
          <Link to={`/new?mode=trip&trip=${trip.id}&date=${today}`}>
            <Icon name="plus" size={18} />
            记今天的账
          </Link>
        </Button>
        <Button asChild size="sm" variant="ghost">
          <Link to={`/trips/${trip.id}`} aria-label={`查看行程 ${trip.region} ${dateRange(trip.start_date, trip.end_date)}`}>
            查看行程
          </Link>
        </Button>
      </div>
    </Card>
  )
}

function Quick({ to, icon, title, sub, gray, disabled }: { to?: string; icon: IconName; title: string; sub: string; gray?: boolean; disabled?: boolean }) {
  const body = (
    <>
      <span className={cn('flex size-[42px] items-center justify-center rounded-[10px]', gray ? 'bg-[#f1f2f4] text-[#4b5563]' : 'bg-accent text-primary')}>
        <Icon name={icon} />
      </span>
      <b className="mt-2 block text-base">{title}</b>
      <span className="text-sm text-muted-foreground">{sub}</span>
    </>
  )
  const cls = 'block rounded-xl border border-border bg-card p-3 shadow-xs'
  if (disabled || !to)
    return (
      <div className={cn(cls, 'opacity-50')} aria-disabled="true">
        {body}
      </div>
    )
  return (
    <Link to={to} className={cls}>
      {body}
    </Link>
  )
}

/** 最近记的一笔账 */
function EntryRow({ e }: { e: Entry }) {
  return (
    <Link to={`/entries/${e.id}`} className="flex items-center gap-3 py-3">
      <span className={cn('flex size-[42px] flex-none items-center justify-center rounded-[10px]', e.mode === 'trip' ? 'bg-accent text-primary' : 'bg-[#f1f2f4] text-[#4b5563]')}>
        <Icon name={e.mode === 'trip' ? 'plane' : 'shop'} />
      </span>
      <span className="min-w-0 flex-1">
        <EntryTitle e={e} />
        <span className="block truncate text-[13.5px] text-muted-foreground">
          {[shortDate(e.date), e.description, e.invoice_count ? `${e.invoice_count} 张发票` : '还没有发票'].filter(Boolean).join(' · ')}
        </span>
      </span>
      {e.pending ? (
        <span className="flex flex-none items-center gap-1.5">
          <PendingTag />
          <b className="text-[15px] text-[#b45309]">{e.pending_reason === 'no_amount' || !e.pending_reason ? '待补金额' : pendingReasonText(e.pending_reason, e.unpriced_count)}</b>
        </span>
      ) : (
        <b className="flex-none text-base tabular-nums">{formatMoney(e.total)}</b>
      )}
    </Link>
  )
}

/** 最近记的一条车补 */
function CarRow({ c }: { c: CarTrip }) {
  return (
    <Link to={`/car/${c.id}`} className="flex items-center gap-3 py-3" data-testid="recent-car">
      <span className="flex size-[42px] flex-none items-center justify-center rounded-[10px] bg-[#f1f2f4] text-[#4b5563]">
        <Icon name="car" />
      </span>
      <span className="min-w-0 flex-1">
        <b className="block truncate text-base">{placeText(c.origin, c.destination, c.round_trip)}</b>
        <span className="block truncate text-[13.5px] text-muted-foreground">{[shortDate(c.end_date), '车补', `${c.km} 公里`, c.work_content].filter(Boolean).join(' · ')}</span>
      </span>
      <b className="flex-none text-base tabular-nums">{formatMoney(c.amount)}</b>
    </Link>
  )
}

/** 最近记的一笔的标题：「办公」按这一笔的结算月显示改过的名字（PR-Q；首页只显示，不放铅笔，黄总 12/5「首页不用」） */
function EntryTitle({ e }: { e: Entry }) {
  const short = categoryShort(useOfficeLabelOf(monthOf(e.date)))
  return <b className="block truncate text-base">{entryTitle(e, short)}</b>
}
