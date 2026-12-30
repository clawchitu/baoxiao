/*
 * 行程详情（设计稿 04）：起止、过夜、补贴和归属月、含补贴的合计、四类小计；按天列账（每天的小计来自接口）；
 * 「改行程」可改地点、起止（D7）和摘要（PR-U），补贴跟着重算；删除行程前写清会连带删掉多少（plan.md L6-6）。
 */
import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { toast } from 'sonner'
import { errorMessage, isApiError } from '@/api/client'
import { AMOUNT_FIELDS, useDeletePreview, useDeleteTrip, useSaveTrip, useTrip, type AmountField, type Entry, type Trip, type TripTotals } from '@/api/ledger'
import { useOfficeLabelsOf } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { AttachCounts, EntryLines, OfficeNames, PendingCount, Stat } from '@/components/ledger/Bits'
import { SubsidyCard, TripFields } from '@/components/ledger/TripFields'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { FieldError } from '@/components/ui/input'
import { dateRange, dayLabel, monthShort } from '@/lib/dates'
import { formatMoney, formatShort } from '@/lib/money'
import { categoryShort, officeLabelOver, officeMonths } from '@/lib/officeLabel'
import { validateTrip, type TripDraft } from '@/lib/trip'

export function TripDetailPage() {
  const { id = '' } = useParams()
  const q = useTrip(id)
  const [editOpen, setEditOpen] = useState(false)
  const [delOpen, setDelOpen] = useState(false)
  if (q.isPending) return <Loading />
  if (q.isError)
    return (
      <>
        <PageHeader title="行程" back="/ledger" />
        <ErrorCard error={q.error} onRetry={isApiError(q.error, 404) ? undefined : () => q.refetch()} />
      </>
    )
  const { trip, days, totals } = q.data
  return (
    <>
      <PageHeader
        title={trip.region}
        back="/ledger"
        right={
          <Button variant="ghost" size="sm" onClick={() => setEditOpen(true)}>
            改行程
          </Button>
        }
      />
      <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_320px] lg:items-start lg:gap-5">
        <div className="lg:order-2">
          <Card className="mb-3" data-testid="trip-summary">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm text-muted-foreground" data-testid="trip-dates">
                {dateRange(trip.start_date, trip.end_date)} · {trip.nights} 晚
              </span>
              <Badge data-testid="trip-subsidy">
                补贴 {formatMoney(trip.subsidy)} · 计入 {monthShort(trip.subsidy_month)}
              </Badge>
            </div>
            {trip.summary && (
              <div className="mt-1.5 break-words text-sm" data-testid="trip-summary-text">
                摘要：{trip.summary}
              </div>
            )}
            <div className="mt-2 flex items-end justify-between">
              <div>
                <div className="text-sm text-muted-foreground">行程合计（含补贴，不含车补）</div>
                <div className="text-[28px] font-bold tabular-nums">{formatMoney(totals.total)}</div>
              </div>
              <div className="text-right text-sm text-muted-foreground">
                发票 {totals.invoice_count} 张
                <br />
                凭证 {totals.other_count} 份
              </div>
            </div>
            {totals.pending_count > 0 && (
              <div className="mt-1 text-right text-sm">
                <PendingCount n={totals.pending_count} />
              </div>
            )}
            <CategoryStats entries={days.flatMap((d) => d.entries)} totals={totals} subsidyMonth={trip.subsidy_month} />
          </Card>
          <Button asChild block className="mb-3 hidden lg:flex">
            <Link to={`/new?mode=trip&trip=${trip.id}`}>
              <Icon name="plus" size={18} />
              给这个行程记一笔
            </Link>
          </Button>
        </div>
        <div className="lg:order-1">
          {days.length === 0 && <Card className="mb-3 text-center text-[15px] text-muted-foreground">这个行程还没有记账。</Card>}
          {days.map((d) => (
            <section key={d.date} className="mb-3 overflow-hidden rounded-xl border border-border bg-card" data-testid="trip-day">
              <div className="flex items-center justify-between bg-muted px-4 py-3 text-[15.5px] font-bold">
                <span>
                  {dayLabel(d.date)}
                  {!d.in_trip && (
                    <Badge variant="warn" className="ml-2 align-middle">
                      不在行程日期内
                    </Badge>
                  )}
                </span>
                <span className="text-[13.5px] font-medium text-muted-foreground tabular-nums">{formatMoney(d.totals.expense)}</span>
              </div>
              {d.entries.map((e) => (
                <EntryLines key={e.id} entry={e} />
              ))}
              <div className="flex items-center gap-2 border-t border-[#f3f4f6] px-4 py-2.5 text-[13px] text-muted-foreground">
                <Icon name="clip" size={18} />
                <AttachCounts invoices={d.totals.invoice_count} others={d.totals.other_count} />
                <PendingCount n={d.totals.pending_count} className="ml-auto" />
              </div>
            </section>
          ))}
          <Button asChild block className="lg:hidden">
            <Link to={`/new?mode=trip&trip=${trip.id}`}>
              <Icon name="plus" size={18} />
              给这个行程记一笔
            </Link>
          </Button>
          <Button variant="danger" block size="sm" className="mt-4" onClick={() => setDelOpen(true)}>
            删除这个行程
          </Button>
        </div>
      </div>
      {editOpen && <EditTripDialog trip={trip} onClose={() => setEditOpen(false)} />}
      <DeleteTripDialog trip={trip} open={delOpen} onOpenChange={setDelOpen} />
    </>
  )
}

/**
 * 四类小计。「办公」按改过的名字显示（PR-V）：看这个行程的办公类金额记在哪几个月，用那几个月的名字，
 * 和每笔的标签、各月导出的报销单一致；还没有这类金额时用补贴归属月的。
 * 手机一行两格：自己起的名字（最多 8 个字）和五位数以上的金额在四分之一宽里放不下。
 */
function CategoryStats({ entries, totals, subsidyMonth }: { entries: Entry[]; totals: TripTotals; subsidyMonth: string }) {
  const used = officeMonths(entries)
  const labels = useOfficeLabelsOf(used.length ? used : [subsidyMonth])
  const short = categoryShort(officeLabelOver(labels))
  return (
    <>
      <div className="mt-2.5 grid grid-cols-2 gap-2 text-[13px] sm:grid-cols-4 lg:grid-cols-2" data-testid="trip-cats">
        {AMOUNT_FIELDS.map((f: AmountField) => (
          <Stat key={f} label={short[f]} value={formatShort(totals[f])} className="[&_b]:text-[15px]" testId={`trip-${f}`} />
        ))}
      </div>
      <OfficeNames months={labels} className="mt-2" testId="trip-office-names" />
    </>
  )
}

function EditTripDialog({ trip, onClose }: { trip: Trip; onClose: () => void }) {
  const [draft, setDraft] = useState<TripDraft>({
    region: trip.region,
    start_date: trip.start_date,
    end_date: trip.end_date,
    summary: trip.summary ?? '',
  })
  const [errors, setErrors] = useState<Partial<Record<keyof TripDraft, string>>>({})
  const save = useSaveTrip(trip.id)
  const onSubmit = (ev: FormEvent) => {
    ev.preventDefault()
    const { input, errors: errs } = validateTrip(draft)
    setErrors(errs)
    if (!input) return
    save.mutate(input, {
      onSuccess: () => {
        toast.success('行程已更新，补贴已重算')
        onClose()
      },
      onError: (e) => {
        const f = isApiError(e, 422) ? (e.fields[0] as keyof TripDraft | undefined) : undefined
        if (f) setErrors({ [f]: e.message })
      },
    })
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <form onSubmit={onSubmit} noValidate>
          <DialogTitle>改行程</DialogTitle>
          <DialogDescription>改地点或日期后，补贴和归属月份会重算。</DialogDescription>
          <div className="mt-3">
            <TripFields draft={draft} onChange={setDraft} errors={errors} idPrefix="edit-trip" />
          </div>
          <SubsidyCard start={draft.start_date} end={draft.end_date} />
          {save.isError && !isApiError(save.error, 422) && <FieldError message={errorMessage(save.error)} />}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost" size="sm">
                取消
              </Button>
            </DialogClose>
            <Button type="submit" size="sm" disabled={save.isPending}>
              {save.isPending ? '保存中…' : '保存'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function DeleteTripDialog({ trip, open, onOpenChange }: { trip: Trip; open: boolean; onOpenChange: (o: boolean) => void }) {
  const nav = useNavigate()
  const preview = useDeletePreview(trip.id, open)
  const del = useDeleteTrip(trip.id)
  const p = preview.data
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogTitle>删除「{trip.region}」？</DialogTitle>
        <DialogDescription data-testid="delete-trip-counts">
          {p ? `连同 ${p.entries} 笔记账、${p.attachments} 张附件、${p.car_trips} 条车补一起删除，删了不能恢复。` : '正在统计会一起删掉的记账和附件…'}
        </DialogDescription>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost" size="sm">
              取消
            </Button>
          </DialogClose>
          <Button
            variant="destructive"
            size="sm"
            disabled={!p || del.isPending}
            onClick={() =>
              del.mutate(undefined, {
                onSuccess: () => {
                  toast.success('行程已删除')
                  nav('/ledger', { replace: true })
                },
              })
            }
          >
            {del.isPending ? '删除中…' : '删除'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
