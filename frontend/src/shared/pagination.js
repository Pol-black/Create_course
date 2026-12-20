import { PAGE_SIZE } from './constants.js'


export function pageItems(list, page, size = PAGE_SIZE) {
  const items = list || []
  const pageCount = Math.max(1, Math.ceil(items.length / size) || 1)
  const safePage = Math.min(Math.max(1, page || 1), pageCount)
  const start = (safePage - 1) * size
  return {
    items: items.slice(start, start + size),
    page: safePage,
    pageCount,
    total: items.length,
  }
}


export function pageNumbers(page, pageCount, siblingCount = 1) {
  const total = Math.max(1, pageCount || 1)
  const current = Math.min(Math.max(1, page || 1), total)

  if (total <= 7) {
    return Array.from({ length: total }, (_, i) => i + 1)
  }

  const set = new Set([1, total])
  for (let i = current - siblingCount; i <= current + siblingCount; i++) {
    if (i >= 1 && i <= total) set.add(i)
  }

  const sorted = [...set].sort((a, b) => a - b)
  const out = []
  let prev = 0
  for (const n of sorted) {
    if (prev && n - prev > 1) out.push('…')
    out.push(n)
    prev = n
  }
  return out
}
