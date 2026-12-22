import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/assistant'

const en: MessageSchema<typeof zh> = {
  title: 'AI project assistant',
  greet:
    'I am the PMS-APQP project assistant and I answer from this project’s real data. You can ask:\n' +
    '· Which tasks are red right now?\n' +
    '· What is still missing for the GR3 gate?\n' +
    '· Which tasks are due this week?\n' +
    '· Generate a weekly project report\n' +
    '· Which tasks does Zhang Hao own?',
  thinking: 'Retrieving project data…',
  placeholder: 'Type a question, e.g. which tasks are red right now?',
  send: 'Send',
  resultTitle: 'Structured result',
  resultEmpty: 'Ask a question and the retrieved structured details will appear here.',
  intent: 'Detected intent',
  hits: 'Matching rows',
  suggestion: 'Suggestion: {{text}}',
  noItems: 'This question returned no structured details.',
  error: 'Query failed, please try again later',
  errorDetail: 'Query failed: {{msg}}',
  suggestions: {
    redTasks: 'Which tasks are red right now?',
    gateGap: 'What is still missing for the GR3 gate?',
    dueTasks: 'Which tasks are due this week?',
    weeklyReport: 'Generate a weekly project report',
    ownerTasks: 'Which tasks does Fan Shuling own?',
    launchProgress: 'How is the launch programme progressing?',
    phaseApqp: 'How do PMS phases map to APQP elements?',
  },
}

export default en
