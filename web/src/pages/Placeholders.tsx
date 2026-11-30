import type { Me } from '@/api/account'
import { PageHeader } from '@/components/Shell'
import { UnderConstruction } from '@/components/States'
import { Card } from '@/components/ui/card'

export function HomePage({ me }: { me: Me }) {
  const greeting = me.name ? `你好，${me.name}` : '你好'
  return (
    <>
      <PageHeader title={greeting} />
      <UnderConstruction what="首页" />
      {!me.name || !me.dept ? (
        <Card className="mt-3 text-[15px]">先到「我的」里填好姓名和部门，生成报销单要用。</Card>
      ) : null}
    </>
  )
}

export function LedgerPage() {
  return (
    <>
      <PageHeader title="账本" />
      <UnderConstruction what="账本" />
    </>
  )
}

export function NewEntryPage() {
  return (
    <>
      <PageHeader title="记一笔" />
      <UnderConstruction what="记一笔" />
    </>
  )
}

export function SettlePage() {
  return (
    <>
      <PageHeader title="月底结算" />
      <UnderConstruction what="结算" />
    </>
  )
}

export function NoAccess() {
  return (
    <>
      <PageHeader title="没有权限" back="/me" />
      <Card className="text-center text-base">这一页只有管理员能看。</Card>
    </>
  )
}

export function NotFound() {
  return (
    <>
      <PageHeader title="页面不存在" />
      <Card className="text-center text-base">地址不对，去首页看看吧。</Card>
    </>
  )
}
