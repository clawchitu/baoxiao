import { describe, expect, it } from 'vitest'
import { defaultKind, isInvoiceDoc, isOfd } from './defaultKind'

describe('defaultKind 附件默认类型', () => {
  it('PDF、OFD 算发票', () => {
    expect(defaultKind({ name: '电子发票.pdf', type: 'application/pdf' })).toBe('invoice')
    expect(defaultKind({ name: '全电发票.OFD', type: '' })).toBe('invoice')
    expect(defaultKind({ name: 'x', type: 'application/ofd' })).toBe('invoice')
    expect(defaultKind({ name: '截图.PDF', type: '' })).toBe('invoice')
  })
  it('图片一律算其他凭证（相机照片、截图都一样）', () => {
    for (const [name, type] of [
      ['IMG_0001.JPG', 'image/jpeg'],
      ['Screenshot_1.png', 'image/png'],
      ['IMG_0002.HEIC', 'image/heic'],
      ['a.webp', 'image/webp'],
      ['', ''],
    ])
      expect(defaultKind({ name, type }), name).toBe('other')
  })
  it('isInvoiceDoc 认已上传附件的 mime', () => {
    expect(isInvoiceDoc({ mime: 'application/ofd', orig_name: 'x' })).toBe(true)
    expect(isInvoiceDoc({ mime: 'image/png', orig_name: 'a.png' })).toBe(false)
  })
})

describe('isOfd 预览时认 OFD', () => {
  it('类型 application/ofd 或扩展名 .ofd 都认，PDF 不认', () => {
    expect(isOfd({ orig_name: '附件', mime: 'application/ofd' })).toBe(true)
    expect(isOfd({ name: '全电.OFD', type: '' })).toBe(true)
    expect(isOfd({ name: '电子发票.pdf', type: 'application/pdf' })).toBe(false)
  })
})
