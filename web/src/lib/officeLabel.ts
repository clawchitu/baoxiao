/**
 * 「办公费」那一列按结算月的名字（PR-O 存，PR-Q 前置）：页面里的类别叫法。
 * OfficeLabelProvider（components/ledger/OfficeLabel.tsx）给出这一块按哪个月、叫什么；没有 Provider 就是「办公费」。
 */
import { createContext, useContext } from 'react'
import { AMOUNT_LABELS, CATEGORY_SHORT, type AmountField } from '@/api/ledger'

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

export function categoryShort(label: string): Record<AmountField, string> {
  return { ...CATEGORY_SHORT, amt_office: officeShort(label) }
}

export function useCategoryShort(): Record<AmountField, string> {
  return categoryShort(useContext(OfficeLabelContext).label)
}
