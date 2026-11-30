import * as React from 'react'
import { Switch as SwitchPrimitive } from 'radix-ui'
import { cn } from '@/lib/utils'

/* 开关（设计稿 .toggle）：52×32，开时强调色 */
function Switch({ className, ...props }: React.ComponentProps<typeof SwitchPrimitive.Root>) {
  return (
    <SwitchPrimitive.Root
      data-slot="switch"
      className={cn(
        'relative inline-flex h-8 w-[52px] flex-none items-center rounded-full bg-[#d4d4d8] outline-none transition-colors focus-visible:ring-[3px] focus-visible:ring-primary/30 data-[state=checked]:bg-primary',
        className,
      )}
      {...props}
    >
      <SwitchPrimitive.Thumb className="block size-[26px] translate-x-[3px] rounded-full bg-white shadow transition-transform data-[state=checked]:translate-x-[23px]" />
    </SwitchPrimitive.Root>
  )
}

export { Switch }
