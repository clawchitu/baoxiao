/*
 * 统计（PR-F，11/30 强哥提、黄总同意；docs/plan.md 3.2「PR-F 统计」）。
 * - /stats/2026：年度。年份切换、1–12 月柱状图（每月一根，按当月合计；纯 CSS，不用图表库）、全年合计和各类合计、车补全年公里。
 *   每根柱整列可点（约 27×200px），点了进那个月的月度统计。
 * - /stats/2026-11：月度。当月合计、四类、补贴、车补（公里 × 当前标准）、出差次数；「查看存档」到历史月份页，没存档给「去结算」。
 * 数字全部来自 /api/stats（服务端用结算那套函数算），前端不算钱。入口：手机「结算」页右上角，电脑侧边栏。
 */
import type { ReactNode } from 'react'
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom'
import { useMonthStats, useYearStats, type MonthStats, type MonthStatsDetail, type YearStats } from '@/api/stats'
import { Icon } from '@/components/Icons'
import { MonthPicker } from '@/components/ledger/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Button } from '@/components/ui/button'
import { Card, CardHint, CardTitle } from '@/components/ui/card'
import { isMonth, monthLabel, monthShort, todayShanghai } from '@/lib/dates'
import { formatMoney } from '@/lib/money'
import { officeLabelOver, officeMonthLabels } from '@/lib/officeLabel'
import { barHeights, barLabel, isYear } from '@/lib/stats'
import { cn } from '@/lib/utils'

const CATS = [
  { key: 'transport', label: '交通费' },
  { key: 'lodging', label: '住宿费' },
  { key: 'entertain', label: '招待费' },
  { key: 'office', label: null }, // 按月改过的名字（PR-V），见 catLabel
  { key: 'subsidy', label: '出差补贴' },
] as const

/** 各类的叫法：office 是「办公费」那一列在这个范围里的名字 */
const catLabel = (c: (typeof CATS)[number], office: string) => c.label ?? office

const RULE_HINT = '补贴和出差次数都算在返回的那个月（当天往返也算一次出差）；车补按结束日算，用现在的车补标准，和结算预览一致。'

export function StatsRedirect() {
  return <Navigate to={`/stats/${todayShanghai().slice(0, 4)}`} replace />
}

export function StatsPage() {
  const { key } = useParams()
  if (isYear(key)) return <YearPage year={key} />
  if (isMonth(key)) return <MonthPage month={key} />
  return <StatsRedirect />
}

// ---------------------------------------------------------------------------
// 年度

function YearPicker({ year, onChange }: { year: string; onChange: (y: string) => void }) {
  const y = Number(year)
  return (
    <div className="mb-3 flex h-14 items-center justify-between rounded-[10px] border border-border bg-card px-2.5 lg:max-w-[360px]">
      <button type="button" aria-label="上一年" disabled={y <= 2000} className="flex size-11 items-center justify-center rounded-xl bg-muted disabled:opacity-40" onClick={() => onChange(String(y - 1))}>
        <Icon name="left" size={18} />
      </button>
      <b className="text-[19px] tabular-nums" data-testid="year-label">
        {y} 年
      </b>
      <button type="button" aria-label="下一年" disabled={y >= 2099} className="flex size-11 items-center justify-center rounded-xl bg-muted disabled:opacity-40" onClick={() => onChange(String(y + 1))}>
        <Icon name="right" size={18} />
      </button>
    </div>
  )
}

function YearPage({ year }: { year: string }) {
  const nav = useNavigate()
  const q = useYearStats(year)
  const y = q.data?.year === Number(year) ? q.data : undefined
  return (
    <>
      <PageHeader title="统计" back="/settle" />
      <YearPicker year={year} onChange={(v) => nav(`/stats/${v}`)} />
      {q.isError ? <ErrorCard error={q.error} onRetry={() => q.refetch()} /> : !y ? <Loading /> : <YearBody y={y} />}
    </>
  )
}

function YearBody({ y }: { y: YearStats }) {
  const t = y.totals
  const offices = officeMonthLabels(y.months)
  const office = officeLabelOver(offices)
  return (
    <div className="lg:grid lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] lg:items-start lg:gap-4">
      <Card className="mb-3 px-1.5 lg:mb-0 lg:px-3">
        <CardTitle className="mb-1 px-1.5">每月合计</CardTitle>
        <Legend />
        <BarChart months={y.months} />
        <CardHint className="mt-2 px-1.5">柱上数字单位是元，「1.2万」= 1.2 万元。点柱子看那个月的统计。</CardHint>
      </Card>
      <Card data-testid="year-totals">
        <div className="text-sm text-muted-foreground">{y.year} 年合计（含车补）</div>
        <div className="text-[30px] font-bold tabular-nums" data-testid="year-total">
          {formatMoney(t.total)}
        </div>
        <div className="mt-3 grid grid-cols-2 gap-2">
          {CATS.map((c) => (
            <Cell key={c.key} label={catLabel(c, office)} value={formatMoney(t[c.key], { symbol: false })} testId={`year-${c.key}`} />
          ))}
          <Cell label="车补" value={formatMoney(t.car_amount, { symbol: false })} testId="year-car_amount" />
        </div>
        {new Set(offices.map((o) => o.label)).size > 1 && (
          <CardHint className="mt-2" data-testid="year-office-names">
            「{office}」是报销单上的同一列，各月名字不一样：{offices.map((o) => `${monthShort(o.month)}${o.label}`).join('，')}。
          </CardHint>
        )}
        <div className="mt-3 space-y-1 text-[15px] leading-relaxed">
          <div data-testid="year-trips">
            出差 <b>{t.trip_count} 次</b> · 发票 <b>{t.invoice_count} 张</b>
          </div>
          <div data-testid="year-car">
            车补全年 <b className="tabular-nums">{t.car_km} 公里</b>（{t.car_trip_count} 次）
          </div>
        </div>
        <CardHint className="mt-2">{RULE_HINT}</CardHint>
      </Card>
    </div>
  )
}

function Legend() {
  return (
    <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 px-1.5 text-[13.5px] text-muted-foreground" data-testid="legend">
      <span className="flex items-center gap-1.5">
        <span className="size-3 rounded-[3px] bg-primary" />
        当月合计（含车补）
      </span>
      <span className="flex items-center gap-1.5">
        <span className="h-1.5 w-3 rounded-[2px] bg-[#e4e4e7]" />
        这个月没有数
      </span>
    </div>
  )
}

/** 12 根柱：grid 12 等分，每列整列是一个链接（390px 下约 27px 宽、200px 高） */
function BarChart({ months }: { months: MonthStats[] }) {
  const heights = barHeights(months.map((m) => m.total))
  const current = todayShanghai().slice(0, 7)
  return (
    <ol className="grid grid-cols-12" aria-label="每月合计柱状图" data-testid="year-chart">
      {months.map((m, i) => {
        const n = i + 1
        const h = heights[i] * 0.84 // 顶上留出写数字的地方
        return (
          <li key={m.month} className="min-w-0">
            <Link
              to={`/stats/${m.month}`}
              aria-label={`${n} 月合计 ${formatMoney(m.total)}，看这个月的统计`}
              data-testid="bar"
              className="flex h-[200px] flex-col items-center rounded-lg pt-1 hover:bg-muted active:bg-muted"
            >
              <span className="relative w-full flex-1">
                {h > 0 ? (
                  <>
                    <span className="absolute -inset-x-1 text-center text-[11px] leading-none font-semibold tracking-tighter whitespace-nowrap tabular-nums" style={{ bottom: `calc(${h}% + 4px)` }}>
                      {barLabel(m.total)}
                    </span>
                    <span className="absolute bottom-0 left-1/2 w-[62%] max-w-9 -translate-x-1/2 rounded-t-[4px] bg-primary" style={{ height: `${h}%` }} />
                  </>
                ) : (
                  <span className="absolute bottom-0 left-1/2 h-1.5 w-[62%] max-w-9 -translate-x-1/2 rounded-t-[3px] bg-[#e4e4e7]" />
                )}
              </span>
              <span className={cn('flex h-8 items-center text-[12px] text-muted-foreground', m.month === current && 'font-bold text-primary')}>{n}月</span>
            </Link>
          </li>
        )
      })}
    </ol>
  )
}

function Cell({ label, value, testId }: { label: string; value: ReactNode; testId?: string }) {
  return (
    <div className="min-w-0 rounded-xl bg-muted p-2.5" data-testid={testId}>
      <span className="line-clamp-2 text-sm leading-6 break-words text-muted-foreground" title={label}>
        {label}
      </span>
      <b className="mt-0.5 block text-[17px] whitespace-nowrap tabular-nums">{value}</b>
    </div>
  )
}

// ---------------------------------------------------------------------------
// 月度

function MonthPage({ month }: { month: string }) {
  const nav = useNavigate()
  const q = useMonthStats(month)
  const s = q.data?.month === month ? q.data : undefined
  return (
    <>
      <PageHeader title={`${monthLabel(month)}统计`} back={`/stats/${month.slice(0, 4)}`} />
      {/* 只在 2000–2099 里切（和服务端一致），到头了箭头不动 */}
      <MonthPicker month={month} onChange={(m) => isMonth(m) && nav(`/stats/${m}`)} className="lg:max-w-[360px]" />
      {q.isError ? <ErrorCard error={q.error} onRetry={() => q.refetch()} /> : !s ? <Loading /> : <MonthBody s={s} />}
    </>
  )
}

function MonthBody({ s }: { s: MonthStatsDetail }) {
  const hasCar = s.car_trip_count > 0
  return (
    <div className="lg:grid lg:grid-cols-2 lg:items-start lg:gap-4">
      <Card className="mb-3 lg:mb-0" data-testid="month-stats">
        <div className="text-sm text-muted-foreground">当月合计（含车补）</div>
        <div className="text-[30px] font-bold tabular-nums" data-testid="month-total">
          {formatMoney(s.total)}
        </div>
        <div className="text-[14.5px] text-muted-foreground">
          报销单 {formatMoney(s.main_total)} ＋ 车补 {formatMoney(s.car_amount)}
        </div>
        <ul className="mt-3 border-t border-[#f0f1f3]">
          {CATS.map((c) => (
            <Line key={c.key} label={catLabel(c, s.office_label)} amount={s[c.key]} testId={`month-${c.key}`} />
          ))}
          <Line
            label="车补"
            sub={hasCar ? `${s.car_km} 公里 × ${s.car_rate} 元/公里` : undefined}
            amount={s.car_amount}
            testId="month-car_amount"
          />
        </ul>
        <div className="mt-3 grid grid-cols-3 gap-2">
          <Cell label="出差" value={`${s.trip_count} 次`} testId="month-trips" />
          <Cell label="发票" value={`${s.invoice_count} 张`} />
          <Cell label="车补" value={`${s.car_trip_count} 次`} />
        </div>
        <CardHint className="mt-2">{RULE_HINT}</CardHint>
      </Card>
      <ArchiveCard s={s} />
    </div>
  )
}

function Line({ label, sub, amount, testId }: { label: string; sub?: string; amount: string; testId?: string }) {
  return (
    <li className="flex items-center justify-between gap-3 border-b border-[#f0f1f3] py-2.5 text-[16px]" data-testid={testId}>
      <span className="min-w-0 break-words">
        {label}
        {sub && <small className="block text-[13px] text-muted-foreground">{sub}</small>}
      </span>
      <b className={cn('flex-none tabular-nums', /^0+(\.0+)?$/.test(amount) && 'font-normal text-muted-foreground')}>{formatMoney(amount, { symbol: false })}</b>
    </li>
  )
}

/** 存档：有就「查看存档」进历史月份（那里能重新下载）；没有就「还没有生成存档」+「去结算」 */
function ArchiveCard({ s }: { s: MonthStatsDetail }) {
  return (
    <Card data-testid="archive">
      <CardTitle>存档</CardTitle>
      {s.archive ? (
        <>
          <p className="mb-3 text-[15px]">已经生成过第 {s.archive.version} 版存档，可以在历史月份里重新下载。</p>
          <Button asChild variant="soft" size="sm" block>
            <Link to={`/settle/history/${s.month}`}>
              <Icon name="arch" size={18} />
              查看存档
            </Link>
          </Button>
        </>
      ) : (
        <>
          <p className="mb-3 text-[15px] text-muted-foreground">还没有生成存档</p>
          <Button asChild variant="soft" size="sm" block>
            <Link to={`/settle/${s.month}`}>
              <Icon name="box" size={18} />
              去结算
            </Link>
          </Button>
        </>
      )}
      <CardHint className="mt-2">统计按现在的数据算；存档是生成那一刻的样子（车补按当时的标准），之后改过账两边可能不一样。</CardHint>
    </Card>
  )
}
