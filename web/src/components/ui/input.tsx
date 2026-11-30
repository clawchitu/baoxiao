import * as React from 'react'
import { cn } from '@/lib/utils'

/* 输入框（设计稿 .in）：手机 54px 高、18px 字；电脑 44px、15px。聚焦时强调色边框加 3px 外圈。 */
function Input({ className, type, ...props }: React.ComponentProps<'input'>) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        'h-[54px] w-full min-w-0 rounded-lg border border-input bg-card px-3.5 text-lg text-foreground shadow-xs outline-none transition-[border-color,box-shadow] placeholder:text-[#a1a1aa]',
        'focus-visible:border-primary focus-visible:ring-[3px] focus-visible:ring-primary/20',
        'aria-invalid:border-destructive aria-invalid:ring-destructive/15 disabled:opacity-60',
        'lg:h-11 lg:text-[15px]',
        className,
      )}
      {...props}
    />
  )
}

function Label({ className, ...props }: React.ComponentProps<'label'>) {
  return <label data-slot="label" className={cn('mb-2 mt-3.5 block text-[15px] font-semibold text-[#374151]', className)} {...props} />
}

/** 表单项下面的错误提示 */
function FieldError({ message, id }: { message?: string; id?: string }) {
  if (!message) return null
  return (
    <p id={id} role="alert" className="mt-1.5 text-sm text-destructive">
      {message}
    </p>
  )
}

export { FieldError, Input, Label }
