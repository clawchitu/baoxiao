import { describe, expect, it, vi } from 'vitest'
import { ensureKind } from './uploadQueue'

describe('ensureKind：上传后核对附件类型', () => {
  it('服务端存的是发票、用户最后选的是凭证：补一次 PATCH', async () => {
    const patch = vi.fn(async () => undefined)
    await ensureKind({ id: 'a1', kind: 'invoice' }, 'other', patch)
    expect(patch).toHaveBeenCalledWith('a1', 'other')
  })
  it('一样就不发请求', async () => {
    const patch = vi.fn(async () => undefined)
    await ensureKind({ id: 'a1', kind: 'other' }, 'other', patch)
    expect(patch).not.toHaveBeenCalled()
  })
})
