import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { projectApi } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { Card, ErrorBox, Loading, Tag } from '../components/ui'
import { useLocale } from '../hooks/useLocale'

const GROUP_KEY: Record<string, string> = {
  core: 'organization.group.pmTeam',
  pm_team: 'organization.group.pmTeam',
  extended: 'organization.group.extended',
  pmc: 'organization.group.pmc',
  customer: 'organization.group.customer',
}

export default function OrganizationView() {
  const { t } = useTranslation()
  const { isEn } = useLocale()
  const tr = t as unknown as (k: string) => string
  const groupLabel = (g: string) => (GROUP_KEY[g] ? tr(GROUP_KEY[g]) : g)
  const roles = useAsync(() => projectApi.roles(), [])
  const members = useAsync(() => projectApi.members(), [])
  const [group, setGroup] = useState('')
  const [openRole, setOpenRole] = useState<string | null>(null)

  if (roles.loading || members.loading) return <Loading text={t('organization.loading')} />
  if (roles.error) return <ErrorBox message={roles.error} onRetry={roles.reload} />
  if (members.error) return <ErrorBox message={members.error} onRetry={members.reload} />

  const all = members.data!.items
  const groups = Array.from(new Set(all.map((m) => m.group_name)))
  const filtered = group ? all.filter((m) => m.group_name === group) : all

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      <Card title={t('organization.rolesTitle', { n: roles.data!.items.length })}>
        <table className="fx-table">
          <thead>
            <tr>
              <th style={{ width: 70 }}>{t('organization.roleCol.role')}</th>
              <th style={{ width: 150 }}>{t('organization.roleCol.fullName')}</th>
              <th>{t('organization.roleCol.duty')}</th>
              <th style={{ width: 200 }}>{t('organization.roleCol.keyNodes')}</th>
              <th style={{ width: 90 }}>{t('organization.roleCol.team')}</th>
              <th style={{ width: 120 }}>{t('organization.roleCol.members')}</th>
            </tr>
          </thead>
          <tbody>
            {roles.data!.items.map((r) => {
              const holders = all.filter((m) => m.role_code === r.role_code)
              const isOpen = openRole === r.role_code
              return (
                <>
                  <tr
                    key={r.role_code}
                    className="fx-row-clickable"
                    onClick={() => setOpenRole(isOpen ? null : r.role_code)}
                  >
                    <td><b>{r.role_code}</b></td>
                    <td>{r.full_name || r.role_name}</td>
                    <td className="fx-muted">{r.responsibility || '—'}</td>
                    <td className="fx-muted">{r.key_nodes || '—'}</td>
                    <td>
                      <Tag tone="blue">{groupLabel(r.team_group)}</Tag>
                    </td>
                    <td>{holders.map((h) => h.name).join(isEn ? ', ' : '、') || '—'}</td>
                  </tr>
                  {isOpen && holders.length > 0 ? (
                    <tr key={`${r.role_code}-detail`}>
                      <td colSpan={6} style={{ background: 'var(--fx-panel-2)' }}>
                        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', padding: '4px 0' }}>
                          {holders.map((h) => (
                            <div key={h.member_code} className="fx-list-item" style={{ minWidth: 220 }}>
                              <b>{h.name}</b>{' '}
                              <span className="fx-muted">{h.title}</span>
                              <div className="fx-muted" style={{ marginTop: 3 }}>{h.duty || '—'}</div>
                              <div className="fx-mono fx-muted" style={{ marginTop: 3 }}>
                                {h.email || t('organization.noEmail')}
                              </div>
                            </div>
                          ))}
                        </div>
                      </td>
                    </tr>
                  ) : null}
                </>
              )
            })}
          </tbody>
        </table>
      </Card>

      <Card
        title={t('organization.rosterTitle', { n: filtered.length })}
        extra={
          <select className="fx-select" value={group} onChange={(e) => setGroup(e.target.value)}>
            <option value="">{t('organization.allTeams')}</option>
            {groups.map((g) => (
              <option key={g} value={g}>
                {groupLabel(g)}
              </option>
            ))}
          </select>
        }
        bodyStyle={{ padding: 0 }}
      >
        <div className="fx-table-wrap">
          <table className="fx-table">
            <thead>
              <tr>
                <th style={{ width: 90 }}>{t('organization.memberCol.code')}</th>
                <th style={{ width: 100 }}>{t('organization.memberCol.name')}</th>
                <th style={{ width: 70 }}>{t('organization.memberCol.role')}</th>
                <th style={{ width: 160 }}>{t('organization.memberCol.title')}</th>
                <th>{t('organization.memberCol.duty')}</th>
                <th style={{ width: 200 }}>{t('organization.memberCol.email')}</th>
                <th style={{ width: 100 }}>{t('organization.memberCol.team')}</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((m) => (
                <tr key={m.member_code}>
                  <td className="fx-mono">{m.member_code}</td>
                  <td><b>{m.name}</b></td>
                  <td><Tag>{m.role_code}</Tag></td>
                  <td className="fx-muted">{m.title}</td>
                  <td className="fx-muted">{m.duty || '—'}</td>
                  <td className="fx-mono">{m.email || '—'}</td>
                  <td>{groupLabel(m.group_name)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}
