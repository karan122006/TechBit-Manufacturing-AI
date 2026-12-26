import { useEffect, useState } from 'react'
import { api } from '../api'

interface Sub { state: string; paid_until: string | null; days_left: number | null; read_only: boolean; price_usd_month: number; read_only_from: string | null }

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString('en-MY', { day: 'numeric', month: 'short', year: 'numeric' }) : '')

// Shown only when something about the subscription needs attention.
export default function SubscriptionBanner() {
  const [s, setS] = useState<Sub | null>(null)
  useEffect(() => { api.get<Sub>('/orgs/subscription').then(setS).catch(() => setS(null)) }, [])
  if (!s) return null
  let text = ''
  let tone = 'bg-amber-50 border-amber-200 text-amber-900'
  if (s.read_only) {
    text = `Your subscription has ${s.state === 'cancelled' ? 'ended' : 'lapsed'}. Everything stays readable and exportable; renew to add or change records.`
    tone = 'bg-red-50 border-red-200 text-red-900'
  } else if (s.state === 'grace') {
    text = `Payment is overdue. TechBit becomes read-only on ${day(s.read_only_from)} unless the subscription is renewed.`
  } else if (s.state === 'trial' && s.days_left != null && s.days_left <= 5) {
    text = `Your free trial ends ${s.days_left <= 0 ? 'today' : `in ${s.days_left} day${s.days_left === 1 ? '' : 's'}`} (US$${s.price_usd_month} a month after that).`
  } else {
    return null
  }
  return (
    <div role="status" className={`mb-6 rounded-lg border px-4 py-3 text-sm ${tone}`}>
      {text} <span className="whitespace-nowrap">Contact TechBit to renew.</span>
    </div>
  )
}
