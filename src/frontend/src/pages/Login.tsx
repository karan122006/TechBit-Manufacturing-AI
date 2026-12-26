import { FormEvent, useEffect, useState } from 'react'
import Icon, { Wordmark } from '../Icon'
import { api } from '../api'
import { useApi } from '../useApi'
import { email as checkEmail, need, password as checkPassword } from '@/lib/form'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Separator } from '@/components/ui/separator'

interface LoginProps {
  onLogin: (email: string, password: string) => Promise<void>
  onSignup: (form: { full_name: string; email: string; password: string; company: string }) => Promise<void>
  onToken: (token: string) => Promise<void>
}

interface Provider { id: string; label: string; ready: boolean; url: string }
interface Finished { access_token: string | null; email: string; full_name: string }

// 'company': Google or Microsoft confirmed who this is, and only the company name is missing
type Mode = 'signin' | 'signup' | 'forgot' | 'company'

// The demo account is filled in only on a developer's machine, never on a hosted build.
const DEMO = import.meta.env.DEV

function Field({ id, label, type = 'text', value, onChange, autoComplete, hint }: {
  id: string; label: string; type?: string; value: string; onChange: (v: string) => void; autoComplete?: string; hint?: string
}) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium text-slate-800">{label}</label>
      <Input id={id} type={type} autoComplete={autoComplete} value={value} onChange={(e) => onChange(e.target.value)}
        required className="text-[15px] !min-h-[44px]" aria-describedby={hint ? `${id}-hint` : undefined} />
      {hint && <p id={`${id}-hint`} className="text-xs text-slate-500">{hint}</p>}
    </div>
  )
}

export default function Login({ onLogin, onSignup, onToken }: LoginProps) {
  const providers = useApi<Provider[]>('/auth/oauth/providers', []).data
  const [mode, setMode] = useState<Mode>('signin')
  const [email, setEmail] = useState(DEMO ? 'admin@precisionauto.com' : '')
  const [password, setPassword] = useState(DEMO ? 'admin123' : '')
  const [fullName, setFullName] = useState('')
  const [company, setCompany] = useState('')
  const [show, setShow] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [loading, setLoading] = useState(false)

  // Back from Google or Microsoft: ask the server how it went
  useEffect(() => {
    if (!window.location.search.includes('signin=done')) return
    window.history.replaceState(null, '', '/')
    setLoading(true)
    api.post<Finished>('/auth/oauth/finish', {}).then((r) => {
      if (r.access_token) return onToken(r.access_token)
      setMode('company'); setEmail(r.email); setFullName(r.full_name)
    }).catch((e) => setError(e.message)).finally(() => setLoading(false))
  }, [])

  function switchTo(m: Mode) {
    setMode(m); setError(''); setNotice('')
    if (m !== 'signin') setPassword('')
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const problem = ((mode === 'signup' || mode === 'company') && (need(fullName, 'your name') || need(company, 'your company name')))
      || need(email, 'your work email') || checkEmail(email)
      || (mode === 'signin' && need(password, 'your password')) || (mode === 'signup' && checkPassword(password))
    if (problem) { setError(problem); return }
    setLoading(true)
    setError('')
    setNotice('')
    try {
      if (mode === 'signin') await onLogin(email, password)
      else if (mode === 'signup') await onSignup({ full_name: fullName, email, password, company })
      else if (mode === 'company') {
        const r = await api.post<Finished>('/auth/oauth/finish', { full_name: fullName, company })
        await onToken(r.access_token!)
      } else {
        const r = await api.post<{ message: string }>('/auth/password-reset/request', { email })
        setNotice(r.message)
      }
    } catch (err: any) {
      setError(err.message || 'Something went wrong. Try again.')
    } finally {
      setLoading(false)
    }
  }

  const title = mode === 'signin' ? 'Sign in' : mode === 'signup' ? 'Create your company account' : mode === 'company' ? 'Name your company' : 'Reset your password'
  const lead = mode === 'signin' ? 'Supplier invoices, checked before you pay.'
    : mode === 'company' ? `You are signed in as ${email}. If your team already uses Eunomic, ask its admin to invite this email instead.`
    : mode === 'signup' ? 'You become the admin and can invite your team after.'
    : 'Enter your work email and we will send a link to choose a new password.'
  const busy = mode === 'signin' ? 'Signing in…' : mode !== 'forgot' ? 'Creating account…' : 'Sending…'
  const cta = mode === 'signin' ? 'Continue' : mode !== 'forgot' ? 'Create account' : 'Send reset link'

  return (
    <div className="min-h-screen grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] bg-white">
      {/* Sign-in */}
      <div className="flex flex-col px-6 sm:px-12 py-8">
        <div className="flex items-center">
          <Wordmark height={26} />
        </div>

        <div className="flex-1 flex items-center">
          <div className="w-full max-w-[380px] mx-auto py-12">
            <h1 className="text-[28px] font-semibold tracking-tight text-slate-900">{title}</h1>
            <p className="mt-2 text-[15px] text-slate-500">{lead}</p>

            {(mode === 'signin' || mode === 'signup') && providers.length > 0 && (
              <div className="mt-8 space-y-3">
                {providers.map((p) => (
                  <Button key={p.id} type="button" variant="outline" disabled={loading} className="w-full !min-h-[46px] text-[15px]"
                    onClick={() => p.ready ? window.location.assign(p.url)
                      : setError(`${p.label} sign-in is not set up yet. Add ${p.id.toUpperCase()}_CLIENT_ID and ${p.id.toUpperCase()}_CLIENT_SECRET to src/backend/.env, then restart the backend.`)}>
                    <Icon name={p.id} />Continue with {p.label}
                  </Button>
                ))}
                <div className="flex items-center gap-3 pt-2 text-xs text-slate-500"><Separator className="flex-1" />or use your email<Separator className="flex-1" /></div>
              </div>
            )}

            <form onSubmit={handleSubmit} className="mt-6 space-y-5" noValidate>
              {(mode === 'signup' || mode === 'company') && (
                <>
                  <Field id="full_name" label="Your name" value={fullName} onChange={setFullName} autoComplete="name" />
                  <Field id="company" label="Company name" value={company} onChange={setCompany} autoComplete="organization" />
                </>
              )}
              {mode !== 'company' && <Field id="email" label="Work email" type="email" value={email} onChange={setEmail} autoComplete="username" />}
              {(mode === 'signin' || mode === 'signup') && (
                <div className="space-y-1.5">
                  <div className="flex items-baseline justify-between">
                    <label htmlFor="password" className="block text-sm font-medium text-slate-800">Password</label>
                    {mode === 'signin' && (
                      <button type="button" onClick={() => switchTo('forgot')} className="text-sm text-slate-600 hover:text-slate-900 underline-offset-2 hover:underline">
                        Forgot password?
                      </button>
                    )}
                  </div>
                  <div className="relative">
                    <Input id="password" type={show ? 'text' : 'password'} autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
                      value={password} onChange={(e) => setPassword(e.target.value)} required
                      aria-invalid={!!error} aria-describedby={error ? 'login-error' : undefined}
                      className="pl-3.5 pr-12 text-[15px] !min-h-[44px]" />
                    <button type="button" onClick={() => setShow((s) => !s)} aria-label={show ? 'Hide password' : 'Show password'}
                      className="absolute right-1 top-1 h-9 w-9 grid place-items-center rounded-md text-slate-500 hover:text-slate-900 hover:bg-slate-100">
                      <Icon name={show ? 'eyeOff' : 'eye'} />
                    </button>
                  </div>
                  {mode === 'signup' && <p className="text-xs text-slate-500">At least 10 characters, not only numbers.</p>}
                </div>
              )}

              {error && (
                <p id="login-error" role="alert" className="text-sm text-red-700 flex items-start gap-2">
                  <Icon name="alert" size={16} className="mt-0.5" />{error}
                </p>
              )}
              {notice && (
                <p role="status" className="text-sm text-emerald-800 flex items-start gap-2">
                  <Icon name="check" size={16} className="mt-0.5" />{notice}
                </p>
              )}

              <Button type="submit" disabled={loading} className="w-full !min-h-[46px] text-[15px]">
                {loading
                  ? <><span className="h-4 w-4 rounded-full border-2 border-white/40 border-t-white animate-spin" aria-hidden="true" />{busy}</>
                  : <>{cta}<Icon name="arrowRight" size={16} /></>}
              </Button>
            </form>

            <p className="mt-6 text-sm text-slate-500">
              {mode === 'signin' ? (
                <>New to Eunomic? <button type="button" onClick={() => switchTo('signup')} className="font-medium text-slate-900 hover:underline">Create a company account</button></>
              ) : (
                <>Already have an account? <button type="button" onClick={() => switchTo('signin')} className="font-medium text-slate-900 hover:underline">Sign in</button></>
              )}
            </p>
            {DEMO && mode === 'signin' && (
              <p className="mt-2 text-sm text-slate-500">Demo account is filled in for you: <span className="text-slate-700">admin@precisionauto.com</span></p>
            )}
          </div>
        </div>

        <p className="text-xs text-slate-500">Nothing is paid without a person approving it.</p>
      </div>

      {/* What it does */}
      <div className="hidden lg:flex relative bg-brand-navy text-white px-14 py-12 flex-col justify-center overflow-hidden">
        <div className="max-w-[520px]">
          <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-brand-mint">Before money leaves</p>
          <h2 className="mt-4 text-[34px] leading-[1.15] font-semibold tracking-tight">
            Every supplier invoice, checked against what you ordered and what actually arrived.
          </h2>

          <div className="mt-10 rounded-2xl bg-white text-slate-900 p-6 shadow-[0_24px_60px_-20px_rgba(0,0,0,0.6)]">
            <div className="flex items-center justify-between gap-3">
              <span className="text-[11px] font-semibold uppercase tracking-[0.08em] text-slate-500">Example decision</span>
              <span className="text-xs font-semibold px-2.5 py-1 rounded-full bg-amber-50 text-amber-800">Needs your decision</span>
            </div>
            <div className="mt-3 text-sm text-slate-500">INV-88214 · Berjaya Precision Parts</div>
            <div className="mt-1 text-[22px] font-semibold tracking-tight tabular">
              Pay <span className="text-emerald-700">RM 6,600.00</span> · hold <span className="text-amber-800">RM 4,400.00</span>
            </div>
            <ul className="mt-5 space-y-2.5 text-sm">
              <li className="flex items-center gap-2.5"><Icon name="check" size={16} className="text-emerald-700" />Supplier, bank account and tax verified</li>
              <li className="flex items-center gap-2.5"><Icon name="check" size={16} className="text-emerald-700" />Price matches the purchase order</li>
              <li className="flex items-center gap-2.5"><Icon name="alert" size={16} className="text-amber-700" />Billed 1,000 · only 600 passed inspection</li>
            </ul>
          </div>

          <ul className="mt-10 grid grid-cols-3 gap-6 text-sm text-slate-200">
            <li><div className="font-semibold text-white">Three-way match</div><div className="mt-1">Invoice, PO and goods receipt, line by line</div></li>
            <li><div className="font-semibold text-white">Tax by country</div><div className="mt-1">Rates checked against local rules</div></li>
            <li><div className="font-semibold text-white">Audit trail</div><div className="mt-1">Every decision recorded, tamper-evident</div></li>
          </ul>
        </div>
      </div>
    </div>
  )
}
