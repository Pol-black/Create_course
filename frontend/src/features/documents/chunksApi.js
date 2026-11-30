import { jsonRequest, request } from '../../shared/api.js'

export const getChunks = (docId) => request(`/documents/${docId}/chunks`)

export const createChunk = (docId, { text, heading, position } = {}) =>
  request(`/documents/${docId}/chunks`, jsonRequest('POST', { text, heading, position }))

export const updateChunk = (docId, chunkId, data) =>
  request(`/documents/${docId}/chunks/${chunkId}`, jsonRequest('PATCH', data))

export const deleteChunk = (docId, chunkId) =>
  request(`/documents/${docId}/chunks/${chunkId}`, { method: 'DELETE' })

export const mergeChunks = (docId, chunkIds) =>
  request(`/documents/${docId}/chunks/merge`, jsonRequest('POST', { chunk_ids: chunkIds }))

export const splitChunk = (docId, chunkId, parts) =>
  request(`/documents/${docId}/chunks/${chunkId}/split`, jsonRequest('POST', { parts }))
