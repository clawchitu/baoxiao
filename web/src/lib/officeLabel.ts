/**
 * 「办公费」那一列按结算月的名字（PR-O 存，PR-Q 前置）：页面里的类别叫法。
 * OfficeLabelProvider（components/ledger/OfficeLabel.tsx）给出这一块按哪个月、叫什么；没有 Provider 就是「办公费」。
 */
import { createContext, useContext } from 'react'
import { AMOUNT_LABELS, CATEGORY_SHORT, type AmountField } from '@/api/ledger'
import { monthOf } from '@/lib/dates'

export const OFFICE_DEFAULT = '办公费'

/** disabled：这一块正在保存、上传等，里面的铅笔都不能点 */
export const OfficeLabelContext = createContext<{ month: string | null; label: string; disabled?: boolean }>({ month: null, label: OFFICE_DEFAULT })

export function useOfficeLabelCtx() {
  return useContext(OfficeLabelContext)
}

/** 四类的全称（下拉、金额框的标签） */
export function amountLabels(label: string): Record<AmountField, string> {
  return { ...AMOUNT_LABELS, amt_office: label }
}

export function useAmountLabels(): Record<AmountField, string> {
  return amountLabels(useContext(OfficeLabelContext).label)
}

/** 窄地方用的两个字的叫法：没改名还是「办公」，改了名就照写 */
export function officeShort(label: string): string {
  return label === OFFICE_DEFAULT ? CATEGORY_SHORT.amt_office : label
}

/** 金额是不是 0（接口给的字符串："0.00"、"0"） */
const isZero = (v: string) => /^0+(\.0+)?$/.test(v)

/** 算进合计的「办公费」类金额分布在哪几个结算月（按先后）。待补的不算进合计，这里也不看 */
export function officeMonths(entries: { date: string; pending: boolean; amt_office: string }[]): string[] {
  return [...new Set(entries.filter((e) => !e.pending && !isZero(e.amt_office)).map((e) => monthOf(e.date)))].sort()
}

/**
 * 跨几个月的合计（行程汇总卡、年度统计）里「办公费」那一类叫什么（PR-V）。
 * 和导出一致：钱记在哪个月，就用那个月的名字。各月一样就一个；不一样就按月份先后去重，用「、」连起来。
 */
export function officeLabelOver(months: { month: string; label: string }[]): string {
  const names = [...new Set([...months].sort((a, b) => a.month.localeCompare(b.month)).map((m) => m.label))]
  return names.length ? names.join('、') : OFFICE_DEFAULT
}

/** 年度统计：各月的接口数据 → 有金额的月份和名字 */
export function officeMonthLabels(months: { month: string; office: string; office_label: string }[]): { month: string; label: string }[] {
  return months.filter((m) => !isZero(m.office)).map((m) => ({ month: m.month, label: m.office_label }))
}

export function categoryShort(label: string): Record<AmountField, string> {
  return { ...CATEGORY_SHORT, amt_office: officeShort(label) }
}

export function useCategoryShort(): Record<AmountField, string> {
  return categoryShort(useContext(OfficeLabelContext).label)
}
