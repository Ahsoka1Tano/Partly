import { Package, UserRound, X } from 'lucide-react'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { day, money, type Overview, type Payment, type Product } from './api'

export const statusLabels: Record<Payment['status'], string> = { paid: 'Оплачен', overdue: 'Просрочен', upcoming: 'Предстоит' }

export function ProductImage({ product, className = '' }: { product: Pick<Product, 'image' | 'name' | 'card'>; className?: string }) {
  const [unavailable, setUnavailable] = useState('')
  const image = product.card?.image_url
  if (image && unavailable !== image) {
    return <img className={`product-image collection-image ${className}`} src={image} alt={product.name} loading="lazy" decoding="async" width={1024} height={1024}
      onError={() => setUnavailable(image)} />
  }
  if (product.card || !Number.isInteger(product.image) || product.image < 0 || product.image > 15) {
    return <div className={`product-image image-fallback ${className}`} role="img" aria-label={product.name}><Package size={28} aria-hidden="true" /></div>
  }
  const position = `${(product.image % 4) * 100 / 3}% ${Math.floor(product.image / 4) * 100 / 3}%`
  return <div className={`product-image ${className}`} role="img" aria-label={product.name} style={{ backgroundPosition: position }} />
}

export function AvatarMark({ name }: { name: string }) {
  const first = Array.from(name.trim())[0]
  return first && /^[a-zа-яё0-9]$/iu.test(first)
    ? <span aria-hidden="true">{first.toUpperCase()}</span>
    : <UserRound size={20} aria-hidden="true" />
}

export const addDays = (iso: string, days: number) => {
  const date = new Date(iso + 'T00:00:00Z')
  date.setUTCDate(date.getUTCDate() + days)
  return date.toISOString().slice(0, 10)
}
export const shortDay = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }).replace('.', '')

export type Part = { amount: number; due?: string; status: Payment['status'] | 'draft'; caption?: string }

/** Signature element: a purchase drawn as its parts. */
export function Ribbon({ parts, label }: { parts: Part[]; label?: string }) {
  return <ol className={parts.some(part => money(part.amount).length > 10) ? 'ribbon long-amounts' : 'ribbon'} aria-label={label ?? 'График платежей'}>
    {parts.map((part, index) => <li key={index} className={`part part-${part.status}`}>
      <i className="part-bar" />
      <small>{part.caption ?? (part.due ? shortDay(part.due) : `Часть ${index + 1}`)}</small>
      <b>{money(part.amount)}</b>
      {part.status !== 'draft' && <small>{statusLabels[part.status]}</small>}
    </li>)}
  </ol>
}

export function useDialog(onDismiss: () => void) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])

  async function close() {
    const dialog = ref.current
    if (!dialog || dialog.hasAttribute('data-closing')) return
    dialog.setAttribute('data-closing', '')
    const motions = dialog.getAnimations?.() ?? []
    if (motions.length) await Promise.allSettled(motions.map(motion => motion.finished))
    if (dialog !== ref.current) return
    dialog.removeAttribute('data-closing')
    onDismiss()
  }
  return { ref, close }
}

export function Modal({ title, children, close: onDismiss, wide = false }: { title: string; children: ReactNode; close: () => void; wide?: boolean }) {
  const heading = useId()
  const { ref, close } = useDialog(onDismiss)
  return <dialog ref={ref} aria-labelledby={heading} className={`modal ${wide ? 'modal-wide' : ''}`}
    onClick={event => {
      if (event.target !== event.currentTarget) return
      const bounds = event.currentTarget.getBoundingClientRect()
      if (event.clientX < bounds.left || event.clientX >= bounds.right ||
          event.clientY < bounds.top || event.clientY >= bounds.bottom) close()
    }}
    onCancel={(event) => { event.preventDefault(); close() }}>
    <div className="modal-head"><h2 id={heading}>{title}</h2><button className="icon" aria-label="Закрыть" onClick={close}><X size={20} /></button></div>
    <div className="modal-body">{children}</div>
  </dialog>
}

export function BudgetCalendar({ forecast }: Pick<Overview, 'forecast'>) {
  const [selected, setSelected] = useState('')
  const { days } = forecast
  if (!days.length) return null
  const current = days.find(item => item.day === selected) ?? days[0]
  const offset = (new Date(days[0].day).getUTCDay() + 6) % 7
  return <section className="card span-2 budget">
    <div className="section-heading">
      <h2>Остаток бюджета по дням</h2>
      <span className="muted">{day(days[0].day)} — {day(days[days.length - 1].day)}</span>
    </div>
    <div className="budget-grid">
      {['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map(label => <small key={label}>{label}</small>)}
      {days.map((item, index) => <button key={item.day}
        style={index === 0 ? { gridColumnStart: offset + 1 } : undefined}
        aria-pressed={current.day === item.day}
        aria-label={day(item.day) + ', ' + money(item.cash)}
        className={item.cash < 0 ? 'deficit' : ''}
        onClick={() => setSelected(item.day)}>
        <time dateTime={item.day}>{Number(item.day.slice(-2))}</time>
        <span>{money(item.cash)}</span>
      </button>)}
    </div>
    <div className="budget-detail" aria-live="polite">
      <div><span>Остаток на {day(current.day)}</span><strong key={current.day}>{money(current.cash)}</strong></div>
      <div><span>Расходы к этой дате</span><b>{money(current.expenses + forecast.reserved_expenses)}</b></div>
      <div><span>Долги к этой дате</span><b>{money(current.debts)}</b></div>
      <div><span>Резерв</span><b>{money(current.reserve)}</b></div>
    </div>
  </section>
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
  </div>
}

/** The Partly logo: the P mark with "artly" tucked under its bowl (vector, public/partly-logo.svg). */
export function Logo() {
  return <img className="logo-image" src="/partly-logo.svg" alt="Partly" width="2270" height="1015" />
}
