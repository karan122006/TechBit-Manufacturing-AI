import { useState } from 'react'
import Icon from '../Icon'
import { fmtMoney } from '../types'

// The sign-in page's example: one real rule set (pay for what passed, at the agreed price) that people can play with.
const ORDERED = 1000
const AGREED = 11

export function check(passed: number, price: number, newBank: boolean) {
  const billed = ORDERED * price
  const pay = newBank ? 0 : passed * AGREED
  const why: string[] = []
  if (newBank) why.push('The bank account is new. Call the supplier before paying anything.')
  if (passed < ORDERED) why.push(`${(ORDERED - passed).toLocaleString()} of ${ORDERED.toLocaleString()} brackets did not pass inspection.`)
  if (price > AGREED) why.push(`Each bracket is billed ${fmtMoney(price - AGREED)} above the agreed price.`)
  return { billed, pay, hold: billed - pay, why }
}

function Slider({ id, label, value, shown, ...range }: { id: string; label: string; value: number; shown: string; min: number; max: number; step: number; onChange: (v: number) => void }) {
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 text-sm"><label htmlFor={id}>{label}</label><b className="whitespace-nowrap tabular-nums">{shown}</b></div>
      <input id={id} type="range" {...range} value={value} aria-valuetext={shown} onChange={(e) => range.onChange(Number(e.target.value))} className="mt-1 h-7 w-full cursor-pointer accent-brand-green" />
    </div>
  )
}

export default function PaymentCheck() {
  const [passed, setPassed] = useState(600)
  const [price, setPrice] = useState(AGREED)
  const [newBank, setNewBank] = useState(false)
  const { billed, pay, hold, why } = check(passed, price, newBank)
  const share = (pay / billed) * 100

  return (
    <section aria-labelledby="check-h" className="hidden flex-col justify-center bg-brand-mint px-10 py-12 text-brand-navy lg:flex xl:px-16">
      <div className="mx-auto w-full max-w-[560px]">
        <h2 id="check-h" className="text-[34px] font-semibold leading-[1.12] tracking-tight xl:text-[40px]">Pay for what arrived, not for what was billed.</h2>
        <p className="mt-3 max-w-[46ch] text-[15px]">Move the sliders. Eunomic makes this check on every supplier invoice before money leaves.</p>

        {/* A supplier invoice, torn off at the bottom */}
        <div className="mt-8 bg-white px-7 pb-10 pt-6 [mask:conic-gradient(from_-45deg_at_bottom,#0000,#000_1deg_89deg,#0000_90deg)_50%/16px_100%]">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 border-b-2 border-brand-navy pb-3">
            <span className="font-display text-lg font-semibold">Berjaya Precision Parts</span><span className="text-sm">Invoice INV-88214</span>
          </div>
          <div className="flex justify-between gap-4 py-3 text-sm tabular-nums"><span>{ORDERED.toLocaleString()} steel brackets, ordered at {fmtMoney(AGREED)}</span><b className="whitespace-nowrap">{fmtMoney(billed)}</b></div>

          <div className="grid gap-x-8 gap-y-3 border-t border-slate-200 pt-4 sm:grid-cols-2">
            <Slider id="passed" label="Passed inspection" value={passed} shown={passed.toLocaleString()} min={0} max={ORDERED} step={50} onChange={setPassed} />
            <Slider id="price" label="Invoice price" value={price} shown={fmtMoney(price)} min={AGREED} max={14} step={0.25} onChange={setPrice} />
          </div>
          <label className="mt-2 flex cursor-pointer items-center gap-2.5 py-1 text-sm">
            <input type="checkbox" checked={newBank} onChange={(e) => setNewBank(e.target.checked)} className="h-4 w-4 accent-brand-green" />The supplier sent a new bank account
          </label>

          <div className="mt-5 flex h-3 gap-0.5" aria-hidden="true">
            <span className="bg-brand-green transition-[width] duration-300" style={{ width: `${share}%` }} />
            <span className="flex-1 bg-amber-500" />
          </div>
          <dl aria-live="polite" className="mt-3 flex justify-between gap-4 font-display tabular-nums">
            <div><dt className="text-sm">Pay now</dt><dd className="text-2xl font-semibold text-brand-green xl:text-[28px]">{fmtMoney(pay)}</dd></div>
            <div className="text-right"><dt className="text-sm">Hold</dt><dd className="text-2xl font-semibold text-amber-700 xl:text-[28px]">{fmtMoney(hold)}</dd></div>
          </dl>
          <ul className="mt-4 min-h-[84px] space-y-1.5 text-sm">
            {why.map((w) => <li key={w} className="flex items-start gap-2"><Icon name="alert" className="mt-px text-amber-700" />{w}</li>)}
            {!why.length && <li className="flex items-start gap-2"><Icon name="check" className="mt-px text-brand-green" />Order, delivery and price all agree. Safe to pay in full.</li>}
          </ul>
        </div>
      </div>
    </section>
  )
}
