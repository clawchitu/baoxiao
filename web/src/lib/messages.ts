import { isApiError } from '@/api/client'
import { formatClock } from '@/lib/format'

/** 登录失败的提示：锁定时显示解锁时间 */
export function loginErrorText(e: unknown): string {
  if (isApiError(e) && e.code === 'locked' && typeof e.data.locked_until === 'string') {
    return `已锁定，${formatClock(e.data.locked_until)} 后再试`
  }
  return isApiError(e) ? e.message : '登录失败，请稍后再试'
}
