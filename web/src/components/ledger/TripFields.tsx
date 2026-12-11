/*
 * 行程表单（设计稿 03）：地点（带以前去过的地点联想）、出发日、返回日（默认等于出发日）、选填的摘要（PR-U），下方只读补贴卡。
 * 补贴、过夜、归属月由服务端按规则算（/api/rules/subsidy），前端不算钱；没有「当天往返 / 要过夜」开关（plan.md 0.1）。
 */
import { useState } from 'react'
import { useSubsidyPreview, useSuggest } from '@/api/ledger'
import { Chip } from '@/components/ledger/Bits'
import { Card } from '@/components/ui/card'
import { FieldError, Input, Label } from '@/components/ui/input'
import { isDate, monthShort } from '@/lib/dates'
import type { TripDraft } from '@/lib/trip'
import { formatMoney } from '@/lib/money'

export function TripFields({
  draft,
  onChange,
  errors,
  idPrefix = 'trip',
}: {
  draft: TripDraft
  onChange: (d: TripDraft) => void
  errors: Partial<Record<keyof TripDraft, string>>
  idPrefix?: string
}) {
  const [focused, setFocused] = useState(false)
  const suggest = useSuggest('regions', draft.region.trim())
  const chips = (suggest.data?.items ?? []).filter((x) => x !== draft.region.trim()).slice(0, 6)
  const set = (patch: Partial<TripDraft>) => onChange({ ...draft, ...patch })
  return (
    <>
      <Label htmlFor={`${idPrefix}-region`} className="mt-0">
        出差地点
      </Label>
      <Input
        id={`${idPrefix}-region`}
        value={draft.region}
        maxLength={60}
        autoComplete="off"
        placeholder="比如：南京江宁"
        aria-invalid={!!errors.region}
        onFocus={() => setFocused(true)}
        onChange={(ev) => set({ region: ev.target.value })}
      />
      <FieldError message={errors.region} />
      {(focused || !draft.region) && chips.length > 0 && (
        <>
          <div className="mt-2 flex flex-wrap gap-2">
            {chips.map((c) => (
              <Chip key={c} onClick={() => set({ region: c })}>
                {c}
              </Chip>
            ))}
          </div>
          <p className="mt-2 text-[13.5px] text-muted-foreground">点一下可用以前去过的地点</p>
        </>
      )}
      <div className="grid grid-cols-2 gap-2.5">
        <div>
          <Label htmlFor={`${idPrefix}-start`}>出发日期</Label>
          <Input
            id={`${idPrefix}-start`}
            type="date"
            className="text-base"
            value={draft.start_date}
            aria-invalid={!!errors.start_date}
            onChange={(ev) => {
              const start = ev.target.value
              // 返回日默认等于出发日：原来就等于出发日（没单独改过）、没填或早于新的出发日时，跟着出发日走
              const follow = !draft.end_date || draft.end_date === draft.start_date || draft.end_date < start
              const end = follow ? start : draft.end_date
              set({ start_date: start, end_date: end })
            }}
          />
          <FieldError message={errors.start_date} />
        </div>
        <div>
          <Label htmlFor={`${idPrefix}-end`}>返回日期</Label>
          <Input
            id={`${idPrefix}-end`}
            type="date"
            className="text-base"
            value={draft.end_date}
            min={draft.start_date || undefined}
            aria-invalid={!!errors.end_date}
            onChange={(ev) => set({ end_date: ev.target.value })}
          />
          <FieldError message={errors.end_date} />
        </div>
      </div>
      <Label htmlFor={`${idPrefix}-summary`}>
        摘要<span className="ml-1 font-normal text-muted-foreground">（选填）</span>
      </Label>
      <Input
        id={`${idPrefix}-summary`}
        value={draft.summary}
        maxLength={100}
        autoComplete="off"
        placeholder="比如：设备安装调试"
        aria-invalid={!!errors.summary}
        onChange={(ev) => set({ summary: ev.target.value })}
      />
      <FieldError message={errors.summary} />
      <p className="mt-1.5 text-[13.5px] text-muted-foreground">填了会写在报销单这个行程第一行的摘要格，不填就空着</p>
    </>
  )
}

/** 只读补贴卡：「过夜 N 晚 × 80 元 = X 元，补贴计入 M 月（返回的那个月）」 */
export function SubsidyCard({ start, end }: { start: string; end: string }) {
  const endV = end || start
  const ok = isDate(start) && isDate(endV) && endV >= start
  const q = useSubsidyPreview(start, endV, ok)
  const s = ok ? q.data : undefined
  return (
    <Card className="mt-3 border-[#cfe9e1] bg-[#f2faf7]" data-testid="subsidy-card">
      <div className="flex items-center justify-between">
        <span className="text-base font-bold">出差补贴</span>
        <span className="text-[28px] font-bold tabular-nums text-primary-dark" data-testid="subsidy-amount">
          {s ? formatMoney(s.subsidy) : '—'}
        </span>
      </div>
      <div className="mt-2 rounded-xl bg-card px-3 py-2.5 text-sm leading-[1.9]">
        {s ? (
          <>
            过夜 <b className="tabular-nums">{s.nights} 晚</b> × 80 元 = <b className="tabular-nums">{formatMoney(s.subsidy, { symbol: false })} 元</b>
            <br />
            补贴计入 <b>{monthShort(s.subsidy_month)}</b>（返回的那个月）
            {s.cross_month && <span className="mt-1 block text-[#b45309]">跨月行程：补贴记在 {monthShort(s.subsidy_month)}，出发那个月这一行不带补贴。</span>}
            {s.nights === 0 && <span className="block text-muted-foreground">当天往返没有补贴。</span>}
          </>
        ) : (
          <span className="text-muted-foreground">选好出发和返回日期后显示</span>
        )}
      </div>
    </Card>
  )
}
