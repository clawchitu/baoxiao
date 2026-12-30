import { describe, expect, it } from 'vitest'
import type { CarTrip } from '@/api/car'
import type { Entry } from '@/api/ledger'
import { mergeRecent } from './recent'

const e = (id: string, created_at: string) => ({ id, created_at }) as Entry
const c = (id: string, created_at: string) => ({ id, created_at }) as CarTrip
const ids = (xs: ReturnType<typeof mergeRecent>) => xs.map((x) => (x.kind === 'car' ? x.car.id : x.entry.id))

describe('mergeRecent 首页最近记的', () => {
  it('记账和车补按建立时间混排，新的在前，最多 5 条', () => {
    const entries = [e('e1', '2026-12-29T09:00:00+00:00'), e('e2', '2026-12-27T09:00:00+00:00'), e('e3', '2026-12-25T09:00:00+00:00')]
    const cars = [c('c1', '2026-12-28T09:00:00.123456+00:00'), c('c2', '2026-12-26T09:00:00+00:00'), c('c3', '2026-12-24T09:00:00+00:00')]
    expect(ids(mergeRecent(entries, cars))).toEqual(['e1', 'c1', 'e2', 'c2', 'e3'])
  })
  it('同一毫秒里按微秒排', () => {
    expect(ids(mergeRecent([e('e1', '2026-12-29T09:00:00.123100+00:00')], [c('c1', '2026-12-29T09:00:00.123900+00:00')], 1))).toEqual(['c1'])
  })
  it('只有一种、都没有', () => {
    expect(ids(mergeRecent([], [c('c1', '2026-12-28T09:00:00+00:00')]))).toEqual(['c1'])
    expect(mergeRecent([], [])).toEqual([])
  })
})
