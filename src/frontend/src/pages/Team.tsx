import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import Icon from '../Icon'
import { api } from '../api'
import { Organization, User } from '../types'
import StatusBadge from '../components/StatusBadge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import SelectField from '../components/SelectField'
import { email, Field, need, TextField, tin, useForm } from '@/lib/form'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

export const ROLES: { value: string; label: string; what: string }[] = [
  { value: 'viewer', label: 'Viewer', what: 'Sees everything, changes nothing' },
  { value: 'clerk', label: 'Clerk', what: 'Uploads invoices and records' },
  { value: 'manager', label: 'Manager', what: 'Resolves exceptions' },
  { value: 'controller', label: 'Controller', what: 'Approves payments, invites clerks' },
  { value: 'admin', label: 'Admin', what: 'Everything, including team and settings' },
]

const SUGGESTED = ['Owner', 'Finance manager', 'Accounts executive', 'Purchasing manager', 'Storekeeper', 'Quality inspector']

function CopyLink({ url, note, email }: { url: string; note: string; email: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="rounded-lg border bg-white p-4 text-sm">
      <p className="text-slate-700">{note}</p>
      <div className="mt-2 flex gap-2">
        <Input readOnly value={url} aria-label="One-time link" className="flex-1 min-w-0 text-xs font-mono" onFocus={(e) => e.currentTarget.select()} />
        <Button variant="outline" type="button" onClick={async () => { await navigator.clipboard.writeText(url); setCopied(true) }}>
          <Icon name="copy" size={16} />{copied ? 'Copied' : 'Copy'}
        </Button>
        <Button asChild><a href={`mailto:${encodeURIComponent(email)}?subject=${encodeURIComponent('Your Eunomic link')}&body=${encodeURIComponent(`Hello,\n\nUse this link to choose your password. It works once:\n\n${url}\n`)}`}><Icon name="mail" />Email it</a></Button>
      </div>
    </div>
  )
}

export default function Team({ me, onCompanySaved }: { me: User; onCompanySaved?: () => void }) {
  const [members, setMembers] = useState<User[]>([])
  const [error, setError] = useState('')
  const [link, setLink] = useState<{ url: string; note: string; email: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [company, setCompany] = useState<Organization | null>(null)
  // Set while the "create a position" window is open: who gets the new position once it exists
  const [assign, setAssign] = useState<{ to: (position: string) => void } | null>(null)

  const business = useForm({ name: '', taxId: '' }, (v) => ({ name: need(v.name, 'your business name'), taxId: tin(v.taxId) }))
  const invite = useForm({ email: '', name: '', position: '', role: 'clerk' }, (v) => ({
    email: need(v.email, 'their work email') || email(v.email) || (members.some((m) => m.email.toLowerCase() === v.email.trim().toLowerCase()) && 'This person is already in your team'),
    name: need(v.name, 'their name'),
    position: !v.position && 'Choose a position',
  }))
  const positions = company?.positions ?? SUGGESTED
  const newPosition = useForm({ position: '' }, (v) => ({
    position: need(v.position, 'a position') || (positions.some((p) => p.toLowerCase() === v.position.trim().toLowerCase()) && 'This position already exists'),
  }))

  const myRole = members.find((m) => m.id === me.id)?.role || me.role
  const canInvite = myRole === 'admin' || myRole === 'controller'
  const isAdmin = myRole === 'admin'

  async function load() {
    try {
      setMembers(await api.get<User[]>('/users/'))
      const [org] = await api.get<Organization[]>('/orgs/')
      if (org) { setCompany(org); business.reset({ name: org.name, taxId: org.tax_id || '' }) }
    } catch (e: any) { setError(e.message) }
  }

  const fail = (e: any) => toast.error('That did not work', { description: e.message })

  async function saveCompany() {
    if (!company) return
    try {
      setCompany(await api.put(`/orgs/${company.id}`, { name: business.values.name, tax_id: business.values.taxId.trim().toUpperCase() || null }))
      toast.success('Business details saved'); onCompanySaved?.()
    } catch (err: any) { fail(err) }
  }

  async function savePositions(next: string[]) {
    if (!company) return false
    try { setCompany(await api.put(`/orgs/${company.id}`, { positions: next })); return true } catch (err: any) { fail(err); return false }
  }

  async function createPosition() {
    const position = newPosition.values.position.trim()
    if (!(await savePositions([...positions, position]))) return
    toast.success(`Position "${position}" created`)
    assign?.to(position)
    setAssign(null); newPosition.reset()
  }
  useEffect(() => { load() }, [])

  async function sendInvite() {
    const { email, name, position, role } = invite.values
    setBusy(true); setLink(null)
    try {
      const r = await api.post<{ invite_url: string; emailed: boolean; email_problem: string | null }>('/users/invite', { email: email.trim(), full_name: name.trim(), position, role })
      setLink({ url: r.invite_url, note: r.emailed ? `Invitation emailed to ${email}. You can also send this link yourself:` : `The invitation was not emailed: ${r.email_problem}. Send this one-time link to ${email} yourself:`, email })
      if (r.emailed) toast.warning(`Invitation sent to ${name}`, { description: 'Waiting for them to choose a password.' })
      else toast.warning(`${name} added, but not emailed`, { description: r.email_problem })
      invite.reset()
      load()
    } catch (err: any) { fail(err) } finally { setBusy(false) }
  }

  async function update(m: User, change: Partial<User>) {
    try { await api.put(`/users/${m.id}`, change); toast.success(`${m.full_name} updated`); load() } catch (err: any) { fail(err) }
  }

  async function resetLink(m: User) {
    setLink(null)
    try {
      const r = await api.post<{ url: string; purpose: string }>(`/users/${m.id}/reset-link`)
      setLink({ url: r.url, note: r.purpose === 'invite' ? `New invitation link for ${m.email}:` : `One-time password reset link for ${m.email}:`, email: m.email })
    } catch (err: any) { fail(err) }
  }

  return (
    <div className="space-y-6 max-w-5xl">
      {error && <p role="alert" className="text-sm text-red-700 flex items-start gap-2"><Icon name="alert" size={16} className="mt-0.5" />{error}</p>}

      {company && isAdmin && (
        <Card role="region" className="p-5" aria-labelledby="co-h">
          <h2 id="co-h" className="font-semibold">Your business</h2>
          <form noValidate onSubmit={business.submit(saveCompany)} className="mt-4 grid items-start gap-4 sm:grid-cols-[1fr_1fr_auto]">
            <TextField form={business} name="name" label="Business name" maxLength={255} />
            <TextField form={business} name="taxId" label="Tax identification number (TIN)" hint="Needed to look up and reject e-invoices on MyInvois" />
            <Button type="submit" className="sm:mt-7">Save</Button>
          </form>
        </Card>
      )}

      <Card role="region" className="p-0 overflow-hidden" aria-labelledby="members-h">
        <div className="px-5 py-4 border-b border-slate-200">
          <h2 id="members-h" className="font-semibold text-slate-900">People</h2>
          <p className="text-sm text-slate-500">{members.filter((m) => m.is_active).length} can sign in{members.some((m) => m.invited) && `, ${members.filter((m) => m.invited).length} invited and not signed in yet`}.</p>
        </div>
        <Table>
          <TableHeader className="text-left text-slate-500">
            <TableRow><TableHead className="px-5 py-2">Name</TableHead><TableHead className="px-5 py-2">Position</TableHead><TableHead className="px-5 py-2">Access</TableHead><TableHead className="px-5 py-2">Status</TableHead><TableHead className="px-5 py-2" /></TableRow>
          </TableHeader>
          <TableBody>
            {members.map((m) => (
              <TableRow key={m.id}>
                <TableCell className="px-5 py-3"><div className="font-medium text-slate-900">{m.full_name}{m.id === me.id && <span className="text-slate-500 font-normal"> (you)</span>}</div><div className="text-slate-500">{m.email}</div></TableCell>
                <TableCell className="px-5 py-3">
                  {isAdmin ? (
<SelectField aria-label={`Position of ${m.full_name}`} className="w-48" value={m.position || ''} onValueChange={(position) => update(m, { position })} placeholder="No position"
                      options={[...new Set([...(m.position ? [m.position] : []), ...positions])].map((p) => ({ value: p, label: p }))}
                      action={{ label: 'Create new position…', onSelect: () => setAssign({ to: (position) => update(m, { position }) }) }} />
                  ) : m.position || '—'}
                </TableCell>
                <TableCell className="px-5 py-3">
                  {isAdmin ? (
                    <SelectField aria-label={`Access for ${m.full_name}`} className="w-32" value={m.role} onValueChange={(role) => update(m, { role })} options={ROLES} />
                  ) : <span className="capitalize">{m.role}</span>}
                </TableCell>
                <TableCell className="px-5 py-3"><StatusBadge status={m.is_active ? 'active' : m.invited ? 'invited' : 'turned off'} /></TableCell>
                <TableCell className="px-5 py-3 text-right whitespace-nowrap">
                  {isAdmin && m.id !== me.id && (
                    <>
                      <Button variant="ghost" onClick={() => resetLink(m)}><Icon name="key" size={16} />{m.invited ? 'New link' : 'Reset password'}</Button>
                      {m.is_active && <Button variant="ghost" onClick={() => update(m, { is_active: false })}>Turn off</Button>}
                    </>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>

      {link && <CopyLink {...link} />}

      {canInvite && (
        <Card data-tour="team" role="region" className="p-5" aria-labelledby="invite-h">
          <h2 id="invite-h" className="font-semibold text-slate-900">Add a team member</h2>
          <p className="mt-1 text-sm text-slate-500">They get an email with a link to choose their password.</p>
          <form noValidate onSubmit={invite.submit(sendInvite)} className="mt-4 grid items-start gap-4 sm:grid-cols-2 lg:grid-cols-[1.3fr_1.2fr_1.2fr_9rem_auto]">
            <TextField form={invite} name="email" label="Work email" type="email" />
            <TextField form={invite} name="name" label="Name" maxLength={255} />
            <Field form={invite} name="position" label="Position">
              <SelectField value={invite.values.position} onValueChange={(position) => invite.set({ position })} placeholder="Choose a position" options={positions.map((p) => ({ value: p, label: p }))}
                action={isAdmin ? { label: 'Create new position…', onSelect: () => setAssign({ to: (position) => invite.set({ position }) }) } : undefined} />
            </Field>
            <Field form={invite} name="role" label="Access" hint={ROLES.find((r) => r.value === invite.values.role)?.what}>
              <SelectField value={invite.values.role} onValueChange={(role) => invite.set({ role })} options={ROLES.filter((r) => isAdmin || !['admin', 'controller'].includes(r.value))} />
            </Field>
            <Button type="submit" disabled={busy} className="lg:mt-7"><Icon name="userPlus" />{busy ? 'Adding…' : 'Add and invite'}</Button>
          </form>
        </Card>
      )}

      {isAdmin && company && (
        <Card role="region" className="p-5" aria-labelledby="pos-h">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div><h2 id="pos-h" className="font-semibold">Positions</h2><p className="mt-1 text-sm text-muted-foreground">The job titles you can give people. Removing one here does not change anyone who has it.</p></div>
            <Button variant="outline" onClick={() => setAssign({ to: () => {} })}><Icon name="plus" />Create position</Button>
          </div>
          <ul className="mt-4 flex flex-wrap gap-2">
            {positions.map((p) => (
              <li key={p}><Badge variant="neutral" className="gap-1 py-1 text-sm font-medium">{p}
                <button aria-label={`Remove ${p}`} onClick={() => savePositions(positions.filter((x) => x !== p))} className="rounded p-0.5 hover:bg-slate-200"><Icon name="x" size={12} /></button>
              </Badge></li>
            ))}
          </ul>
        </Card>
      )}

      <Dialog open={!!assign} onOpenChange={(open) => { if (!open) { setAssign(null); newPosition.reset() } }}>
        <DialogContent className="max-w-sm">
          <form noValidate onSubmit={newPosition.submit(createPosition)} className="space-y-4">
            <DialogHeader><DialogTitle>Create a position</DialogTitle><DialogDescription>It is added to the list for everyone you add later.</DialogDescription></DialogHeader>
            <TextField form={newPosition} name="position" label="Position" placeholder="Production planner" maxLength={100} />
            <DialogFooter><Button type="submit">Create position</Button></DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}
