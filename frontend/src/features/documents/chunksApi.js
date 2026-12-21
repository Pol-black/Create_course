import { jsonRequest, request } from '../../shared/api.js'

function base(docId, chunkSetId) {
  return chunkSetId
    ? `/documents/chunk-sets/${chunkSetId}/chunks`
    : `/documents/${docId}/chunks`
}

export const getChunks = (docId, chunkSetId) => request(base(docId, chunkSetId))

export const createChunk = (docId, { text, heading, position } = {}, chunkSetId) =>
  request(base(docId, chunkSetId), jsonRequest('POST', { text, heading, position }))

export const updateChunk = (docId, chunkId, data, chunkSetId) =>
  request(`${base(docId, chunkSetId)}/${chunkId}`, jsonRequest('PATCH', data))

export const deleteChunk = (docId, chunkId, chunkSetId) =>
  request(`${base(docId, chunkSetId)}/${chunkId}`, { method: 'DELETE' })

export const mergeChunks = (docId, chunkIds, chunkSetId) =>
  request(`${base(docId, chunkSetId)}/merge`, jsonRequest('POST', { chunk_ids: chunkIds }))

export const splitChunk = (docId, chunkId, parts, chunkSetId) =>
  request(`${base(docId, chunkSetId)}/${chunkId}/split`, jsonRequest('POST', { parts }))
