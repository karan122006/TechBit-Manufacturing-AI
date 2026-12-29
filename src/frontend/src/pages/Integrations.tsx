import { DragEvent, useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import Icon from '../Icon'
import SelectField from '../components/SelectField'
import { User, fmtMoney } from '../types'
import { useApi } from '../useApi'
import { checkFiles } from '@/lib/files'
import { email, Field, need, TextField, useForm } from '@/lib/form'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Separator } from '@/components/ui/separator'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const fail = (title: string) => (e: any) => { toast.error(title, { description: e.message }) }

// ---------------------------------------------------------------- email

interface EmailAccount { connected: boolean; own_account: boolean; host?: string; port?: number; username?: string; from_email?: string }

const PROVIDERS: Record<string, { label: string; host: string; help: string }> = {
  gmail: { label: 'Gmail or Google Workspace', host: 'smtp.gmail.com', help: 'Your normal Google password will not work. Turn on 2-Step Verification, create a 16-letter app password at myaccount.google.com/apppasswords, and paste it below.' },
  microsoft: { label: 'Microsoft 365 (work account)', host: 'smtp.office365.com', help: 'Your Microsoft 365 admin must allow "Authenticated SMTP" for this mailbox. Personal Outlook.com accounts do not support this.' },
  zoho: { label: 'Zoho Mail', host: 'smtp.zoho.com', help: 'Create an app password in Zoho under Security, App Passwords.' },
  other: { label: 'Another provider', host: '', help: 'Your email provider lists these under "SMTP settings".' },
}

function EmailCard({ admin }: { admin: boolean }) {
  const account = useApi<EmailAccount | null>('/orgs/email-account', null)
  const a = account.data
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const form = useForm({ provider: 'gmail', address: '', password: '', host: '', port: '587', username: '' }, (v) => ({
    address: need(v.address, 'the email address to send from') || email(v.address),
    password: need(v.password, 'the app password')
      || (v.provider === 'gmail' && !/^[a-z]{16}$/i.test(v.password.replace(/\s/g, '')) && 'This is not a Google app password. An app password is 16 letters; your normal Google password will not work here.'),
    host: v.provider === 'other' && (need(v.host, 'the server name') || (!/^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/.test(v.host.trim()) && 'Enter a server name like smtp.yourcompany.com')),
  }))
  const { provider } = form.values

  // Saving sends a real message first, so "connected" always means it works
  async function connect(body: object) {
    setBusy(true)
    try {
      const r = await api.put<EmailAccount>('/orgs/email-account', body)
      account.setData(r); setEditing(false); form.reset()
      toast.success('Email is working', { description: `A test message was sent to ${r.from_email}.` })
    } catch (e: any) { fail('Email did not work')(e) } finally { setBusy(false) }
  }

  function submit() {
    const v = form.values
    const other = v.provider === 'other'
    connect({
      host: other ? v.host.trim() : PROVIDERS[v.provider].host, port: other ? Number(v.port) : 587,
      username: (other && v.username.trim()) || v.address.trim(), password: v.password, from_email: v.address.trim(),
    })
  }

  async function disconnect() {
    try { account.setData(await api.del('/orgs/email-account')); toast.info('Email disconnected', { description: 'Escalations and invitations are no longer emailed.' }) } catch (e) { fail('Not disconnected')(e) }
  }

  if (account.error) return <Alert variant="destructive">{account.error}</Alert>
  if (!a) return <Skeleton className="h-64" />
  const showForm = admin && (editing || !a.connected)
  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center gap-3">
          <CardTitle className="text-lg">Email account</CardTitle>
          <Badge variant={a.connected ? 'success' : 'danger'}>{a.connected ? 'Connected' : 'Not connected'}</Badge>
        </div>
        <CardDescription>Eunomic sends escalations, team invitations and password links from this account.</CardDescription>
      </CardHeader>
      <CardContent>
        {!a.connected && !admin && <p className="text-sm">Ask an admin to connect an email account. Until then you can copy each message and send it yourself.</p>}
        {a.connected && !editing && (
          <div className="flex flex-wrap items-center justify-between gap-4">
            <p className="text-sm">{a.own_account ? <>Sending from <b>{a.from_email || 'your company account'}</b>{a.host && <span className="text-muted-foreground"> through {a.host}</span>}</> : 'Sending through the email account set up on the server.'}</p>
            {admin && (
              <div className="flex flex-wrap gap-2">
                {a.own_account && <Button variant="outline" disabled={busy} onClick={() => connect({ host: a.host, port: a.port, username: a.username, from_email: a.from_email })}><Icon name="send" />{busy ? 'Sending…' : 'Send a test'}</Button>}
                <Button variant="outline" onClick={() => setEditing(true)}>{a.own_account ? 'Change account' : 'Use your own account'}</Button>
                {a.own_account && <Button variant="danger" onClick={disconnect}>Disconnect</Button>}
              </div>
            )}
          </div>
        )}
        {showForm && (
          <form noValidate onSubmit={form.submit(submit)} className="grid max-w-3xl items-start gap-4 sm:grid-cols-2">
            <Field form={form} name="provider" label="Email provider" hint={PROVIDERS[provider].help} className="sm:col-span-2">
              <SelectField value={provider} onValueChange={(p) => form.set({ provider: p })} options={Object.entries(PROVIDERS).map(([value, p]) => ({ value, label: p.label }))} />
            </Field>
            {provider === 'other' && (
              <>
                <TextField form={form} name="host" label="Server name" placeholder="smtp.yourcompany.com" />
                <Field form={form} name="port" label="Port"><SelectField value={form.values.port} onValueChange={(port) => form.set({ port })} options={['587', '465', '2525'].map((p) => ({ value: p, label: p }))} /></Field>
                <TextField form={form} name="username" label="Username (optional)" hint="Leave empty if it is the email address" className="sm:col-span-2" />
              </>
            )}
            <TextField form={form} name="address" label="Send from" type="email" placeholder="accounts@yourcompany.com" autoComplete="off" />
            <TextField form={form} name="password" label="App password" type="password" autoComplete="new-password" hint="Stored encrypted and never shown again" />
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              <Button type="submit" disabled={busy}><Icon name="plug" />{busy ? 'Sending a test message…' : 'Connect and send a test'}</Button>
              {editing && <Button type="button" variant="ghost" onClick={() => { setEditing(false); form.reset() }}>Cancel</Button>}
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  )
}

// ---------------------------------------------------------------- import

const IMPORTS: Record<string, { label: string; columns: string[]; note: string }> = {
  suppliers: { label: 'Suppliers', columns: ['Name', 'Code', 'Tax ID', 'Email'], note: 'An AutoCount creditor listing or SQL Account supplier list works as it is.' },
  'purchase-orders': { label: 'Purchase orders', columns: ['PO number', 'Supplier', 'Date', 'Item code', 'Quantity', 'Unit price'], note: 'One row for each line on the order.' },
  'goods-receipts': { label: 'Goods receipts', columns: ['GRN number', 'PO number', 'Item code or line', 'Received', 'Rejected'], note: 'One row for each line received. Admin or controller only.' },
}

function importSummary(r: any): string {
  const parts: string[] = []
  if (r.created !== undefined) parts.push(`${r.created} added`, `${r.updated} updated`)
  if (r.pos_created !== undefined) parts.push(`${r.pos_created} purchase orders added`)
  if (r.grns_created !== undefined) parts.push(`${r.grns_created} goods receipts added`)
  if (r.skipped_existing) parts.push(`${r.skipped_existing} already here, skipped`)
  return parts.join(', ')
}

function ImportCard() {
  const [kind, setKind] = useState('suppliers')
  const [over, setOver] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<{ file: string; r: any } | null>(null)
  const what = IMPORTS[kind]

  async function take(list: FileList | null) {
    const { good, bad } = checkFiles(Array.from(list || []).slice(0, 1), ['.xlsx', '.csv'])
    if (bad.length) { toast.error('That file cannot be imported', { description: bad[0] }); return }
    if (!good.length) return
    setBusy(true); setDone(null)
    const form = new FormData()
    form.append('file', good[0])
    try {
      const r = await api.postForm(`/integrations/import/${kind}`, form)
      setDone({ file: good[0].name, r })
      if (r.errors?.length) toast.warning(`${what.label} imported, with problems`, { description: `${r.errors.length} row(s) need fixing in the file.` })
      else toast.success(`${what.label} imported`, { description: importSummary(r) })
    } catch (e: any) { fail('Import failed')(e) } finally { setBusy(false) }
  }

  return (
    <Card>
      <CardHeader><CardTitle className="text-lg">Import from Excel or CSV</CardTitle><CardDescription>Column names are recognised for you. Importing the same file twice adds nothing twice.</CardDescription></CardHeader>
      <CardContent className="space-y-5">
        <Tabs value={kind} onValueChange={(k) => { setKind(k); setDone(null) }}>
          <TabsList aria-label="What to import" className="h-auto flex-wrap justify-start">{Object.entries(IMPORTS).map(([k, i]) => <TabsTrigger key={k} value={k}>{i.label}</TabsTrigger>)}</TabsList>
        </Tabs>
        <div className="grid gap-6 lg:grid-cols-2">
          <label onDragOver={(e: DragEvent) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={(e: DragEvent) => { e.preventDefault(); setOver(false); if (!busy) take(e.dataTransfer.files) }}
            className={`flex min-h-40 cursor-pointer flex-col items-center justify-center gap-1 rounded-lg border-2 border-dashed p-6 text-center text-sm has-[:focus-visible]:border-ring ${over ? 'border-primary bg-emerald-50' : 'hover:border-slate-400'}`}>
            <span className="font-medium">{busy ? 'Importing…' : `Drop your ${what.label.toLowerCase()} file here, or choose one`}</span>
            <span className="text-muted-foreground">.xlsx or .csv, up to 10 MB</span>
            <input type="file" accept=".csv,.xlsx" disabled={busy} className="sr-only" onChange={(e) => { take(e.target.files); e.target.value = '' }} />
          </label>
          <div className="text-sm">
            <p className="font-medium">Columns to include</p>
            <div className="mt-2 flex flex-wrap gap-1.5">{what.columns.map((c) => <Badge key={c} variant="neutral">{c}</Badge>)}</div>
            <p className="mt-3 text-muted-foreground">{what.note}</p>
          </div>
        </div>
        {done && (
          <div aria-live="polite" className="space-y-2 border-t pt-4 text-sm">
            <p><b>{done.file}</b>: {importSummary(done.r)}</p>
            {done.r.columns_recognised && <p className="text-muted-foreground">Read {Object.entries(done.r.columns_recognised).map(([f, h]) => `${h} as ${f.replace(/_/g, ' ')}`).join(', ')}{done.r.header_row > 1 && ` (headings found on row ${done.r.header_row})`}</p>}
            {done.r.columns_ignored?.length > 0 && <p className="text-muted-foreground">Not used: {done.r.columns_ignored.join(', ')}</p>}
            {done.r.errors?.length > 0 && (
              <Alert variant="destructive">
                <AlertTitle>{done.r.errors.length} row(s) to fix in the file</AlertTitle>
                <AlertDescription><ul className="list-disc space-y-0.5 pl-5">{done.r.errors.slice(0, 20).map((e: string, i: number) => <li key={i}>{e}</li>)}</ul></AlertDescription>
              </Alert>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}

// ---------------------------------------------------------------- export

const EXPORTS: { name: string; what: string; files: { label: string; path: string; file: string }[] }[] = [
  { name: 'Suppliers', what: 'Names, tax IDs and contacts', files: [{ label: 'Excel', path: '/integrations/export/suppliers?fmt=xlsx', file: 'suppliers.xlsx' }] },
  { name: 'Purchase orders', what: 'Every order and its lines', files: [{ label: 'Excel', path: '/integrations/export/purchase-orders?fmt=xlsx', file: 'purchase_orders.xlsx' }] },
  { name: 'Invoices', what: 'Every invoice and where it stands', files: [{ label: 'Excel', path: '/integrations/export/invoices?fmt=xlsx', file: 'invoices.xlsx' }, { label: 'CSV', path: '/integrations/export/invoices?fmt=csv', file: 'invoices.csv' }] },
  { name: 'AutoCount', what: 'Approved purchase invoices, ready to import', files: [{ label: 'CSV', path: '/integrations/export/autocount/purchase-invoices', file: 'autocount_pi.csv' }] },
  { name: 'SQL Account', what: 'Approved purchase invoices, ready to import', files: [{ label: 'CSV', path: '/integrations/export/sqlaccount/purchase-invoices', file: 'sqlaccount_pi.csv' }] },
  { name: 'Tally', what: 'Purchase vouchers for approved invoices', files: [{ label: 'XML', path: '/integrations/export/tally/vouchers-xml', file: 'tally_purchase_vouchers.xml' }] },
]

async function download(path: string, filename: string) {
  try {
    const res = await fetch(`/api/v1${path}`, { headers: { Authorization: `Bearer ${localStorage.getItem('techbit_token')}` } })
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Download failed (${res.status})`)
    const url = URL.createObjectURL(await res.blob())
    const a = Object.assign(document.createElement('a'), { href: url, download: filename })
    a.click()
    URL.revokeObjectURL(url)
    toast.info(`Downloaded ${filename}`)
  } catch (e: any) { fail('Download failed')(e) }
}

function ExportCard() {
  return (
    <Card>
      <CardHeader><CardTitle className="text-lg">Export</CardTitle><CardDescription>Your records as files, and files your accounting software can read.</CardDescription></CardHeader>
      <CardContent>
        <Table>
          <TableHeader><TableRow><TableHead>For</TableHead><TableHead>What is in it</TableHead><TableHead className="text-right">Download</TableHead></TableRow></TableHeader>
          <TableBody>
            {EXPORTS.map((x) => (
              <TableRow key={x.name}>
                <TableCell className="font-medium">{x.name}</TableCell><TableCell className="text-muted-foreground">{x.what}</TableCell>
                <TableCell><div className="flex justify-end gap-2">{x.files.map((f) => <Button key={f.file} variant="outline" size="sm" aria-label={`Download ${x.name} as ${f.label}`} onClick={() => download(f.path, f.file)}><Icon name="download" />{f.label}</Button>)}</div></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}

// ---------------------------------------------------------------- upkeep

function UpkeepCard() {
  const [due, setDue] = useState<any>(null)
  async function runDeadlines() {
    try {
      const r = await api.post('/payment-deadlines/check', {})
      setDue(r)
      if (r.overdue_count) toast.error(`${r.overdue_count} overdue invoice(s)`, { description: `${r.exceptions_created} new problem(s) opened.` })
      else toast.success('No overdue invoices')
    } catch (e: any) { fail('Check failed')(e) }
  }
  async function runBackup() {
    try { const r = await api.post('/admin/backup', {}); toast.success('Backup saved', { description: r.backup_path }) } catch (e: any) { fail('Backup failed')(e) }
  }
  return (
    <Card>
      <CardHeader><CardTitle className="text-lg">Checks and backup</CardTitle></CardHeader>
      <CardContent className="space-y-5 text-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><p className="font-medium">Payment deadlines</p><p className="text-muted-foreground">Finds overdue invoices and payment terms longer than 60 days.</p></div>
          <Button variant="outline" onClick={runDeadlines}>Run check</Button>
        </div>
        {due && (
          <Table>
            <TableHeader><TableRow><TableHead>Days overdue</TableHead><TableHead className="text-right">Amount</TableHead></TableRow></TableHeader>
            <TableBody>{Object.entries(due.ageing_summary).map(([k, v]) => <TableRow key={k}><TableCell>{k}</TableCell><TableCell className="text-right tabular-nums">{fmtMoney(v as string)}</TableCell></TableRow>)}</TableBody>
          </Table>
        )}
        <Separator />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><p className="font-medium">Database backup</p><p className="text-muted-foreground">Saves a copy of all your records on this computer.</p></div>
          <Button variant="outline" onClick={runBackup}>Back up now</Button>
        </div>
      </CardContent>
    </Card>
  )
}

export default function Integrations({ user }: { user: User }) {
  const members = useApi<User[]>('/users/', [])
  const admin = (members.data.find((m) => m.id === user.id)?.role || user.role) === 'admin'
  return (
    <Tabs defaultValue="email" className="max-w-5xl">
      <TabsList data-tour="integrations" aria-label="Integrations">
        <TabsTrigger value="email">Email</TabsTrigger><TabsTrigger value="import">Import</TabsTrigger><TabsTrigger value="export">Export</TabsTrigger><TabsTrigger value="upkeep">Checks and backup</TabsTrigger>
      </TabsList>
      <TabsContent value="email" className="mt-5"><EmailCard admin={admin} /></TabsContent>
      <TabsContent value="import" className="mt-5"><ImportCard /></TabsContent>
      <TabsContent value="export" className="mt-5"><ExportCard /></TabsContent>
      <TabsContent value="upkeep" className="mt-5"><UpkeepCard /></TabsContent>
    </Tabs>
  )
}
