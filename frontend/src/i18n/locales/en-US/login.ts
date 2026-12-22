import type { MessageSchema } from '../../types'
import type zh from '../zh-CN/login'

const en: MessageSchema<typeof zh> = {
  title: 'PMS-APQP Workbench',
  sub: 'Program management workbench · Sign in to continue',
  user: 'Account',
  userPlaceholder: 'e.g. fan.shuling',
  password: 'Password',
  submit: 'Sign in',
  submitting: 'Signing in…',
  failed: 'Sign-in failed. Please try again later.',
  demoTitle: 'Demo accounts (click to fill)',
  demoHint: 'Default password: Faurecia@2026 (admin uses Admin@2026)',
  demoPm: 'Fan Shuling · Project Manager (PM)',
  demoPsl: 'Zhang Hao · Project System Lead (PSL)',
  demoPdl: 'Li Wenbo · Product Design Lead (PDL)',
  demoAdmin: 'admin · System administrator',
}

export default en
