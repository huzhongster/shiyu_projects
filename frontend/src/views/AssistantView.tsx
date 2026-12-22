import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { assistantApi } from '../api/endpoints'
import { Card, Tag } from '../components/ui'
import { useLabels } from '../i18n/labels'
import { translateApiError } from '../i18n/errors'
import { useSuggestionLabel } from '../i18n/suggestions'
import type { AssistantAnswer } from '../api/types'

interface Msg {
  role: 'user' | 'bot'
  text: string
  /** 用户原始提问（用于切换语言后重放取得当前语言的回答） */
  question?: string
  answer?: AssistantAnswer
}

export default function AssistantView() {
  const { t, i18n } = useTranslation()
  const L = useLabels()
  const suggestionLabel = useSuggestionLabel()
  const [msgs, setMsgs] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [suggestions, setSuggestions] = useState<string[]>([])
  const scrollRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    assistantApi
      .suggestions()
      .then((r) => setSuggestions(r.items))
      .catch(() => setSuggestions([]))
  }, [i18n.language])

  // 切换语言后重放历史提问，让机器人回答与结果表跟随当前语言
  useEffect(() => {
    const questions = msgs
      .filter((m) => m.role === 'user' && m.question)
      .map((m) => m.question as string)
    if (questions.length === 0) return
    let alive = true
    Promise.all(questions.map((q) => assistantApi.ask(q)))
      .then((answers) => {
        if (!alive) return
        let idx = 0
        setMsgs((prev) =>
          prev.map((m) => {
            if (m.role === 'user') return m
            const ans = answers[idx]
            idx += 1
            return ans ? { ...m, text: ans.answer, answer: ans } : m
          }),
        )
      })
      .catch(() => {
        /* ignore: 保留旧回答 */
      })
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [i18n.language])

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [msgs, busy])

  const ask = async (q: string, display?: string) => {
    const question = q.trim()
    if (!question || busy) return
    // `question` 是发给接口的原文；`display` 只影响气泡里展示的文案（英文界面用）
    setMsgs((m) => [...m, { role: 'user', text: display ?? question, question }])
    setInput('')
    setBusy(true)
    try {
      const res = await assistantApi.ask(question)
      setMsgs((m) => [...m, { role: 'bot', text: res.answer, answer: res }])
    } catch (e) {
      setMsgs((m) => [
        ...m,
        { role: 'bot', text: t('assistant.errorDetail', { msg: translateApiError(t, e, 'assistant.error') }) },
      ])
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fx-grid" style={{ gridTemplateColumns: '1.5fr 1fr', gap: 14 }}>
      <Card title={t('assistant.title')} bodyStyle={{ padding: 12 }}>
        <div className="fx-chat" ref={scrollRef}>
          <div className="fx-msg bot" style={{ whiteSpace: 'pre-line' }}>{t('assistant.greet')}</div>
          {msgs.map((m, i) => (
            <div key={i} className={`fx-msg ${m.role}`}>
              {m.role === 'bot' && m.answer ? (
                <div style={{ marginBottom: 6 }}>
                  <Tag tone="blue">{L.intent(m.answer.intent, m.answer.intent)}</Tag>
                </div>
              ) : null}
              {m.text}
            </div>
          ))}
          {busy ? (
            <div className="fx-msg bot">
              <span className="fx-spinner" style={{ width: 13, height: 13 }} />
              {t('assistant.thinking')}
            </div>
          ) : null}
        </div>

        <form
          style={{ display: 'flex', gap: 8, marginTop: 12 }}
          onSubmit={(e) => {
            e.preventDefault()
            void ask(input)
          }}
        >
          <input
            className="fx-input"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={t('assistant.placeholder')}
            data-testid="assistant-input"
          />
          <button className="fx-btn primary" type="submit" disabled={busy || !input.trim()} data-testid="assistant-send">
            {t('assistant.send')}
          </button>
        </form>

        {suggestions.length > 0 ? (
          <div className="fx-quick">
            {suggestions.map((s) => (
              <button
                key={s}
                className="fx-chip"
                onClick={() => void ask(s, suggestionLabel(s))}
                disabled={busy}
              >
                {suggestionLabel(s)}
              </button>
            ))}
          </div>
        ) : null}
      </Card>

      <Card title={t('assistant.resultTitle')}>
        {(() => {
          const last = [...msgs].reverse().find((m) => m.answer)
          if (!last?.answer) {
            return <div className="fx-muted">{t('assistant.resultEmpty')}</div>
          }
          const a = last.answer
          const items = a.items ?? []
          const itemKeys = items.length > 0 ? Object.keys(items[0]) : []
          return (
            <div className="fx-grid" style={{ gap: 12 }}>
              <div className="fx-stat-strip">
                <div className="item">
                  <span className="k">{t('assistant.intent')}</span>
                  <span className="v">{L.intent(a.intent, a.intent)}</span>
                </div>
                <div className="item">
                  <span className="k">{t('assistant.hits')}</span>
                  <span className="v">{items.length}</span>
                </div>
              </div>

              {a.suggestion ? (
                <div className="fx-login-hint">{t('assistant.suggestion', { text: a.suggestion })}</div>
              ) : null}

              {items.length > 0 ? (
                <div className="fx-table-wrap" style={{ maxHeight: 420 }}>
                  <table className="fx-table">
                    <thead>
                      <tr>
                        {itemKeys.map((k) => (
                          <th key={k}>{L.historyField(k, k)}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((it, i) => (
                        <tr key={i}>
                          {itemKeys.map((k) => (
                            <td key={k} className="fx-ellipsis" title={String(it[k] ?? '')}>
                              {it[k] == null ? '—' : String(it[k])}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="fx-muted">{t('assistant.noItems')}</div>
              )}
            </div>
          )
        })()}
      </Card>
    </div>
  )
}
