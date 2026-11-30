/*
 * 接口客户端：同源 /api、Cookie 会话（credentials: same-origin，前端不存任何令牌）。
 * - 写操作（非 GET/HEAD）一律带 X-Requested-With: baoxiao（服务端防跨站，没有就 403）。
 * - 错误统一成 ApiError：服务端的 {error, message, fields} 原样带出；断网、非 JSON 的 5xx 给中文兜底提示。
 * - 401（会话没了、过期、账号被停用）时调 onUnauthorized：跳 /login 并记住原地址（登录后回来）。
 *   登录、设置密码链接这些本来就不需要会话的请求传 authRedirect: false。
 */

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly fields: string[]
  readonly data: Record<string, unknown>

  constructor(status: number, code: string, message: string, data: Record<string, unknown> = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.fields = Array.isArray(data.fields) ? (data.fields as string[]) : []
    this.data = data
  }
}

export const NETWORK_MESSAGE = '网络不通，请检查网络后再试'
export const SERVER_MESSAGE = '服务器出错了，请稍后再试'

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  /** 401 时是否跳登录页。默认 true */
  authRedirect?: boolean
  signal?: AbortSignal
}

type UnauthorizedHandler = () => void

let unauthorizedHandler: UnauthorizedHandler = () => {
  if (typeof window === 'undefined') return
  const { pathname, search } = window.location
  if (pathname === '/login') return
  window.location.assign(loginUrl(pathname + search))
}

/** App 启动时换成用 router 跳转的版本；测试里换成假的 */
export function setUnauthorizedHandler(fn: UnauthorizedHandler) {
  unauthorizedHandler = fn
}

/** /login?next=<原地址>；首页不带 next */
export function loginUrl(from: string): string {
  const next = safeNext(from)
  return next === '/' ? '/login' : `/login?next=${encodeURIComponent(next)}`
}

/**
 * 只接受站内路径（/ 开头、不是 // 开头），其余一律回首页，防止登录后被带到别的网站。
 * 含控制字符、空白或反斜杠的也一律回首页（浏览器解析 URL 时会吞掉制表符、换行，把 \ 当 /）。
 */
export function safeNext(raw: string | null | undefined): string {
  // eslint-disable-next-line no-control-regex
  if (!raw || !raw.startsWith('/') || raw.startsWith('//') || /[\x00-\x20\x7f\\]/.test(raw)) return '/'
  if (raw.startsWith('/login') || raw.startsWith('/set-password')) return '/'
  return raw
}

export async function api<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
  const method = opts.method ?? 'GET'
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method !== 'GET') headers['X-Requested-With'] = 'baoxiao'
  let body: string | undefined
  if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(opts.body)
  }
  let res: Response
  try {
    res = await fetch(`/api${path}`, { method, headers, body, credentials: 'same-origin', signal: opts.signal })
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw new ApiError(0, 'network', NETWORK_MESSAGE)
  }
  if (res.status === 204) return undefined as T
  let data: unknown = undefined
  const text = await res.text().catch(() => '')
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = undefined
    }
  }
  if (res.ok) return data as T
  const obj = data && typeof data === 'object' ? (data as Record<string, unknown>) : {}
  const code = typeof obj.error === 'string' ? obj.error : res.status >= 500 ? 'server' : 'http'
  const message = typeof obj.message === 'string' && obj.message ? obj.message : res.status >= 500 ? SERVER_MESSAGE : `请求失败（${res.status}）`
  const err = new ApiError(res.status, code, message, obj)
  if (res.status === 401 && opts.authRedirect !== false) unauthorizedHandler()
  throw err
}

export function isApiError(e: unknown, status?: number): e is ApiError {
  return e instanceof ApiError && (status === undefined || e.status === status)
}

/** 给 toast / 行内提示用的一句话 */
export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) return e.message
  return SERVER_MESSAGE
}
