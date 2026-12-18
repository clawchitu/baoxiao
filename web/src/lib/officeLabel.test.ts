import { describe, expect, it } from 'vitest'
import { OFFICE_DEFAULT, amountLabels, categoryShort, officeLabelOver, officeMonthLabels, officeMonths } from './officeLabel'

const e = (date: string, amt_office: string, pending = false) => ({ date, amt_office, pending })

describe('「办公费」改过的名字', () => {
  it('全称和短的叫法都跟着改', () => {
    expect(amountLabels('展会开销').amt_office).toBe('展会开销')
    expect(categoryShort('展会开销').amt_office).toBe('展会开销')
    expect(categoryShort(OFFICE_DEFAULT).amt_office).toBe('办公')
  })

  it('看金额记在哪几个月：0 的、待补的（不算进合计）不看，按先后、去重', () => {
    expect(officeMonths([e('2026-12-31', '5.00'), e('2026-11-30', '1.00'), e('2026-12-01', '2.00')])).toEqual(['2026-11', '2026-12'])
    expect(officeMonths([e('2026-11-30', '0.00'), e('2026-12-01', '2.00'), e('2027-01-01', '9.00', true)])).toEqual(['2026-12'])
    expect(officeMonths([])).toEqual([])
  })

  it('跨几个月：名字一样只写一个，不一样按月份先后用「、」连起来', () => {
    expect(officeLabelOver([{ month: '2026-12', label: '展会开销' }])).toBe('展会开销')
    expect(officeLabelOver([{ month: '2026-11', label: '展会开销' }, { month: '2026-12', label: '展会开销' }])).toBe('展会开销')
    expect(officeLabelOver([{ month: '2027-01', label: '快递费' }, { month: '2026-12', label: '展会开销' }])).toBe('展会开销、快递费')
    expect(officeLabelOver([])).toBe(OFFICE_DEFAULT)
  })

  it('年度统计只看有金额的月份', () => {
    const m = (month: string, office: string, office_label: string) => ({ month, office, office_label })
    expect(officeMonthLabels([m('2026-10', '0.00', '杂费'), m('2026-11', '3.00', '办公费'), m('2026-12', '1911.88', '展会开销')])).toEqual([
      { month: '2026-11', label: '办公费' },
      { month: '2026-12', label: '展会开销' },
    ])
  })
})

/*
 * 防止再写死（黄总 12/18 报：行程汇总卡还写「办公」）。页面代码里不许直接写「办公…」，也不许绕过这里直接拿固定叫法；
 * 要显示这一类的名字，用 categoryShort(useOfficeLabelOf(月份)) / amountLabels(…) / officeLabelOver。
 * useAmountLabels / useCategoryShort 只能在 OfficeLabelProvider 里面用（外面会静默退回「办公费」），所以只许下面列的文件引用。
 */
describe('页面里没有写死的「办公」', () => {
  const files = import.meta.glob<string>(['../**/*.ts', '../**/*.tsx', '!../**/*.test.ts'], { query: '?raw', import: 'default', eager: true })
  // 默认叫法只在这两处定义
  const DEFINED = ['../api/ledger.ts', './officeLabel.ts']
  // 说的就是原来那一列本身（改名的入口和说明），不是拿它当类别名显示
  const ALLOWED = ['「办公费」那一列：', '清空就是「办公费」。']
  const IN_PROVIDER = ['../pages/EntryPage.tsx', '../components/ledger/Attachments.tsx']
  // 只认行首、空白、{ 后面的注释开头：accept="image/*" 里的 /* 不是注释
  const strip = (s: string) => s.replace(/(^|[\s{(,])\/\*[\s\S]*?\*\//gm, '$1').replace(/(^|\s)\/\/.*$/gm, '$1')

  it('扫得到源码', () => {
    expect(Object.keys(files)).toEqual(expect.arrayContaining(['../pages/TripDetailPage.tsx', '../pages/StatsPage.tsx', ...DEFINED, ...IN_PROVIDER]))
    // 去注释没有把 image/* 后面的代码一起删掉
    const att = strip(files['../components/ledger/Attachments.tsx'])
    expect(att).toContain('nav-thumbs')
    expect(att.match(/image\/\*/g)?.length).toBe(files['../components/ledger/Attachments.tsx'].match(/image\/\*/g)?.length)
    expect(strip("a /* 办公 */ b\n  // 办公\n{/* 办公 */}")).not.toContain('办公')
  })

  it.each(Object.keys(files).filter((f) => !DEFINED.includes(f)))('%s', (f) => {
    const code = ALLOWED.reduce((s, a) => s.replaceAll(a, ''), strip(files[f]))
    expect(code.split('\n').filter((l) => l.includes('办公'))).toEqual([])
    expect(code).not.toMatch(/\b(AMOUNT_LABELS|CATEGORY_SHORT)\b/)
    if (!IN_PROVIDER.includes(f)) expect(code).not.toMatch(/\b(useAmountLabels|useCategoryShort)\b/)
  })
})
