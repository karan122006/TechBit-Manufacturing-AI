import { FormEvent, ReactNode, useId, useState } from 'react'
import { Slot } from '@radix-ui/react-slot'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

type Values = Record<string, string>
type Problem = string | false | undefined

// Each rule returns what is wrong, in words the person can act on, or undefined. The server checks again.
export const need = (v: string, what: string): Problem => !v.trim() && `Enter ${what}`
export const email = (v: string): Problem => !!v.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@.]{2,}$/.test(v.trim()) && 'Enter a full email address, like name@company.com'
export const above0 = (v: string, what: string): Problem => !(Number(v) > 0) && `Enter ${what} greater than 0`
export const from0 = (v: string, what: string): Problem => (v.trim() === '' || !(Number(v) >= 0)) && `Enter ${what}, 0 or more`
export const tin = (v: string): Problem => !!v.trim() && !/^[A-Za-z]{1,2}\d{8,12}$/.test(v.trim()) && 'A TIN is 1 or 2 letters then 8 to 12 digits, like C25845632020'
export const password = (v: string): Problem => (v.length < 10 && 'Use at least 10 characters') || (/^\d+$/.test(v) && 'Use letters as well as numbers')

// Problems show once a box has been left or the form was submitted, and clear as soon as they are fixed.
export function useForm<T extends Values>(initial: T, check: (v: T) => { [K in keyof T]?: Problem }) {
  const [values, setValues] = useState(initial)
  const [seen, setSeen] = useState<{ [K in keyof T]?: boolean }>({})
  const problems = check(values)
  return {
    values,
    set: (patch: Partial<T>) => setValues((v) => ({ ...v, ...patch })),
    reset: (to: T = initial) => { setValues(to); setSeen({}) },
    leave: (name: keyof T) => setSeen((s) => ({ ...s, [name]: true })),
    problem: (name: keyof T) => (seen[name] && problems[name]) || undefined,
    submit: (send: () => void) => (e: FormEvent<HTMLFormElement>) => {
      e.preventDefault()
      const form = e.currentTarget
      if (!Object.values(problems).some(Boolean)) return send()
      setSeen(Object.fromEntries(Object.keys(values).map((k) => [k, true])) as typeof seen)
      setTimeout(() => form.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus())
    },
  }
}
type Form<T extends Values> = ReturnType<typeof useForm<T>>

interface FieldProps<T extends Values> { form: Form<T>; name: keyof T & string; label: string; hint?: ReactNode; className?: string }

// Label, control and message, tied together for screen readers.
export function Field<T extends Values>({ form, name, label, hint, className = '', children }: FieldProps<T> & { children: ReactNode }) {
  const id = useId()
  const problem = form.problem(name)
  const note = problem || hint
  return (
    <div className={`space-y-1.5 ${className}`}>
      <Label htmlFor={id}>{label}</Label>
      <Slot id={id} aria-invalid={!!problem} aria-describedby={note ? `${id}-note` : undefined}>{children}</Slot>
      {note && <p id={`${id}-note`} className={`text-xs ${problem ? 'font-medium text-red-700' : 'text-muted-foreground'}`}>{note}</p>}
    </div>
  )
}

export function TextField<T extends Values>({ form, name, label, hint, className, ...input }: FieldProps<T> & Omit<React.ComponentProps<'input'>, 'form' | 'name'>) {
  return (
    <Field form={form} name={name} label={label} hint={hint} className={className}>
      <Input {...input} value={form.values[name]} onChange={(e) => form.set({ [name]: e.target.value } as Partial<T>)} onBlur={() => form.leave(name)} />
    </Field>
  )
}
