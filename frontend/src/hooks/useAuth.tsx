import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { authApi } from '../api/endpoints'
import {
  getAccessToken,
  getRefreshToken,
  setTokens,
  setUnauthorizedHandler,
} from '../api/client'
import type { CurrentUser } from '../api/types'

interface AuthState {
  user: CurrentUser | null
  booting: boolean
  login: (username: string, password: string) => Promise<void>
  logout: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const { i18n } = useTranslation()
  const [user, setUser] = useState<CurrentUser | null>(null)
  const [booting, setBooting] = useState(true)
  const inFlight = useRef(false)
  const hasUser = useRef(false)
  hasUser.current = Boolean(user)

  const clear = useCallback(() => {
    setTokens(null, null)
    setUser(null)
  }, [])

  // Silent re-login on cold start using a persisted refresh token.
  useEffect(() => {
    let alive = true
    const boot = async () => {
      if (!getRefreshToken()) {
        if (alive) setBooting(false)
        return
      }
      try {
        const session = await authApi.refresh()
        if (!alive) return
        setTokens(session.access_token, session.refresh_token)
        const me = await authApi.me()
        if (alive) setUser(me)
      } catch {
        if (alive) clear()
      } finally {
        if (alive) setBooting(false)
      }
    }
    void boot()
    return () => {
      alive = false
    }
  }, [clear])

  // 切换语言后刷新 /auth/me，让用户显示名等按当前语言更新
  useEffect(() => {
    if (!hasUser.current || !getAccessToken()) return
    let alive = true
    authApi
      .me()
      .then((me) => {
        if (alive) setUser(me)
      })
      .catch(() => {
        /* ignore: 保持旧值，下一次请求失败会走统一 401 处理 */
      })
    return () => {
      alive = false
    }
  }, [i18n.language])

  // The API client calls this when a refresh attempt has definitively failed.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (inFlight.current) return
      inFlight.current = true
      clear()
      window.setTimeout(() => {
        inFlight.current = false
      }, 300)
    })
  }, [clear])

  const login = useCallback(async (username: string, password: string) => {
    const res = await authApi.login(username, password)
    setTokens(res.access_token, res.refresh_token)
    // 登录响应不含权限列表，立即拉取完整档案，供前端做按钮级权限控制。
    const me = await authApi.me()
    setUser(me)
  }, [])

  const logout = useCallback(async () => {
    try {
      await authApi.logout()
    } catch {
      /* ignore: local session is cleared regardless */
    }
    clear()
  }, [clear])

  const value = useMemo<AuthState>(
    () => ({ user, booting, login, logout }),
    [user, booting, login, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>')
  return ctx
}

export function useAccessTokenPresent(): boolean {
  return Boolean(getAccessToken())
}
