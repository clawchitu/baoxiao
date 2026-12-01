/** 结算页面共用的小块：微信黄条、「重新生成（新一版）」确认框、存档状态标签。 */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { errorMessage, isApiError } from '@/api/client'
import { newId } from '@/api/ledger'
import { useGenerate } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { monthLabel } from '@/lib/dates'
import type { Env } from '@/lib/env'
import { cn } from '@/lib/utils'

/** 微信里打开时顶部的黄条（design.md 第 10 节） */
export function WechatBar({ env }: { env: Env }) {
  if (!env.wechat) return null
  return (
    <div role="note" data-testid="wechat-bar" className="mt-3 rounded-xl border border-[#fde68a] bg-[#fffbeb] px-3.5 py-3 text-[14.5px] leading-relaxed text-[#92400e]">
      <b className="block text-[15.5px]">你在微信里打开，不能直接下载文件</b>
      点右上角「···」→「在浏览器打开」；或用下面的「复制下载链接」，也可以单独打开报销单.xlsx / 车补单.docx。
    </div>
  )
}

export function ArchiveTag({ changed }: { changed: boolean | null }) {
  return changed ? (
    <small className="block text-[13px] font-semibold text-[#b45309]" data-testid="tag-changed">
      有改动
    </small>
  ) : (
    <small className="block text-[13px] text-muted-foreground">已存档</small>
  )
}

/**
 * 「重新生成（新一版）」：先确认（L6-13：有车补时提示按现在的标准算），再生成，成功后去结果页。
 * 生成期间按钮变「正在生成…」并禁用，对话框不能关。这个月有待补的记账时服务端返回 409 pending_entries，
 * 对话框里问「还有 N 笔待补，确定先不算它们？」，确认后带 ack 再发（和结算页同一个确认）。
 */
export function RegenerateButton({
  month,
  remark,
  hasCar,
  rate,
  nextVersion,
  className,
  label = '重新生成',
}: {
  month: string
  remark: string
  hasCar: boolean
  rate: string
  nextVersion: number
  className?: string
  label?: string
}) {
  const [open, setOpen] = useState(false)
  const [id, setId] = useState(newId)
  const gen = useGenerate(month)
  const nav = useNavigate()
  const pendingErr = isApiError(gen.error, 409) && gen.error.code === 'pending_entries' ? gen.error : null
  const pendingCount = Array.isArray(pendingErr?.data.pending_entries) ? pendingErr.data.pending_entries.length : 0
  const run = (ack = false) =>
    gen.mutate(
      { id, remark, ack },
      {
        onSuccess: (s) => {
          setId(newId())
          nav(`/settlements/${s.id}`)
        },
      },
    )
  return (
    <Dialog open={open} onOpenChange={(v) => !gen.isPending && setOpen(v)}>
      <DialogTrigger asChild>
        <Button size="sm" className={cn('flex-1', className)}>
          {label}
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogTitle>重新生成 {monthLabel(month)}？</DialogTitle>
        <DialogDescription>
          按现在的数据再出一份（第 {nextVersion} 版），旧版本都保留，随时能下载。
          {hasCar && (
            <b className="mt-1.5 block text-foreground" data-testid="regen-rate">
              车补将按现在的 {rate} 元/公里计算。
            </b>
          )}
        </DialogDescription>
        {pendingErr ? (
          <p role="alert" className="mt-3 rounded-lg bg-[#fef3c7] px-3 py-2 text-[15px] font-semibold text-[#78350f]" data-testid="regen-pending">
            还有 {pendingCount} 笔待补，确定先不算它们？没填金额的不会算进报销单，发票也不打包。
          </p>
        ) : (
          gen.isError && (
            <p role="alert" className="mt-3 text-[15px] text-destructive">
              {errorMessage(gen.error)}
            </p>
          )
        )}
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost" disabled={gen.isPending}>
              取消
            </Button>
          </DialogClose>
          <Button disabled={gen.isPending} onClick={() => run(!!pendingErr)} data-testid="regen-confirm">
            <Icon name="box" size={18} />
            {gen.isPending ? '正在生成…' : pendingErr ? '先不算，生成' : '生成新一版'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
