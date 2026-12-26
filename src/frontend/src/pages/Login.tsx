import { FormEvent, useState } from 'react'
import Icon, { LogoMark } from '../Icon'

interface LoginProps {
  onLogin: (email: string, password: string) => Promise<void>
}

export default function Login({ onLogin }: LoginProps) {
  const [email, setEmail] = useState('admin@precisionauto.com')
  const [password, setPassword] = useState('admin123')
  const [show, setShow] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setLoading(true)
    setError('')
    try {
      await onLogin(email, password)
    } catch (err: any) {
      setError(err.message || 'Sign-in failed. Check your email and password.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] bg-white">
      {/* Sign-in */}
      <div className="flex flex-col px-6 sm:px-12 py-8">
        <div className="flex items-center gap-2.5">
          <LogoMark />
          <span className="text-[15px] font-semibold tracking-tight text-slate-900">TechBit</span>
        </div>

        <div className="flex-1 flex items-center">
          <div className="w-full max-w-[380px] mx-auto py-12">
            <h1 className="text-[28px] font-semibold tracking-tight text-slate-900">Sign in</h1>
            <p className="mt-2 text-[15px] text-slate-500">Supplier invoices, checked before you pay.</p>

            <form onSubmit={handleSubmit} className="mt-8 space-y-5" noValidate>
              <div className="space-y-1.5">
                <label htmlFor="email" className="block text-sm font-medium text-slate-800">Work email</label>
                <input id="email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)}
                  required className="w-full px-3.5 text-[15px] !min-h-[44px]" />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="password" className="block text-sm font-medium text-slate-800">Password</label>
                <div className="relative">
                  <input id="password" type={show ? 'text' : 'password'} autoComplete="current-password" value={password}
                    onChange={(e) => setPassword(e.target.value)} required
                    aria-invalid={!!error} aria-describedby={error ? 'login-error' : undefined}
                    className="w-full pl-3.5 pr-12 text-[15px] !min-h-[44px]" />
                  <button type="button" onClick={() => setShow((s) => !s)} aria-label={show ? 'Hide password' : 'Show password'}
                    className="absolute right-1 top-1 h-9 w-9 grid place-items-center rounded-md text-slate-500 hover:text-slate-900 hover:bg-slate-100">
                    <Icon name={show ? 'eyeOff' : 'eye'} />
                  </button>
                </div>
              </div>

              {error && (
                <p id="login-error" role="alert" className="text-sm text-red-700 flex items-start gap-2">
                  <Icon name="alert" size={16} className="mt-0.5" />{error}
                </p>
              )}

              <button type="submit" disabled={loading} className="btn-primary w-full !min-h-[46px] text-[15px]">
                {loading
                  ? <><span className="h-4 w-4 rounded-full border-2 border-white/40 border-t-white animate-spin" aria-hidden="true" />Signing in…</>
                  : <>Continue<Icon name="arrowRight" size={16} /></>}
              </button>
            </form>

            <p className="mt-6 text-sm text-slate-500">
              Demo account is filled in for you: <span className="text-slate-700">admin@precisionauto.com</span>
            </p>
          </div>
        </div>

        <p className="text-xs text-slate-500">Nothing is paid without a person approving it.</p>
      </div>

      {/* What it does */}
      <div className="hidden lg:flex relative bg-slate-950 text-white px-14 py-12 flex-col justify-center overflow-hidden">
        <div className="max-w-[520px]">
          <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-slate-300">Before money leaves</p>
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

          <ul className="mt-10 grid grid-cols-3 gap-6 text-sm text-slate-300">
            <li><div className="font-semibold text-white">Three-way match</div><div className="mt-1">Invoice, PO and goods receipt, line by line</div></li>
            <li><div className="font-semibold text-white">Tax by country</div><div className="mt-1">Rates checked against local rules</div></li>
            <li><div className="font-semibold text-white">Audit trail</div><div className="mt-1">Every decision recorded, tamper-evident</div></li>
          </ul>
        </div>
      </div>
    </div>
  )
}
