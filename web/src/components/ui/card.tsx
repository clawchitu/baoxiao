import * as React from 'react'
import { cn } from '@/lib/utils'

/* 卡片（设计稿 .card）：白底、1px 边、12px 圆角、16px 内边距、轻阴影 */
function Card({ className, ...props }: React.ComponentProps<'div'>) {
  return <div data-slot="card" className={cn('rounded-xl border border-border bg-card p-4 shadow-xs', className)} {...props} />
}

function CardTitle({ className, ...props }: React.ComponentProps<'h3'>) {
  return <h3 data-slot="card-title" className={cn('mb-2.5 text-[17px] font-bold', className)} {...props} />
}

function CardHint({ className, ...props }: React.ComponentProps<'p'>) {
  return <p data-slot="card-hint" className={cn('text-[13.5px] leading-relaxed text-muted-foreground', className)} {...props} />
}

export { Card, CardHint, CardTitle }
