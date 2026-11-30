/*
 * 历史月份（设计稿 09；plan.md PR10、Q2、L6-13）：每月最新一版；存档后数据改过的标黄「有改动」，
 * 给「下载原存档」（直接取当时的文件，字节不变）和「重新生成」（新一版，旧版永远保留）。
 * 下载都进结果页，走和刚生成时同样的三条出路（PR11）。点月份看这个月的全部版本。
 */
import { Link, Navigate, useParams } from 'react-router-dom'
import { useHistory, useVersions, type SettlementBrief } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { ArchiveTag, RegenerateButton } from '@/components/settle/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { isMonth, monthLabel } from '@/lib/dates'
import { formatDateTime } from '@/lib/format'
import { formatMoney } from '@/lib/money'
import { cn } from '@/lib/utils'

function briefLine(s: SettlementBrief): string {
  const parts = [`${formatDateTime(s.created_at)} 生成`]
  if (s.row_count) parts.push(`${s.row_count} 行`, `发票 ${s.invoice_count} 张`)
  if (s.has_docx) parts.push(`车补 ${s.km_total} 公里`)
  return parts.join(' · ')
}

export function SettleHistoryPage() {
  const q = useHistory()
  return (
    <>
      <PageHeader title="历史月份" back="/settle" />
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorCard error={q.error} onRetry={() => q.refetch()} />
      ) : q.data.months.length === 0 ? (
        <Card className="text-center text-[15px] text-muted-foreground">还没有生成过报销包。到「结算」里选月份生成，生成后会存在这里。</Card>
      ) : (
        <>
          <Card className="mb-3 px-3 py-1" data-testid="history">
            {q.data.months.map((m) => {
              const s = m.latest
              return (
                <div key={m.month} className="border-b border-[#f0f1f3] py-3 last:border-b-0" data-testid="history-month">
                  <Link to={`/settle/history/${m.month}`} className="flex items-center gap-3">
                    <span className={cn('flex size-10 flex-none items-center justify-center rounded-xl bg-accent text-primary', s.changed && 'bg-[#fef3c7] text-[#b45309]')}>
                      <Icon name="arch" size={20} />
                    </span>
                    <span className="min-w-0 flex-1">
                      <b className="block text-[16.5px]">{monthLabel(m.month)}</b>
                      <span className="block truncate text-[13.5px] text-muted-foreground">
                        第 {s.version} 版 · {briefLine(s)}
                      </span>
                    </span>
                    <span className="text-right">
                      <b className="tabular-nums">{formatMoney(s.total)}</b>
                      <ArchiveTag changed={s.changed} />
                    </span>
                  </Link>
                  <div className="mt-2.5 flex gap-2.5 pl-[52px]">
                    {s.changed ? (
                      <>
                        <Button asChild variant="ghost" size="sm" className="flex-1">
                          <Link to={`/settlements/${s.id}`}>下载原存档</Link>
                        </Button>
                        <RegenerateButton month={m.month} remark={s.remark} hasCar={s.has_docx} rate={q.data.current_rate} nextVersion={s.version + 1} />
                      </>
                    ) : (
                      <Button asChild variant="soft" size="sm" className="flex-1">
                        <Link to={`/settlements/${s.id}`}>
                          <Icon name="dl" size={18} />
                          重新下载
                        </Link>
                      </Button>
                    )}
                  </div>
                </div>
              )
            })}
          </Card>
          {q.data.months.some((m) => m.latest.changed) && (
            <div className="rounded-xl border border-[#fde68a] bg-[#fffbeb] px-3.5 py-3 text-[14.5px] leading-relaxed text-[#92400e]">
              <b>为什么「有改动」？</b>
              <br />
              存档之后，这个月的账、行程、车补、附件或表头被改过。「下载原存档」拿到的是当时生成的那份；「重新生成」会按现在的数据再出一份，旧版保留可查。
            </div>
          )}
        </>
      )}
    </>
  )
}

export function SettleVersionsPage() {
  const { month } = useParams()
  if (!isMonth(month)) return <Navigate to="/settle/history" replace />
  return <Versions month={month} />
}

function Versions({ month }: { month: string }) {
  const q = useVersions(month)
  const latest = q.data?.versions[0]
  return (
    <>
      <PageHeader title={`${monthLabel(month)} · 版本`} back="/settle/history" />
      {q.isPending ? (
        <Loading />
      ) : q.isError ? (
        <ErrorCard error={q.error} onRetry={() => q.refetch()} />
      ) : !latest ? (
        <Card className="text-center text-[15px] text-muted-foreground">这个月还没有存档。</Card>
      ) : (
        <>
          <Card className="mb-3 px-3 py-1" data-testid="versions">
            {q.data.versions.map((v) => (
              <Link key={v.id} to={`/settlements/${v.id}`} className="flex items-center gap-3 border-b border-[#f0f1f3] py-3 last:border-b-0" data-testid="version-row">
                <span className="min-w-0 flex-1">
                  <b className="block text-[16px]">第 {v.version} 版</b>
                  <span className="block truncate text-[13.5px] text-muted-foreground">{briefLine(v)}</span>
                </span>
                <span className="text-right">
                  <b className="tabular-nums">{formatMoney(v.total)}</b>
                  <ArchiveTag changed={v.changed} />
                </span>
                <span className="text-[15px] font-semibold text-primary">下载</span>
              </Link>
            ))}
          </Card>
          <div className="flex gap-2.5">
            <Button asChild variant="ghost" size="sm" className="flex-1">
              <Link to={`/settle/${month}`}>看现在的预览</Link>
            </Button>
            <RegenerateButton month={month} remark={latest.remark} hasCar={latest.has_docx} rate={q.data.current_rate} nextVersion={latest.version + 1} label="重新生成（新一版）" />
          </div>
          <CardHint className="mt-2">每次重新生成都会多一版，永不覆盖。</CardHint>
        </>
      )}
    </>
  )
}
