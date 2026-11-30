/*
 * 我的 → 使用说明（PR-E，plan.md PR12「一页用户说明」）：手机优先，文字短，示例都是虚构的。
 * 口径和服务端一致：出差补贴 = 过夜天数 × 80（rules/settle.py SUBSIDY_PER_NIGHT），当天往返不给，跨月算在返回那个月；
 * 车补 = 公里 × 车补标准，过路费记到交通费。车补标准现取（「我的」里也能看）。
 */
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useCarRate } from '@/api/car'
import { PageHeader } from '@/components/Shell'
import { Card, CardTitle } from '@/components/ui/card'
import { PASSWORD_MIN } from '@/lib/validation'

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <Card className="mb-3" data-testid={`help-${id}`}>
      <CardTitle>{title}</CardTitle>
      <div className="space-y-2 text-[15.5px] leading-relaxed [&_b]:font-semibold">{children}</div>
    </Card>
  )
}

function Steps({ items }: { items: ReactNode[] }) {
  return (
    <ol className="list-decimal space-y-1 pl-5">
      {items.map((x, i) => (
        <li key={i}>{x}</li>
      ))}
    </ol>
  )
}

function Example({ children }: { children: ReactNode }) {
  return <p className="rounded-lg bg-muted px-3 py-2 text-[14.5px] text-muted-foreground">{children}</p>
}

export function HelpPage() {
  const rate = useCarRate()
  return (
    <>
      <PageHeader title="使用说明" back="/me" />
      <div className="lg:max-w-[720px]">
        <Section id="login" title="登录和设密码">
          <Steps
            items={[
              <>管理员给你建好账号后，会在微信里发一条「设置密码」链接（7 天内有效，只能用一次）。</>,
              <>点开链接，设一个至少 {PASSWORD_MIN} 位的密码，就登录进来了。</>,
              <>以后用手机号和密码登录，30 天内不用再登。</>,
            ]}
          />
          <p>
            <b>忘了密码、链接过期：</b>找管理员重新发一条链接。本系统不开放注册。
          </p>
        </Section>

        <Section id="home-screen" title="加到手机主屏幕">
          <p>加到主屏后像 App 一样一点就开，不用每次找链接。</p>
          <p>
            <b>iPhone（Safari）：</b>点底部的「分享」按钮 →「添加到主屏幕」→「添加」。
          </p>
          <p>
            <b>安卓（Chrome）：</b>点右上角「⋮」→「添加到主屏幕」（有的叫「安装应用」）。
          </p>
          <p>在微信里打开的，先点右上角「···」→「在浏览器打开」，再按上面加。</p>
        </Section>

        <Section id="wechat" title="微信里下载不了文件">
          <p>微信不让直接下载 zip 等文件，两个办法：</p>
          <Steps
            items={[
              <>点右上角「···」→「在浏览器打开」，再点下载。</>,
              <>
                在报销包页点「复制下载链接」，粘贴发给「文件传输助手」，到电脑上点开就能下载（24 小时内有效，不用登录）。
              </>,
            ]}
          />
        </Section>

        <Section id="ledger" title="记账和结算">
          <Steps
            items={[
              <>出差先在首页点「新建出差」，填地区和去、回的日期。</>,
              <>每花一笔钱点「记一笔」：选这个行程，填金额，拍下发票。不在出差里的（本地请客、住宿等）点「本地费用」，填客户。</>,
              <>月底点「结算」：看一眼预览和合计，填备注（可不填），点「生成报销包」。</>,
              <>生成后可以下载、分享，或复制下载链接；以后在「历史月份」里随时能再下。</>,
            ]}
          />
          <Example>例：去「示例市」出差，高铁 128.50 元记交通费，酒店 360 元记住宿费，各拍一张发票。</Example>
        </Section>

        <Section id="subsidy" title="出差补贴怎么算">
          <p>
            <b>过夜天数 × 80 元</b>，按行程的去、回日期自动算，不用自己填。
          </p>
          <p>当天去当天回（没过夜）不给补贴。跨月的行程，补贴算在回来的那个月。</p>
          <Example>
            例：11 月 3 日去、11 月 5 日回，过夜 2 晚，补贴 2 × 80 = 160 元。
            <br />
            例：10 月 30 日去、11 月 2 日回，过夜 3 晚，240 元算在 11 月。
          </Example>
        </Section>

        <Section id="car" title="开私车：车补">
          <Steps
            items={[
              <>首页点「记车补」，填日期、起点、终点、做什么事。</>,
              <>公里数可以点「高德算」自动算（往返会乘 2），也可以自己填或改。</>,
              <>上传导航截图，结算时会放进报销包的「导航截图」文件夹。</>,
            ]}
          />
          <p>
            <b>车补 = 公里 × 车补标准</b>
            {rate.data ? `（现在是 ${rate.data.rate} 元/公里）` : ''}，单独出一张车补单。
          </p>
          <p>过路费、停车费记到交通费：在车补里填过路费，会自动记成一笔交通费。</p>
          <Example>例：往返 100 公里，标准 1.5 元/公里，车补 150 元；过路费 40 元另记交通费。</Example>
        </Section>

        <Section id="help" title="遇到问题">
          <p>忘记密码、账号被停用、数据对不上，都找管理员。</p>
          <p>
            <Link to="/me" className="font-semibold text-primary">
              回「我的」
            </Link>
          </p>
        </Section>
      </div>
    </>
  )
}
