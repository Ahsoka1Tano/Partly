import { X } from 'lucide-react'
import { useEffect, useRef, type CSSProperties, type ReactNode } from 'react'
import { day, money, type Overview, type Payment, type Product } from './api'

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

export function LimitChain({ overview }: { overview: Overview }) {
  const { forecast } = overview
  const limiting = forecast.days.find((item) => item.day === forecast.limiting_date)
  const steps = limiting ? [
    { label: 'Баланс кошелька', value: forecast.wallet },
    { label: 'Доступные накопления', value: limiting.savings, op: '+' },
    { label: 'Учтённые поступления', value: limiting.income + limiting.additional, op: '+' },
    { label: 'Обязательные расходы и текущие долги', value: limiting.expenses + forecast.reserved_expenses + limiting.debts, op: '−' },
    { label: forecast.history_mode === 'personal' ? 'Персональный резерв Q75' : 'Групповой резерв Q75', value: limiting.reserve, op: '−' },
    { label: 'Остаток бюджета', value: limiting.cash, op: '=' },
  ] : []
  const labels: Record<string, string> = {
    overdue: 'Лимит закрыт, пока есть просрочка',
    insufficient_data: 'Недостаточно данных для расчёта лимита',
    budget_deficit: 'На одном из дней не хватает бюджета',
  }
  return <div className="chain">
    <p className="chain-formula">Прогноз на 21 день{limiting && ` · лимит определяет ${day(limiting.day)}`}</p>
    {limiting && <ol className="chain-steps">
      {steps.map((step) => <li key={step.label}>
        <span className="chain-value">{step.op && <span className="chain-op" aria-hidden="true">{step.op}</span>}{money(step.value)}</span>
        <span className="chain-label">{step.label}</span>
      </li>)}
    </ol>}
    <div className={`chain-result ${forecast.reason ? 'blocked' : ''}`}>
      <span>{labels[forecast.reason ?? ''] ?? 'Доступно на три будущих платежа'}</span>
      <strong>{money(forecast.limit)}</strong>
      {!forecast.reason && forecast.q > 0 && <small>Безопасный размер равного платежа {money(forecast.q)}</small>}
    </div>
    {limiting && <details>
      <summary>Остаток бюджета по дням</summary>
      <ul>{forecast.days.map((item) => <li key={item.day}>{day(item.day)} · {money(item.cash)}</li>)}</ul>
    </details>}
  </div>
}

/** The Partly logo: the P mark with "artly" tucked under its bowl (vector, public/partly-logo.svg). */
export function Logo() {
  return <img className="logo-image" src="/partly-logo.svg" alt="Partly" width="2270" height="1015" />
}
