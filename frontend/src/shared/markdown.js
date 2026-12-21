import MarkdownIt from 'markdown-it'

// html: false
const md = new MarkdownIt({ html: false, linkify: true, breaks: false })

// уровень заголовков раздела
function shiftHeading(tokens, idx, options, env, self) {
  const token = tokens[idx]
  const level = Number(token.tag.slice(1))
  token.tag = `h${Math.min(level + 2, 6)}`
  return self.renderToken(tokens, idx, options)
}

md.renderer.rules.heading_open = shiftHeading
md.renderer.rules.heading_close = shiftHeading

export function renderMarkdown(source) {
  return md.render(source || '')
}
