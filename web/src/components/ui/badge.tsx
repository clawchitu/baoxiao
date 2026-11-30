import * as React from 'react'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

/* 标签（设计稿 .pill）：13px 粗体、6px 圆角 */
const badgeVariants = cva('inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-0.5 text-[13px] font-semibold', {
  variants: {
    variant: {
      default: 'bg-accent text-primary-dark',
      gray: 'bg-[#f1f2f4] text-[#4b5563]',
      warn: 'bg-[#fef3c7] text-[#b45309]',
      danger: 'bg-[#fee2e2] text-[#b91c1c]',
    },
  },
  defaultVariants: { variant: 'default' },
})

function Badge({ className, variant, ...props }: React.ComponentProps<'span'> & VariantProps<typeof badgeVariants>) {
  return <span data-slot="badge" className={cn(badgeVariants({ variant }), className)} {...props} />
}

export { Badge }
