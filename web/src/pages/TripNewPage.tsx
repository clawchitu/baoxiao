/** 新建出差行程（设计稿 03）。保存后直接去记一笔（行程已选好）。 */
import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { errorMessage, isApiError } from '@/api/client'
import { newId, useSaveTrip } from '@/api/ledger'
import { SubsidyCard, TripFields } from '@/components/ledger/TripFields'
import { PageHeader } from '@/components/Shell'
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { FieldError } from '@/components/ui/input'
import { todayShanghai } from '@/lib/dates'
import { validateTrip, type TripDraft } from '@/lib/trip'

export function TripNewPage() {
  const nav = useNavigate()
  const today = todayShanghai()
  const [draft, setDraft] = useState<TripDraft>({ region: '', start_date: today, end_date: today, summary: '' })
  const [errors, setErrors] = useState<Partial<Record<keyof TripDraft, string>>>({})
  // 客户端生成的行程 id：保存失败（或响应丢了）再点一次，用的还是它，不会多出一个行程
  const [tripId] = useState(newId)
  const save = useSaveTrip(tripId, false)
  const onSubmit = (ev: FormEvent) => {
    ev.preventDefault()
    const { input, errors: errs } = validateTrip(draft)
    setErrors(errs)
    if (!input) return
    save.mutate(input, {
      onSuccess: (trip) => nav(`/new?mode=trip&trip=${trip.id}`, { replace: true }),
      onError: (e) => {
        if (isApiError(e, 422) && e.fields.length) setErrors({ [e.fields[0]]: e.message })
      },
    })
  }
  return (
    <>
      <PageHeader title="新建出差行程" back="/ledger" />
      <form onSubmit={onSubmit} noValidate className="lg:max-w-[560px]">
        <Card>
          <TripFields draft={draft} onChange={setDraft} errors={errors} />
        </Card>
        <SubsidyCard start={draft.start_date} end={draft.end_date} />
        <CardHint className="mx-1 mb-4 mt-2">返回日期可以先估一个，回来后在行程详情里改；补贴会跟着重算。</CardHint>
        {save.isError && !isApiError(save.error, 422) && <FieldError message={errorMessage(save.error)} />}
        <Button type="submit" block disabled={save.isPending}>
          {save.isPending ? '保存中…' : '保存行程，开始记账'}
        </Button>
      </form>
    </>
  )
}
