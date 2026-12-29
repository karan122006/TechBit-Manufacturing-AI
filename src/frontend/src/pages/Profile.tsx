import { toast } from 'sonner'
import { api } from '../api'
import Icon from '../Icon'
import { Organization, User, initials } from '../types'
import { useApi } from '../useApi'
import Team, { ROLES } from './Team'
import StatusBadge from '../components/StatusBadge'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { need, password, TextField, useForm } from '@/lib/form'

interface ProfileProps { user: User; org?: Organization; onChanged: () => void; onLogout: () => void; onTour: () => void }

export default function Profile({ user, org, onChanged, onLogout, onTour }: ProfileProps) {
  // The company membership holds the role that applies, not the account itself
  const members = useApi<User[]>('/users/', [])
  const me = members.data.find((m) => m.id === user.id)
  const role = me?.role || user.role
  const roleInfo = ROLES.find((r) => r.value === role)
  const name = useForm({ name: user.full_name }, (v) => ({ name: need(v.name, 'your name') }))
  const pw = useForm({ current: '', next: '' }, (v) => ({ current: need(v.current, 'your current password'), next: password(v.next) || (v.next === v.current && 'Choose a different password from the current one') }))

  async function saveName() {
    try {
      await api.put(`/users/${user.id}`, { full_name: name.values.name.trim() })
      toast.success('Name saved')
      onChanged()
    } catch (err: any) { toast.error('That did not work', { description: err.message }) }
  }

  async function changePassword() {
    try {
      await api.post('/auth/change-password', { current_password: pw.values.current, new_password: pw.values.next })
      toast.success('Password changed', { description: 'Other signed-in sessions have been signed out.' }); pw.reset()
    } catch (err: any) { toast.error('That did not work', { description: err.message }) }
  }

  const details = [
    ['Email', user.email],
    ['Business', org?.name || '—'],
    ['Position', me?.position || '—'],
    ['Access', roleInfo ? `${roleInfo.label}: ${roleInfo.what.toLowerCase()}` : role],
    ['Currency', org?.currency || '—'],
    ['Member since', new Date(user.created_at).toLocaleDateString('en-MY', { day: 'numeric', month: 'long', year: 'numeric' })],
  ]

  return (
    <div className="space-y-6">
    <div className="grid grid-cols-1 lg:grid-cols-[1fr_1.2fr] gap-6 items-start max-w-5xl">
      <Card className="overflow-hidden">
        <CardContent className="pt-6">
          <Avatar className="h-16 w-16">
            <AvatarFallback className="bg-brand-mint text-xl font-semibold text-brand-navy">{initials(user.full_name || user.email)}</AvatarFallback>
          </Avatar>
          <h2 className="mt-3 text-xl font-semibold">{user.full_name}</h2>
          <div className="mt-2 flex gap-2">
            <Badge variant="info" className="capitalize">{role}</Badge>
            {user.is_active && <StatusBadge status="active" />}
          </div>
          <dl className="mt-5 divide-y border-t text-sm">
            {details.map(([k, v]) => (
              <div key={k} className="flex justify-between gap-4 py-3">
                <dt className="text-muted-foreground shrink-0">{k}</dt><dd className="font-medium text-right break-words min-w-0">{v}</dd>
              </div>
            ))}
          </dl>
          <Button variant="outline" className="mt-4 w-full" onClick={onTour}><Icon name="tour" />Take the tour</Button>
          <Button variant="outline" className="mt-2 w-full" onClick={onLogout}><Icon name="logout" />Sign out</Button>
        </CardContent>
      </Card>

      <div className="space-y-6">
        <Card>
          <CardHeader><CardTitle>Your name</CardTitle><CardDescription>Shown to your team and in the audit trail.</CardDescription></CardHeader>
          <CardContent className="space-y-3">
            <form noValidate onSubmit={name.submit(saveName)} className="flex items-start gap-3">
              <TextField form={name} name="name" label="Full name" autoComplete="name" maxLength={255} className="flex-1" />
              <Button type="submit" className="mt-7" disabled={name.values.name.trim() === user.full_name}>Save</Button>
            </form>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Password</CardTitle><CardDescription>Changing it signs you out everywhere else.</CardDescription></CardHeader>
          <CardContent className="space-y-3">
            <form noValidate onSubmit={pw.submit(changePassword)} className="space-y-4">
              <TextField form={pw} name="current" label="Current password" type="password" autoComplete="current-password" />
              <TextField form={pw} name="next" label="New password" type="password" autoComplete="new-password" hint="At least 10 characters, not only numbers" />
              <Button type="submit">Change password</Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </div>
    {role === 'admin' && <Team me={user} onCompanySaved={onChanged} />}
    </div>
  )
}
