import {
  ArrowRight, Buildings, ChartBar, CheckCircle, ClipboardText, Copy, CreditCard, DownloadSimple, EnvelopeSimple, Eye, EyeSlash, FileText,
  Gauge, GoogleLogo, Icon as PhosphorIcon, Key, PaperPlaneTilt, Package, Plugs, Plus, Receipt, Scales, ShieldCheck, SignOut, Table as TableGlyph,
  UploadSimple, UserPlus, UsersThree, Warning, WindowsLogo, X, Check,
} from '@phosphor-icons/react'

// Phosphor icons (MIT). Decorative by default: pair with visible text.
const ICONS: Record<string, PhosphorIcon> = {
  home: Gauge, review: ClipboardText, check: CheckCircle, alert: Warning, wallet: CreditCard, doc: Receipt, cart: FileText, truck: Package,
  building: Buildings, scale: Scales, plug: Plugs, logout: SignOut, eye: Eye, eyeOff: EyeSlash, arrowRight: ArrowRight, users: UsersThree,
  key: Key, copy: Copy, shield: ShieldCheck, mail: EnvelopeSimple, send: PaperPlaneTilt, userPlus: UserPlus, tick: Check, x: X,
  upload: UploadSimple, download: DownloadSimple, plus: Plus, chart: ChartBar, table: TableGlyph,
  google: GoogleLogo, microsoft: WindowsLogo,
}

export default function Icon({ name, size = 18, className = '', fill = false }: { name: string; size?: number; className?: string; fill?: boolean }) {
  const Glyph = ICONS[name]
  return <Glyph size={size} weight={fill ? 'fill' : 'regular'} aria-hidden="true" className={`shrink-0 ${className}`} />
}

export function LogoMark({ size = 28, dark = false }: { size?: number; dark?: boolean }) {
  // The Eunomic symbol, from the brand files in public/brand (never redrawn or recoloured here)
  return (
    <img src={dark ? '/brand/eunomic-symbol-dark-background.svg' : '/brand/eunomic-symbol-full-colour.svg'}
      width={size} height={size} alt="" aria-hidden="true" className="shrink-0" />
  )
}

// The full Eunomic logo (symbol + name). The file's artwork is 4841 x 1112, so width follows height.
export function Wordmark({ height = 24, dark = false }: { height?: number; dark?: boolean }) {
  return (
    <img src={dark ? '/brand/eunomic-logo-dark-background.svg' : '/brand/eunomic-logo-full-colour.svg'}
      height={height} width={Math.round(height * 4841 / 1112)} alt="Eunomic" className="shrink-0" />
  )
}
