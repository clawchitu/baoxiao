/** 结算页面共用的小块：微信黄条、「重新生成（新一版）」确认框、存档状态标签。 */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { errorMessage } from '@/api/client'
import { newId } from '@/api/ledger'
import { useGenerate, usePreview } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { attemptFor, freshAttempt } from '@/lib/attempt'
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
 * 有没有车补、标准多少都按现在的数据（打开确认框时取这个月的预览），不看旧存档有没有车补单：
 * 存档之后才补记车补的月份也要提示（PR #8 Opus 建议 4）。预览没取到之前「生成新一版」不能点。
 * 生成期间按钮变「正在生成…」并禁用，对话框不能关。
 */
export function RegenerateButton({
  month,
  remark,
  nextVersion,
  className,
  label = '重新生成',
}: {
  month: string
  remark: string
  nextVersion: number
  className?: string
  label?: string
}) {
  const [open, setOpen] = useState(false)
  const [attempt, setAttempt] = useState(() => freshAttempt(newId))
  const gen = useGenerate(month)
  const preview = usePreview(month, { enabled: open })
  // 打开时总会重新取一次（缓存里可能是补记车补之前的）；取完之前不能点。取不到（网络）也让生成，只是没法提示标准
  const checking = preview.isFetching
  const car = !checking && preview.data?.month === month ? preview.data.car : null
  const nav = useNavigate()
  const run = () => {
    const a = attemptFor(attempt, remark, newId)
    setAttempt(a)
    gen.mutate(
      { id: a.id, remark },
      {
        onSuccess: (s) => {
          setAttempt(freshAttempt(newId))
          nav(`/settlements/${s.id}`)
        },
      },
    )
  }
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
          {car && preview.data && (
            <b className="mt-1.5 block text-foreground" data-testid="regen-rate">
              车补将按现在的 {preview.data.totals.car_rate} 元/公里计算。
            </b>
          )}
          {checking && <span className="mt-1.5 block">正在核对车补…</span>}
        </DialogDescription>
        {gen.isError && (
          <p role="alert" className="mt-3 text-[15px] text-destructive">
            {errorMessage(gen.error)}
          </p>
        )}
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost" disabled={gen.isPending}>
              取消
            </Button>
          </DialogClose>
          <Button disabled={gen.isPending || checking} onClick={run} data-testid="regen-confirm">
            <Icon name="box" size={18} />
            {gen.isPending ? '正在生成…' : '生成新一版'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
