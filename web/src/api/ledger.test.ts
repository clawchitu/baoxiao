import { describe, expect, it } from 'vitest'
import { sameAsInput, type Entry, type EntryInput } from './ledger'

const entry: Entry = {
  id: 'e1',
  mode: 'trip',
  trip_id: 't1',
  trip: null,
  client: null,
  date: '2026-11-30',
  amt_transport: '128.50',
  amt_lodging: '0.00',
  amt_entertain: '0.00',
  amt_office: '0.00',
  total: '128.50',
  description: '售后',
  car_trip_id: null,
  invoice_count: 0,
  other_count: 0,
  created_at: '',
  updated_at: '',
}
const input: EntryInput = {
  mode: 'trip',
  trip_id: 't1',
  client: null,
  date: '2026-11-30',
  amt_transport: '128.50',
  amt_lodging: '',
  amt_entertain: '',
  amt_office: '',
  description: ' 售后 ',
}

describe('sameAsInput：重试时 POST 返回的旧记录和现在要存的是否一样', () => {
  it('空框等于 0、摘要去首尾空格后一样', () => {
    expect(sameAsInput(entry, input)).toBe(true)
  })
  it('改了金额、日期、模式都算不一样（要再 PUT 一次）', () => {
    expect(sameAsInput(entry, { ...input, amt_transport: '128.60' })).toBe(false)
    expect(sameAsInput(entry, { ...input, date: '2026-11-29' })).toBe(false)
    expect(sameAsInput(entry, { ...input, mode: 'local', trip_id: null, client: '客户' })).toBe(false)
  })
})
