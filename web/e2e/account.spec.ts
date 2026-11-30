/*
 * 账户主流程（plan.md PR6 验收）：命令行建管理员拿到设置密码链接 → 打开链接设密码 → 进首页 →「我的」改表头 →
 * 退出 → 用新密码登录 → 刷新仍是登录状态 → 管理员建一个成员、复制链接（链接能打开）。
 * 手机视口（WebKit）额外断言底部标签栏在可视区内、主按钮没被挡住。各存一张截图（CI artifact e2e-screenshots）。
 */
import { expect, test, type Locator, type Page } from '@playwright/test'
import { createAdmin } from './cli'

const PASSWORD = 'e2e-password-1'

/** 链接里的路径和 # 片段（令牌在 # 后面） */
function pathOf(link: string): string {
  const u = new URL(link)
  return u.pathname + u.hash
}

/** 每个项目用自己的号段，两个项目并行也不会撞（号码都是虚构的） */
function phones(project: string) {
  const base = project.startsWith('mobile') ? '138000001' : '138000002'
  return { admin: `${base}01`, member: `${base}02` }
}

/** 元素中心点上最上层的元素是不是它自己（或它里面的）：没被标签栏、弹层挡住 */
async function expectNotCovered(page: Page, target: Locator) {
  await target.scrollIntoViewIfNeeded()
  const box = await target.boundingBox()
  expect(box).not.toBeNull()
  const vp = page.viewportSize()!
  expect(box!.y).toBeGreaterThanOrEqual(0)
  expect(box!.y + box!.height).toBeLessThanOrEqual(vp.height)
  const hit = await target.evaluate((el) => {
    const r = el.getBoundingClientRect()
    const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)
    return !!top && (top === el || el.contains(top))
  })
  expect(hit, '按钮被别的元素挡住了').toBe(true)
}

test('设密码 → 改表头 → 退出 → 登录 → 刷新 → 建成员并复制链接', async ({ page, browser }, info) => {
  const isMobile = info.project.name.startsWith('mobile')
  const { admin, member } = phones(info.project.name)
  const shots = `e2e-screenshots/${info.project.name}`

  // 1. 命令行建管理员，打开设置密码链接
  const link = createAdmin(admin, '测试管理员')
  await page.goto(pathOf(link))
  await expect(page.getByRole('heading', { name: '设置密码' })).toBeVisible()
  // 令牌读到以后从地址栏拿掉
  await expect(page).toHaveURL(/\/set-password$/)
  await expect(page.getByLabel('姓名')).toHaveValue('测试管理员')
  await page.getByLabel('部门').fill('测试部')
  await page.getByLabel('新密码').fill('short')
  await page.getByLabel('再输一次').fill('short')
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByText('密码至少 8 位')).toBeVisible()
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()

  // 2. 进首页
  await expect(page.getByRole('heading', { name: '你好，测试管理员' })).toBeVisible()
  await expect(page).toHaveURL(/\/$/)
  if (isMobile) {
    const tabbar = page.getByTestId('tabbar')
    await expect(tabbar).toBeVisible()
    const box = (await tabbar.boundingBox())!
    expect(box.y + box.height).toBeLessThanOrEqual(page.viewportSize()!.height + 0.5)
    await expect(page.getByRole('complementary', { name: '侧边栏' })).toBeHidden()
  } else {
    await expect(page.getByRole('complementary', { name: '侧边栏' })).toBeVisible()
    await expect(page.getByTestId('tabbar')).toBeHidden()
  }

  // 3. 「我的」改表头
  await page.getByRole('link', { name: '我的', exact: true }).click()
  await expect(page.getByRole('heading', { name: '我的' })).toBeVisible()
  await expect(page.getByLabel('部门')).toHaveValue('测试部')
  await page.getByLabel('职务').fill('测试工程师')
  await page.getByLabel('联系电话').fill('0510-0000000')
  const save = page.getByRole('button', { name: '保存表头' })
  if (isMobile) await expectNotCovered(page, save)
  await save.click()
  await expect(page.getByText('表头已保存')).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('职务')).toHaveValue('测试工程师')
  await expect(page.getByLabel('联系电话')).toHaveValue('0510-0000000')
  const logoutBtn = page.getByRole('button', { name: '退出登录' })
  if (isMobile) {
    // 滚到页面最底：最后一个按钮（退出登录）仍在标签栏上方
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
    await expectNotCovered(page, logoutBtn)
  }
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: `${shots}-me.png` })

  // 4. 退出（Dialog 再确认）
  await logoutBtn.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('退出登录？')).toBeVisible()
  if (isMobile) await expectNotCovered(page, dialog.getByRole('button', { name: '退出登录' }))
  await dialog.getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL(/\/login$/)
  // 退出后直接访问要登录的页：回登录页并记住原地址
  await page.goto('/me')
  await expect(page).toHaveURL(/\/login\?next=%2Fme$/)

  // 5. 用新密码登录 → 回到原来要去的「我的」
  await page.getByLabel('手机号').fill(admin)
  await page.getByLabel('密码', { exact: true }).fill('wrong-password')
  await page.getByRole('button', { name: '登录' }).click()
  await expect(page.getByRole('alert')).toHaveText('手机号或密码不对')
  await page.getByLabel('密码', { exact: true }).fill(PASSWORD)
  const loginBtn = page.getByRole('button', { name: '登录' })
  if (isMobile) await expectNotCovered(page, loginBtn)
  await page.screenshot({ path: `${shots}-login.png` })
  await loginBtn.click()
  await expect(page.getByRole('heading', { name: '我的' })).toBeVisible()

  // 6. 刷新仍是登录状态（Cookie 会话）
  await page.reload()
  await expect(page.getByRole('heading', { name: '我的' })).toBeVisible()
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '你好，测试管理员' })).toBeVisible()

  // 7. 管理员建一个成员、复制链接
  await page.getByRole('link', { name: '我的', exact: true }).click()
  await page.getByRole('link', { name: /成员管理/ }).first().click()
  await expect(page.getByRole('heading', { name: '成员管理' })).toBeVisible()
  await page.getByRole('button', { name: '新建成员' }).click()
  const create = page.getByRole('dialog')
  await create.getByLabel('手机号').fill(member)
  await create.getByLabel('姓名').fill('测试成员')
  await create.getByRole('button', { name: '创建' }).click()
  const linkDialog = page.getByRole('dialog')
  await expect(linkDialog.getByRole('heading', { name: '设置密码链接' })).toBeVisible()
  const linkText = linkDialog.getByTestId('link-text')
  await expect(linkText).toHaveValue(/^http:\/\/127\.0\.0\.1:\d+\/set-password#[\w-]{43}$/)
  const memberLink = await linkText.inputValue()
  const copy = linkDialog.getByRole('button', { name: '复制链接' })
  if (isMobile) await expectNotCovered(page, copy)
  await copy.click()
  if (isMobile) {
    // WebKit 里拿不到剪贴板读权限：复制成功有提示，失败退回可长按选中的文本框
    await expect(page.getByText('链接已复制，去微信里发给他').or(page.getByText('自动复制不了'))).toBeVisible()
  } else {
    await expect(page.getByText('链接已复制，去微信里发给他')).toBeVisible()
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(memberLink)
  }
  await page.screenshot({ path: `${shots}-member-link.png` })
  await linkDialog.getByRole('button', { name: '关闭' }).click()
  const fmt = (p: string) => `${p.slice(0, 3)} ${p.slice(3, 7)} ${p.slice(7)}`
  await expect(page.getByTestId('member').filter({ hasText: fmt(member) })).toContainText('待设密码')
  await page.screenshot({ path: `${shots}-members.png`, fullPage: true })

  // 新成员打开链接能看到自己的手机号（另开一个没登录的浏览器上下文）
  const other = await browser.newContext({ ...info.project.use, baseURL: undefined })
  const p2 = await other.newPage()
  await p2.goto(memberLink)
  await expect(p2.getByText(fmt(member))).toBeVisible()
  await other.close()
})

test('普通成员看不到成员管理，访问 /admin 显示无权限', async ({ page, browser }, info) => {
  const base = info.project.name.startsWith('mobile') ? '138000003' : '138000004'
  const adminLink = createAdmin(`${base}01`, '另一个管理员')
  // 管理员设好密码，建一个普通成员
  await page.goto(pathOf(adminLink))
  await page.getByLabel('新密码').fill(PASSWORD)
  await page.getByLabel('再输一次').fill(PASSWORD)
  await page.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(page.getByRole('heading', { name: /你好/ })).toBeVisible()
  const res = await page.request.post('/api/admin/users', {
    data: { phone: `${base}02`, name: '普通成员' },
    headers: { 'X-Requested-With': 'baoxiao' },
  })
  expect(res.status()).toBe(201)
  const { link } = await res.json()

  const ctx = await browser.newContext({ ...info.project.use, baseURL: undefined })
  const p2 = await ctx.newPage()
  await p2.goto(new URL(link.url).toString())
  await p2.getByLabel('新密码').fill(PASSWORD)
  await p2.getByLabel('再输一次').fill(PASSWORD)
  await p2.getByRole('button', { name: '设置密码并登录' }).click()
  await expect(p2.getByRole('heading', { name: '你好，普通成员' })).toBeVisible()
  await p2.getByRole('link', { name: '我的', exact: true }).click()
  await expect(p2.getByRole('link', { name: /成员管理/ })).toHaveCount(0)
  await p2.goto(new URL('/admin/users', link.url).toString())
  await expect(p2.getByRole('heading', { name: '没有权限' })).toBeVisible()
  await ctx.close()
})
