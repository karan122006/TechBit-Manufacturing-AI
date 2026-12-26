import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import Icon from '../Icon'
import { ExceptionItem, Invoice, Supplier, User } from '../types'
import { useApi } from '../useApi'
import SelectField from './SelectField'
import { email, Field, need, TextField, useForm } from '@/lib/form'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'

interface Sent { to: string; name: string; subject: string; body: string; emailed: boolean; email_problem: string | null }
interface Props { exc: ExceptionItem; invoice?: Invoice; me: User; onClose: () => void; onDone: () => void; onAddTeam: () => void; onConnectEmail: () => void }

const PRIORITY = [
  { value: 'high', label: 'High', on: 'border-red-500 bg-red-50 text-red-800', dot: 'bg-red-500' },
  { value: 'medium', label: 'Medium', on: 'border-amber-500 bg-amber-50 text-amber-900', dot: 'bg-amber-500' },
  { value: 'low', label: 'Low', on: 'border-sky-500 bg-sky-50 text-sky-800', dot: 'bg-sky-500' },
]

export default function EscalateDialog({ exc, invoice, me, onClose, onDone, onAddTeam, onConnectEmail }: Props) {
  const team = useApi<User[]>('/users/', [])
  const suppliers = useApi<Supplier[]>('/suppliers/', [])
  const number = invoice?.invoice_number || ''
  const mates = team.data.filter((m) => (m.is_active || m.invited) && m.id !== me.id)

  const [busy, setBusy] = useState(false)
  const form = useForm({
    kind: 'team', userId: '', supplierId: invoice?.supplier_id || '', name: '', email: '', priority: '',
    subject: `Invoice ${number}: ${exc.type.replace(/_/g, ' ')}`, issue: exc.reason, fix: exc.recommended_resolution || '',
  }, (v) => ({
    userId: v.kind === 'team' && !v.userId && 'Choose who should fix this',
    priority: v.kind === 'team' && !v.priority && 'Choose a priority',
    supplierId: v.kind === 'supplier' && !v.supplierId && 'Choose a supplier',
    name: v.kind === 'other' && need(v.name, 'their name'),
    email: v.kind !== 'team' && (need(v.email, 'their email') || email(v.email)),
    subject: need(v.subject, 'a subject'), issue: need(v.issue, 'what the issue is'), fix: need(v.fix, 'what they should fix'),
  }))
  const { kind, userId, supplierId, priority } = form.values
  const supplierEmail = (id: string) => suppliers.data.find((s) => s.id === id)?.contact_email || ''
  const [unsent, setUnsent] = useState<Sent | null>(null)


  async function send() {
    const v = form.values
    setBusy(true)
    try {
      const r = await api.post<Sent>(`/exceptions/${exc.id}/escalate`, {
        kind, subject: v.subject, issue: v.issue, fix: v.fix,
        ...(kind === 'team' ? { user_id: userId, priority } : { name: kind === 'supplier' ? suppliers.data.find((s) => s.id === supplierId)?.display_name : v.name, email: v.email.trim() }),
      })
      onDone()
      const icon = <Icon name="send" size={22} fill />
      if (r.emailed) {
        toast.warning(`Escalated to ${r.name}`, { icon, description: `Email sent to ${r.to}. Waiting for them to act.` })
        onClose()
      } else {
        toast.warning(`Escalated to ${r.name}, but not emailed`, { icon, description: r.email_problem })
        setUnsent(r)
      }
    } catch (err: any) { toast.error('Not escalated', { description: err.message }) } finally { setBusy(false) }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose() }}>
      <DialogContent className="max-h-[92vh] max-w-xl overflow-y-auto">
        {unsent ? (
          <div className="space-y-4">
            <DialogHeader>
              <DialogTitle>Send this to {unsent.name}</DialogTitle>
              <DialogDescription>The problem is escalated, but the email did not go out: {unsent.email_problem}. Send it from your own email, or connect an account so Eunomic can.</DialogDescription>
            </DialogHeader>
            <div className="rounded-lg border bg-muted/50 p-4 text-sm">
              <p><b>To:</b> {unsent.to}</p>
              <p><b>Subject:</b> {unsent.subject}</p>
              <p className="mt-3 max-h-64 overflow-y-auto whitespace-pre-wrap">{unsent.body}</p>
            </div>
            <DialogFooter className="flex-wrap gap-2 sm:space-x-0">
              <Button variant="ghost" onClick={onConnectEmail}><Icon name="plug" />Connect email</Button>
              <Button variant="outline" onClick={async () => { await navigator.clipboard.writeText(unsent.body); toast.success('Message copied') }}><Icon name="copy" />Copy message</Button>
              <Button asChild><a href={`mailto:${encodeURIComponent(unsent.to)}?subject=${encodeURIComponent(unsent.subject)}&body=${encodeURIComponent(unsent.body)}`}><Icon name="mail" />Open in email app</a></Button>
            </DialogFooter>
          </div>
        ) : (
          <form noValidate onSubmit={form.submit(send)} className="space-y-4">
            <DialogHeader>
              <DialogTitle>Escalate invoice {number}</DialogTitle>
              <DialogDescription>Choose who should fix this. They get an email with the issue and what to do.</DialogDescription>
            </DialogHeader>

            <Tabs value={kind} onValueChange={(k) => form.set({ kind: k, email: k === 'supplier' ? supplierEmail(supplierId) : '' })}>
              <TabsList aria-label="Escalate to" className="grid w-full grid-cols-3">
                <TabsTrigger value="team">Team member</TabsTrigger><TabsTrigger value="supplier">Supplier</TabsTrigger><TabsTrigger value="other">Someone else</TabsTrigger>
              </TabsList>
            </Tabs>

            {kind === 'team' && (
              <>
                <Field form={form} name="userId" label="Team member"
                  hint={mates.find((m) => m.id === userId)?.invited ? 'Invited, not signed in yet. They still get the email.' : mates.find((m) => m.id === userId)?.email}>
                  <SelectField value={userId} onValueChange={(id) => form.set({ userId: id })} placeholder={mates.length || team.loading ? 'Choose a person' : 'No one else in your team yet'}
                    options={mates.map((m) => ({ value: m.id, label: `${m.full_name}, ${m.position || m.role}${m.invited ? ' (invited)' : ''}` }))}
                    action={{ label: 'Add a team member…', onSelect: onAddTeam }} />
                </Field>
                <fieldset aria-describedby="priority-note">
                  <legend className="text-sm font-medium leading-none">Priority</legend>
                  <div className="mt-2 grid grid-cols-3 gap-2">
                    {PRIORITY.map((p) => (
                      <label key={p.value} className={`flex cursor-pointer items-center justify-center gap-2 rounded-md border py-2 text-sm font-medium has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring ${priority === p.value ? p.on : 'text-muted-foreground hover:bg-accent'}`}>
                        <input type="radio" name="priority" value={p.value} checked={priority === p.value} aria-invalid={!!form.problem('priority')} onChange={() => form.set({ priority: p.value })} className="sr-only" />
                        <span className={`h-2.5 w-2.5 rounded-full ${p.dot}`} />{p.label}
                      </label>
                    ))}
                  </div>
                  <p id="priority-note" className="mt-1.5 text-xs font-medium text-red-700">{form.problem('priority')}</p>
                </fieldset>
              </>
            )}
            {kind !== 'team' && (
              <div className="grid items-start gap-4 sm:grid-cols-2">
                {kind === 'supplier' ? (
                  <Field form={form} name="supplierId" label="Supplier">
                    <SelectField value={supplierId} onValueChange={(id) => form.set({ supplierId: id, email: supplierEmail(id) })} placeholder="Choose a supplier" options={suppliers.data.map((s) => ({ value: s.id, label: s.display_name }))} />
                  </Field>
                ) : <TextField form={form} name="name" label="Name" maxLength={255} />}
                <TextField form={form} name="email" label="Email" type="email" />
              </div>
            )}

            <TextField form={form} name="subject" label="Subject" maxLength={200} />
            <Field form={form} name="issue" label="What the issue is"><Textarea rows={3} maxLength={4000} value={form.values.issue} onChange={(e) => form.set({ issue: e.target.value })} /></Field>
            <Field form={form} name="fix" label="What to fix"><Textarea rows={3} maxLength={4000} value={form.values.fix} onChange={(e) => form.set({ fix: e.target.value })} /></Field>

            <DialogFooter className="gap-2 sm:space-x-0">
              <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
              <Button type="submit" disabled={busy}><Icon name="send" />{busy ? 'Sending…' : 'Escalate and send'}</Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
