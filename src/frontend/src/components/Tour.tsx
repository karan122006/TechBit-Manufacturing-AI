import { useEffect, useRef, useState } from 'react'
import { PageKey } from '../Layout'
import Icon from '../Icon'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'

// The seeded sample companies (src/backend/app/demo_data.py and seed.py)
export const DEMO_LOGIN = { email: 'demo@perdana.com', password: 'demo123' }
const DEMO_EMAILS = [DEMO_LOGIN.email, 'admin@precisionauto.com']

// Shown by itself once per browser, to demo users only. Anyone can replay it from the menu.
const SEEN = 'eunomic_tour_seen'
export const tourDue = (email: string) => { try { return DEMO_EMAILS.includes(email) && !localStorage.getItem(SEEN) } catch { return false } }
export const forgetTour = () => { try { localStorage.removeItem(SEEN) } catch { /* storage is off */ } }

// In the order work really flows. Each stop outlines the element marked data-tour="<page>".
const STOPS: { page: PageKey; title: string; what: string; tip: string }[] = [
  { page: 'dashboard', title: 'Overview', what: 'Your day at a glance: what needs a decision, what is ready to approve, what is due, and the money Eunomic protected.', tip: 'Click any number or chart to open the records behind it.' },
  { page: 'suppliers', title: 'Suppliers', what: 'Who you buy from, with their tax ID and email. Invoices are checked against these details.', tip: 'With your own company, start here. You can also import a list from Excel.' },
  { page: 'purchase-orders', title: 'Purchase orders', what: 'What you agreed to buy, and at what price. An invoice that asks for more gets flagged.', tip: 'Save a draft, then press Issue PO when it goes to the supplier.' },
  { page: 'goods-receipts', title: 'Goods receipts', what: 'What arrived, and how much of it passed inspection. This is how you avoid paying for missing or rejected goods.', tip: 'Record each delivery against its purchase order.' },
  { page: 'invoices', title: 'Invoices', what: 'Drop in a PDF or a photo. Eunomic reads the numbers and compares them with the order and the delivery.', tip: 'The tabs below filter by overdue, awaiting approval, paid and more.' },
  { page: 'matching', title: 'Matching', what: 'Puts one invoice next to its order and receipt, line by line, so you can see what agrees.', tip: 'Choose an invoice and press Run matching.' },
  { page: 'review', title: 'Review & approve', what: 'The recommendation for one invoice: how much to pay, how much to hold, and the reason.', tip: 'Read the reason, then approve it or change it. A person always decides.' },
  { page: 'exceptions', title: 'Exceptions', what: 'Every problem found, with the money at risk. Serious ones are marked “Act first”.', tip: 'Press Escalate to send a problem to a teammate, the supplier or anyone else.' },
  { page: 'payments', title: 'Payments', what: 'A record of what you have paid. Eunomic never moves money itself.', tip: 'After your bank sends the transfer, record it here.' },
  { page: 'integrations', title: 'Integrations', what: 'Connect the email account that sends escalations, import from Excel, and export to your accounting software.', tip: 'Connect email first, so invitations and escalations reach people.' },
  { page: 'team', title: 'Team', what: 'Invite colleagues, set what each may do, and give them a position.', tip: 'A clerk can record. Managers and admins decide.' },
]
const START: { page: PageKey; text: string }[] = [
  { page: 'suppliers', text: 'Add your suppliers' }, { page: 'purchase-orders', text: 'Create a purchase order' }, { page: 'goods-receipts', text: 'Record what arrived' },
  { page: 'invoices', text: 'Upload the supplier’s invoice' }, { page: 'review', text: 'Decide what to pay' },
]

interface TourProps { company?: string; onNavigate: (page: PageKey) => void; onClose: () => void }

export default function Tour({ company, onNavigate, onClose }: TourProps) {
  const [at, setAt] = useState(-1) // -1 is the welcome, STOPS.length the ending
  const stop = STOPS[at]
  const title = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    if (!stop) return
    onNavigate(stop.page)
    title.current?.focus({ preventScroll: true })
    // The page may still be loading its data, so keep looking until the element is there
    let el: Element | null = null
    const timer = setInterval(() => {
      el = document.querySelector(`[data-tour="${stop.page}"]`)
      if (!el) return
      clearInterval(timer)
      el.setAttribute('data-tour-on', '')
      el.scrollIntoView({ block: 'nearest' })
    }, 100)
    return () => { clearInterval(timer); el?.removeAttribute('data-tour-on') }
  }, [at])

  function close(page?: PageKey) {
    try { localStorage.setItem(SEEN, '1') } catch { /* storage is off: it will show again */ }
    if (page) onNavigate(page)
    onClose()
  }

  if (!stop) {
    const welcome = at < 0
    return (
      <Dialog open onOpenChange={() => close()}>
        <DialogContent className="max-w-[520px] gap-0 p-0">
          <div className="bg-brand-mint px-7 pb-6 pt-7 text-brand-navy">
            <DialogTitle className="font-display text-[26px] leading-tight">{welcome ? 'Welcome to Eunomic' : 'That is everything'}</DialogTitle>
            <DialogDescription className="mt-2 text-[15px] text-brand-navy">
              {welcome ? `Eunomic checks supplier invoices before you pay them.${company ? ` You are looking at ${company}.` : ''}` : 'This is the order work flows in. Pick one to begin with, or look around on your own.'}
            </DialogDescription>
          </div>
          <div className="px-7 pb-6 pt-5">
            {welcome ? (
              <ol className="space-y-3 text-[15px]">
                {['You record what you ordered and what arrived.', 'Eunomic compares every invoice with both, and finds the problems.', 'You approve, hold or escalate, before any money leaves.'].map((t, i) => (
                  <li key={t} className="flex gap-3"><b className="w-4 shrink-0 font-display text-brand-green">{i + 1}</b>{t}</li>
                ))}
              </ol>
            ) : (
              <ol className="divide-y">
                {START.map((s, i) => (
                  <li key={s.page}>
                    <button onClick={() => close(s.page)} className="group flex min-h-[44px] w-full items-center gap-3 text-left text-[15px] hover:text-brand-green">
                      <b className="w-4 shrink-0 font-display text-brand-green">{i + 1}</b>{s.text}<Icon name="arrowRight" size={16} className="ml-auto text-slate-400 group-hover:text-brand-green" />
                    </button>
                  </li>
                ))}
              </ol>
            )}
            <div className="mt-6 flex items-center justify-between gap-3">
              {welcome ? (
                <><Button variant="ghost" onClick={() => close()}>Skip the tour</Button><Button size="lg" onClick={() => setAt(0)}>Show me around<Icon name="arrowRight" size={16} /></Button></>
              ) : (
                <><p className="text-sm text-muted-foreground">Replay it any time with “Take the tour”.</p><Button onClick={() => close('dashboard')}>Finish</Button></>
              )}
            </div>
          </div>
        </DialogContent>
      </Dialog>
    )
  }

  return (
    <section role="dialog" aria-labelledby="tour-h" aria-describedby="tour-d" className="fixed inset-x-3 bottom-3 z-40 rounded-lg bg-brand-navy p-5 text-white shadow-2xl sm:left-auto sm:right-5 sm:bottom-5 sm:w-[400px]">
      <div className="flex items-center justify-between gap-3">
        <h2 id="tour-h" ref={title} tabIndex={-1} className="text-lg font-semibold outline-none">{stop.title}</h2>
        <span className="text-sm tabular-nums text-slate-300">{at + 1} of {STOPS.length}</span>
      </div>
      <div id="tour-d" className="mt-1.5 space-y-2 text-[15px] leading-relaxed">
        <p>{stop.what}</p>
        <p className="text-brand-mint">{stop.tip}</p>
      </div>
      <div className="mt-4 h-1 bg-white/15" aria-hidden="true"><div className="h-full bg-brand-mint transition-[width] duration-300" style={{ width: `${((at + 1) / STOPS.length) * 100}%` }} /></div>
      <div className="mt-3 flex items-center gap-2">
        <Button variant="ghost" className="-ml-3 text-slate-300 hover:bg-white/10 hover:text-white" onClick={() => close()}>Skip the tour</Button>
        <Button variant="ghost" className="ml-auto text-white hover:bg-white/10 hover:text-white" onClick={() => setAt(at - 1)}>Back</Button>
        <Button className="bg-brand-mint text-brand-navy hover:bg-white" onClick={() => setAt(at + 1)}>{at + 1 < STOPS.length ? 'Next' : 'Finish'}</Button>
      </div>
    </section>
  )
}
