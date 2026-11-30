/*
 * 记车补 / 改车补（设计稿 06；plan.md PR9、PR13、L4、L5、L6-1、L6-2、L6-7、L6-13）：
 * - 挂不挂行程、起止日期（单日两个相等）、起点终点、单程 / 往返（默认往返）、公里数、工作内容（限 20 字）、其他说明。
 * - 「高德算」：服务端配了 Key 才出现。往返填「单程 × 2 再四舍五入」，单程填「单程四舍五入」（服务端算好两种）；
 *   有多个候选时点选。手填的公里数按填的算，不再翻倍。
 * - 「公里 × 标准 = 金额」：标准和金额都来自服务端（/api/rules/car-amount）。
 * - 过路费（可选）：存在一笔「来自车补」的交通费记账上，由服务端在同一个事务里新增 / 修改 / 删除；
 *   清空过路费、删车补会连带删掉那笔记账（先确认）。发票去那笔记账上加。
 * - 导航截图：保存车补后逐张上传（客户端 id，失败可重试）。
 */
import { useState, type Dispatch, type FormEvent, type SetStateAction } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import {
  useAmapDistance,
  useAppConfig,
  useCarAmount,
  useCarTrip,
  useDeleteCarTrip,
  useSaveCarTrip,
  sameCarInputs,
  type AmapPlace,
  type AmapResult,
  type CarTripDetail,
  type CarTripInput,
} from '@/api/car'
import { errorMessage, isApiError } from '@/api/client'
import { newId, useTrips, type TripListItem } from '@/api/ledger'
import { Icon } from '@/components/Icons'
import { NavPanel } from '@/components/ledger/Attachments'
import { Chip, Seg } from '@/components/ledger/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { FieldError, Input, Label } from '@/components/ui/input'
import { charCount, parseKm, PLACE_MAX, REMARK_MAX, WORK_MAX, workContentError } from '@/lib/car'
import { dateRange, isDate, monthOf, monthShort, todayShanghai } from '@/lib/dates'
import { formatMoney, parseAmount } from '@/lib/money'
import { useUploadQueue } from '@/lib/uploadQueue'
import { cn } from '@/lib/utils'

type Draft = {
  tripId: string
  start: string
  end: string
  origin: string
  destination: string
  roundTrip: boolean
  km: string
  /** 高德算出的单程公里（一位小数），保存时带给服务端判断 amap / amap_edited */
  amapOneway: string | null
  /** 高德给的两种填法：往返、单程（切换开关时没改过的公里数跟着换） */
  amapKm: { round: string; one: string } | null
  work: string
  remark: string
  toll: string
  /** 没挂行程时过路费记到哪个客户；空 = 终点 */
  tollClient: string
}
type Field = 'trip_id' | 'start_date' | 'end_date' | 'origin' | 'destination' | 'km' | 'work_content' | 'remark' | 'toll_amount' | 'toll_client'
type Errors = Partial<Record<Field, string>>

function tollPositive(v: string): boolean {
  const p = parseAmount(v)
  return p.ok && p.cents > 0
}

const TOLL_HINT = '过路费、停车费请记到交通费。这里填了会自动记成一笔「交通费」，标「来自车补」：挂了行程就记到这个行程，没挂就记成本地费用。车补只算里程费。'

export function NewCarTripPage() {
  const [params] = useSearchParams()
  const trips = useTrips()
  if (trips.isPending) return <Loading />
  if (trips.isError) return <ErrorCard error={trips.error} onRetry={() => trips.refetch()} />
  const today = todayShanghai()
  const trip = trips.data.trips.find((t) => t.id === params.get('trip'))
  const initial: Draft = {
    tripId: trip?.id ?? '',
    start: trip?.start_date ?? today,
    end: trip?.end_date ?? today,
    origin: '',
    destination: trip?.region ?? '',
    roundTrip: true,
    km: '',
    amapOneway: null,
    amapKm: null,
    work: '',
    remark: '',
    toll: '',
    tollClient: '',
  }
  return <CarTripForm initial={initial} trips={trips.data.trips} />
}

export function EditCarTripPage() {
  const { id = '' } = useParams()
  const car = useCarTrip(id)
  const trips = useTrips()
  if (car.isPending || trips.isPending) return <Loading />
  if (car.isError || trips.isError)
    return (
      <>
        <PageHeader title="改车补" back="/ledger?tab=car" />
        <ErrorCard error={car.error ?? trips.error} />
      </>
    )
  const c = car.data
  const initial: Draft = {
    tripId: c.trip_id ?? '',
    start: c.start_date,
    end: c.end_date,
    origin: c.origin,
    destination: c.destination,
    roundTrip: c.round_trip,
    km: c.km,
    amapOneway: c.amap_oneway_km,
    // 高德算的：还原两种填法，切单程 / 往返时没改过的公里数照样跟着换（PR #7 Opus 建议 3）
    amapKm: c.amap_km ? { round: c.amap_km.round_trip, one: c.amap_km.one_way } : null,
    work: c.work_content,
    remark: c.remark,
    toll: c.toll ? c.toll.amount : '',
    tollClient: c.toll?.mode === 'local' && c.toll.client !== c.destination ? (c.toll.client ?? '') : '',
  }
  return <CarTripForm key={c.id} initial={initial} trips={trips.data.trips} existing={c} />
}

function CarTripForm({ initial, trips, existing }: { initial: Draft; trips: TripListItem[]; existing?: CarTripDetail }) {
  const nav = useNavigate()
  const [carId] = useState(() => existing?.id ?? newId())
  const [saved, setSaved] = useState(!!existing)
  const [draft, setDraft] = useState<Draft>(initial)
  const [errors, setErrors] = useState<Errors>({})
  const [afterSave, setAfterSave] = useState<string | null>(null)
  // 上一次存进服务端的内容：导航截图没传完时表单还能改，离开或重试前和它比，改过就先存（同记一笔）
  const [savedInput, setSavedInput] = useState<CarTripInput | null>(null)
  // 清空过路费要先确认（会删掉那笔过路费记账和它的附件）：确认后接着做的事
  const [clearToll, setClearToll] = useState<{ input: CarTripInput; then: (input: CarTripInput) => void } | null>(null)
  const [delOpen, setDelOpen] = useState(false)
  // 正在存车补或传截图（含两步之间的空当）：表单和按钮都锁住，这期间改的内容不会被丢掉（同记一笔，PR #6）
  const [working, setWorking] = useState(false)
  const save = useSaveCarTrip(carId, saved)
  const queue = useUploadQueue('car_trip')
  const set = (p: Partial<Draft>) => setDraft((d) => ({ ...d, ...p }))

  const km = parseKm(draft.km)
  const amount = useCarAmount(km.ok ? km.value : null)
  const toll = parseAmount(draft.toll)
  const hasToll = toll.ok && toll.cents > 0
  const endV = draft.end || draft.start
  const destination = (d: Draft) => `/ledger?tab=car&month=${monthOf(isDate(d.end) ? d.end : d.start)}`

  const validate = (): CarTripInput | null => {
    const errs: Errors = {}
    if (!isDate(draft.start)) errs.start_date = '请选开始日期'
    if (draft.end && !isDate(draft.end)) errs.end_date = '请选结束日期'
    else if (isDate(draft.start) && isDate(endV) && endV < draft.start) errs.end_date = '结束日期不能早于开始日期'
    for (const [f, label, v] of [
      ['origin', '起点', draft.origin],
      ['destination', '终点', draft.destination],
    ] as const) {
      if (!v.trim()) errs[f] = `请填${label}`
      else if (charCount(v) > PLACE_MAX) errs[f] = `${label}最多 ${PLACE_MAX} 个字`
    }
    if (!km.ok) errs.km = km.error
    const workErr = workContentError(draft.work)
    if (workErr) errs.work_content = workErr
    if (charCount(draft.remark) > REMARK_MAX) errs.remark = `其他说明最多 ${REMARK_MAX} 个字`
    if (!toll.ok) errs.toll_amount = `过路费${toll.error}`
    if (!draft.tripId && charCount(draft.tollClient) > 50) errs.toll_client = '客户最多 50 个字'
    setErrors(errs)
    if (Object.keys(errs).length) return null
    return {
      trip_id: draft.tripId || null,
      start_date: draft.start,
      end_date: endV,
      origin: draft.origin.trim(),
      destination: draft.destination.trim(),
      round_trip: draft.roundTrip,
      km: (km as { value: string }).value,
      amap_oneway_km: draft.amapOneway,
      work_content: draft.work.trim(),
      remark: draft.remark.trim(),
      toll_amount: (toll as { value: string }).value,
      toll_client: draft.tripId ? null : draft.tollClient.trim() || null,
    }
  }

  const finish = (d: Draft) => {
    toast.success('已保存')
    nav(destination(d), { replace: true })
  }

  /** 服务端现在有没有过路费记账（最近一次保存的内容；还没保存过就看打开时的） */
  const hadToll = savedInput ? tollPositive(savedInput.toll_amount) : !!existing?.toll
  const confirmIfClearing = (input: CarTripInput, then: (input: CarTripInput) => void) => {
    if (hadToll && !tollPositive(input.toll_amount)) setClearToll({ input, then })
    else then(input)
  }

  const busy = working || save.isPending || queue.items.some((x) => x.status === 'uploading')

  const doSave = (input: CarTripInput) => {
    const snapshot = draft
    setWorking(true)
    save.mutate(input, {
      onSuccess: async (c) => {
        setSaved(true)
        setSavedInput(input)
        const failed = await queue.run(c.id)
        if (failed === 0) return finish(snapshot)
        setAfterSave(destination(snapshot))
        setWorking(false)
      },
      onError: (e) => {
        setWorking(false)
        if (isApiError(e, 422) && e.fields.length) setErrors({ [e.fields[0] as Field]: e.message })
      },
    })
  }

  const onSubmit = (ev: FormEvent) => {
    ev.preventDefault()
    if (busy) return
    const input = validate()
    if (!input) return
    // 清空过路费会删掉那笔过路费记账（连同它的附件）：先确认
    confirmIfClearing(input, doSave)
  }

  /** 截图没传完时离开或重试之前：表单改过就先存（存不上就停在这里，不提示「已保存」） */
  const leaveAfterSave = async (retry: boolean, confirmed?: CarTripInput) => {
    if (busy) return
    const input = confirmed ?? validate()
    if (!input) return
    const changed = !savedInput || !sameCarInputs(input, savedInput)
    // 改过且清空了过路费：先确认，确认后带着这份内容再进来
    if (changed && !confirmed) return confirmIfClearing(input, (i) => void leaveAfterSave(retry, i))
    setWorking(true)
    if (changed) {
      try {
        await save.mutateAsync(input)
      } catch (e) {
        if (isApiError(e, 422) && e.fields.length) setErrors({ [e.fields[0] as Field]: e.message })
        return setWorking(false)
      }
      setSavedInput(input)
    }
    if (retry) {
      queue.requeueFailed()
      if ((await queue.run(carId)) > 0) return setWorking(false)
      finish(draft)
      return
    }
    const failed = queue.items.filter((x) => x.status === 'failed').length
    if (failed) toast.warning(`车补已保存，${failed} 张导航截图没传上，可以进这条车补再补传`)
    else toast.success('已保存')
    nav(afterSave ?? destination(draft), { replace: true })
  }

  const kmHint = km.ok && amount.data?.amount && amount.data.km === km.value ? amount.data : null
  return (
    <>
      <PageHeader title={existing ? '改车补' : '记车补'} back={existing ? destination(initial) : '/'} right={<span className="text-sm text-muted-foreground">开私车</span>} />
      <form onSubmit={onSubmit} noValidate className="lg:max-w-[640px]" data-testid="car-form">
        <fieldset disabled={busy} className="min-w-0">
          <Label htmlFor="car-trip" className="mt-0">
            挂到哪个行程（可不挂）
          </Label>
          <div className="relative">
            <select
              id="car-trip"
              value={draft.tripId}
              onChange={(ev) => set({ tripId: ev.target.value })}
              className="h-[54px] w-full appearance-none rounded-lg border border-input bg-card px-3.5 pr-10 text-lg shadow-xs outline-none focus-visible:border-primary focus-visible:ring-[3px] focus-visible:ring-primary/20 lg:h-11 lg:text-[15px]"
            >
              <option value="">不挂行程，单独记</option>
              {trips.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.region} · {dateRange(t.start_date, t.end_date)}
                </option>
              ))}
            </select>
            <Icon name="chev" size={18} className="pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 rotate-90 text-muted-foreground" />
          </div>
          <FieldError message={errors.trip_id} />

          <div className="grid grid-cols-2 gap-2.5">
            <div>
              <Label htmlFor="car-start">开始日期</Label>
              <Input
                id="car-start"
                type="date"
                className="text-base"
                value={draft.start}
                aria-invalid={!!errors.start_date}
                onChange={(ev) => {
                  const start = ev.target.value
                  // 结束日默认等于开始日：原来就相等（没单独改过）或早于新的开始日时跟着走
                  const follow = !draft.end || draft.end === draft.start || draft.end < start
                  set({ start, end: follow ? start : draft.end })
                }}
              />
              <FieldError message={errors.start_date} />
            </div>
            <div>
              <Label htmlFor="car-end">结束日期</Label>
              <Input
                id="car-end"
                type="date"
                className="text-base"
                value={draft.end}
                min={draft.start || undefined}
                aria-invalid={!!errors.end_date}
                onChange={(ev) => set({ end: ev.target.value })}
              />
              <FieldError message={errors.end_date} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2.5">
            <div>
              <Label htmlFor="car-origin">起点</Label>
              <Input
                id="car-origin"
                value={draft.origin}
                maxLength={60}
                autoComplete="off"
                placeholder="比如：无锡"
                aria-invalid={!!errors.origin}
                onChange={(ev) => set({ origin: ev.target.value, amapOneway: null, amapKm: null })}
              />
              <FieldError message={errors.origin} />
            </div>
            <div>
              <Label htmlFor="car-dest">终点</Label>
              <Input
                id="car-dest"
                value={draft.destination}
                maxLength={60}
                autoComplete="off"
                placeholder="比如：上海"
                aria-invalid={!!errors.destination}
                onChange={(ev) => set({ destination: ev.target.value, amapOneway: null, amapKm: null })}
              />
              <FieldError message={errors.destination} />
            </div>
          </div>

          <Label>单程还是往返</Label>
          <Seg
            label="单程还是往返"
            value={draft.roundTrip ? 'round' : 'one'}
            onChange={(v) => {
              const roundTrip = v === 'round'
              const a = draft.amapKm
              // 高德填的数没改过：跟着开关换成另一种填法；手填的不动（不翻倍）
              const follow = a && draft.km === (draft.roundTrip ? a.round : a.one)
              set({ roundTrip, km: follow ? (roundTrip ? a.round : a.one) : draft.km })
            }}
            options={[
              { value: 'one', label: '单程' },
              { value: 'round', label: '往返' },
            ]}
          />

          <Label htmlFor="car-km">行驶公里数</Label>
          <KmField draft={draft} set={set} setDraft={setDraft} error={errors.km} />
          <FieldError message={errors.km} />

          <Label htmlFor="car-work">工作内容</Label>
          <Input
            id="car-work"
            value={draft.work}
            maxLength={30}
            autoComplete="off"
            placeholder="比如：拜访客户"
            aria-invalid={!!errors.work_content}
            aria-describedby="car-work-count"
            onChange={(ev) => set({ work: ev.target.value })}
          />
          <p id="car-work-count" className={cn('mt-1 text-right text-[13px] tabular-nums text-muted-foreground', charCount(draft.work) > WORK_MAX && 'text-destructive')}>
            {charCount(draft.work)} / {WORK_MAX}
          </p>
          <FieldError message={errors.work_content} />

          <Label htmlFor="car-remark">其他说明（可不填）</Label>
          <Input
            id="car-remark"
            value={draft.remark}
            maxLength={60}
            autoComplete="off"
            placeholder="例如：顺路送样品"
            aria-invalid={!!errors.remark}
            onChange={(ev) => set({ remark: ev.target.value })}
          />
          <FieldError message={errors.remark} />
        </fieldset>

        <Label>导航截图</Label>
        <NavPanel queue={queue} attachments={existing?.attachments ?? []} carTripId={saved ? carId : undefined} inlineRetry={!afterSave} disabled={busy} />
        <CardHint className="mt-2">导航截图不算单据张数，结算时打包进「导航截图/」文件夹。</CardHint>

        <fieldset disabled={busy} className="min-w-0">
          <Label htmlFor="car-toll">过路费（可选）</Label>
          <div className="relative">
            <Input
              id="car-toll"
              inputMode="decimal"
              autoComplete="off"
              placeholder="0.00"
              className="pr-12 tabular-nums"
              value={draft.toll}
              aria-invalid={!!errors.toll_amount}
              onChange={(ev) => set({ toll: ev.target.value })}
            />
            <span className="pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 text-muted-foreground">元</span>
          </div>
          <FieldError message={errors.toll_amount} />
          <CardHint className="mt-2" data-testid="toll-hint">
            {TOLL_HINT}
          </CardHint>
          {hasToll && !draft.tripId && (
            <>
              <Label htmlFor="car-toll-client">过路费记到哪个客户</Label>
              <Input
                id="car-toll-client"
                value={draft.tollClient}
                maxLength={60}
                autoComplete="off"
                placeholder={draft.destination.trim() || '默认是终点'}
                aria-invalid={!!errors.toll_client}
                onChange={(ev) => set({ tollClient: ev.target.value })}
              />
              <FieldError message={errors.toll_client} />
              <CardHint className="mt-1.5">不填就记到终点「{draft.destination.trim() || '…'}」。</CardHint>
            </>
          )}
          {hasToll && isDate(endV) && <CardHint className="mt-1.5">过路费记在结束那天（{endV.slice(5).replace('-', '.')}），和车补同一个月。</CardHint>}
          {existing?.toll && (
            <Link
              to={`/entries/${existing.toll.entry_id}`}
              className="mt-2.5 flex items-center justify-between rounded-xl border border-[#fde68a] bg-[#fffbeb] px-3.5 py-3 text-[15px] text-[#78350f]"
              data-testid="toll-entry-link"
            >
              <span>
                过路费记账 {formatMoney(existing.toll.amount)} · {existing.toll.invoice_count ? `发票 ${existing.toll.invoice_count} 张` : '还没有发票'}
              </span>
              <span className="font-semibold">去加发票 ›</span>
            </Link>
          )}
        </fieldset>

        <Card className="my-3.5 border-[#cfe9e1] bg-[#f2faf7]" data-testid="car-amount-card">
          <div className="flex items-center justify-between">
            <span className="text-base font-bold">车补金额</span>
            <span className="text-[28px] font-bold tabular-nums text-primary-dark" data-testid="car-amount">
              {kmHint ? formatMoney(kmHint.amount) : '—'}
            </span>
          </div>
          <div className="mt-0.5 text-sm text-muted-foreground">
            {kmHint ? `${kmHint.km} 公里 × ${kmHint.rate} 元/公里` : amount.data ? `填好公里数后显示 · 标准 ${amount.data.rate} 元/公里` : '填好公里数后显示'}
            {isDate(endV) && ` · 计入 ${monthShort(monthOf(endV))}车补单`}
          </div>
        </Card>

        {save.isError && !isApiError(save.error, 422) && (
          <p role="alert" className="mb-2 text-sm text-destructive">
            {errorMessage(save.error)}，点保存重试（不会记成两条）
          </p>
        )}
        {afterSave ? (
          <>
            <CardHint className="mb-2">车补已经存上了。这里改过的内容，点下面的按钮时会一起保存。</CardHint>
            {queue.items.some((x) => x.status === 'failed') ? (
              <div className="grid grid-cols-2 gap-2.5">
                <Button variant="ghost" onClick={() => void leaveAfterSave(false)} disabled={busy}>
                  先不传了
                </Button>
                <Button onClick={() => void leaveAfterSave(true)} disabled={busy}>
                  重试上传
                </Button>
              </div>
            ) : (
              <Button block onClick={() => void leaveAfterSave(false)} disabled={busy}>
                完成
              </Button>
            )}
          </>
        ) : (
          <Button type="submit" block disabled={busy} data-testid="save-car">
            {save.isPending ? '保存中…' : busy ? '上传中…' : '保存车补'}
          </Button>
        )}
        {existing && (
          <Button variant="danger" block size="sm" className="mt-3" disabled={busy} onClick={() => setDelOpen(true)}>
            删除这条车补
          </Button>
        )}
      </form>
      <Dialog open={!!clearToll} onOpenChange={(o) => !o && setClearToll(null)}>
        <DialogContent>
          <DialogTitle>清空过路费？</DialogTitle>
          <DialogDescription>
            {existing?.toll && !savedInput
              ? `会删掉那笔 ${formatMoney(existing.toll.amount)} 的过路费记账${existing.toll.invoice_count + existing.toll.other_count ? `，连同上面的 ${existing.toll.invoice_count + existing.toll.other_count} 张附件` : ''}，删了不能恢复。`
              : '会删掉那笔过路费记账（连同上面的附件），删了不能恢复。'}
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
              disabled={save.isPending}
              onClick={() => {
                const c = clearToll
                setClearToll(null)
                if (c) c.then(c.input)
              }}
            >
              清空并保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {existing && <DeleteCarTripDialog car={existing} open={delOpen} onOpenChange={setDelOpen} after={destination(initial)} />}
    </>
  )
}

/** 公里数框 + 「高德算」（服务端配了 Key 才出现）+ 候选点选 + 说明 */
function KmField({ draft, set, setDraft, error }: { draft: Draft; set: (p: Partial<Draft>) => void; setDraft: Dispatch<SetStateAction<Draft>>; error?: string }) {
  const config = useAppConfig()
  const amap = useAmapDistance()
  // 候选连同发请求时的起点终点一起记：之后改了起点或终点，这些候选就作废（不能把旧地点的坐标配上新地名，PR #7 Codex 必须修 2）
  const [choose, setChoose] = useState<{ result: Extract<AmapResult, { status: 'choose' }>; asked: { origin: string; destination: string } } | null>(null)
  const [picked, setPicked] = useState<{ origin?: AmapPlace; destination?: AmapPlace }>({})
  const [amapError, setAmapError] = useState<string | null>(null)

  const run = (pick: { origin?: AmapPlace; destination?: AmapPlace }) => {
    setAmapError(null)
    const asked = { origin: draft.origin.trim(), destination: draft.destination.trim() }
    const kmAtAsk = draft.km
    amap.mutate(
      {
        ...asked,
        origin_location: pick.origin?.location ?? null,
        destination_location: pick.destination?.location ?? null,
      },
      {
        onSuccess: (r) => {
          if (r.status === 'choose') {
            setChoose({ result: r, asked })
            return
          }
          setChoose(null)
          setPicked({})
          const amapKm = { round: r.km_round_trip, one: r.km_one_way }
          // 按收到结果时的表单填：算的过程中切了单程 / 往返，按现在的开关填；
          // 起点终点改了、或者公里数已经手改过，这个结果作废（不悄悄盖掉用户填的数）
          setDraft((d) =>
            d.origin.trim() !== asked.origin || d.destination.trim() !== asked.destination || d.km !== kmAtAsk
              ? d
              : { ...d, amapOneway: r.oneway_km, amapKm, km: d.roundTrip ? amapKm.round : amapKm.one },
          )
        },
        onError: (e) => setAmapError(isApiError(e) && e.status < 500 && e.status !== 0 ? e.message : '没算出来，请手填'),
      },
    )
  }

  // 候选只在起点终点没改过时有效
  const live = choose && choose.asked.origin === draft.origin.trim() && choose.asked.destination === draft.destination.trim() ? choose.result : null
  const pick = (side: 'origin' | 'destination', p: AmapPlace) => {
    if (!live || !live[side]?.candidates.some((c) => c.location === p.location)) return
    const next = { ...picked, [side]: p }
    setPicked(next)
    if ((!live.origin || next.origin) && (!live.destination || next.destination)) run(next)
  }

  const canAmap = draft.origin.trim() !== '' && draft.destination.trim() !== ''
  const a = draft.amapKm
  const amapFill = a ? (draft.roundTrip ? a.round : a.one) : null
  return (
    <>
      <div className="flex gap-2.5">
        <div className="relative flex-1">
          <Input
            id="car-km"
            inputMode="decimal"
            autoComplete="off"
            placeholder="0"
            className="pr-12 font-bold tabular-nums"
            value={draft.km}
            aria-invalid={!!error}
            disabled={amap.isPending}
            onChange={(ev) => set({ km: ev.target.value })}
          />
          <span className="pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 text-muted-foreground">公里</span>
        </div>
        {config.data?.amap && (
          <Button
            variant="soft"
            className="h-[54px] w-[128px] flex-none lg:h-11"
            disabled={!canAmap || amap.isPending}
            onClick={() => {
              setChoose(null)
              setPicked({})
              run({})
            }}
            data-testid="amap-button"
          >
            <Icon name="map" size={18} />
            {amap.isPending ? '算中…' : '高德算'}
          </Button>
        )}
      </div>
      {live && (
        <div className="mt-2.5 rounded-xl border border-border bg-card p-3" data-testid="amap-choose">
          {(['origin', 'destination'] as const).map((side) => {
            const c = live[side]
            if (!c) return null
            return (
              <div key={side} className="mb-2 last:mb-0">
                <p className="mb-1.5 text-sm font-semibold">
                  {side === 'origin' ? '起点' : '终点'}「{c.query}」有好几个地方，点一下选：
                </p>
                <div className="flex flex-wrap gap-2">
                  {c.candidates.map((p) => (
                    <Chip key={p.location} on={picked[side]?.location === p.location} onClick={() => pick(side, p)} className="h-auto min-h-9 py-1 text-left">
                      {p.name}
                    </Chip>
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      )}
      {amapError && (
        <p role="alert" className="mt-1.5 text-sm text-[#b45309]" data-testid="amap-error">
          {amapError}
        </p>
      )}
      <CardHint className="mt-1.5">
        {draft.amapOneway && amapFill && draft.km.trim() === amapFill ? (
          <>
            高德驾车：单程 {draft.amapOneway} 公里{draft.roundTrip ? ' × 2（往返）' : '（单程）'}≈ <b>{amapFill}</b> 公里，可以再改。
          </>
        ) : null}
        手填的数字按填的算，不再翻倍。
      </CardHint>
    </>
  )
}

function DeleteCarTripDialog({ car, open, onOpenChange, after }: { car: CarTripDetail; open: boolean; onOpenChange: (o: boolean) => void; after: string }) {
  const nav = useNavigate()
  const del = useDeleteCarTrip(car.id)
  const tollAtts = car.toll ? car.toll.invoice_count + car.toll.other_count : 0
  const parts = [
    car.toll ? `过路费记账 ${formatMoney(car.toll.amount)}${tollAtts ? `（${tollAtts} 张附件）` : ''}` : '',
    car.attachments.length ? `${car.attachments.length} 张导航截图` : '',
  ].filter(Boolean)
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogTitle>删除这条车补？</DialogTitle>
        <DialogDescription>
          {car.km} 公里 {formatMoney(car.amount)}
          {parts.length ? `，连同${parts.join('、')}一起删除` : ''}，删了不能恢复。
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
            disabled={del.isPending}
            onClick={() =>
              del.mutate(undefined, {
                onSuccess: () => {
                  toast.success('已删除')
                  nav(after, { replace: true })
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
