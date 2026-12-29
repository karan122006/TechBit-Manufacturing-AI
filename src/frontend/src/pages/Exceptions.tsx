import { FormEvent, useEffect, useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import Icon from '../Icon'
import EscalateDialog from '../components/EscalateDialog'
import { ExceptionItem, Invoice, User, fmtMoney } from '../types'
import StatusBadge from '../components/StatusBadge'
import { PageKey } from '../Layout'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

interface ExceptionsProps {
  user: User
  filter?: string
  onNavigate: (page: PageKey, filter?: string) => void
}

export default function Exceptions({ user, filter, onNavigate }: ExceptionsProps) {
  const [exceptions, setExceptions] = useState<ExceptionItem[]>([])
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [view, setView] = useState(filter || 'all')
  const [escalating, setEscalating] = useState<ExceptionItem | null>(null)
  const [searchText, setSearchText] = useState('')
  const [error, setError] = useState('')
  const [notDuplicate, setNotDuplicate] = useState<ExceptionItem | null>(null)
  const [comment, setComment] = useState('')

  useEffect(() => {
    setView(filter || 'all')
  }, [filter])

  useEffect(() => {
    loadData()
  }, [])

  async function loadData() {
    try {
      const [exList, invList] = await Promise.all([
        api.get<ExceptionItem[]>('/exceptions'),
        api.get<Invoice[]>('/invoices'),
      ])
      setExceptions(exList)
      setInvoices(invList)
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function handleAction(exc: ExceptionItem, action: string, comment?: string) {
    try {
      const params = new URLSearchParams()
      params.append('action', action)
      if (comment) params.append('comment', comment)
      await api.post(`/exceptions/${exc.id}/actions?${params.toString()}`, {})
      const number = invoices.find((i) => i.id === exc.invoice_id)?.invoice_number
      if (action === 'reject') toast.error(`Invoice ${number} rejected`, { description: 'It will not be paid.' })
      else toast.success(`Fixed: ${exc.type.replace(/_/g, ' ')} on ${number}`)
      await loadData()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    }
  }

  function submitNotDuplicate(e: FormEvent) {
    e.preventDefault()
    if (!notDuplicate) return
    handleAction(notDuplicate, 'not_duplicate', comment.trim())
    setNotDuplicate(null)
    setComment('')
  }

  const isOpen = (e: ExceptionItem) => e.status !== 'resolved' && e.status !== 'rejected'
  const mine = exceptions.filter((e) => isOpen(e) && e.escalated_to_id === user.id)
  const inView = view === 'mine' ? mine : view === 'open' ? exceptions.filter(isOpen) : exceptions
  const visible = [...inView].sort((a, b) => Number(b.serious) - Number(a.serious)).filter((e) => {
    if (!searchText.trim()) return true
    const q = searchText.toLowerCase()
    return e.type.toLowerCase().includes(q) || (e.reason || '').toLowerCase().includes(q)
  })

  return (
    <div className="space-y-4">
      {error && <Alert variant="destructive">{error}</Alert>}

      <div className="flex flex-wrap gap-2 items-center justify-between">
        <Tabs value={view} onValueChange={setView}>
          <TabsList aria-label="Filter exceptions">
            <TabsTrigger value="open">Open</TabsTrigger><TabsTrigger value="mine">Escalated to me{mine.length > 0 && ` (${mine.length})`}</TabsTrigger><TabsTrigger value="all">All</TabsTrigger>
          </TabsList>
        </Tabs>
        <Input
          type="text"
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
          placeholder="Filter by type or reason (e.g. impersonation, bank)..."
          className="text-xs w-72"
        />
      </div>

      <Card data-tour="exceptions" className="overflow-x-auto">
        <Table>
          <TableHeader className="bg-slate-50 text-slate-600 text-xs">
            <TableRow>
              <TableHead className="px-4 py-3">Type</TableHead>
              <TableHead className="px-4 py-3">Invoice</TableHead>
              <TableHead className="px-4 py-3">At risk</TableHead>
              <TableHead className="px-4 py-3">Reason &amp; Recommended Action</TableHead>
              <TableHead className="px-4 py-3">Status</TableHead>
              <TableHead className="px-4 py-3">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {visible.length === 0 ? (
              <TableRow><TableCell colSpan={6} className="px-4 py-8 text-center text-slate-500">No exceptions match this view.</TableCell></TableRow>
            ) : (
              visible.map((exc) => {
                const isSupplierExc = ['unknown_supplier', 'supplier_mismatch', 'bank_detail_change'].includes(exc.type)
                return (
                  <TableRow key={exc.id} className={`[&>*]:align-top ${exc.serious ? 'bg-red-50/70 shadow-[inset_4px_0_0_#B5372D] hover:bg-red-50' : ''}`}>
                    <TableCell className="px-4 py-3">
                      <Badge variant={isSupplierExc ? 'destructive' : 'neutral'} className="whitespace-nowrap">
                        {exc.type.replace(/_/g, ' ')}
                      </Badge>
                      {exc.serious && <div className="mt-2 flex items-center gap-1 text-xs font-semibold text-red-700"><Icon name="alert" size={14} />Act first</div>}
                    </TableCell>
                    <TableCell className="px-4 py-3 text-slate-600 whitespace-nowrap">
                      {invoices.find((i) => i.id === exc.invoice_id)?.invoice_number || exc.invoice_id.slice(0, 8)}
                    </TableCell>
                    <TableCell className="px-4 py-3 text-red-600 font-semibold whitespace-nowrap">{fmtMoney(exc.amount_at_risk)}</TableCell>
                    <TableCell className="px-4 py-3 min-w-60 max-w-md">
                      <p className="text-sm font-medium text-slate-900 whitespace-pre-wrap">{exc.reason}</p>
                      {exc.recommended_resolution && (
                        <p className="mt-1 text-xs text-slate-500">Recommended: {exc.recommended_resolution}</p>
                      )}
                    </TableCell>
                    <TableCell className="px-4 py-3 whitespace-nowrap">
                      <StatusBadge status={exc.status} />
                      {exc.escalated_to_name && isOpen(exc) ? (
                        <div className="mt-1 max-w-40 whitespace-normal text-xs text-slate-600">
                          With {exc.escalated_to_id === user.id ? 'you' : exc.escalated_to_name}
                          {exc.priority && <span className={`block font-semibold capitalize ${{ high: 'text-red-700', medium: 'text-amber-800', low: 'text-sky-800' }[exc.priority]}`}>{exc.priority} priority</span>}
                        </div>
                      ) : exc.assigned_role && <div className="mt-1 text-[11px] font-medium text-slate-500">Role: {exc.assigned_role}</div>}
                    </TableCell>
                    <TableCell className="px-4 py-3">
                      <div className="flex min-w-36 flex-wrap gap-1.5">
                      {isOpen(exc) && (
                        exc.type === 'duplicate_invoice' ? (
                          <Button variant="success" size="sm" onClick={() => setNotDuplicate(exc)}><Icon name="tick" />Not a duplicate</Button>
                        ) : (
                          <Button variant="success" size="sm" onClick={() => handleAction(exc, 'approve')}><Icon name="tick" />Approve</Button>
                        )
                      )}
                      {isOpen(exc) && (
                        <>
                          <Button variant="warning" size="sm" onClick={() => setEscalating(exc)}><Icon name="send" />Escalate</Button>
                          <Button variant="danger" size="sm" onClick={() => handleAction(exc, 'reject')}><Icon name="x" />Reject</Button>
                        </>
                      )}
                      </div>
                    </TableCell>
                  </TableRow>
                )
              })
            )}
          </TableBody>
        </Table>
      </Card>

      {escalating && (
        <EscalateDialog exc={escalating} invoice={invoices.find((i) => i.id === escalating.invoice_id)} me={user}
          onClose={() => setEscalating(null)} onDone={loadData} onAddTeam={() => onNavigate('team')} onConnectEmail={() => onNavigate('integrations')} />
      )}

      <Dialog open={!!notDuplicate} onOpenChange={(open) => { if (!open) setNotDuplicate(null) }}>
        <DialogContent>
          <form onSubmit={submitNotDuplicate} className="space-y-4">
            <DialogHeader>
              <DialogTitle>Not a duplicate?</DialogTitle>
              <DialogDescription>Say why, for the audit trail. Only a controller or admin can do this.</DialogDescription>
            </DialogHeader>
            <Textarea aria-label="Reason" value={comment} onChange={(e) => setComment(e.target.value)} required placeholder="e.g. Second delivery on the same PO" />
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setNotDuplicate(null)}>Cancel</Button>
              <Button type="submit" variant="success" disabled={!comment.trim()}>Mark as not a duplicate</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}
