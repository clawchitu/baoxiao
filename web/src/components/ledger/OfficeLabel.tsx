/**
 * 「办公费」那一列按结算月的名字（PR-O 存，PR-Q 前置：黄总 12/5「就在办公费上加个角标，让我随便改」）。
 * - OfficeLabelProvider：一块页面按哪个结算月显示（记一笔页按这一笔的日期，账本、账目明细按看的月份）；
 *   里面的 useAmountLabels / useCategoryShort 拿到换过名字的类别叫法。没有 Provider 就是「办公费」。
 * - OfficePencil：名字旁边的小铅笔，点开一个小框改名，存走 PUT /api/settle/{月}/office-label，各处一起变。
 */
import { createContext, useContext, useState, type FormEvent } from 'react'
import { errorMessage } from '@/api/client'
import { AMOUNT_LABELS, CATEGORY_SHORT, type AmountField } from '@/api/ledger'
import { useOfficeLabel, useOfficeLabelOf } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { FieldError, Input } from '@/components/ui/input'
import { monthLabel } from '@/lib/dates'

export const OFFICE_DEFAULT = '办公费'
const OFFICE_LABEL_MAX = 8

const Ctx = createContext<{ month: string | null; label: string }>({ month: null, label: OFFICE_DEFAULT })

export function OfficeLabelProvider({ month, children }: { month: string | null; children: React.ReactNode }) {
  const label = useOfficeLabelOf(month)
  return <Ctx.Provider value={{ month, label }}>{children}</Ctx.Provider>
}

export function useOfficeLabelCtx() {
  return useContext(Ctx)
}

/** 四类的全称（下拉、金额框的标签） */
export function useAmountLabels(): Record<AmountField, string> {
  const { label } = useContext(Ctx)
  return { ...AMOUNT_LABELS, amt_office: label }
}

/** 窄地方用的两个字的叫法：没改名还是「办公」，改了名就照写 */
export function officeShort(label: string): string {
  return label === OFFICE_DEFAULT ? CATEGORY_SHORT.amt_office : label
}

export function useCategoryShort(): Record<AmountField, string> {
  const { label } = useContext(Ctx)
  return { ...CATEGORY_SHORT, amt_office: officeShort(label) }
}

/** 名字旁边的小铅笔：点开改这个月的名字。month 不给就用 Provider 的 */
export function OfficePencil({ month: given, label: shown, disabled }: { month?: string; label?: string; disabled?: boolean }) {
  const ctx = useContext(Ctx)
  const month = given ?? ctx.month
  const label = shown ?? ctx.label
  const [open, setOpen] = useState(false)
  if (!month) return null
  return (
    <>
      <button
        type="button"
        disabled={disabled}
        onClick={(ev) => {
          ev.preventDefault()
          ev.stopPropagation()
          setOpen(true)
        }}
        aria-label={`改「${label}」这一列的名字`}
        className="ml-1 inline-flex size-6 flex-none items-center justify-center rounded-md align-middle text-primary hover:bg-primary/10 disabled:opacity-50"
        data-testid="office-pencil"
      >
        <Icon name="pen" size={15} />
      </button>
      {open && <RenameDialog month={month} label={label} onClose={() => setOpen(false)} />}
    </>
  )
}

function RenameDialog({ month, label, onClose }: { month: string; label: string; onClose: () => void }) {
  const [value, setValue] = useState(label)
  const save = useOfficeLabel(month)
  const onSubmit = (ev: FormEvent) => {
    ev.preventDefault()
    // 对话框在页面的表单外面（portal），但 React 的提交事件会冒到外面的表单：拦住，别把整笔也提交了
    ev.stopPropagation()
    const v = value.trim()
    save.mutate(v === OFFICE_DEFAULT ? '' : v, { onSuccess: onClose })
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent>
        <form onSubmit={onSubmit} noValidate>
          <DialogTitle>「{label}」这一列改个名字</DialogTitle>
          <DialogDescription>只改{monthLabel(month)}：记一笔、结算预览和导出的报销单表头一起变。清空就是「办公费」。</DialogDescription>
          <Input
            autoFocus
            className="mt-3"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            maxLength={OFFICE_LABEL_MAX + 4}
            placeholder={OFFICE_DEFAULT}
            disabled={save.isPending}
            aria-label="这一列的名字"
            aria-invalid={save.isError || undefined}
            data-testid="office-label-input"
          />
          <FieldError id="office-label-error" message={save.isError ? errorMessage(save.error) : undefined} />
          <DialogFooter className="mt-4">
            <DialogClose asChild>
              <Button type="button" variant="ghost" size="sm">
                取消
              </Button>
            </DialogClose>
            <Button type="submit" size="sm" disabled={save.isPending} data-testid="office-label-save">
              {save.isPending ? '保存中…' : '保存'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
