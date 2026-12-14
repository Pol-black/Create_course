/** Фильтр документов по подстроке в названии файла. */
export function filterByFileName(documents, query) {
  const q = String(query ?? '').trim().toLowerCase()
  if (!q) return documents
  return documents.filter((d) => String(d.file_name ?? '').toLowerCase().includes(q))
}
