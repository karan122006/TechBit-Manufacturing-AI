import { FormEvent, useEffect, useState } from 'react'
import Icon from '../Icon'
import { api } from '../api'
import { User } from '../types'

interface Member extends User { is_active: boolean }

const ROLES: { value: string; label: string; what: string }[] = [
  { value: 'viewer', label: 'Viewer', what: 'Sees everything, changes nothing' },
  { value: 'clerk', label: 'Clerk', what: 'Uploads invoices and records' },
  { value: 'manager', label: 'Manager', what: 'Resolves exceptions' },
  { value: 'controller', label: 'Controller', what: 'Approves payments, invites clerks' },
  { value: 'admin', label: 'Admin', what: 'Everything, including team and settings' },
]

function CopyLink({ url, note }: { url: string; note: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
      <p className="text-slate-700">{note}</p>
      <div className="mt-2 flex gap-2">
        <input readOnly value={url} aria-label="One-time link" className="flex-1 min-w-0 px-3 text-xs font-mono" onFocus={(e) => e.currentTarget.select()} />
        <button type="button" className="btn-secondary" onClick={async () => { await navigator.clipboard.writeText(url); setCopied(true) }}>
          <Icon name="copy" size={16} />{copied ? 'Copied' : 'Copy'}
        </button>
      </div>
    </div>
  )
}

export default function Team({ me }: { me: User }) {
  const [members, setMembers] = useState<Member[]>([])
  const [error, setError] = useState('')
  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteName, setInviteName] = useState('')
  const [inviteRole, setInviteRole] = useState('clerk')
  const [link, setLink] = useState<{ url: string; note: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [pw, setPw] = useState({ current: '', next: '' })
  const [pwMsg, setPwMsg] = useState('')
  const [company, setCompany] = useState<{ id: string; name: string; tax_id: string | null } | null>(null)
  const [companyMsg, setCompanyMsg] = useState('')

  const myRole = members.find((m) => m.id === me.id)?.role || me.role
  const canInvite = myRole === 'admin' || myRole === 'controller'
  const isAdmin = myRole === 'admin'

  async function load() {
    try {
      setMembers(await api.get<Member[]>('/users/'))
      const orgs = await api.get<{ id: string; name: string; tax_id: string | null }[]>('/orgs/')
      if (orgs[0]) setCompany(orgs[0])
    } catch (e: any) { setError(e.message) }
  }

  async function saveCompany(e: FormEvent) {
    e.preventDefault()
    if (!company) return
    setCompanyMsg('')
    try {
      const r = await api.put(`/orgs/${company.id}`, { name: company.name, tax_id: (company.tax_id || '').trim() || null })
      setCompany(r); setCompanyMsg('Saved.')
    } catch (err: any) { setCompanyMsg(err.message) }
  }
  useEffect(() => { load() }, [])

  async function invite(e: FormEvent) {
    e.preventDefault()
    setBusy(true); setError(''); setLink(null)
    try {
      const r = await api.post<{ invite_url: string; emailed: boolean }>('/users/invite', { email: inviteEmail, full_name: inviteName, role: inviteRole })
      setLink({ url: r.invite_url, note: r.emailed ? `Invitation emailed to ${inviteEmail}. You can also send this link yourself:` : `Send this one-time link to ${inviteEmail} (email is not set up yet):` })
      setInviteEmail(''); setInviteName('')
      load()
    } catch (err: any) { setError(err.message) } finally { setBusy(false) }
  }

  async function update(m: Member, change: Partial<Member>) {
    setError('')
    try { await api.put(`/users/${m.id}`, change); load() } catch (err: any) { setError(err.message) }
  }

  async function resetLink(m: Member) {
    setError(''); setLink(null)
    try {
      const r = await api.post<{ url: string; purpose: string }>(`/users/${m.id}/reset-link`)
      setLink({ url: r.url, note: r.purpose === 'invite' ? `New invitation link for ${m.email}:` : `One-time password reset link for ${m.email}:` })
    } catch (err: any) { setError(err.message) }
  }

  async function changePassword(e: FormEvent) {
    e.preventDefault()
    setPwMsg('')
    try {
      const r = await api.post<{ message: string }>('/auth/change-password', { current_password: pw.current, new_password: pw.next })
      setPwMsg(r.message); setPw({ current: '', next: '' })
    } catch (err: any) { setPwMsg(err.message) }
  }

  return (
    <div className="space-y-6 max-w-4xl">
      {error && <p role="alert" className="text-sm text-red-700 flex items-start gap-2"><Icon name="alert" size={16} className="mt-0.5" />{error}</p>}

      <section className="card p-0 overflow-hidden" aria-labelledby="members-h">
        <div className="px-5 py-4 border-b border-slate-200">
          <h2 id="members-h" className="font-semibold text-slate-900">People</h2>
          <p className="text-sm text-slate-500">{members.length} {members.length === 1 ? 'person' : 'people'} can sign in to this company.</p>
        </div>
        <table className="w-full text-sm">
          <thead className="text-left text-slate-500">
            <tr><th className="px-5 py-2 font-medium">Name</th><th className="px-5 py-2 font-medium">Role</th><th className="px-5 py-2 font-medium">Status</th><th className="px-5 py-2" /></tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {members.map((m) => (
              <tr key={m.id}>
                <td className="px-5 py-3"><div className="font-medium text-slate-900">{m.full_name}{m.id === me.id && <span className="text-slate-500 font-normal"> (you)</span>}</div><div className="text-slate-500">{m.email}</div></td>
                <td className="px-5 py-3">
                  {isAdmin ? (
                    <select aria-label={`Role for ${m.full_name}`} value={m.role} onChange={(e) => update(m, { role: e.target.value })}>
                      {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
                    </select>
                  ) : <span className="capitalize">{m.role}</span>}
                </td>
                <td className="px-5 py-3">{m.is_active ? <span className="text-emerald-800">Active</span> : <span className="text-slate-500">Invited / off</span>}</td>
                <td className="px-5 py-3 text-right whitespace-nowrap">
                  {isAdmin && m.id !== me.id && (
                    <>
                      <button className="btn-ghost" onClick={() => resetLink(m)}><Icon name="key" size={16} />Link</button>
                      {m.is_active && <button className="btn-ghost" onClick={() => update(m, { is_active: false })}>Turn off</button>}
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {link && <CopyLink url={link.url} note={link.note} />}

      {canInvite && (
        <section className="card p-5" aria-labelledby="invite-h">
          <h2 id="invite-h" className="font-semibold text-slate-900">Invite someone</h2>
          <form onSubmit={invite} className="mt-4 grid sm:grid-cols-[1fr_1fr_auto_auto] gap-3 items-end">
            <div className="space-y-1.5"><label htmlFor="inv-email" className="block text-sm font-medium text-slate-800">Work email</label>
              <input id="inv-email" type="email" value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)} required className="w-full px-3" /></div>
            <div className="space-y-1.5"><label htmlFor="inv-name" className="block text-sm font-medium text-slate-800">Name</label>
              <input id="inv-name" value={inviteName} onChange={(e) => setInviteName(e.target.value)} className="w-full px-3" /></div>
            <div className="space-y-1.5"><label htmlFor="inv-role" className="block text-sm font-medium text-slate-800">Role</label>
              <select id="inv-role" value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
                {ROLES.filter((r) => isAdmin || !['admin', 'controller'].includes(r.value)).map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select></div>
            <button type="submit" disabled={busy || !inviteEmail} className="btn-primary">{busy ? 'Inviting…' : 'Invite'}</button>
          </form>
          <p className="mt-3 text-xs text-slate-500">{ROLES.find((r) => r.value === inviteRole)?.what}</p>
        </section>
      )}

      {company && isAdmin && (
        <section className="card p-5" aria-labelledby="co-h">
          <h2 id="co-h" className="font-semibold text-slate-900">Company</h2>
          <form onSubmit={saveCompany} className="mt-4 grid sm:grid-cols-[1fr_1fr_auto] gap-3 items-end">
            <div className="space-y-1.5"><label htmlFor="co-name" className="block text-sm font-medium text-slate-800">Company name</label>
              <input id="co-name" value={company.name} onChange={(e) => setCompany({ ...company, name: e.target.value })} className="w-full px-3" /></div>
            <div className="space-y-1.5"><label htmlFor="co-tin" className="block text-sm font-medium text-slate-800">Tax identification number (TIN)</label>
              <input id="co-tin" value={company.tax_id || ''} onChange={(e) => setCompany({ ...company, tax_id: e.target.value })} className="w-full px-3" placeholder="e.g. C25845632020" /></div>
            <button type="submit" className="btn-secondary">Save</button>
          </form>
          <p className="mt-3 text-xs text-slate-500">Your TIN lets TechBit look up e-invoices on MyInvois and reject wrong ones within 72 hours.</p>
          {companyMsg && <p role="status" className="mt-2 text-sm text-slate-700">{companyMsg}</p>}
        </section>
      )}

      <section className="card p-5" aria-labelledby="pw-h">
        <h2 id="pw-h" className="font-semibold text-slate-900">Your password</h2>
        <form onSubmit={changePassword} className="mt-4 grid sm:grid-cols-[1fr_1fr_auto] gap-3 items-end">
          <div className="space-y-1.5"><label htmlFor="pw-cur" className="block text-sm font-medium text-slate-800">Current password</label>
            <input id="pw-cur" type="password" autoComplete="current-password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} className="w-full px-3" /></div>
          <div className="space-y-1.5"><label htmlFor="pw-new" className="block text-sm font-medium text-slate-800">New password</label>
            <input id="pw-new" type="password" autoComplete="new-password" value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} className="w-full px-3" /></div>
          <button type="submit" disabled={!pw.current || !pw.next} className="btn-secondary">Change password</button>
        </form>
        {pwMsg && <p role="status" className="mt-3 text-sm text-slate-700">{pwMsg}</p>}
      </section>
    </div>
  )
}
