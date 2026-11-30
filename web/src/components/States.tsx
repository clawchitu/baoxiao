/** 统一的加载中、出错、建设中 */
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { errorMessage } from '@/api/client'

export function Loading({ label = '加载中…' }: { label?: string }) {
  return (
    <div role="status" className="flex min-h-[40dvh] items-center justify-center gap-3 text-muted-foreground">
      <span className="size-5 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      {label}
    </div>
  )
}

export function ErrorCard({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <Card className="my-6 text-center">
      <p className="text-base">{errorMessage(error)}</p>
      {onRetry && (
        <Button variant="ghost" size="sm" className="mt-3" onClick={onRetry}>
          重试
        </Button>
      )}
    </Card>
  )
}

export function UnderConstruction({ what }: { what: string }) {
  return (
    <Card className="mt-2 text-center">
      <p className="text-lg font-semibold">{what}正在建设中</p>
      <CardHint className="mt-1.5">后面的版本会陆续加上。</CardHint>
    </Card>
  )
}
