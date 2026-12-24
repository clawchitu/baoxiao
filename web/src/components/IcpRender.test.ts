import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'
import { Icp, PSB_TEXT, PSB_URL } from './Icp'

it('公安备案图标紧挨号码，都在公安备案网的链接里', () => {
  const html = renderToStaticMarkup(createElement(Icp))
  const link = html.slice(html.indexOf(`<a href="${PSB_URL}"`))
  expect(link).toMatch(new RegExp(`^<a [^>]*><img [^>]*psb-badge[^>]*>${PSB_TEXT}</a>`))
})
