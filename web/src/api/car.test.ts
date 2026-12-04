import { describe, expect, it } from 'vitest'
import { sameCarTrip, type CarTrip, type CarTripInput } from './car'
import { uploadPath } from './ledger'

const car: CarTrip = {
  id: 'c1',
  trip_id: null,
  trip: null,
  start_date: '2026-11-24',
  end_date: '2026-11-25',
  month: '2026-11',
  origin: '无锡',
  destination: '上海',
  round_trip: true,
  km: '279',
  km_source: 'manual',
  amap_oneway_km: null,
  amap_km: null,
  work_content: '拜访客户',
  remark: '',
  rate: '1.5',
  amount: '418.50',
  toll: { entry_id: 'e1', amount: '35.00', mode: 'local', client: '上海', date: '2026-11-25', invoice_count: 0, other_count: 0 },
  nav_count: 0,
  created_at: '',
  updated_at: '',
}
const input: CarTripInput = {
  trip_id: null,
  start_date: '2026-11-24',
  end_date: '2026-11-25',
  origin: ' 无锡 ',
  destination: '上海',
  round_trip: true,
  km: '279',
  amap_oneway_km: null,
  work_content: '拜访客户',
  remark: '',
  toll_amount: '35.00',
  toll_client: null,
}

describe('sameCarTrip：重试时 POST 返回的旧车补和现在要存的是否一样', () => {
  it('一样（去首尾空格、过路费按分比、客户默认终点）', () => {
    expect(sameCarTrip(car, input)).toBe(true)
    expect(sameCarTrip(car, { ...input, toll_amount: '35' })).toBe(true)
  })
  it('改了公里、往返、过路费、过路费客户都算不一样（要再 PUT 一次）', () => {
    expect(sameCarTrip(car, { ...input, km: '280' })).toBe(false)
    expect(sameCarTrip(car, { ...input, round_trip: false })).toBe(false)
    expect(sameCarTrip(car, { ...input, toll_amount: '' })).toBe(false)
    expect(sameCarTrip(car, { ...input, toll_client: '别的客户' })).toBe(false)
    expect(sameCarTrip({ ...car, toll: null }, { ...input, toll_amount: '' })).toBe(true)
  })
})

describe('uploadPath', () => {
  it('记账的附件带 kind，车补的导航截图不带', () => {
    expect(uploadPath('entry', 'e1', { id: 'a1', kind: 'invoice', name: '发票.jpg' })).toBe(
      `/api/entries/e1/attachments?id=a1&kind=invoice&name=${encodeURIComponent('发票.jpg')}`,
    )
    expect(uploadPath('entry', 'e1', { id: 'a1', kind: 'invoice', name: 'a.pdf', category: 'amt_transport', amount: '780.00', amountSource: 'parsed' })).toBe(
      '/api/entries/e1/attachments?id=a1&kind=invoice&name=a.pdf&category=amt_transport&amount=780.00&amount_source=parsed',
    )
    expect(uploadPath('car_trip', 'c1', { id: 'a2', kind: 'invoice', name: 'nav.png' })).toBe('/api/car-trips/c1/attachments?id=a2&name=nav.png')
  })
})
