import MarkdownIt from 'markdown-it'

// html: false — сырой HTML из текста раздела не вставляется (очистка без DOMPurify).
const md = new MarkdownIt({ html: false, linkify: true, breaks: false })

// Как раньше: # в тексте раздела → h3 (на странице уже есть h1/h2).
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
