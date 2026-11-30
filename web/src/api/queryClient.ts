import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { ApiError, errorMessage } from './client'

declare module '@tanstack/react-query' {
  interface Register {
    /** inline: 这个请求的错误由页面自己在表单里显示，不弹全局提示 */
    mutationMeta: { inline?: boolean }
    queryMeta: { inline?: boolean }
  }
}

/** 4xx 不重试；断网和 5xx 重试一次 */
export function shouldRetry(count: number, err: unknown): boolean {
  if (err instanceof ApiError && err.status >= 400 && err.status < 500) return false
  return count < 1
}

export function createQueryClient() {
  return new QueryClient({
    queryCache: new QueryCache({
      onError: (err, query) => {
        if (query.meta?.inline) return
        // 401 已经跳登录页了，不再提示
        if (err instanceof ApiError && err.status === 401) return
        toast.error(errorMessage(err), { id: 'query-error' })
      },
    }),
    mutationCache: new MutationCache({
      onError: (err, _v, _c, mutation) => {
        if (mutation.meta?.inline) return
        if (err instanceof ApiError && err.status === 401) return
        toast.error(errorMessage(err))
      },
    }),
    defaultOptions: {
      queries: { retry: shouldRetry, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  })
}
