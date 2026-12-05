/*
 * 月底结算（设计稿 08 手机、11 电脑；plan.md PR10、L3、L6-5、L6-12、L6-13、D8、Q3）。
 * - 网址带月份 /settle/2026-11，左右切换月份。
 * - 预览全部来自 /api/settle/{月}/preview（服务端用 PR3 的 build_rows 算），前端不算钱。
 *   手机 7 列（地区和日期合一格），电脑 10 列，和导出的「科希家报销单」一一对应。
 * - 本月备注默认带出这个月上一版存档的备注（D8）。
 * - 生成和下载分两步（L3）：点「生成报销包」→ 服务端出包存档 → 跳结果页再下载 / 分享 / 复制链接。
 *   生成期间按钮「正在生成…」并禁用、备注框锁住；存档 id 由这里生成，响应丢了再点不会多出一版。
 * - 「办公费」那一列可以按月改名（PR-O，黄总把它当杂项列）：生成卡片里一个输入框，失焦或回车保存，
 *   预览的列头和导出的表头跟着变。
 * - 有待补（没填金额）的记账：生成按钮上方黄色提示逐条列出、点进去补；点生成先弹确认框，确认后才带
 *   include_pending_ack 发（服务端不带就 409，不会悄悄漏掉）。
 */
import { useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom'
import { errorMessage, isApiError } from '@/api/client'
import { newId, pendingReasonText } from '@/api/ledger'
import { useOfficeLabel, usePreview, useGenerate, type PendingEntry, type Preview, type SettleRow } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { MonthPicker } from '@/components/ledger/Bits'
import { WechatBar } from '@/components/settle/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHint, CardTitle } from '@/components/ui/card'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { FieldError, Input, Label } from '@/components/ui/input'
import { isMonth, monthLabel, monthOf, shortDate, todayShanghai } from '@/lib/dates'
import { currentEnv } from '@/lib/env'
import { formatDateTime } from '@/lib/format'
import { formatCell, formatMoney } from '@/lib/money'
import { cn } from '@/lib/utils'

const REMARK_MAX = 100
const OFFICE_DEFAULT = '办公费'
const OFFICE_LABEL_MAX = 8

export function SettleRedirect() {
  return <Navigate to={`/settle/${monthOf(todayShanghai())}`} replace />
}

export function SettlePage() {
  const { month } = useParams()
  if (!isMonth(month)) return <SettleRedirect />
  // 换月份时整页重来（备注、生成用的 id 都重新取）
  return <SettleMonth key={month} month={month} />
}

function SettleMonth({ month }: { month: string }) {
  const nav = useNavigate()
  const env = currentEnv()
  const q = usePreview(month)
  const p = q.data?.month === month ? q.data : undefined
  return (
    <>
      <PageHeader
        title={`${monthLabel(month)}结算`}
        right={
          <div className="flex">
            <Link to={`/stats/${month.slice(0, 4)}`} className="flex h-11 items-center gap-1 px-1.5 text-[15px] font-semibold text-primary" data-testid="stats-entry">
              <Icon name="chart" size={18} />
              统计
            </Link>
            <Link to="/settle/history" className="flex h-11 items-center gap-1 px-1 text-[15px] font-semibold text-primary">
              <Icon name="arch" size={18} />
              历史月份
            </Link>
          </div>
        }
      />
      <WechatBar env={env} />
      <MonthPicker month={month} onChange={(m) => nav(`/settle/${m}`)} className="mt-3 lg:max-w-[360px]" />
      {q.isError ? (
        <ErrorCard error={q.error} onRetry={() => q.refetch()} />
      ) : !p ? (
        <Loading />
      ) : (
        <Body p={p} />
      )}
    </>
  )
}

/**
 * 手机：预览表 → 补贴算式 → 车补 → 合计 → 备注和生成（设计稿 08，一列，用 order 排）。
 * 电脑：上面一排三张卡（合计、补贴明细、备注和生成），下面是和 Excel 一一对应的 10 列宽表，再往下是车补（设计稿 11）。
 */
const AREAS = "lg:grid lg:grid-cols-3 lg:items-start lg:gap-4 lg:[grid-template-areas:'ovf_ovf_ovf'_'total_sub_gen'_'table_table_table'_'car_car_car']"

function Body({ p }: { p: Preview }) {
  const t = p.totals
  const empty = p.problems.some((x) => x.code === 'empty')
  return (
    <div className={cn('flex flex-col', AREAS)}>
      {p.overflow && (
        <div role="note" data-testid="overflow" className="order-1 mb-3 rounded-xl border border-[#fde68a] bg-[#fffbeb] px-3.5 py-3 text-[15px] text-[#92400e] lg:mb-0 lg:[grid-area:ovf]">
          {p.overflow}。拆出来的每张单据张数各算各的，所有发票都在报销包里。
        </div>
      )}
      {p.rows.length > 0 ? (
        <>
          <Card className="order-2 mb-3 px-2.5 lg:hidden" data-testid="preview-mobile">
            <div className="flex items-center justify-between px-1 pb-1.5">
              <CardTitle className="mb-0">报销单预览</CardTitle>
              <span className="text-sm text-muted-foreground">
                {t.row_count} / 21 行{t.sheet_count > 1 ? ` · ${t.sheet_count} 张` : ''}
              </span>
            </div>
            <MobileTable p={p} />
          </Card>
          <div className="hidden min-w-0 lg:block lg:[grid-area:table]">
            <WideTable p={p} />
            <p className="mt-2.5 text-[13.5px] text-muted-foreground">这张表的列和顺序跟导出的「科希家报销单」完全一样。</p>
          </div>
        </>
      ) : (
        !empty && <Card className="order-2 mb-3 text-[15px] text-muted-foreground lg:mb-0 lg:[grid-area:table]">这个月没有主报销单的内容，只出车补单。</Card>
      )}
      {empty && <Card className="order-2 mb-3 text-center text-[15px] text-muted-foreground lg:mb-0 lg:[grid-area:table]">该月没有消费记录。</Card>}
      {p.subsidies.length > 0 && (
        <Card className="order-3 mb-3 lg:mb-0 lg:[grid-area:sub]">
          <Subsidies p={p} />
        </Card>
      )}
      {p.car && (
        <div className="order-4 min-w-0 lg:[grid-area:car]">
          <CarCard p={p} />
        </div>
      )}
      {p.rows.length > 0 && (
        <Card className="order-5 mb-3 lg:mb-0 lg:[grid-area:total]">
          <div className="text-sm text-muted-foreground">主报销单合计</div>
          <div className="text-[30px] font-bold tabular-nums" data-testid="settle-total">
            {formatMoney(t.total)}
          </div>
          <div className="text-[14px] text-muted-foreground">{t.total_upper}</div>
          <div className="mt-3 space-y-1 text-[15px] leading-relaxed">
            <div>
              费用 <b className="tabular-nums">{formatMoney(t.expense, { symbol: false })}</b> ＋ 补贴{' '}
              <b className="tabular-nums">{formatMoney(t.subsidy, { symbol: false })}</b>
            </div>
            <div data-testid="invoice-count">
              单据张数 <b>{t.invoice_count} 张</b>（只数发票{t.sheet_count > 1 ? `；${p.sheets.map((s) => `第 ${s.index} 张 ${s.invoice_count} 张`).join('，')}` : ''}）
            </div>
            <div className="text-muted-foreground">
              其他凭证 {t.other_count} 份{p.car ? ` · 导航截图 ${t.nav_count} 张` : ''}，一起打包但不计数
            </div>
          </div>
        </Card>
      )}
      <div className="order-6 lg:[grid-area:gen]">
        <GenerateCard p={p} />
      </div>
    </div>
  )
}

function Subsidies({ p }: { p: Preview }) {
  return (
    <>
      <CardTitle>补贴怎么算的</CardTitle>
      <ul className="space-y-1.5 text-[15px] leading-relaxed" data-testid="subsidy-lines">
        {p.subsidies.map((s) => (
          <li key={s.trip_id}>
            {s.region} {shortDate(s.start_date)}→{shortDate(s.end_date)}　{s.nights} 晚 × {Number(s.per_night)} ={' '}
            <b className="tabular-nums">{formatMoney(s.amount, { symbol: false })}</b>
            {s.cross_month && (
              <Badge variant="warn" className="ml-1.5">
                跨月·计入本月
              </Badge>
            )}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[15px]">
        补贴合计 <b className="tabular-nums">{formatMoney(p.totals.subsidy)}</b>
      </p>
      <CardHint className="mt-1">每晚 80 元；跨月行程算在返回的月份。</CardHint>
    </>
  )
}

function rowLabel(r: SettleRow): string | null {
  return r.kind === 'subsidy_only' ? '只含补贴' : null
}

function MobileTable({ p }: { p: Preview }) {
  const t = p.totals
  const cell = 'px-[3px] py-2 text-right tabular-nums whitespace-nowrap'
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-[12.5px]">
        <thead>
          <tr className="border-b border-border text-[12px] text-muted-foreground">
            <th className="px-[3px] py-1.5 text-left font-semibold">地区 / 日期</th>
            <th className="px-[3px] text-right font-semibold">交通</th>
            <th className="px-[3px] text-right font-semibold">住宿</th>
            <th className="px-[3px] text-right font-semibold">招待</th>
            <th className="px-[3px] text-right font-semibold" data-testid="office-head-mobile">
              {officeShort(p.office_label)}
            </th>
            <th className="px-[3px] text-right font-semibold">补助</th>
            <th className="px-[3px] text-right font-semibold">小计</th>
          </tr>
        </thead>
        <tbody>
          {p.rows.map((r, i) => (
            <tr key={i} className={cn('border-b border-[#f0f1f3]', i === 21 && 'border-t-2 border-t-[#fbbf24]')} data-testid="preview-row">
              <td className="max-w-[92px] px-[3px] py-2 text-left">
                <span className="block truncate font-semibold">{r.region}</span>
                <small className="block text-[12px] text-muted-foreground">
                  {r.date_text}
                  {rowLabel(r) ? ` · ${rowLabel(r)}` : ''}
                </small>
              </td>
              <td className={cell}>{short(r.transport)}</td>
              <td className={cell}>{short(r.lodging)}</td>
              <td className={cell}>{short(r.entertain)}</td>
              <td className={cell}>{short(r.office)}</td>
              <td className={cell}>{short(r.subsidy)}</td>
              <td className={cn(cell, 'font-bold')}>{short(r.subtotal)}</td>
            </tr>
          ))}
          <tr className="bg-muted font-bold">
            <td className="px-[3px] py-2 text-left">合计</td>
            <td className={cell}>{short(t.transport)}</td>
            <td className={cell}>{short(t.lodging)}</td>
            <td className={cell}>{short(t.entertain)}</td>
            <td className={cell}>{short(t.office)}</td>
            <td className={cell}>{short(t.subsidy)}</td>
            <td className={cell}>{short(t.total)}</td>
          </tr>
        </tbody>
      </table>
    </div>
  )
}

/** 手机窄表的列头都是两个字：没改名还是「办公」，改了名就照写 */
function officeShort(label: string): string {
  return label === OFFICE_DEFAULT ? '办公' : label
}

/** 手机窄表：0 写「-」，整数不带 .00 */
function short(v: string): string {
  const s = formatCell(v)
  return s.endsWith('.00') ? s.slice(0, -3) : s
}

function WideTable({ p }: { p: Preview }) {
  const t = p.totals
  const th = 'whitespace-nowrap border-b border-border px-2.5 py-[11px] font-semibold'
  const td = 'whitespace-nowrap border-b border-[#f0f1f3] px-2.5 py-3 text-right tabular-nums'
  return (
    <div className="overflow-x-auto rounded-xl border border-border">
      <table className="w-full border-collapse bg-card text-[15px]" data-testid="preview-wide">
        <thead>
          <tr className="bg-muted text-[13.5px] text-muted-foreground">
            <th className={cn(th, 'text-left')}>#</th>
            <th className={cn(th, 'text-left')}>地区</th>
            <th className={cn(th, 'text-left')}>日期</th>
            <th className={cn(th, 'text-left')}>摘要</th>
            <th className={cn(th, 'text-right')}>小计</th>
            <th className={cn(th, 'text-right')}>交通费</th>
            <th className={cn(th, 'text-right')}>住宿费</th>
            <th className={cn(th, 'text-right')}>招待费</th>
            <th className={cn(th, 'text-right')} data-testid="office-head-wide">
              {p.office_label}
            </th>
            <th className={cn(th, 'text-right')}>出差补助</th>
          </tr>
        </thead>
        <tbody>
          {p.rows.map((r, i) => (
            <tr key={i} className={cn(i === 21 && 'border-t-2 border-t-[#fbbf24]')}>
              <td className={cn(td, 'text-left text-muted-foreground')}>{i + 1}</td>
              <td className={cn(td, 'text-left')}>{r.region}</td>
              <td className={cn(td, 'text-left')}>{r.date_text}</td>
              <td className={cn(td, 'min-w-[160px] whitespace-normal text-left text-[#4b5563]')}>
                {r.summary}
                {p.subsidies.some((s) => s.trip_id === r.trip_id && s.cross_month) && (
                  <Badge variant="warn" className="ml-1.5">
                    跨月补贴
                  </Badge>
                )}
              </td>
              <td className={cn(td, 'font-bold')}>{formatCell(r.subtotal)}</td>
              <td className={td}>{formatCell(r.transport)}</td>
              <td className={td}>{formatCell(r.lodging)}</td>
              <td className={td}>{formatCell(r.entertain)}</td>
              <td className={td}>{formatCell(r.office)}</td>
              <td className={td}>{formatCell(r.subsidy)}</td>
            </tr>
          ))}
          <tr className="bg-muted font-bold">
            <td className={cn(td, 'text-left')} colSpan={4}>
              合计（报销单共 {t.row_count} 行{t.sheet_count > 1 ? `，拆成 ${t.sheet_count} 张` : ' / 21 行'}）
            </td>
            <td className={td}>{formatCell(t.total)}</td>
            <td className={td}>{formatCell(t.transport)}</td>
            <td className={td}>{formatCell(t.lodging)}</td>
            <td className={td}>{formatCell(t.entertain)}</td>
            <td className={td}>{formatCell(t.office)}</td>
            <td className={td}>{formatCell(t.subsidy)}</td>
          </tr>
        </tbody>
      </table>
    </div>
  )
}

function CarCard({ p }: { p: Preview }) {
  const t = p.totals
  return (
    <Card className="mb-3 lg:mb-0" data-testid="car-preview">
      <div className="flex items-center justify-between gap-2">
        <CardTitle className="mb-0">车补（单独一张车补单）</CardTitle>
        <Badge variant="gray">不进主报销单</Badge>
      </div>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full border-collapse text-[14px]">
          <thead>
            <tr className="border-b border-border text-[12.5px] text-muted-foreground">
              <th className="px-1 py-1.5 text-left font-semibold">时间</th>
              <th className="px-1 text-left font-semibold">地点</th>
              <th className="px-1 text-right font-semibold">公里</th>
              <th className="px-1 text-left font-semibold">工作内容</th>
              <th className="hidden px-1 text-left font-semibold lg:table-cell">其他说明</th>
              <th className="hidden px-1 text-right font-semibold lg:table-cell">导航截图</th>
            </tr>
          </thead>
          <tbody>
            {p.car!.rows.map((r) => (
              <tr key={r.id} className="border-b border-[#f0f1f3]">
                <td className="px-1 py-2 tabular-nums">{r.time}</td>
                <td className="px-1 py-2">
                  {r.place}
                  <small className="text-muted-foreground lg:hidden">（{r.round_trip ? '往返' : '单程'}）</small>
                </td>
                <td className="px-1 py-2 text-right tabular-nums">{r.km}</td>
                <td className="px-1 py-2">{r.work}</td>
                <td className="hidden px-1 py-2 lg:table-cell">{r.note}</td>
                <td className="hidden px-1 py-2 text-right lg:table-cell">{r.nav_count} 张</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-2.5 text-[15px] leading-relaxed" data-testid="car-calc">
        公里总计 <b>{t.km_total}</b> × {t.car_rate} 元/公里 = <b>{formatMoney(t.car_amount)}</b>
        <br />
        <span className="text-muted-foreground">
          大写：{t.car_amount_upper} · 导航截图 {t.nav_count} 张 · 标准取现在的设置
        </span>
      </p>
    </Card>
  )
}

/**
 * 「办公费」那一列这个月的名字（PR-O）：失焦或回车保存；清空 = 回到「办公费」。只改这个月，别的月份不受影响。
 * 状态放在生成卡片里：点「生成报销包」先等名字存好（存不上就不生成，PR #19 Codex 第 1 轮）。
 * 保存期间输入框锁住，后面的编辑不会丢；预览刷新也不会重置正在填的值。
 */
function useOfficeLabelDraft(p: Preview) {
  const [value, setValue] = useState(p.office_label)
  const save = useOfficeLabel(p.month)
  const inflight = useRef<Promise<boolean> | null>(null)
  const put = (v: string): Promise<boolean> => {
    const pr = save
      .mutateAsync(v === OFFICE_DEFAULT ? '' : v)
      .then(
        () => {
          setValue(v)
          return true
        },
        () => false,
      )
      .finally(() => {
        inflight.current = null
      })
    inflight.current = pr
    return pr
  }
  /** 失焦、回车：和最近一次预览返回的名字一样就不存。存好（或不用存）返回 true；存不上返回 false，错误提示留在框下面 */
  const commit = (): Promise<boolean> => {
    if (inflight.current) return inflight.current // 保存期间框是锁着的：值就是正在存的那个
    const v = value.trim() || OFFICE_DEFAULT
    if (v !== p.office_label) return put(v)
    if (save.isError) save.reset() // 改回了预览里的名字：上次没存上的提示不再适用
    return Promise.resolve(true)
  }
  /**
   * 生成前：不管看着变没变，总是先把当前输入存一次（PUT 幂等），存好才生成（PR #19 Codex 第 2 轮）。
   * 本页以为没变时服务端可能已经是别的名字：上次的 PUT 其实提交了、只是响应丢了，或者别的页面改了同一个月。
   */
  const commitForGenerate = async (): Promise<boolean> => {
    if (inflight.current) await inflight.current
    return put(value.trim() || OFFICE_DEFAULT)
  }
  return { value, setValue, save, commit, commitForGenerate }
}

function OfficeLabelField({ draft, disabled }: { draft: ReturnType<typeof useOfficeLabelDraft>; disabled: boolean }) {
  const { value, setValue, save, commit } = draft
  const onBlur = () => void commit()
  // 在生成的表单里：回车只保存名字，不提交生成
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== 'Enter') return
    e.preventDefault()
    void commit()
  }
  return (
    <>
      <Label htmlFor="office-label">「办公费」那一列的名称（只改这个月）</Label>
      <Input
        id="office-label"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onBlur={onBlur}
        onKeyDown={onKeyDown}
        disabled={disabled || save.isPending}
        maxLength={OFFICE_LABEL_MAX + 4}
        placeholder={OFFICE_DEFAULT}
        aria-invalid={save.isError || undefined}
        aria-describedby={save.isError ? 'office-label-error' : undefined}
        data-testid="office-label"
      />
      <FieldError id="office-label-error" message={save.isError ? errorMessage(save.error) : undefined} />
      {!save.isError && <CardHint className="mt-1">比如这个月是快递费，就改成「快递费」；导出的报销单表头跟着变。清空就是「办公费」。</CardHint>}
    </>
  )
}

function GenerateCard({ p }: { p: Preview }) {
  const nav = useNavigate()
  const [remark, setRemark] = useState(p.remark_default)
  // 存档 id 由客户端生成：失败或响应丢了再点，用的还是它（服务端按 id 判重，不会多出一版）
  const [id, setId] = useState(newId)
  const gen = useGenerate(p.month)
  const label = useOfficeLabelDraft(p)
  const busy = gen.isPending
  // 点了生成、在等列名存好：按钮也禁用，连点不会撞上 409 busy（PR #19 Opus 第 2 轮）。
  // 不按失焦那次保存的状态禁用：输入后直接点生成时失焦先到，按钮一禁用这次点击就丢了
  const [waitLabel, setWaitLabel] = useState(false)
  const waiting = useRef(false)
  const tooLong = remark.trim().length > REMARK_MAX
  const pending = p.pending_entries
  const [askPending, setAskPending] = useState(false)
  const run = (ack: boolean) => {
    setAskPending(false)
    gen.mutate(
      { id, remark: remark.trim(), ack },
      {
        onSuccess: (s) => {
          setId(newId())
          nav(`/settlements/${s.id}`)
        },
      },
    )
  }
  const onSubmit = async (ev: FormEvent) => {
    ev.preventDefault()
    if (busy || waiting.current || tooLong || !p.can_generate) return
    // 先把列名存好（失焦刚发出的那次也等），导出的表头才是输入框里的名字；存不上就不生成。
    // 只出车补单时没有这一列（输入框也不显示），不用存
    if (p.outputs.xlsx) {
      waiting.current = true
      setWaitLabel(true)
      const ok = await label.commitForGenerate()
      waiting.current = false
      setWaitLabel(false)
      if (!ok) return
    }
    if (pending.length) setAskPending(true)
    else run(false)
  }
  const headerProblems = p.problems.filter((x) => x.code !== 'empty')
  const outputs = [p.outputs.xlsx ? '报销单.xlsx' : '', p.outputs.docx ? '车补报销单.docx' : ''].filter(Boolean)
  return (
    <Card className="mb-3 lg:mb-0">
      <form onSubmit={onSubmit} noValidate>
        {p.outputs.xlsx && (
          <>
            <Label htmlFor="remark" className="mt-0">
              本月备注（可选，填到报销单「备注」栏）
            </Label>
            <textarea
              id="remark"
              value={remark}
              onChange={(e) => setRemark(e.target.value)}
              disabled={busy}
              rows={2}
              placeholder="例如：贵阳机票上个月已报完"
              aria-invalid={tooLong || undefined}
              className="w-full rounded-lg border border-input bg-card px-3.5 py-2.5 text-[16px] outline-none focus-visible:border-primary focus-visible:ring-[3px] focus-visible:ring-primary/20 disabled:opacity-60 aria-invalid:border-destructive"
            />
            {tooLong && (
              <p role="alert" className="mt-1 text-sm text-destructive">
                本月备注最多 {REMARK_MAX} 个字（现在 {remark.trim().length} 个）
              </p>
            )}
            <OfficeLabelField draft={label} disabled={busy} />
          </>
        )}
        <CardHint className="mt-1.5">
          表头：员工姓名 {p.header.name || '（没填）'} · 部门 {p.header.dept || '（没填）'}
          {p.car ? ` · 职务 ${p.header.title || '（没填）'} · 电话 ${p.header.phone_display || '（没填）'}` : ''}（在
          <Link to="/me" className="font-semibold text-primary">
            「我的」
          </Link>
          里改）
        </CardHint>
        {headerProblems.length > 0 && (
          <div role="alert" data-testid="problems" className="mt-3 rounded-lg border border-[#fde68a] bg-[#fffbeb] px-3 py-2.5 text-[15px] text-[#92400e]">
            {headerProblems.map((x) => (
              <p key={x.code}>{x.message}</p>
            ))}
            <Link to="/me" className="mt-1 inline-block font-semibold text-primary">
              去「我的」填 ›
            </Link>
          </div>
        )}
        {p.latest && (
          <p className="mt-3 text-[14.5px] leading-relaxed text-muted-foreground" data-testid="latest-archive">
            本月已存档第 {p.latest.version} 版（{formatDateTime(p.latest.created_at)}）
            {p.latest.changed ? <b className="text-[#b45309]">，之后数据有改动</b> : '，和现在的数据一致'}。
            <Link to={`/settlements/${p.latest.id}`} className="font-semibold text-primary">
              下载这一版
            </Link>
            。再生成会多出第 {p.latest.version + 1} 版，旧版保留。
          </p>
        )}
        {p.latest && p.car && (
          <p className="mt-1 text-[14.5px] font-semibold" data-testid="rate-hint">
            将按现在的 {p.totals.car_rate} 元/公里计算车补。
          </p>
        )}
        {gen.isError && (
          <p role="alert" className="mt-3 text-[15px] text-destructive">
            {isApiError(gen.error, 409) && gen.error.code === 'busy' ? '这个月正在生成，请稍等几秒再到「历史月份」里看' : errorMessage(gen.error)}
          </p>
        )}
        {pending.length > 0 && <PendingNote pending={pending} />}
        <Button type="submit" block className="mt-4" disabled={busy || waitLabel || tooLong || !p.can_generate} data-testid="generate">
          <Icon name="box" size={20} />
          {busy ? '正在生成…' : p.latest ? '生成新一版报销包' : '生成报销包'}
        </Button>
        <CardHint className="mt-2">
          {p.can_generate
            ? `报销包_${p.month}.zip：${outputs.join('、')}${p.totals.invoice_count + p.totals.other_count ? '、发票/、其他凭证/' : ''}${p.totals.nav_count ? '、导航截图/' : ''}。生成后自动存进「历史月份」，下一步再下载或分享。`
            : '有内容、表头填好之后才能生成。'}
        </CardHint>
      </form>
      <Dialog open={askPending} onOpenChange={setAskPending}>
        <DialogContent>
          <DialogTitle>还有 {pending.length} 笔待补，确定先不算它们？</DialogTitle>
          <DialogDescription>没填金额的不会算进这次报销单，它们的发票也不打包。补上金额后可以再生成新一版。</DialogDescription>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost">先去补</Button>
            </DialogClose>
            <Button onClick={() => run(true)} data-testid="pending-confirm">
              先不算，生成
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  )
}

/** 待补的记账：黄色提示 + 逐条列出，点进去补金额 */
function PendingNote({ pending }: { pending: PendingEntry[] }) {
  return (
    <div role="alert" data-testid="pending-note" className="mt-3 rounded-lg border border-[#fde68a] bg-[#fef3c7] px-3 py-2.5 text-[15px] text-[#78350f]">
      <b className="block">还有 {pending.length} 笔没填金额（待补），不会算进这次报销单，发票也不打包</b>
      <ul className="mt-1.5">
        {pending.map((x) => (
          <li key={x.id}>
            <Link to={`/entries/${x.id}`} className="flex items-center justify-between gap-2 border-t border-[#fde68a] py-2 first:border-t-0">
              <span className="min-w-0 truncate">
                {shortDate(x.date)} {x.client ?? x.region ?? ''}
                {x.attachment_count ? ` · 附件 ${x.attachment_count} 张` : ''}
                {x.reason && x.reason !== 'no_amount' ? ` · ${pendingReasonText(x.reason)}` : ''}
              </span>
              <b className="flex-none text-primary">去补 ›</b>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  )
}
