import { FormEvent, useEffect, useState } from 'react'
import Icon, { LogoMark } from '../Icon'
import { api } from '../api'

// Pages opened from an emailed (or copied) one-time link: accept an invitation, or reset a password.
export type LinkKind = 'accept-invite' | 'reset-password'

export function linkFromLocation(): { kind: LinkKind; token: string } | null {
  const path = window.location.pathname.replace(/\/+$/, '')
  const token = new URLSearchParams(window.location.search).get('token') || ''
  if (!token) return null
  if (path.endsWith('/accept-invite')) return { kind: 'accept-invite', token }
  if (path.endsWith('/reset-password')) return { kind: 'reset-password', token }
  return null
}

export default function AccountLink({ kind, token, onDone }: { kind: LinkKind; token: string; onDone: () => void }) {
  const [invite, setInvite] = useState<{ email: string; full_name: string; company: string | null } | null>(null)
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [done, setDone] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (kind !== 'accept-invite') return
    api.post('/auth/invite/preview', { token }).then(setInvite).catch((e) => setError(e.message))
  }, [kind, token])

  async function submit(e: FormEvent) {
    e.preventDefault()
    setError('')
    if (password !== confirm) { setError('The two passwords are not the same'); return }
    setLoading(true)
    try {
      const r = kind === 'accept-invite'
        ? await api.post<{ message: string }>('/auth/invite/accept', { token, password })
        : await api.post<{ message: string }>('/auth/password-reset/confirm', { token, new_password: password })
      setDone(r.message)
    } catch (err: any) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  function finish() {
    window.history.replaceState(null, '', '/')
    onDone()
  }

  const title = kind === 'accept-invite' ? 'Join your team' : 'Choose a new password'
  const lead = kind === 'accept-invite'
    ? (invite ? `${invite.full_name}, you're invited to ${invite.company || 'your company'} on TechBit. Choose a password for ${invite.email}.` : 'Checking your invitation…')
    : 'This link works once. After this, every other signed-in session is signed out.'

  return (
    <div className="min-h-screen bg-white flex flex-col px-6 sm:px-12 py-8">
      <div className="flex items-center gap-2.5">
        <LogoMark />
        <span className="text-[15px] font-semibold tracking-tight text-slate-900">TechBit</span>
      </div>
      <div className="flex-1 flex items-center">
        <div className="w-full max-w-[380px] mx-auto py-12">
          <h1 className="text-[28px] font-semibold tracking-tight text-slate-900">{title}</h1>
          <p className="mt-2 text-[15px] text-slate-500">{lead}</p>

          {done ? (
            <div className="mt-8 space-y-5">
              <p role="status" className="text-sm text-emerald-800 flex items-start gap-2"><Icon name="check" size={16} className="mt-0.5" />{done}</p>
              <button onClick={finish} className="btn-primary w-full !min-h-[46px] text-[15px]">Go to sign in<Icon name="arrowRight" size={16} /></button>
            </div>
          ) : (
            <form onSubmit={submit} className="mt-8 space-y-5" noValidate>
              <div className="space-y-1.5">
                <label htmlFor="new-password" className="block text-sm font-medium text-slate-800">New password</label>
                <input id="new-password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)}
                  className="w-full px-3.5 text-[15px] !min-h-[44px]" aria-describedby="pw-hint" />
                <p id="pw-hint" className="text-xs text-slate-500">At least 10 characters, not only numbers.</p>
              </div>
              <div className="space-y-1.5">
                <label htmlFor="confirm-password" className="block text-sm font-medium text-slate-800">Type it again</label>
                <input id="confirm-password" type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)}
                  className="w-full px-3.5 text-[15px] !min-h-[44px]" />
              </div>
              {error && <p role="alert" className="text-sm text-red-700 flex items-start gap-2"><Icon name="alert" size={16} className="mt-0.5" />{error}</p>}
              <button type="submit" disabled={loading || (kind === 'accept-invite' && !invite)} className="btn-primary w-full !min-h-[46px] text-[15px]">
                {loading ? 'Saving…' : kind === 'accept-invite' ? 'Join' : 'Save new password'}
              </button>
              <button type="button" onClick={finish} className="btn-ghost w-full">Back to sign in</button>
            </form>
          )}
        </div>
      </div>
    </div>
  )
}
