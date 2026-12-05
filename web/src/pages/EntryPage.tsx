/*
 * 记一笔 / 改一笔（设计稿 05；plan.md L6-9、L6-11、D6）：
 * - 出差 / 本地切换；出差选行程（默认进行中的那个）、日期（默认今天，能选行程以外的日子，超出只提示）；
 *   本地填客户（带用过的客户名联想）。摘要。
 * - 一笔（报销单上的一行）挂多张发票，金额按发票汇总（PR-N，黄总 12/1 15:06 / 15:18）：新记的一笔都是
 *   amount_mode=attachments。每张附件自己带类别和金额：选了 PDF / OFD 电子发票马上识别（/api/invoices/parse），
 *   识别出的金额和类别写到这张附件上（类别认不出先放办公费，点一下能改）；「办公费」按这一笔的结算月显示改过的名字，
 *   旁边的铅笔随时改名（PR-Q，黄总 12/5）；照片 / 其他凭证自己填金额、选类别，不填不计入。
 *   四个金额框只读 = 各类之和（存过之后显示服务端重算的 amt_*，加上还没传的预览，整数分相加）。
 *   一次多选的发票全部进这一笔，不再拆成多笔、不再问「单独记一笔」。
 * - 认不出金额的发票整行标红「请填金额」，这一笔存成「待补」（不进结算和统计，结算前提示），补上金额后才算。
 * - 同一笔里同号的发票不让加第二张（服务端也拦）；别的记账里有同号的只提示「这张发票已经传过」。
 * - 新记一笔用客户端 id：保存失败可以重试，不会记两笔。先存记账，再逐个传附件，没传上的「点重试」。
 * - 「自动计算」开关（PR-P，黄总 12/5）：默认开（按票汇总）。关掉 = 四个框手填（amount_mode=manual，和旧的手填记账一样），
 *   先填上当前按票加总的数；票只当附件（照样计张数、查重、打包），每张的类别、金额不显示（数据留着），没金额的票不标红、
 *   不让这一笔待补。切回自动要确认一句，服务端在同一个事务里按每张票重算。开关随保存一起存。
 * - 车补生成的过路费记账（带 car_trip_id）：四个框照旧手填，附件不记金额，没有开关；只能看、加附件，改和删回车补页。
 */
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useBlocker, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { toast } from 'sonner'
import { errorMessage, isApiError } from '@/api/client'
import {
  AMOUNT_FIELDS,
  AMOUNT_LABELS,
  abandonUploads,
  invalidateLedger,
  keys,
  newId,
  parseInvoiceQueued,
  sameInputs,
  useDeleteEntry,
  useEntry,
  useSaveEntry,
  useSuggest,
  useTrips,
  type AmountField,
  type AmountMode,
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
import { Switch } from '@/components/ui/switch'
import { OfficeLabelProvider, OfficePencil } from '@/components/ledger/OfficeLabel'
import { useAmountLabels, useCategoryShort, useOfficeLabelCtx } from '@/lib/officeLabel'
import { useOfficeLabelOf } from '@/api/settle'
import { BACK_TO_AUTO, MANUAL_NOTE, attachmentSums, manualFromSums, type Sums } from '@/lib/amountMode'
import { dateRange, daysBetween, inRange, isDate, monthOf, todayShanghai } from '@/lib/dates'
import { duplicateInEntry, monthDay, reasonText } from '@/lib/invoiceParse'
import { centsToString, formatMoney, parseAmount } from '@/lib/money'
import { FALLBACK_CATEGORY, amountValue, needsPlan, plannedOf, useUploadQueue, type PendingFile, type RowSync } from '@/lib/uploadQueue'
import { cn } from '@/lib/utils'

type Mode = 'trip' | 'local'
type Draft = {
  mode: Mode
  tripId: string
  client: string
  date: string
  amounts: Record<AmountField, string>
  description: string
  /** 「自动计算」开关（PR-P）：开 = 按票汇总（attachments），关 = 手填（manual） */
  auto: boolean
}
type Errors = Partial<Record<'trip_id' | 'client' | 'date' | 'description' | 'amounts' | 'attachments' | AmountField, string>>

const EMPTY_AMOUNTS: Record<AmountField, string> = { amt_transport: '', amt_lodging: '', amt_entertain: '', amt_office: '' }

/**
 * 服务端 422 指出的字段 → 页面上显示错误的位置（PR-N Opus 第 3 轮建议 1：不能悄悄失败）。
 * 附件登记的问题（一次超过 50 张、某张类别 / 金额不对）显示在附件下面；按附件汇总时某一列加起来太大（amt_*）
 * 显示在金额下面（四个框是只读的，没有各自的错误位置）；手填的记账和其余照字段名（不变）。
 */
function errorField(fields: string[], priced: boolean): keyof Errors {
  if (fields.some((f) => f === 'planned_attachments' || f === 'category' || f === 'amount')) return 'attachments'
  if (fields.length > 1 || (priced && fields.some((f) => f.startsWith('amt_')))) return 'amounts'
  return fields[0] as keyof Errors
}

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
    auto: true,
  }
  return <EntryForm initial={initial} trips={list} />
}

export function EditEntryPage() {
  const { id = '' } = useParams()
  const entry = useEntry(id)
  const trips = useTrips()
  if (entry.isPending || trips.isPending) return <Loading />
  // 已经有数据、只是刷新失败（比如关「自动计算」前拿最新的那份）：表单留着，不能把正在改的内容换成出错页
  if (!entry.data || !trips.data)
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
    // 按附件汇总的记账不手填金额（框是只读的汇总）
    amounts:
      e.amount_mode === 'attachments'
        ? { ...EMPTY_AMOUNTS }
        : (Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, /^0+(\.0+)?$/.test(e[f]) ? '' : e[f]])) as Record<AmountField, string>),
    description: e.description,
    auto: e.amount_mode === 'attachments',
  }
  return <EntryForm key={e.id} initial={initial} trips={trips.data.trips} existing={e} />
}

/** 一张电子发票的识别结果（按附件 id 记着：传上去之后照样显示提示） */
type Parsed = { r?: InvoiceParse; error?: string }

function EntryForm({ initial, trips, existing }: { initial: Draft; trips: TripListItem[]; existing?: EntryDetail }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [entryId] = useState(() => existing?.id ?? newId())
  const [saved, setSaved] = useState(!!existing)
  // 新记一笔存过之后：服务端那份（已传的附件、重算后的金额）
  const live = useEntry(!existing && saved ? entryId : undefined)
  const server: EntryDetail | undefined = existing ?? live.data
  const [draft, setDraft] = useState<Draft>(initial)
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
  const readOnly = !!existing?.car_trip_id
  // 这个页面打开（或上次存好）时这一笔的模式：PUT 带上，服务端和库里的对一下，别处刚切过就 409（PR #20 Codex 第 2 轮）
  const baseMode = useRef<AmountMode | undefined>(existing?.amount_mode)
  // 按票汇总（「自动计算」开着）；过路费总是手填。
  const priced = draft.auto && !readOnly
  // 附件的类别和金额：开关关着也照记（不计入，切回自动时按它们算），过路费不记
  const queue = useUploadQueue('entry', !readOnly)
  // 已传的那几行（类别、金额框）：保存前查金额填得对不对、等它们的改动存完
  const [rows] = useState<RowSync>(() => new Map())
  // 用户自己动过日期（点日子、改日期框）或已经按第一张发票填过：后面的发票不再改日期
  const dateTouched = useRef(false)
  const set = (p: Partial<Draft>) => {
    if ('date' in p) dateTouched.current = true
    setDraft((d) => ({ ...d, ...p }))
  }
  const trip = trips.find((t) => t.id === draft.tripId)
  // 「办公费」那一列按这一笔的结算月叫（PR-Q：记账按日期所在的月结算，和 rules.month_of 一样）
  const labelMonth = isDate(draft.date) ? monthOf(draft.date) : null
  const officeLabel = useOfficeLabelOf(labelMonth)
  const labels = { ...AMOUNT_LABELS, amt_office: officeLabel }

  // 手填记账的四个框
  const parsed = useMemo(() => Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, parseAmount(draft.amounts[f])])) as Record<AmountField, ReturnType<typeof parseAmount>>, [draft.amounts])
  // 还在本机、服务端还没有那一行的（没登记、或刚登记页面还没刷新到）
  const localItems = useMemo(() => {
    const onServer = new Set((server?.attachments ?? []).map((a) => a.id))
    return queue.items.filter((p) => !onServer.has(p.attId))
  }, [server, queue.items])
  // 按附件汇总：服务端重算的 amt_*（存过的）+ 还没传上的那几张（预览），整数分相加
  // 已登记到服务端的（含没传完的 uploading 行）服务端已经算进 amt_* 了；只加还在本机、没登记的
  const autoSums = useMemo(() => attachmentSums(server, localItems), [server, localItems])
  const sums = useMemo(
    () => (priced ? autoSums : (Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, parsed[f].ok ? (parsed[f] as { cents: number }).cents : 0])) as Sums)),
    [priced, autoSums, parsed],
  )
  // 关掉「自动计算」：四个框先填上当前按票加总的数；切回自动先确认
  const [askAuto, setAskAuto] = useState(false)
  const [switching, setSwitching] = useState(false)
  const onAuto = async (on: boolean) => {
    if (on) return setAskAuto(true)
    // 关之前先把每张票上的改动存完（PR #20 Codex 必须修 1）：关掉后那几行就不显示了，在途、没存上的改动不能跟着丢，
    // 四个框也要按存好之后的数填。填错的、存不上的：不让关，提示
    if (queue.items.some((p) => !parseAmount(p.amount).ok) || [...rows.values()].some((r) => r.invalid())) {
      setErrors((x) => ({ ...x, attachments: '有附件的金额填得不对（最多两位小数），改好再关「自动计算」' }))
      return
    }
    setSwitching(true)
    try {
      const bad = (await Promise.allSettled([...rows.values()].map((r) => r.flush()))).filter((r): r is PromiseRejectedResult => r.status === 'rejected')
      if (bad.length) {
        toast.error(`有 ${bad.length} 张的类别或金额没存上（${errorMessage(bad[0].reason)}），存好再关「自动计算」`)
        return
      }
      // 按存好之后服务端的那份算（rows 的改动刚存上，页面上的 server 可能还是旧的）
      let fresh = server
      if (saved) {
        // 拿不到最新的那份就不关：按旧的数填四个框会填错（PR #20 Opus 建议）
        try {
          await qc.refetchQueries({ queryKey: keys.entry(entryId) }, { throwOnError: true })
        } catch (e) {
          toast.error(`没拿到最新的金额（${errorMessage(e)}），请再关一次「自动计算」`)
          return
        }
        fresh = qc.getQueryData<EntryDetail>(keys.entry(entryId)) ?? server
      }
      const onServer = new Set((fresh?.attachments ?? []).map((a) => a.id))
      setErrors((x) => ({ ...x, attachments: undefined }))
      set({ auto: false, amounts: manualFromSums(attachmentSums(fresh, queue.items.filter((p) => !onServer.has(p.attId)))) })
    } finally {
      setSwitching(false)
    }
  }
  const totalCents = AMOUNT_FIELDS.reduce((s, f) => s + sums[f], 0)
  // 没金额的发票（标红的）：已传的按服务端，待传的按框里的
  const unpriced = priced
    ? (server?.attachments ?? []).filter((a) => a.kind === 'invoice' && !a.amount).length + localItems.filter((p) => p.kind === 'invoice' && !amountValue(p.amount)).length
    : 0
  const pendingSave = totalCents === 0 || unpriced > 0

  const destination = (d: Draft) => (d.mode === 'trip' && d.tripId ? `/trips/${d.tripId}` : `/ledger?tab=local&month=${monthOf(d.date)}`)

  const validate = (): EntryInput | null => {
    const errs: Errors = {}
    if (draft.mode === 'trip' && !draft.tripId) errs.trip_id = '请选行程'
    const client = draft.client.trim()
    if (draft.mode === 'local' && !client) errs.client = '请填客户'
    else if (draft.mode === 'local' && client.length > 50) errs.client = '客户最多 50 个字'
    if (!isDate(draft.date)) errs.date = '请选日期'
    if (!priced)
      for (const f of AMOUNT_FIELDS) {
        const p = parsed[f]
        if (!p.ok) errs[f] = `${labels[f]}${p.error}`
      }
    if (draft.description.trim().length > 100) errs.description = '摘要最多 100 个字'
    // 附件的金额填得不对（比如 12.345）：不能当成「没填」悄悄存掉，拦住让用户改
    if (priced && (queue.items.some((p) => !parseAmount(p.amount).ok) || [...rows.values()].some((r) => r.invalid())))
      errs.attachments = '有附件的金额填得不对（最多两位小数），改好再保存'
    setErrors(errs)
    if (Object.keys(errs).length) return null
    return {
      mode: draft.mode,
      trip_id: draft.mode === 'trip' ? draft.tripId : null,
      client: draft.mode === 'local' ? client : null,
      date: draft.date,
      ...(Object.fromEntries(AMOUNT_FIELDS.map((f) => [f, priced ? '' : (parsed[f] as { value: string }).value])) as Record<AmountField, string>),
      description: draft.description.trim(),
      amount_mode: priced ? 'attachments' : 'manual',
      base_mode: baseMode.current,
    }
  }

  /** 已传的那几行还没存完 / 没存上的改动：存掉。存不上提示、返回 false，停在页面上（不提示「已保存」） */
  const flushRows = async (): Promise<boolean> => {
    const results = await Promise.allSettled([...rows.values()].map((r) => r.flush()))
    const bad = results.filter((r): r is PromiseRejectedResult => r.status === 'rejected')
    if (!bad.length) return true
    toast.error(`有 ${bad.length} 张的类别或金额没存上（${errorMessage(bad[0].reason)}），请再点一次保存`)
    return false
  }

  const parsing = queue.items.some((x) => x.status === 'parsing')
  // 正在关「自动计算」（等每张票的改动存完、拿最新的数）也算：表单、附件面板、保存都锁住（PR #20 Codex 第 2 轮必须修 1）
  const busy = working || switching || save.isPending || queue.items.some((x) => x.status === 'uploading')

  // 电子发票识别结果，按附件 id；同一笔里重复、去掉了的提示
  const [parses, setParses] = useState<Record<string, Parsed>>({})
  const parsesRef = useRef(parses)
  const setParse = (attId: string, p: Parsed) => {
    parsesRef.current = { ...parsesRef.current, [attId]: p }
    setParses(parsesRef.current)
  }
  const [notices, setNotices] = useState<string[]>([])
  const removedAtts = useRef(new Set<string>())

  /** 选了 PDF / OFD：逐张识别（服务端排队），结果写到这张自己的类别和金额上；识别完才排进上传 */
  const onInvoiceDocs = (docs: PendingFile[]) => {
    // 开关关着也识别：同一笔里查重、日期，识别出的类别和金额记在这张上（不计入）
    if (readOnly) return
    for (const doc of docs) {
      queue.patch(doc.key, { status: 'parsing' })
      parseInvoiceQueued(doc.file, doc.attId)
        .then((r) => {
          if (removedAtts.current.has(doc.attId)) return
          // 同一笔里已经有这张（已传的、或排在前面的待传的）：不再加
          const others = [
            ...(server?.attachments ?? []).map((a) => a.invoice_no),
            ...Object.entries(parsesRef.current)
              .filter(([id]) => id !== doc.attId)
              .map(([, p]) => p.r?.invoice_no),
          ]
          if (duplicateInEntry(r.invoice_no, others)) {
            removedAtts.current.add(doc.attId)
            queue.remove(doc.key)
            setNotices((xs) => [...xs, `${doc.file.name || '发票'}和这一笔里已有的一张是同一张发票，没再加`])
            return
          }
          setParse(doc.attId, { r })
          queue.patch(doc.key, {
            status: 'waiting',
            category: r.category ?? FALLBACK_CATEGORY,
            amount: r.amount ?? '',
            amountSource: r.amount ? 'parsed' : null,
          })
          // 日期：新记一笔、日期没动过时取第一张发票的日期
          if (r.date && !existing && !dateTouched.current) {
            dateTouched.current = true
            setDraft((d) => ({ ...d, date: r.date! }))
          }
        })
        .catch((e) => {
          if (removedAtts.current.has(doc.attId)) return
          setParse(doc.attId, { error: `没识别出来（${errorMessage(e)}），请对着发票填金额` })
          queue.patch(doc.key, { status: 'waiting' })
        })
    }
  }
  // 去掉了一张（待传的或已传的）：它的识别结果和提示一起去掉
  const onRemoved = (attId: string) => {
    removedAtts.current.add(attId)
    const { [attId]: _gone, ...rest } = parsesRef.current
    parsesRef.current = rest
    setParses(rest)
  }
  const dateReview = Object.values(parses).some((p) => p.r?.mismatch.includes('date'))

  // 上次存下来的（没存过就是打开时的）表单：和它不一样 = 有没存的内容（客户、日期也算）
  const [baseline, setBaseline] = useState(() => JSON.stringify(initial))
  const dirty = !readOnly && (queue.items.length > 0 || JSON.stringify(draft) !== baseline)
  // 已经存好、删掉，或用户明确不存了（「先不传了」）：跳走时放过。用户在提示框里点「留下」后恢复。
  const settledRef = useRef(false)
  const [settled, setSettled] = useState(false)
  const leave = (to: string) => {
    settledRef.current = true
    setSettled(true)
    nav(to, { replace: true })
  }
  // 已传那几行有没存的类别 / 金额、或 PATCH 还在路上：离开也要拦（PR-N Opus 建议 1）。只在事件里读
  const rowsDirty = () => [...rows.values()].some((r) => r.dirty())
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) => currentLocation.pathname !== nextLocation.pathname && !settledRef.current && (dirty || rowsDirty()),
  )
  const stay = () => {
    settledRef.current = false
    setSettled(false)
    blocker.reset?.()
  }
  const dirtyRef = useRef(dirty)
  useEffect(() => {
    dirtyRef.current = dirty
  }, [dirty])
  useEffect(() => {
    const warn = (ev: BeforeUnloadEvent) => {
      if (dirtyRef.current || [...rows.values()].some((r) => r.dirty())) ev.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [rows])

  // 表单在存的过程中是锁住的，存进去的就是现在看到的
  const savedMessage = () => (unpriced > 0 ? `已存为待补：有 ${unpriced} 张发票没填金额，记得补` : totalCents === 0 ? '已存为待补，记得补金额' : '已保存')
  const finish = (d: Draft) => {
    setBaseline(JSON.stringify(d))
    toast.success(savedMessage())
    leave(destination(d))
  }

  const onSubmit = (ev: FormEvent) => {
    ev.preventDefault()
    if (readOnly || busy || parsing) return
    const input = validate()
    if (!input) return
    const snapshot = draft
    // 从开始存到附件传完、跳走之前一直锁住表单：这期间改的内容不会被丢掉（PR #6 Codex 第 2 轮必须修）
    setWorking(true)
    // 要传的附件和记账一起登记（同一个事务，PR-N Codex 第 2 轮）：存好之后、传完之前关掉页面，这一笔也是待补「附件没传完」
    const toPlan = queue.items.filter((x) => needsPlan(x) && x.status !== 'parsing')
    const planKeys = toPlan.map((x) => x.key)
    const planBefore = new Map(toPlan.map((x) => [x.key, x.planState]))
    // 请求带走了这时的类别、金额：落定之前这几行不能改、不能删（Codex 第 3 轮）
    queue.setPlanState(planKeys, 'planning')
    save.mutate(toPlan.length ? { ...input, planned_attachments: toPlan.map((x) => plannedOf(x, !readOnly)) } : input, {
      onSuccess: async (entry) => {
        baseMode.current = entry.amount_mode
        queue.setPlanState(planKeys, 'planned')
        setSaved(true)
        setSavedInput(input)
        setBaseline(JSON.stringify(snapshot))
        if (!(await flushRows())) return setWorking(false)
        const failed = await queue.run(entry.id)
        if (failed === 0) return finish(snapshot)
        setAfterSave(destination(snapshot))
        setWorking(false)
      },
      onError: (e) => {
        // 明确被拒：这次没登记（同一个事务）——从没发出过的解锁、照旧是本机的，之前就结果不明的仍锁着（Codex 第 4 轮）；
        // 没收到明确答复：可能已经登记了，仍锁着，下次保存再带上
        queue.failPlan(planBefore, e)
        setWorking(false)
        if (isApiError(e, 422) && e.fields.length) {
          const f = errorField(e.fields, priced)
          setErrors({ [f]: e.message })
        }
      },
    })
  }

  /** 附件没传完时离开或重试之前：表单改过就先存（存不上就停在这里，不提示「已保存」） */
  const persistEdits = async (): Promise<EntryInput | null> => {
    const input = validate()
    if (!input) return null
    if (savedInput && sameInputs(input, savedInput)) return (await flushRows()) ? input : null
    try {
      baseMode.current = (await save.mutateAsync(input)).amount_mode
    } catch (e) {
      if (isApiError(e, 422) && e.fields.length) setErrors({ [errorField(e.fields, priced)]: e.message })
      return null
    }
    setSavedInput(input)
    setBaseline(JSON.stringify(draftRef.current))
    return (await flushRows()) ? input : null
  }

  // 「先不传了」要确认：没传上的那几张从这一笔里去掉（服务端其实存上的也删），这一笔按已传上的算（PR-N Codex 第 1 轮必须修 1）
  const failedItems = queue.items.filter((x) => x.status === 'failed')
  const failedWithMoney = priced ? failedItems.filter((x) => x.kind === 'invoice' || !!amountValue(x.amount)).length : 0
  const [abandonOpen, setAbandonOpen] = useState(false)

  const leaveAfterSave = async (retry: boolean) => {
    if (busy) return
    setAbandonOpen(false)
    setWorking(true)
    const ok = await persistEdits()
    if (!ok) return setWorking(false)
    if (retry) {
      queue.requeueFailed()
      if ((await queue.run(entryId)) > 0) return setWorking(false)
      finish(draftRef.current)
      return setWorking(false)
    }
    // 放弃没传上的：一个请求去掉它们（服务端其实存上的也删、记取消标记）。不成就留在页面上（这一笔照旧是待补，不会少算钱进结算）
    const gone = queue.items.filter((x) => x.status === 'failed')
    if (gone.length) {
      try {
        await abandonUploads(entryId, gone.map((x) => x.attId))
      } catch (e) {
        toast.error(`没传上的那几张去不掉（${errorMessage(e)}），请再点一次`)
        return setWorking(false)
      }
      for (const it of gone) queue.remove(it.key)
      await invalidateLedger(qc)
    }
    toast.success(savedMessage())
    leave(afterSave ?? destination(draft))
    setWorking(false)
  }

  // 服务端登记了、这台设备上没有在传的（上次关了页面、网断了，或别的标签页正在传）：这一笔是待补。
  // 能在这里删掉单张，或确认这几张都不传了（按已传上的算）
  const staleIds = (server?.attachments ?? []).filter((a) => a.status === 'uploading' && !queue.items.some((p) => p.attId === a.id)).map((a) => a.id)
  const staleOpen = !afterSave && !busy ? staleIds.length : 0
  const [clearing, setClearing] = useState(false)
  const clearStale = async () => {
    setClearing(true)
    try {
      await abandonUploads(entryId, staleIds)
      await invalidateLedger(qc)
    } catch (e) {
      toast.error(errorMessage(e))
    } finally {
      setClearing(false)
    }
  }

  // 「自动计算」关着时去掉票：四个框是手填的，不会跟着变（PR #20 Opus 建议）
  const manualNote = !priced && !readOnly ? MANUAL_NOTE : ''
  const title = existing ? (readOnly ? '过路费（来自车补）' : '改一笔') : '记一笔'
  const totalText = formatMoney(centsToString(totalCents))
  return (
    // 正在保存、上传、切换「自动计算」时，页面上所有铅笔（汇总框、手填框、识别提示、附件类别旁）都不能点
    <OfficeLabelProvider month={labelMonth} disabled={busy || readOnly}>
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
            <TripPicker draft={draft} trips={trips} trip={trip} errors={errors} set={set} review={dateReview} />
          ) : (
            <ClientPicker draft={draft} errors={errors} set={set} review={dateReview} />
          )}

          {!readOnly && (
            <div className="mt-3.5 flex items-center justify-between gap-3 rounded-[10px] border border-border bg-card px-3.5 py-2.5">
              <label htmlFor="auto-calc" className="min-w-0">
                <b className="block text-[15px]">自动计算</b>
                <span className="block text-[13px] text-muted-foreground">{priced ? '四项金额按每张票加总' : '关着：四项金额自己填，票只当附件'}</span>
              </label>
              <Switch id="auto-calc" checked={priced} disabled={switching} onCheckedChange={(v) => void onAuto(v)} data-testid="auto-calc" />
            </div>
          )}
          {priced ? (
            <>
              <Label>金额（按下面每张发票、凭证自动加总）</Label>
              <div className="grid grid-cols-2 gap-2.5" data-testid="sums">
                {AMOUNT_FIELDS.map((f) => (
                  <div
                    key={f}
                    className={cn('h-[76px] rounded-[10px] border border-border bg-muted/40 px-3 py-2.5', sums[f] > 0 && 'border-primary bg-[#f2faf7]')}
                  >
                    <span className="flex items-center text-sm font-semibold text-muted-foreground">
                      {labels[f]}
                      {f === 'amt_office' && <OfficePencil />}
                    </span>
                    <output aria-label={labels[f]} data-testid={`sum-${f}`} className="mt-0.5 block text-[22px] font-bold tabular-nums">
                      {centsToString(sums[f])}
                    </output>
                  </div>
                ))}
              </div>
              <p className="mt-2 flex items-baseline justify-between px-1 text-[15px]">
                <span className="text-muted-foreground">合计</span>
                <b className="text-lg tabular-nums" data-testid="sum-total">
                  {totalText}
                </b>
              </p>
              {unpriced > 0 && (
                <p role="alert" className="mt-2 rounded-lg border-2 border-[#dc2626] bg-[#fef2f2] px-3 py-2 font-bold text-[#991b1b]" data-testid="unpriced-hint">
                  有 {unpriced} 张发票没有金额（下面标红的），这一笔会存成待补，补上金额才算进报销
                </p>
              )}
            </>
          ) : (
            <ManualAmounts draft={draft} parsed={parsed} errors={errors} set={set} pencil={!readOnly} />
          )}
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

        <Label>{priced ? '发票和凭证（每张填类别和金额）' : '附件'}</Label>
        <AttachmentPanel
          queue={queue}
          attachments={server?.attachments ?? []}
          entryId={saved ? entryId : undefined}
          inlineRetry={!afterSave}
          disabled={busy}
          frozen={switching}
          onInvoiceDocs={onInvoiceDocs}
          onRemoved={onRemoved}
          priced={priced}
          deleteNote={manualNote}
          notes={(attId) => <InvoiceNotes p={parses[attId]} />}
          rows={rows}
        />
        <FieldError message={errors.attachments} />
        {staleOpen > 0 && (
          <div role="alert" className={cn('mt-2', WARN)} data-testid="uploads-stale">
            有 {staleOpen} 张附件没传完（上次没传完，或别的页面正在传），这一笔先算待补。可以删掉重新选文件；不传了就点
            <Button variant="ghost" size="sm" className="ml-1 underline" disabled={clearing} onClick={() => void clearStale()} data-testid="uploads-stale-clear">
              不传了，按已传上的算
            </Button>
          </div>
        )}
        {notices.map((m, i) => (
          <p key={i} role="alert" className={cn('mt-2', WARN)} data-testid="invoice-dup-same">
            {m}
          </p>
        ))}
        {!existing && <CardHint className="mt-2">保存时先存这笔账，再逐张上传附件。</CardHint>}

        <div className="h-4" />
        {save.isError && !isApiError(save.error, 422) && (
          <p role="alert" className="mb-2 text-sm text-destructive" data-testid="save-error">
            {/* 别处刚切过「自动计算」（mode_changed）：重试也一样，要刷新 */}
            {errorMessage(save.error)}
            {isApiError(save.error, 409) && save.error.code === 'mode_changed' ? '' : '，点保存重试（不会记成两笔）'}
          </p>
        )}
        {afterSave ? (
          <>
            <CardHint className="mb-2">记账已经存上了。这里改过的内容，点下面的按钮时会一起保存。</CardHint>
            {failedItems.length > 0 ? (
              <div className="grid grid-cols-2 gap-2.5">
                <Button variant="ghost" onClick={() => setAbandonOpen(true)} disabled={busy} data-testid="after-save-skip">
                  先不传了
                </Button>
                <Button onClick={() => void leaveAfterSave(true)} disabled={busy} data-testid="after-save-retry">
                  重试上传
                </Button>
              </div>
            ) : (
              <Button block onClick={() => void leaveAfterSave(false)} disabled={busy} data-testid="after-save-done">
                完成
              </Button>
            )}
          </>
        ) : (
          !readOnly && (
            <Button type="submit" block disabled={busy || parsing} data-testid="save-entry">
              {save.isPending ? '保存中…' : busy ? '上传中…' : parsing ? '正在识别发票…' : pendingSave ? '先存为待补' : `保存 · 共 ${totalText}`}
            </Button>
          )
        )}
        {existing && !readOnly && (
          <Button variant="danger" block size="sm" className="mt-3" onClick={() => setDelOpen(true)} data-testid="delete-entry">
            删除这笔
          </Button>
        )}
      </form>
      {existing && <DeleteEntryDialog entry={existing} open={delOpen} onOpenChange={setDelOpen} onDeleted={() => leave(destination(initial))} />}
      <Dialog open={askAuto} onOpenChange={setAskAuto}>
        <DialogContent>
          <DialogTitle>切回自动计算？</DialogTitle>
          <DialogDescription data-testid="auto-calc-text">{BACK_TO_AUTO}</DialogDescription>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost" size="sm">
                取消
              </Button>
            </DialogClose>
            <Button
              size="sm"
              onClick={() => {
                setAskAuto(false)
                set({ auto: true })
              }}
              data-testid="auto-calc-confirm"
            >
              切回自动
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={abandonOpen} onOpenChange={setAbandonOpen}>
        <DialogContent>
          <DialogTitle>没传上的 {failedItems.length} 张不要了？</DialogTitle>
          <DialogDescription data-testid="abandon-text">
            {failedWithMoney > 0
              ? `这几张会从这一笔里去掉，金额也不算了（其中 ${failedWithMoney} 张是发票或带金额的凭证）。还要报的话点「取消」再重试上传。`
              : '这几张会从这一笔里去掉。'}
            {manualNote}
          </DialogDescription>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost" size="sm">
                取消
              </Button>
            </DialogClose>
            <Button variant="destructive" size="sm" onClick={() => void leaveAfterSave(false)} data-testid="abandon-confirm">
              不要了
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={blocker.state === 'blocked'} onOpenChange={(o) => !o && stay()}>
        <DialogContent>
          <DialogTitle>这一笔还没保存</DialogTitle>
          <DialogDescription>{!settled ? '填的内容、选的附件或改过的金额还没保存，离开就没了。' : ''}</DialogDescription>
          <DialogFooter>
            <Button variant="ghost" size="sm" onClick={() => blocker.proceed?.()} data-testid="leave-anyway">
              不保存，离开
            </Button>
            <Button size="sm" onClick={stay}>
              留下
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </OfficeLabelProvider>
  )
}

/** 手填金额的记账（「自动计算」关着、旧记账、过路费）：四个框照旧能填 */
function ManualAmounts({
  pencil = true,
  draft,
  parsed,
  errors,
  set,
}: {
  draft: Draft
  parsed: Record<AmountField, ReturnType<typeof parseAmount>>
  errors: Errors
  set: (p: Partial<Draft>) => void
  /** 名字旁边带改名的铅笔（过路费不带） */
  pencil?: boolean
}) {
  const labels = useAmountLabels()
  return (
    <>
      <Label>金额（花了哪项填哪项，其余留空）</Label>
      <div className="grid grid-cols-2 gap-2.5">
        {AMOUNT_FIELDS.map((f) => {
          const filled = parsed[f].ok && (parsed[f] as { cents: number }).cents > 0
          return (
            // 不用 <label> 包：里面有改名的铅笔按钮，<label> 会把它当成被标注的那个（金额框自己有 aria-label）
            <div
              key={f}
              className={cn(
                'block h-[76px] rounded-[10px] border border-border bg-card px-3 py-2.5 focus-within:border-primary focus-within:ring-[3px] focus-within:ring-primary/20',
                filled && 'border-primary bg-[#f2faf7]',
                errors[f] && 'border-destructive',
              )}
            >
              <span className="flex items-center text-sm font-semibold text-muted-foreground">
                {labels[f]}
                {f === 'amt_office' && pencil && <OfficePencil />}
              </span>
              <input
                inputMode="decimal"
                autoComplete="off"
                aria-label={labels[f]}
                aria-invalid={!!errors[f]}
                placeholder="0.00"
                value={draft.amounts[f]}
                onChange={(ev) => set({ amounts: { ...draft.amounts, [f]: ev.target.value } })}
                className="mt-0.5 w-full bg-transparent text-[22px] font-bold tabular-nums outline-none placeholder:font-medium placeholder:text-[#d1d5db]"
              />
            </div>
          )
        })}
      </div>
      {AMOUNT_FIELDS.map((f) => {
        const p = parsed[f]
        const msg = errors[f] ?? (p.ok ? undefined : `${labels[f]}${p.error}`)
        return msg ? <FieldError key={f} message={msg} /> : null
      })}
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


const MISMATCH_LABEL = { invoice_no: '发票号码', amount: '金额', date: '日期' } as const
const WARN = 'rounded-lg bg-[#fef3c7] px-3 py-2 font-semibold text-[#78350f]'

/** 一张电子发票的识别提示（写在这张附件那一行里）：识别出的、没填的原因、对不上的、重复的（都不拦保存） */
function InvoiceNotes({ p }: { p?: Parsed }): ReactNode {
  const short = useCategoryShort()
  const office = useOfficeLabelCtx().label
  if (!p) return null
  if (p.error)
    return (
      <p role="alert" className={WARN} data-testid="invoice-failed">
        {p.error}
      </p>
    )
  const r = p.r!
  return (
    <div className="space-y-1 text-[13.5px] leading-snug" data-testid="invoice-notes">
      {r.amount && (
        <p className="text-primary-dark" data-testid="invoice-filled">
          识别出：{short[r.category ?? FALLBACK_CATEGORY]} ¥{r.amount}
          {r.date ? ` · ${monthDay(r.date)}` : ''}
          {!r.category && (
            <>
              （类别没认出，先放{office}，可以改）
              <OfficePencil />
            </>
          )}
        </p>
      )}
      {r.multi && (
        <p role="alert" className={WARN} data-testid="invoice-multi">
          这个 PDF 里有多张票，请拆开再传
        </p>
      )}
      {reasonText(r) && (
        <p role="alert" className={WARN} data-testid="invoice-reason">
          {reasonText(r)}
        </p>
      )}
      {/* 手续费票（rail_fee）上面已经说了按手续费填，不再说「几处金额对不上」 */}
      {r.mismatch.includes('amount') && r.reason !== 'rail_fee' && (
        <p role="alert" className="rounded-lg border-2 border-[#dc2626] bg-[#fef2f2] px-2.5 py-1.5 font-bold text-[#991b1b]" data-testid="invoice-amount-mismatch">
          ⚠ 发票上几处金额（大写、小写、二维码）对不上，{r.amount ? '请对着发票仔细核对金额' : '没自动填金额，请对着发票填写'}
        </p>
      )}
      {r.mismatch.some((m) => m !== 'amount') && (
        <p role="alert" className={WARN} data-testid="invoice-mismatch">
          发票二维码和票面的{r.mismatch.filter((m) => m !== 'amount').map((m) => MISMATCH_LABEL[m]).join('、')}对不上，请核对
        </p>
      )}
      {r.duplicate && (
        <p role="alert" className={WARN} data-testid="invoice-duplicate">
          这张发票已经传过（{monthDay(r.duplicate.date)}那笔）
          <Link to={`/entries/${r.duplicate.entry_id}`} className="ml-1.5 text-primary underline">
            去看看 ›
          </Link>
        </p>
      )}
    </div>
  )
}

function DeleteEntryDialog({ entry, open, onOpenChange, onDeleted }: { entry: EntryDetail; open: boolean; onOpenChange: (o: boolean) => void; onDeleted: () => void }) {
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
                  onDeleted()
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
