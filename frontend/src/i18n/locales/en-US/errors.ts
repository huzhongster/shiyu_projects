import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/errors'

const en: MessageSchema<typeof zh> = {
  network: 'Network connection lost. Please check your network and retry.',
  unauthorized: 'Your session has expired. Please sign in again.',
  forbidden: 'Your role is not allowed to perform this action.',
  notFound: 'The requested resource does not exist.',
  conflict: 'The action conflicts with the current state.',
  validation: 'The submitted content is invalid.',
  tooMany: 'Too many requests. Please try again later.',
  server: 'The service is temporarily unavailable. Please try again later.',
  unknown: 'Request failed.',
  invalidResponse: 'The server returned an unreadable response.',
  loadFailed: 'Failed to load.',
}

export default en
