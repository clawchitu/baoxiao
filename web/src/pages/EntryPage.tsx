/*
 * 记一笔 / 改一笔（设计稿 05；plan.md L6-9、L6-11、D6）：
 * - 出差 / 本地切换；出差选行程（默认进行中的那个）、日期（默认今天，能选行程以外的日子，超出只提示）；
 *   本地填客户（带用过的客户名联想）。4 个金额框（inputmode=decimal，最多两位小数）、摘要。
 * - 保存按钮「保存 · 共 ¥X」：X 用整数分加总（lib/money.ts），不用浮点。
 * - 金额可以全空（先记后补，黄总 12/1 反馈）：按钮变「先存为待补」，存成「待补」，不进结算和统计，记得回来补。
 * - 新记一笔用客户端 id：保存失败可以重试，不会记两笔。先存记账，再逐个传附件，没传上的「点重试」。
 * - 车补生成的过路费记账（带 car_trip_id）只能看、加附件，改和删回车补页。
 * - 选了 PDF / OFD 电子发票马上识别（/api/invoices/parse，照片不识别）：只填还空着的（日期没动过、金额全空时），
 *   都能再改；类别认不出先记在办公费；二维码和票面金额对不上用红框醒目提示（其他字段标黄「请核对」），同号发票传过的提示「这张发票已经传过」，都不拦保存。
 */
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import { errorMessage, isApiError } from '@/api/client'
import {
  AMOUNT_FIELDS,
  AMOUNT_LABELS,
  newId,
  parseInvoice,
  sameInputs,
  useDeleteEntry,
  useEntry,
  useSaveEntry,
  useSuggest,
  useTrips,
  type AmountField,
  type EntryDetail,
  type EntryInput,
  type InvoiceParse,
  type TripListItem,
} from '@/api/ledger'
import { Icon } from '@/components/Icons'
import { AttachmentPanel } from '@/components/ledger/Attachments'
import { Chip, Seg } from '@/components/ledger/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { FieldError, Input, Label } from '@/components/ui/input'
import { dateRange, daysBetween, inRange, isDate, monthOf, todayShanghai } from '@/lib/dates'
import { centsToString, formatMoney, parseAmount } from '@/lib/money'
import { useUploadQueue } from '@/lib/uploadQueue'
import { cn } from '@/lib/utils'

type Mode = 'trip' | 'local'
type Draft = {
  mode: Mode
  tripId: string
  client: string
  date: string
  amounts: Record<AmountField, string>
  description: string
}
type Errors = Partial<Record<'trip_id' | 'client' | 'date' | 'description' | 'amounts' | AmountField, string>>

const EMPTY_AMOUNTS: Record<AmountField, string> = { amt_transport: '', amt_lodging: '', amt_entertain: '', amt_office: '' }

export function NewEntryPage() {
  const [params] = useSearchParams()
  const trips = useTrips()
  if (trips.isPending) return <Loading />
  if (trips.isError) return <ErrorCard error={trips.error} onRetry={() => trips.refetch()} />
  const today = todayShanghai()
  const list = trips.data.trips
  const wanted = params.get('trip')
  const ongoing = list.find((t) => inRange(today, t.start_date, t.end_date))
  const trip = list.find((t) => t.id === wanted) ?? ongoing ?? list[0]
  const date = params.get('date')
  const initial: Draft = {
    mode: params.get('mode') === 'local' ? 'local' : 'trip',
    tripId: trip?.id ?? '',
    client: '',
    date: date && isDate(date) ? date : today,
    amounts: { ...EMPTY_AMOUNTS },
    description: '',
  }
  return <EntryForm initial={initial} trips={list} />
}

export function EditEntryPage() {
  const { id = '' } = useParams()
  const entry = useEntry(id)
  const trips = useTrips()
  if (entry.isPending || trips.isPending) return <Loading />
  if (entry.isError || trips.isError)
    return (
      <>
        <PageHeader title="改一笔" back="/ledger" />
        <ErrorCard error={entry.error ?? trips.error} />
      </>
    )
  const e = entry.data
  const initial: Draft = {
    mode: e.mode,
    tripId: e.trip_id ?? '',
    client: e.client ?? '',
    date: e.date,
    amounts: Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, /^0+(\.0+)?$/.test(e[f]) ? '' : e[f]])) as Record<AmountField, string>,
    description: e.description,
  }
  return <EntryForm key={e.id} initial={initial} trips={trips.data.trips} existing={e} />
}

function EntryForm({ initial, trips, existing }: { initial: Draft; trips: TripListItem[]; existing?: EntryDetail }) {
  const nav = useNavigate()
  const [entryId] = useState(() => existing?.id ?? newId())
  const [saved, setSaved] = useState(!!existing)
  const [draft, setDraft] = useState<Draft>(initial)
  // 识别结果异步回来时要看「当时」的表单（用户可能刚填过），不能用闭包里的旧值
  const draftRef = useRef(draft)
  useEffect(() => {
    draftRef.current = draft
  }, [draft])
  const [errors, setErrors] = useState<Errors>({})
  const [afterSave, setAfterSave] = useState<string | null>(null)
  // 上一次存进服务端的内容：附件没传完时表单还能改，离开或重试前和它比，改过就先存
  const [savedInput, setSavedInput] = useState<EntryInput | null>(null)
  // 正在存记账或传附件（含两步之间的空当）：表单和按钮都锁住
  const [working, setWorking] = useState(false)
  const [delOpen, setDelOpen] = useState(false)
  const save = useSaveEntry(entryId, saved)
  const queue = useUploadQueue()
  const readOnly = !!existing?.car_trip_id
  // 用户自己动过日期（点日子、改日期框）：识别结果不再覆盖（PR #11 Opus 建议 4）
  const dateTouched = useRef(false)
  const set = (p: Partial<Draft>) => {
    if ('date' in p) dateTouched.current = true
    setDraft((d) => ({ ...d, ...p }))
  }
  const trip = trips.find((t) => t.id === draft.tripId)

  const parsed = useMemo(() => Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, parseAmount(draft.amounts[f])])) as Record<AmountField, ReturnType<typeof parseAmount>>, [draft.amounts])
  const totalCents = AMOUNT_FIELDS.reduce((s, f) => s + (parsed[f].ok ? (parsed[f] as { cents: number }).cents : 0), 0)

  const destination = (d: Draft) => (d.mode === 'trip' && d.tripId ? `/trips/${d.tripId}` : `/ledger?tab=local&month=${monthOf(d.date)}`)

  const validate = (): EntryInput | null => {
    const errs: Errors = {}
    if (draft.mode === 'trip' && !draft.tripId) errs.trip_id = '请选行程'
    const client = draft.client.trim()
    if (draft.mode === 'local' && !client) errs.client = '请填客户'
    else if (draft.mode === 'local' && client.length > 50) errs.client = '客户最多 50 个字'
    if (!isDate(draft.date)) errs.date = '请选日期'
    for (const f of AMOUNT_FIELDS) {
      const p = parsed[f]
      if (!p.ok) errs[f] = `${AMOUNT_LABELS[f]}${p.error}`
    }
    if (draft.description.trim().length > 100) errs.description = '摘要最多 100 个字'
    setErrors(errs)
    if (Object.keys(errs).length) return null
    return {
      mode: draft.mode,
      trip_id: draft.mode === 'trip' ? draft.tripId : null,
      client: draft.mode === 'local' ? client : null,
      date: draft.date,
      ...(Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, (parsed[f] as { value: string }).value])) as Record<AmountField, string>),
      description: draft.description.trim(),
    }
  }

  const busy = working || save.isPending || queue.items.some((x) => x.status === 'uploading')

  // 电子发票识别：结果逐张累积；只填还空着的字段（新记一笔、日期没动过；四项金额都空）
  const [inv, setInv] = useState<InvoiceState>(NO_INVOICE)
  // 识别还没回来时不让保存：回来的结果会改表单，存进去的就不是用户看到的（PR #11 Codex 建议 3）
  const parsing = inv.parsing > 0
  const onInvoiceDoc = (file: File, attId: string) => {
    setInv((s) => ({ ...s, parsing: s.parsing + 1 }))
    parseInvoice(file, attId)
      .then((r) => {
        const filled: string[] = []
        const d = draftRef.current
        const next = { ...d }
        if (r.date && !existing && !dateTouched.current && r.date !== d.date) {
          next.date = r.date
          filled.push(`日期 ${monthDay(r.date)}`)
        }
        // 金额是核心，类别只是猜：认不出就先记在办公费（报销单上各类别列都会进合计和大写金额，财务自己会核对分类）
        const cat = r.category ?? FALLBACK_CATEGORY
        if (r.amount && AMOUNT_FIELDS.every((f) => !d.amounts[f].trim())) {
          next.amounts = { ...d.amounts, [cat]: r.amount }
          filled.push(`${AMOUNT_LABELS[cat]} ¥${r.amount}`)
        }
        if (filled.length) {
          draftRef.current = next
          setDraft(next)
        }
        setInv((s) => ({
          parsing: s.parsing - 1,
          results: [...s.results, { r, filled }],
          review: [
            ...s.review,
            ...(r.mismatch.includes('date') ? ['date' as const] : []),
            ...(r.mismatch.includes('amount') ? [r.category ?? FALLBACK_CATEGORY] : []),
          ],
        }))
      })
      .catch(() => setInv((s) => ({ ...s, parsing: s.parsing - 1 })))
  }

  // 表单在存的过程中是锁住的，totalCents 就是存进去的金额
  const savedMessage = () => (totalCents === 0 ? '已存为待补，记得补金额' : '已保存')
  const finish = (d: Draft) => {
    toast.success(savedMessage())
    nav(destination(d), { replace: true })
  }

  const onSubmit = (ev: FormEvent) => {
    ev.preventDefault()
    if (readOnly || busy || parsing) return
    const input = validate()
    if (!input) return
    const snapshot = draft
    // 从开始存到附件传完、跳走之前一直锁住表单：这期间改的内容不会被丢掉（PR #6 Codex 第 2 轮必须修）
    setWorking(true)
    save.mutate(input, {
      onSuccess: async (entry) => {
        setSaved(true)
        setSavedInput(input)
        const failed = await queue.run(entry.id)
        if (failed === 0) return finish(snapshot)
        setAfterSave(destination(snapshot))
        setWorking(false)
      },
      onError: (e) => {
        setWorking(false)
        if (isApiError(e, 422) && e.fields.length) {
          const f = e.fields.length > 1 ? 'amounts' : (e.fields[0] as keyof Errors)
          setErrors({ [f]: e.message })
        }
      },
    })
  }

  /** 附件没传完时离开或重试之前：表单改过就先存（存不上就停在这里，不提示「已保存」） */
  const persistEdits = async (): Promise<EntryInput | null> => {
    const input = validate()
    if (!input) return null
    if (savedInput && sameInputs(input, savedInput)) return input
    try {
      await save.mutateAsync(input)
    } catch (e) {
      if (isApiError(e, 422) && e.fields.length) setErrors({ [e.fields.length > 1 ? 'amounts' : (e.fields[0] as keyof Errors)]: e.message })
      return null
    }
    setSavedInput(input)
    return input
  }

  const leaveAfterSave = async (retry: boolean) => {
    if (busy) return
    setWorking(true)
    const saved = await persistEdits()
    if (!saved) return setWorking(false)
    if (retry) {
      queue.requeueFailed()
      if ((await queue.run(entryId)) > 0) return setWorking(false)
      finish(draft)
      return
    }
    const failed = queue.items.filter((x) => x.status === 'failed').length
    if (failed) toast.warning(`记账已保存，${failed} 张附件没传上，可以进这一笔再补传`)
    else toast.success(savedMessage())
    nav(afterSave ?? destination(draft), { replace: true })
  }

  const title = existing ? (readOnly ? '过路费（来自车补）' : '改一笔') : '记一笔'
  return (
    <>
      <PageHeader title={title} back={existing ? destination(initial) : '/'} />
      <form onSubmit={onSubmit} noValidate className="lg:max-w-[640px]">
        {readOnly && (
          <Card className="mb-3 border-[#fde68a] bg-[#fffbeb] text-[15px] text-[#78350f]">
            这笔是车补的过路费，金额和日期请回车补页修改；这里可以补传发票。
            {existing?.car_trip_id && (
              <Link to={`/car/${existing.car_trip_id}`} className="mt-1.5 block font-semibold underline" data-testid="goto-car">
                去车补页修改 ›
              </Link>
            )}
          </Card>
        )}
        <fieldset disabled={readOnly || busy} className="min-w-0">
          <Seg
            label="记到哪里"
            value={draft.mode}
            onChange={(m) => set({ mode: m })}
            options={[
              { value: 'trip', label: '出差' },
              { value: 'local', label: '本地费用' },
            ]}
          />
          {draft.mode === 'trip' ? (
            <TripPicker draft={draft} trips={trips} trip={trip} errors={errors} set={set} review={inv.review.includes('date')} />
          ) : (
            <ClientPicker draft={draft} errors={errors} set={set} review={inv.review.includes('date')} />
          )}

          <Label>金额（花了哪项填哪项，其余留空）</Label>
          <div className="grid grid-cols-2 gap-2.5">
            {AMOUNT_FIELDS.map((f) => {
              const filled = parsed[f].ok && (parsed[f] as { cents: number }).cents > 0
              const review = inv.review.includes(f)
              return (
                <label
                  key={f}
                  className={cn(
                    'block h-[76px] rounded-[10px] border border-border bg-card px-3 py-2.5 focus-within:border-primary focus-within:ring-[3px] focus-within:ring-primary/20',
                    filled && 'border-primary bg-[#f2faf7]',
                    review && 'border-2 border-[#dc2626] bg-[#fef2f2]',
                    errors[f] && 'border-destructive',
                  )}
                >
                  <span className="block text-sm font-semibold text-muted-foreground">
                    {AMOUNT_LABELS[f]}
                    {review && <b className="ml-1.5 text-[#b91c1c]">金额请核对</b>}
                  </span>
                  <input
                    inputMode="decimal"
                    autoComplete="off"
                    aria-label={AMOUNT_LABELS[f]}
                    aria-invalid={!!errors[f]}
                    placeholder="0.00"
                    value={draft.amounts[f]}
                    onChange={(ev) => set({ amounts: { ...draft.amounts, [f]: ev.target.value } })}
                    className="mt-0.5 w-full bg-transparent text-[22px] font-bold tabular-nums outline-none placeholder:font-medium placeholder:text-[#d1d5db]"
                  />
                </label>
              )
            })}
          </div>
          {AMOUNT_FIELDS.map((f) => (errors[f] ? <FieldError key={f} message={errors[f]} /> : null))}
          <FieldError message={errors.amounts} />

          <Label htmlFor="entry-desc">摘要（可不填）</Label>
          <Input
            id="entry-desc"
            value={draft.description}
            maxLength={120}
            placeholder="比如：售后、打车、客户餐"
            aria-invalid={!!errors.description}
            onChange={(ev) => set({ description: ev.target.value })}
          />
          <FieldError message={errors.description} />
        </fieldset>

        <Label>附件</Label>
        <AttachmentPanel
          queue={queue}
          attachments={existing?.attachments ?? []}
          entryId={saved ? entryId : undefined}
          inlineRetry={!afterSave}
          disabled={busy}
          onInvoiceDocs={(docs) => docs.forEach((x) => onInvoiceDoc(x.file, x.attId))}
        />
        <InvoiceNotes inv={inv} />
        {!existing && <CardHint className="mt-2">保存时先存这笔账，再逐张上传附件。</CardHint>}

        <div className="h-4" />
        {save.isError && !isApiError(save.error, 422) && (
          <p role="alert" className="mb-2 text-sm text-destructive">
            {errorMessage(save.error)}，点保存重试（不会记成两笔）
          </p>
        )}
        {afterSave ? (
          <>
            <CardHint className="mb-2">记账已经存上了。这里改过的内容，点下面的按钮时会一起保存。</CardHint>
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
          !readOnly && (
            <Button type="submit" block disabled={busy || parsing} data-testid="save-entry">
              {save.isPending ? '保存中…' : busy ? '上传中…' : parsing ? '正在识别发票…' : totalCents === 0 ? '先存为待补' : `保存 · 共 ${formatMoney(centsToString(totalCents))}`}
            </Button>
          )
        )}
        {existing && !readOnly && (
          <Button variant="danger" block size="sm" className="mt-3" onClick={() => setDelOpen(true)}>
            删除这笔
          </Button>
        )}
      </form>
      {existing && <DeleteEntryDialog entry={existing} open={delOpen} onOpenChange={setDelOpen} after={destination(initial)} />}
    </>
  )
}

type PickerProps = { draft: Draft; errors: Errors; set: (p: Partial<Draft>) => void; review: boolean }

/** 日期框；review：电子发票的二维码和票面日期对不上，标黄「请核对」 */
function DateInput({ draft, errors, set, review }: PickerProps) {
  return (
    <>
      <Input
        id="entry-date"
        type="date"
        className={cn('text-base', review && 'border-[#f59e0b] bg-[#fffbeb]')}
        value={draft.date}
        aria-invalid={!!errors.date}
        onChange={(ev) => set({ date: ev.target.value })}
      />
      {review && <p className="mt-1 text-sm font-semibold text-[#b45309]">请核对</p>}
      <FieldError message={errors.date} />
    </>
  )
}

function TripPicker({ draft, trips, trip, errors, set, review }: PickerProps & { trips: TripListItem[]; trip?: TripListItem }) {
  const today = todayShanghai()
  const days = trip ? daysBetween(trip.start_date, trip.end_date) : null
  const outside = trip && isDate(draft.date) && !inRange(draft.date, trip.start_date, trip.end_date)
  if (trips.length === 0)
    return (
      <Card className="mt-3 text-[15px]">
        还没有出差行程。
        <Link to="/trips/new" className="font-semibold text-primary">
          先新建出差 ›
        </Link>
      </Card>
    )
  return (
    <>
      <Label htmlFor="entry-trip">记到哪个行程</Label>
      <div className="relative">
        <select
          id="entry-trip"
          value={draft.tripId}
          aria-invalid={!!errors.trip_id}
          onChange={(ev) => set({ tripId: ev.target.value })}
          className="h-[54px] w-full appearance-none rounded-lg border border-input bg-card px-3.5 pr-10 text-lg shadow-xs outline-none focus-visible:border-primary focus-visible:ring-[3px] focus-visible:ring-primary/20 lg:h-11 lg:text-[15px]"
        >
          {!draft.tripId && <option value="">请选行程</option>}
          {trips.map((t) => (
            <option key={t.id} value={t.id}>
              {t.region} · {dateRange(t.start_date, t.end_date)}
            </option>
          ))}
        </select>
        <Icon name="chev" size={18} className="pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 rotate-90 text-muted-foreground" />
      </div>
      <FieldError message={errors.trip_id} />
      <Label htmlFor="entry-date">日期</Label>
      {days && (
        <div className="mb-2 flex flex-wrap gap-2">
          {days.map((d) => (
            <Chip key={d} on={draft.date === d} onClick={() => set({ date: d })}>
              {Number(d.slice(8))}日{d === today ? ' 今天' : ''}
            </Chip>
          ))}
        </div>
      )}
      <DateInput draft={draft} errors={errors} set={set} review={review} />
      {outside && (
        <p className="mt-1.5 text-sm text-[#b45309]" data-testid="outside-trip">
          不在行程日期内（{dateRange(trip.start_date, trip.end_date)}）。提前买票这类可以照记。
        </p>
      )}
    </>
  )
}

function ClientPicker({ draft, errors, set, review }: PickerProps) {
  const suggest = useSuggest('clients', draft.client.trim())
  const chips = (suggest.data?.items ?? []).filter((x) => x !== draft.client.trim()).slice(0, 6)
  return (
    <>
      <Label htmlFor="entry-client">客户</Label>
      <Input
        id="entry-client"
        value={draft.client}
        maxLength={60}
        autoComplete="off"
        placeholder="比如：无锡XX公司"
        aria-invalid={!!errors.client}
        onChange={(ev) => set({ client: ev.target.value })}
      />
      <FieldError message={errors.client} />
      {chips.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-2">
          {chips.map((c) => (
            <Chip key={c} onClick={() => set({ client: c })}>
              {c}
            </Chip>
          ))}
        </div>
      )}
      <Label htmlFor="entry-date">日期</Label>
      <DateInput draft={draft} errors={errors} set={set} review={review} />
    </>
  )
}

type InvoiceState = { parsing: number; results: { r: InvoiceParse; filled: string[] }[]; review: ('date' | AmountField)[] }
const NO_INVOICE: InvoiceState = { parsing: 0, results: [], review: [] }
const MISMATCH_LABEL = { invoice_no: '发票号码', amount: '金额', date: '日期' } as const
/** 发票类别认不出时先放的那一栏（黄总 12/1：分类由财务核对，别让用户操心） */
const FALLBACK_CATEGORY: AmountField = 'amt_office'

function monthDay(d: string): string {
  return `${Number(d.slice(5, 7))}月${Number(d.slice(8, 10))}日`
}

/** 识别电子发票的结果：填了什么、对不上的、重复的（都不拦保存） */
function InvoiceNotes({ inv }: { inv: InvoiceState }) {
  if (!inv.parsing && !inv.results.length) return null
  return (
    <div className="mt-3 space-y-2 text-[14.5px] leading-relaxed" data-testid="invoice-notes">
      {inv.parsing > 0 && <p className="text-muted-foreground">正在识别电子发票…</p>}
      {inv.results.map(({ r, filled }, i) => (
        <div key={i} className="space-y-1">
          {filled.length > 0 && (
            <p className="rounded-lg bg-[#f2faf7] px-3 py-2 text-primary-dark" data-testid="invoice-filled">
              已按电子发票填好：{filled.join('、')}，请看一眼再保存
            </p>
          )}
          {r.mismatch.includes('amount') && (
            <p role="alert" className="rounded-lg border-2 border-[#dc2626] bg-[#fef2f2] px-3 py-2.5 text-[16px] font-bold text-[#991b1b]" data-testid="invoice-amount-mismatch">
              ⚠ 金额和发票二维码对不上，请对着发票仔细核对金额再保存
            </p>
          )}
          {r.mismatch.some((m) => m !== 'amount') && (
            <p role="alert" className="rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]" data-testid="invoice-mismatch">
              发票二维码和票面的{r.mismatch.filter((m) => m !== 'amount').map((m) => MISMATCH_LABEL[m]).join('、')}对不上，请核对
            </p>
          )}
          {r.duplicate && (
            <p role="alert" className="rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]" data-testid="invoice-duplicate">
              这张发票已经传过（{monthDay(r.duplicate.date)}那笔）
              <Link to={`/entries/${r.duplicate.entry_id}`} className="ml-1.5 text-primary underline">
                去看看 ›
              </Link>
            </p>
          )}
        </div>
      ))}
    </div>
  )
}

function DeleteEntryDialog({ entry, open, onOpenChange, after }: { entry: EntryDetail; open: boolean; onOpenChange: (o: boolean) => void; after: string }) {
  const nav = useNavigate()
  const del = useDeleteEntry(entry.id)
  const n = entry.attachments.length
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogTitle>删除这笔记账？</DialogTitle>
        <DialogDescription>
          {formatMoney(entry.total)}
          {n ? `，连同 ${n} 张附件一起删除` : ''}，删了不能恢复。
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
