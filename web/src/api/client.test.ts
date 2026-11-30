import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError, loginUrl, NETWORK_MESSAGE, safeNext, SERVER_MESSAGE, setUnauthorizedHandler } from './client'
import { shouldRetry } from './queryClient'
import { tokenFromHash } from '@/lib/linkToken'

function json(status: number, body: unknown) {
  return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

describe('api 客户端', () => {
  const fetchMock = vi.fn()
  const onUnauthorized = vi.fn()
  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock)
    setUnauthorizedHandler(onUnauthorized)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    fetchMock.mockReset()
    onUnauthorized.mockReset()
  })

  it('GET：同源 /api、带 Cookie、不带防跨站头', async () => {
    fetchMock.mockResolvedValue(json(200, { ok: 1 }))
    await expect(api('/me')).resolves.toEqual({ ok: 1 })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/me')
    expect(init.method).toBe('GET')
    expect(init.credentials).toBe('same-origin')
    expect(init.headers['X-Requested-With']).toBeUndefined()
  })

  it('写操作一律带 X-Requested-With: baoxiao 和 JSON 体', async () => {
    for (const method of ['POST', 'PUT', 'DELETE'] as const) {
      fetchMock.mockResolvedValueOnce(json(200, {}))
      await api('/x', { method, body: { a: 1 } })
      const init = fetchMock.mock.calls.at(-1)![1]
      expect(init.headers['X-Requested-With']).toBe('baoxiao')
      expect(init.headers['Content-Type']).toBe('application/json')
      expect(init.body).toBe('{"a":1}')
      expect(init.credentials).toBe('same-origin')
    }
  })

  it('204 返回 undefined', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    await expect(api('/auth/logout', { method: 'POST' })).resolves.toBeUndefined()
  })

  it('服务端错误原样带出 error、message、fields 和其他字段', async () => {
    fetchMock.mockResolvedValue(json(429, { error: 'locked', message: '已锁定，10:15 后再试', locked_until: '2026-11-30T10:15:00+08:00' }))
    const e = (await api('/auth/login', { method: 'POST', body: {}, authRedirect: false }).catch((x) => x)) as ApiError
    expect(e).toBeInstanceOf(ApiError)
    expect(e.status).toBe(429)
    expect(e.code).toBe('locked')
    expect(e.message).toBe('已锁定，10:15 后再试')
    expect(e.data.locked_until).toBe('2026-11-30T10:15:00+08:00')
    fetchMock.mockResolvedValue(json(422, { error: 'invalid', message: '请输入 11 位手机号', fields: ['phone'] }))
    expect(((await api('/x').catch((x) => x)) as ApiError).fields).toEqual(['phone'])
  })

  it('断网、非 JSON 的 5xx 给中文兜底', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    const net = await api('/me').catch((x) => x)
    expect(net).toMatchObject({ status: 0, code: 'network', message: NETWORK_MESSAGE })
    fetchMock.mockResolvedValue(new Response('<html>502 Bad Gateway</html>', { status: 502 }))
    expect(await api('/me').catch((x) => x)).toMatchObject({ status: 502, code: 'server', message: SERVER_MESSAGE })
  })

  it('401 时调跳登录页的处理；authRedirect: false 时不调', async () => {
    fetchMock.mockResolvedValue(json(401, { error: 'unauthorized', message: '请先登录' }))
    await expect(api('/me')).rejects.toMatchObject({ status: 401 })
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    await expect(api('/auth/login', { method: 'POST', authRedirect: false })).rejects.toMatchObject({ status: 401 })
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    // 403 / 404 不跳
    fetchMock.mockResolvedValue(json(403, { error: 'forbidden', message: 'x' }))
    await expect(api('/admin/users')).rejects.toMatchObject({ status: 403 })
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
  })
})

describe('登录后回到原地址', () => {
  it('loginUrl 记住原地址', () => {
    expect(loginUrl('/me')).toBe('/login?next=%2Fme')
    expect(loginUrl('/settle?month=2026-11')).toBe('/login?next=%2Fsettle%3Fmonth%3D2026-11')
    expect(loginUrl('/')).toBe('/login')
  })
  it('safeNext 只接受站内路径', () => {
    expect(safeNext('/me')).toBe('/me')
    for (const bad of [null, '', 'https://evil.example', '//evil.example', '/\\evil.example', 'javascript:alert(1)', '/login', '/set-password', '/\tevil.example', '/a\nb', '/a b', '/a\\b', '/\x00']) {
      expect(safeNext(bad)).toBe('/')
    }
  })
})

describe('重试', () => {
  it('4xx 不重试，断网和 5xx 重试一次', () => {
    expect(shouldRetry(0, new ApiError(404, 'not_found', ''))).toBe(false)
    expect(shouldRetry(0, new ApiError(401, 'unauthorized', ''))).toBe(false)
    expect(shouldRetry(0, new ApiError(0, 'network', ''))).toBe(true)
    expect(shouldRetry(0, new ApiError(502, 'server', ''))).toBe(true)
    expect(shouldRetry(1, new ApiError(502, 'server', ''))).toBe(false)
  })
})

describe('设置密码链接的令牌', () => {
  it('从 # 后面取，只认令牌字符', () => {
    expect(tokenFromHash('#abcDEF-_123')).toBe('abcDEF-_123')
    expect(tokenFromHash('')).toBe('')
    expect(tokenFromHash('#a/b')).toBe('')
    expect(tokenFromHash('#' + 'a'.repeat(129))).toBe('')
  })
})
