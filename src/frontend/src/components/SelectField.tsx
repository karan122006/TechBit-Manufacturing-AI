import * as React from 'react'
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectSeparator, SelectTrigger, SelectValue } from '@/components/ui/select'

export interface Option { value: string; label: string }
interface SelectFieldProps extends Omit<React.ComponentPropsWithoutRef<'button'>, 'value' | 'onChange'> {
  value: string
  onValueChange: (v: string) => void
  options?: Option[]
  groups?: { label: string; options: Option[] }[]
  placeholder?: string
  action?: { label: string; onSelect: () => void } // a last entry that does something instead of being picked
}

const ACTION = '__action'

// shadcn Select for a plain list of options. Extra props (id, aria-*) go to the trigger.
const SelectField = React.forwardRef<HTMLButtonElement, SelectFieldProps>(({ value, onValueChange, options = [], groups, placeholder, action, disabled, ...trigger }, ref) => {
  const item = (o: Option) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
  return (
    <Select value={value} disabled={disabled} onValueChange={(v) => (v === ACTION ? action?.onSelect() : onValueChange(v))}>
      <SelectTrigger ref={ref} {...trigger}><SelectValue placeholder={placeholder} /></SelectTrigger>
      <SelectContent>
        {options.map(item)}
        {groups?.filter((g) => g.options.length).map((g) => <SelectGroup key={g.label}><SelectLabel>{g.label}</SelectLabel>{g.options.map(item)}</SelectGroup>)}
        {action && <>{options.length > 0 && <SelectSeparator />}<SelectItem value={ACTION} className="font-medium text-primary">{action.label}</SelectItem></>}
      </SelectContent>
    </Select>
  )
})
SelectField.displayName = 'SelectField'
export default SelectField
