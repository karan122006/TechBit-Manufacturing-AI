import { useState } from 'react'
import { Bar, BarChart, CartesianGrid, Cell, Label, LabelList, Pie, PieChart, XAxis, YAxis } from 'recharts'
import { fmtMoney } from '../types'
import { useApi } from '../useApi'
import { PageKey } from '../Layout'
import Icon from '../Icon'
import ChartCard from '../components/ChartCard'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { ChartConfig, ChartContainer, ChartLegend, ChartLegendContent, ChartTooltip, ChartTooltipContent } from '@/components/ui/chart'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'

// GET /dashboard/overview (backend: services/dashboard_overview.py)
interface QueueItem { id: string; number: string; supplier: string; total: string; currency: string; status: string; reason: string; at_risk: string; due_date: string | null }
interface Slice { key: string; count: number; amount: string }
interface Named { label: string; amount: string }
interface Overview {
  serious: { count: number; at_risk: string }
  needs_decision: { count: number; amount: string; at_risk: string; items: QueueItem[] }
  ready_to_approve: { count: number; amount: string; items: QueueItem[] }
  approved_to_pay: { count: number; amount: string }
  protected: { total: string; held_back: string; rejected: string; under_review: string }
  caught: { label: string; count: number }[]
  clean_rate: { cleared: number; of: number; pct: number | null }
  payments: { overdue_count: number; overdue_amount: string; due_7_count: number; due_7_amount: string }
  invoices_total: number
  records: { suppliers: number; purchase_orders: number; open_purchase_orders: number; open_purchase_orders_amount: string; goods_receipts: number }
  charts: {
    monthly: { month: string; ordered: string; invoiced: string; paid: string }[]
    by_stage: Slice[]; due: Slice[]; top_suppliers: Named[]; at_risk: Named[]
  }
}

interface DashboardProps {
  onNavigate: (page: PageKey, filter?: string) => void
  onOpenReview: (invoiceId: string) => void
}

const STATUS_LABEL: Record<string, string> = {
  exception: 'Problem found', extraction_review: 'Values to confirm', received: 'Not checked yet',
  matching: 'Checking', processing: 'Checking', awaiting_approval: 'Ready to approve',
}
const MONTHLY: ChartConfig = {
  ordered: { label: 'Ordered', color: 'var(--chart-warn)' },
  invoiced: { label: 'Invoiced', color: 'var(--chart-info)' },
  paid: { label: 'Paid', color: 'var(--chart-good)' },
}
const STAGE: Record<string, { label: string; color: string; filter: string }> = {
  paid: { label: 'Paid', color: 'var(--chart-good)', filter: 'paid' },
  approved: { label: 'Approved, to pay', color: 'var(--chart-info)', filter: 'approved' },
  needs_decision: { label: 'Needs a decision', color: 'var(--chart-warn)', filter: 'exception' },
  ready: { label: 'Ready to approve', color: 'var(--chart-ready)', filter: 'awaiting_approval' },
  rejected: { label: 'Rejected', color: 'var(--chart-bad)', filter: 'rejected' },
}
const DUE: Record<string, { label: string; color: string; filter: string }> = {
  overdue: { label: 'Overdue', color: 'var(--chart-bad)', filter: 'overdue' },
  due_7: { label: 'Next 7 days', color: 'var(--chart-warn)', filter: 'due_7' },
  due_30: { label: '8–30 days', color: 'var(--chart-info)', filter: 'due_30' },
  later: { label: 'Later', color: '#94a3b8', filter: 'payables' },
  no_date: { label: 'No due date', color: '#94a3b8', filter: 'payables' },
}

const short = (v: number | string) => Number(v).toLocaleString('en', { notation: 'compact', maximumFractionDigits: 1 })
const monthName = (m: string) => new Date(`${m}-01T00:00:00`).toLocaleDateString('en-MY', { month: 'short', year: '2-digit' })
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

// Horizontal bars, biggest first, value at the tip.
function RankBars({ rows, color, format }: { rows: { label: string; value: number }[]; color: string; format: (v: number) => string }) {
  return (
    <ChartContainer config={{ value: { label: 'Total', color } }} className="aspect-auto w-full" style={{ height: rows.length * 38 + 10 }}>
      <BarChart data={rows} layout="vertical" margin={{ left: 0, right: 56 }} accessibilityLayer>
        <XAxis type="number" hide />
        <YAxis type="category" dataKey="label" width={176} tickLine={false} axisLine={false} tickFormatter={(s: string) => s.replace(/ Sdn Bhd$/, '')} />
        <ChartTooltip content={<ChartTooltipContent hideIndicator formatter={(v) => <b className="tabular-nums">{format(Number(v))}</b>} />} />
        <Bar dataKey="value" fill="var(--color-value)" radius={[0, 4, 4, 0]} maxBarSize={18}>
          <LabelList dataKey="value" position="right" className="fill-foreground" formatter={short} />
        </Bar>
      </BarChart>
    </ChartContainer>
  )
}

export default function Dashboard({ onNavigate, onOpenReview }: DashboardProps) {
  const { data: o, error } = useApi<Overview | null>('/dashboard/overview', null)
  const [months, setMonths] = useState('6')
  const [risk, setRisk] = useState('now')

  if (error) return <Alert variant="destructive">{error}</Alert>
  if (!o) {
    return (
      <div role="status" aria-label="Loading your payables" className="grid sm:grid-cols-2 xl:grid-cols-4 gap-4">
        {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-32" />)}
        <Skeleton className="h-80 sm:col-span-2" /><Skeleton className="h-80 sm:col-span-2" />
      </div>
    )
  }

  const c = o.charts
  const tiles = [
    { label: 'Needs your decision', value: String(o.needs_decision.count), sub: `${fmtMoney(o.needs_decision.at_risk)} at risk`, tone: o.needs_decision.count ? 'text-amber-800' : '', go: () => onNavigate('exceptions', 'open') },
    { label: 'Ready to approve', value: String(o.ready_to_approve.count), sub: `${fmtMoney(o.ready_to_approve.amount)} checked and clean`, tone: '', go: () => onNavigate('invoices', 'awaiting_approval') },
    { label: 'Approved to pay', value: fmtMoney(o.approved_to_pay.amount), sub: `${plural(o.approved_to_pay.count, 'invoice')} · ${o.payments.due_7_count} due in 7 days`, tone: '', go: () => onNavigate('invoices', 'approved') },
    { label: 'Money protected', value: fmtMoney(o.protected.total), sub: `${fmtMoney(o.protected.held_back)} held back · ${fmtMoney(o.protected.rejected)} rejected`, tone: 'text-emerald-700', go: () => onNavigate('exceptions', 'all') },
  ]
  const records: { label: string; value: number; sub: string; page: PageKey }[] = [
    { label: 'Invoices', value: o.invoices_total, sub: `${o.payments.overdue_count} overdue`, page: 'invoices' },
    { label: 'Purchase orders', value: o.records.purchase_orders, sub: `${o.records.open_purchase_orders} open · RM ${short(o.records.open_purchase_orders_amount)}`, page: 'purchase-orders' },
    { label: 'Goods receipts', value: o.records.goods_receipts, sub: 'recorded', page: 'goods-receipts' },
    { label: 'Suppliers', value: o.records.suppliers, sub: 'on file', page: 'suppliers' },
  ]
  const monthly = c.monthly.slice(-Number(months)).map((m) => ({ month: monthName(m.month), ordered: Number(m.ordered), invoiced: Number(m.invoiced), paid: Number(m.paid) }))
  const stages = c.by_stage.filter((s) => s.count > 0)
  const due = c.due.filter((d) => d.key !== 'no_date' || d.count > 0).map((d) => ({ ...d, ...DUE[d.key], value: Number(d.amount) }))
  const riskNow = risk === 'now'
  const riskRows = riskNow ? c.at_risk.map((r) => ({ label: r.label, value: Number(r.amount) })) : o.caught.map((r) => ({ label: r.label, value: r.count }))
  const riskFormat = (v: number) => (riskNow ? fmtMoney(v) : plural(v, 'problem'))

  return (
    <div className="space-y-6">
      {o.serious.count > 0 && (
        <Alert variant="destructive" className="flex flex-wrap items-center justify-between gap-3 border-l-4 border-l-red-600">
          <div>
            <AlertTitle className="flex items-center gap-2 text-base font-semibold"><Icon name="alert" size={20} fill />{plural(o.serious.count, 'serious problem')} to act on first</AlertTitle>
            <AlertDescription>{fmtMoney(o.serious.at_risk)} at risk: possible duplicate, supplier or bank risk, or marked high priority.</AlertDescription>
          </div>
          <Button variant="destructive" onClick={() => onNavigate('exceptions', 'open')}>Act now</Button>
        </Alert>
      )}
      {/* One statement strip: money and decisions on top, the records behind them below */}
      <Card data-tour="dashboard" className="overflow-hidden">
        <div className="grid grid-cols-1 gap-px bg-border sm:grid-cols-2 xl:grid-cols-4">
          {tiles.map((t) => (
            <button key={t.label} onClick={t.go} className="bg-card px-5 py-4 text-left hover:bg-accent">
              <span className="text-sm text-muted-foreground">{t.label}</span>
              <span className={`mt-0.5 block whitespace-nowrap font-display text-2xl font-semibold tabular-nums ${t.tone}`}>{t.value}</span>
              <span className="mt-0.5 block text-xs text-muted-foreground">{t.sub}</span>
            </button>
          ))}
        </div>
        <div className="grid grid-cols-2 gap-px border-t bg-border xl:grid-cols-4">
          {records.map((r) => (
            <button key={r.label} onClick={() => onNavigate(r.page)} className="flex flex-wrap items-baseline gap-x-2 bg-slate-50 px-5 py-2.5 text-left text-sm hover:bg-accent">
              <b className="tabular-nums">{r.value}</b>{r.label}<span className="ml-auto text-xs text-muted-foreground">{r.sub}</span>
            </button>
          ))}
        </div>
      </Card>

      <div className="grid grid-cols-1 xl:grid-cols-5 gap-6">
        <ChartCard className="xl:col-span-3" title="Ordered, invoiced and paid" description="Each month, in RM"
          head={['Month', 'Ordered', 'Invoiced', 'Paid']} rows={monthly.map((m) => [m.month, fmtMoney(m.ordered), fmtMoney(m.invoiced), fmtMoney(m.paid)])}
          empty={monthly.every((m) => !m.ordered && !m.invoiced && !m.paid) ? 'Nothing ordered, invoiced or paid in this period.' : undefined}
          actions={<Tabs value={months} onValueChange={setMonths}><TabsList aria-label="Period"><TabsTrigger value="3">3 months</TabsTrigger><TabsTrigger value="6">6 months</TabsTrigger></TabsList></Tabs>}>
          <ChartContainer config={MONTHLY} className="aspect-auto h-[280px] w-full">
            <BarChart data={monthly} barGap={2} accessibilityLayer>
              <CartesianGrid vertical={false} />
              <XAxis dataKey="month" tickLine={false} axisLine={false} tickMargin={8} />
              <YAxis tickLine={false} axisLine={false} width={48} tickFormatter={short} />
              <ChartTooltip content={<ChartTooltipContent formatter={(v, name) => (
                <span className="flex w-full items-center gap-2">
                  <span className="h-2.5 w-2.5 rounded-sm" style={{ background: MONTHLY[String(name)].color }} />
                  {MONTHLY[String(name)].label}<b className="ml-auto pl-4 tabular-nums">{fmtMoney(Number(v))}</b>
                </span>)} />} />
              <ChartLegend content={<ChartLegendContent />} />
              {Object.keys(MONTHLY).map((k) => <Bar key={k} dataKey={k} fill={`var(--color-${k})`} radius={[4, 4, 0, 0]} barSize={24} />)}
            </BarChart>
          </ChartContainer>
        </ChartCard>

        <ChartCard className="xl:col-span-2" title="Where invoices stand" description="Click a stage to see its invoices"
          head={['Stage', 'Invoices', 'Amount']} rows={stages.map((s) => [STAGE[s.key].label, s.count, fmtMoney(s.amount)])}
          empty={stages.length ? undefined : 'No invoices yet. Upload one on the Invoices page.'}>
          <ChartContainer config={{}} className="mx-auto aspect-square h-[180px]">
            <PieChart accessibilityLayer>
              <ChartTooltip content={<ChartTooltipContent hideLabel hideIndicator formatter={(v, name) => <span>{STAGE[String(name)].label} <b>{v}</b></span>} />} />
              <Pie data={stages} dataKey="count" nameKey="key" innerRadius={56} outerRadius={84} strokeWidth={2} stroke="white"
                className="cursor-pointer" onClick={(s) => onNavigate('invoices', STAGE[s.key].filter)}>
                {stages.map((s) => <Cell key={s.key} fill={STAGE[s.key].color} />)}
                <Label position="center" content={({ viewBox }) => {
                  const { cx = 0, cy = 0 } = viewBox as { cx?: number; cy?: number }
                  return (
                    <text x={cx} y={cy} textAnchor="middle">
                      <tspan x={cx} dy="0.1em" className="fill-foreground text-3xl font-bold">{o.invoices_total}</tspan>
                      <tspan x={cx} dy="1.6em" className="fill-muted-foreground text-xs">invoices</tspan>
                    </text>
                  )
                }} />
              </Pie>
            </PieChart>
          </ChartContainer>
          <ul className="mt-3 text-sm">
            {stages.map((s) => (
              <li key={s.key}>
                <button onClick={() => onNavigate('invoices', STAGE[s.key].filter)} className="flex w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left hover:bg-accent">
                  <span className="h-2.5 w-2.5 rounded-sm" style={{ background: STAGE[s.key].color }} />{STAGE[s.key].label}
                  <b className="ml-auto tabular-nums">{s.count}</b><span className="w-20 text-right text-xs tabular-nums text-muted-foreground">RM {short(s.amount)}</span>
                </button>
              </li>
            ))}
          </ul>
        </ChartCard>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 2xl:grid-cols-3 gap-6">
        <ChartCard title="When money is due" description="Unpaid invoices, in RM. Click a bar to see them"
          head={['Due', 'Invoices', 'Amount']} rows={due.map((d) => [d.label, d.count, fmtMoney(d.value)])}
          empty={due.some((d) => d.value) ? undefined : 'Nothing left to pay.'}>
          <ChartContainer config={{ value: { label: 'Due' } }} className="aspect-auto h-[240px] w-full">
            <BarChart data={due} margin={{ top: 20 }} accessibilityLayer>
              <CartesianGrid vertical={false} />
              <XAxis dataKey="label" tickLine={false} axisLine={false} tickMargin={8} interval={0} />
              <ChartTooltip content={<ChartTooltipContent hideIndicator formatter={(v, _n, item) => <span><b className="tabular-nums">{fmtMoney(Number(v))}</b> · {plural(item.payload.count, 'invoice')}</span>} />} />
              <Bar dataKey="value" radius={[4, 4, 0, 0]} maxBarSize={44} className="cursor-pointer" onClick={(d: any) => onNavigate('invoices', d.filter)}>
                {due.map((d) => <Cell key={d.key} fill={d.color} />)}
                <LabelList dataKey="value" position="top" className="fill-foreground" formatter={short} />
              </Bar>
            </BarChart>
          </ChartContainer>
        </ChartCard>

        <ChartCard title="Problems found" description={riskNow ? 'Money at risk in open exceptions, in RM' : 'Every problem caught before payment'}
          head={['Problem', riskNow ? 'At risk' : 'Found']} rows={riskRows.map((r) => [r.label, riskNow ? fmtMoney(r.value) : r.value])}
          empty={riskRows.length ? undefined : 'None yet.'}
          actions={<Tabs value={risk} onValueChange={setRisk}><TabsList aria-label="Problems shown"><TabsTrigger value="now">At risk</TabsTrigger><TabsTrigger value="all">All found</TabsTrigger></TabsList></Tabs>}>
          <RankBars rows={riskRows} color="var(--chart-bad)" format={riskFormat} />
        </ChartCard>

        <ChartCard title="Biggest suppliers" description="Total invoiced, in RM" className="lg:col-span-2 2xl:col-span-1"
          head={['Supplier', 'Invoiced']} rows={c.top_suppliers.map((s) => [s.label, fmtMoney(s.amount)])} empty={c.top_suppliers.length ? undefined : 'No supplier invoices yet.'}>
          <RankBars rows={c.top_suppliers.map((s) => ({ label: s.label, value: Number(s.amount) }))} color="var(--chart-good)" format={fmtMoney} />
        </ChartCard>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6 items-start">
        <Card className="xl:col-span-2 overflow-hidden">
          <CardHeader className="p-5 pb-3"><CardTitle className="text-base">Needs your decision</CardTitle><CardDescription>Biggest risk first. Open one to see what to pay</CardDescription></CardHeader>
          {o.needs_decision.items.length === 0 ? (
            <p className="px-5 pb-5 text-sm text-muted-foreground">Nothing waiting. Every invoice is either clean or decided.</p>
          ) : (
            <ul className="divide-y border-t">
              {o.needs_decision.items.map((i) => (
                <li key={i.id}>
                  <button onClick={() => onOpenReview(i.id)} className="w-full text-left px-5 py-3.5 hover:bg-accent flex flex-wrap gap-x-4 gap-y-1 items-center">
                    <div className="flex-1 min-w-[220px]">
                      <div className="font-semibold">{i.number} · {i.supplier}</div>
                      <div className="text-sm text-muted-foreground truncate">{i.reason}</div>
                    </div>
                    <Badge variant="warning">{STATUS_LABEL[i.status] || i.status}</Badge>
                    <div className="text-right tabular-nums w-[150px]">
                      <div className="font-semibold">{fmtMoney(i.total)}</div>
                      {Number(i.at_risk) > 0 && <div className="text-xs text-red-700">{fmtMoney(i.at_risk)} at risk</div>}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {o.needs_decision.count > o.needs_decision.items.length && (
            <div className="border-t px-5 py-2"><Button variant="link" className="px-0" onClick={() => onNavigate('exceptions', 'open')}>See all {o.needs_decision.count}</Button></div>
          )}
        </Card>

        <div className="space-y-6">
          <Card className="overflow-hidden">
            <CardHeader className="p-5 pb-3"><CardTitle className="text-base">Ready to approve</CardTitle><CardDescription>All checks passed, soonest due first</CardDescription></CardHeader>
            {o.ready_to_approve.items.length === 0 ? (
              <p className="px-5 pb-5 text-sm text-muted-foreground">No clean invoices waiting.</p>
            ) : (
              <ul className="divide-y border-t">
                {o.ready_to_approve.items.map((i) => (
                  <li key={i.id}>
                    <button onClick={() => onOpenReview(i.id)} className="w-full text-left px-5 py-3 hover:bg-accent flex gap-4 items-center">
                      <div className="flex-1 min-w-0"><div className="font-semibold truncate">{i.number} · {i.supplier}</div><div className="text-sm text-muted-foreground">{i.due_date ? `Due ${i.due_date}` : 'No due date'}</div></div>
                      <div className="font-semibold tabular-nums whitespace-nowrap text-emerald-700">{fmtMoney(i.total)}</div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card>
            <CardHeader className="p-5 pb-3"><CardTitle className="text-base">Cleared with no problems</CardTitle></CardHeader>
            <CardContent className="p-5 pt-0">
              <div className="text-3xl font-bold tabular-nums">{o.clean_rate.pct == null ? '—' : `${o.clean_rate.pct}%`}</div>
              <div className="my-3 h-2 rounded-full bg-muted" aria-hidden="true"><div className="h-2 rounded-full bg-[--chart-good]" style={{ width: `${o.clean_rate.pct || 0}%` }} /></div>
              <p className="text-sm text-muted-foreground">{o.clean_rate.cleared} of {o.clean_rate.of} invoices that reached approval needed no exception. Nothing is ever paid without a person approving it.</p>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
