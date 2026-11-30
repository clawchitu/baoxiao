import { PageHeader } from '@/components/Shell'
import { UnderConstruction } from '@/components/States'
import { Card } from '@/components/ui/card'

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
