import { X } from 'lucide-react'
import { useEffect, useRef, type CSSProperties, type ReactNode } from 'react'
import { money, type Overview, type Payment, type Product } from './api'

export const statusLabels: Record<Payment['status'], string> = { paid: 'Оплачен', overdue: 'Просрочен', upcoming: 'Предстоит' }

export function ProductImage({ product, className = '' }: { product: Pick<Product, 'image' | 'name' | 'card'>; className?: string }) {
  if (product.card) {
    return <img className={`product-image collection-image ${className}`} src={product.card.image_url} alt={product.name} loading="lazy" decoding="async" width={1024} height={1024} />
  }
  const position = `${(product.image % 4) * 100 / 3}% ${Math.floor(product.image / 4) * 100 / 3}%`
  return <div className={`product-image ${className}`} role="img" aria-label={product.name} style={{ backgroundPosition: position }} />
}

export const addDays = (iso: string, days: number) => {
  const date = new Date(iso + 'T12:00:00')
  date.setDate(date.getDate() + days)
  return date.toISOString().slice(0, 10)
}
export const shortDay = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }).replace('.', '')

export type Part = { amount: number; due?: string; status: Payment['status'] | 'draft'; caption?: string }

/** Signature element: a purchase drawn as its parts. */
export function Ribbon({ parts, size = 'md', animate = false, label }: { parts: Part[]; size?: 'sm' | 'md' | 'lg'; animate?: boolean; label?: string }) {
  return <ol className={`ribbon ribbon-${size} ${animate ? 'ribbon-animate' : ''}`} aria-label={label ?? 'График платежей'}>
    {parts.map((part, index) => <li key={index} className={`part part-${part.status}`} style={{ '--i': index } as CSSProperties}
      aria-label={`Платёж ${index + 1}: ${money(part.amount)}${part.due ? ', ' + shortDay(part.due) : ''}${part.status in statusLabels ? ', ' + statusLabels[part.status as Payment['status']].toLowerCase() : ''}`}>
      <i className="part-bar" />
      {size !== 'sm' && <span className="part-text">
        {/* A normal space before ₽ lets narrow screens move the sign to the next line. */}
        <b>{money(part.amount).replace(/\s₽$/, ' ₽')}</b>
        <small>{part.caption ?? (part.due ? shortDay(part.due) : `Часть ${index + 1}`)}</small>
      </span>}
    </li>)}
  </ol>
}

export function Modal({ title, children, close, wide = false }: { title: string; children: ReactNode; close: () => void; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { ref.current?.showModal() }, [])
  return <dialog ref={ref} className={`modal ${wide ? 'modal-wide' : ''}`} onCancel={close}>
    <div className="modal-head"><h2>{title}</h2><button className="icon" aria-label="Закрыть" onClick={close}><X size={20} /></button></div>
    {children}
  </dialog>
}

/** Upper bound of the limit in kopecks, the same as MAXIMUM_LIMIT in partly/risk.py. */
const MAXIMUM_LIMIT = 10_000_000

export function LimitChain({ overview }: { overview: Overview }) {
  const { income, expenses, overdue, paid_late_count, discipline_percent } = overview.profile
  const free = Math.max(0, income - expenses)
  const capped = !overdue && overview.limit >= MAXIMUM_LIMIT
  const steps: { label: string; value: string; tone?: string; op?: string }[] = [
    { label: 'Доход в месяц', value: money(income) },
    { label: 'Регулярные расходы', value: money(expenses), op: '−' },
    { label: 'Свободный доход', value: money(free), op: '=' },
    { label: 'Половина свободного дохода · × 0,5', value: money(Math.floor(free / 2)), op: '=' },
  ]
  if (overview.debt) steps.push({ label: 'Остаток текущего долга', value: money(overview.debt), op: '−' })
  if (paid_late_count > 0) steps.push({ label: `Платёжная дисциплина · погашенных просрочек: ${paid_late_count}`, value: `${discipline_percent}%`, op: '×', tone: 'warn' })
  if (capped) steps.push({ label: 'Верхний предел лимита', value: money(MAXIMUM_LIMIT), op: '≤' })
  const note = overdue ? '' : paid_late_count > 0
    ? 'Каждая погашенная просрочка снижает коэффициент на 35 п. п.'
    : overview.debt ? 'Когда вы гасите рассрочки, долг уменьшается и лимит растёт.' : ''
  return <div className="chain">
    <p className="chain-formula">Лимит = min(100 000 ₽; ((доход − расходы) × 0,5 − долг) × дисциплина)</p>
    <ol className="chain-steps">
      {steps.map((step) => <li key={step.label} className={step.tone ?? ''}>
        <span className="chain-value">{step.op && <span className="chain-op" aria-hidden="true">{step.op}</span>}{step.value}</span>
        <span className="chain-label">{step.label}</span>
      </li>)}
    </ol>
    <div className={`chain-result ${overdue ? 'blocked' : ''}`}>
      <span>{overdue ? 'Лимит закрыт, пока есть просрочка' : 'Доступно для оплаты частями'}</span>
      <strong>{money(overview.limit)}</strong>
      {note && <small>{note}</small>}
    </div>
  </div>
}

/** The Partly logo: the P mark with "artly" tucked under its bowl (vector, public/partly-logo.svg). */
export function Logo() {
  return <img className="logo-image" src="/partly-logo.svg" alt="Partly" width="2270" height="1015" />
}
