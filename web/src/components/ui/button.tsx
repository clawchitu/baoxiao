import * as React from 'react'
import { Slot } from 'radix-ui'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

/*
 * 按钮（设计稿 .btn）：手机 56px 高、18px 粗体、10px 圆角；电脑（≥1024）44px、16px。
 * sm 对应 .btn.sm：44px、8px 圆角（电脑 40px）。点按区都 ≥ 44px。
 */
const buttonVariants = cva(
  'inline-flex select-none items-center justify-center gap-2 whitespace-nowrap font-semibold transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/30 disabled:pointer-events-none disabled:opacity-50 [&_svg]:shrink-0',
  {
    variants: {
      variant: {
        default: 'bg-primary text-primary-foreground hover:bg-primary-dark',
        ghost: 'border border-border bg-card text-foreground shadow-xs hover:bg-muted',
        soft: 'bg-accent text-primary-dark hover:bg-accent/80',
        danger: 'border-[1.5px] border-[#fed7aa] bg-card text-danger hover:bg-[#fff7ed]',
        destructive: 'bg-destructive text-white hover:bg-destructive/90',
        link: 'h-auto px-0 font-medium text-primary underline-offset-4 hover:underline',
      },
      size: {
        default: 'h-14 rounded-[10px] px-5 text-lg lg:h-11 lg:rounded-lg lg:text-base',
        sm: 'h-11 rounded-lg px-4 text-base lg:h-10 lg:text-[15px]',
        icon: 'size-11 rounded-lg',
        none: '',
      },
      block: { true: 'w-full' },
    },
    defaultVariants: { variant: 'default', size: 'default' },
  },
)

type ButtonProps = React.ComponentProps<'button'> & VariantProps<typeof buttonVariants> & { asChild?: boolean }

function Button({ className, variant, size, block, asChild = false, type, ...props }: ButtonProps) {
  const Comp = asChild ? Slot.Root : 'button'
  return (
    <Comp
      data-slot="button"
      type={asChild ? undefined : (type ?? 'button')}
      className={cn(buttonVariants({ variant, size: variant === 'link' ? 'none' : size, block }), className)}
      {...props}
    />
  )
}

export { Button }
