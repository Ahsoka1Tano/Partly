import { ArrowDownLeft, ArrowUpRight, Banknote, CalendarDays, ChevronLeft, ChevronRight, CreditCard, Layers, Pencil, PiggyBank, ReceiptText, ShoppingBag, Wallet } from 'lucide-react'
import { useId, useState } from 'react'
import { day, ledgerLabels, money, type Overview } from './api'
import { addDays, shortDay } from './ui'

export const kinds = {
  income: 'Регулярный доход', additional: 'Разовое поступление',
  expense: 'Обязательный расход', savings: 'Ликвидные накопления', debt: 'Внешний долг',
}
export const frequencies = { once: 'Один раз', weekly: 'Каждую неделю', monthly: 'Каждый месяц' }
export const statuses = { planned: 'Предварительный план', confirmed: 'Подтверждено в песочнице', recorded: 'Фактическая операция' }
export type CalendarEvent = {
  id: number; label: string; category?: string | null; mandatory?: boolean; kind: keyof typeof kinds; amount: number; day: string
  frequency: keyof typeof frequencies; status: keyof typeof statuses; settled_on: string | null; locked: boolean
}

const eventKindLabel = (event: CalendarEvent) =>
  [event.kind === 'expense' && event.mandatory === false ? 'Необязательный расход' : kinds[event.kind],
    event.category].filter(Boolean).join(' · ')

const eventKinds = { expense: 'living', income: 'salary', additional: 'income', debt: 'external_debt', savings: 'savings' }
const icons: Record<string, typeof Wallet> = {
  income: ArrowDownLeft, salary: Banknote, living: ReceiptText, expense: ArrowUpRight,
  external_debt: CreditCard, savings: PiggyBank, topup: Wallet, purchase: ShoppingBag, installment: Layers,
}
const fullDate = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' })

export function History({ overview, events, compact, showAll, pending, classify }: {
  pending: boolean; classify: (id: number, mandatory: boolean) => void
  overview: Overview; events: CalendarEvent[]; compact: boolean; showAll: () => void
}) {
  const { transactions } = overview
  const byId = new Map(events.map(event => [event.id, event]))
  // Older ledger rows only have a date, amount and kind. Keep unambiguous matches.
  const key = (kind: string, date: string, amount: number) => [kind, date, Math.abs(amount)].join('/')
  const labels = new Map<string, string | null>()
  for (const event of events) {
    if (!event.settled_on) continue
    const id = key(eventKinds[event.kind], event.settled_on, event.amount)
    labels.set(id, labels.has(id) ? null : event.label)
  }
  const seen = new Set<string>()
  for (const row of transactions) {
    const id = key(row.kind, row.day, row.amount)
    if (seen.has(id)) labels.delete(id)
    seen.add(id)
  }
  return <section className={compact ? 'card' : 'card span-2'}>
    <div className="section-heading"><h2>{compact ? 'Последние операции' : 'История операций'}</h2>
      {compact && <button className="link" onClick={showAll}>Все <ChevronRight size={16} /></button>}
    </div>
    {transactions.length ? <div className="ledger">{transactions.slice(0, compact ? 4 : undefined).map(t => {
      const event = t.event_id == null ? undefined : byId.get(t.event_id)
      const label = t.label ?? event?.label ?? labels.get(key(t.kind, t.day, t.amount))
      const optional = (t.kind === 'living' || t.kind === 'expense') && (t.mandatory ?? event?.mandatory) === false
      const category = (t.category === undefined ? event?.category : t.category)
        ?? (optional ? 'Необязательный расход' : ledgerLabels[t.kind] ?? t.kind)
      const Icon = icons[t.kind] ?? ReceiptText
      return <div className="ledger-row" key={t.id}>
        <Icon size={20} aria-hidden="true" />
        <div><b>{label || category}</b>
          <small>{label && <span>{category}</span>}
            <time dateTime={t.day}>{fullDate(t.day)}</time>{t.source_day && ' · Аиша, ' + fullDate(t.source_day)}</small>
          {!compact && t.can_classify && <button className="link" disabled={pending}
            onClick={() => classify(t.id, t.kind !== 'living')}>
            {t.kind === 'living' ? 'Сделать необязательным' : 'Сделать обязательным'}
          </button>}
        </div>
        <strong className={t.amount > 0 ? 'plus' : ''}>{t.amount > 0 ? '+' : ''}{money(t.amount)}</strong>
      </div>
    })}</div> : <p className="muted">Операций пока нет.</p>}
  </section>
}

export function Forecast({ forecast }: Pick<Overview, 'forecast'>) {
  const { days } = forecast
  const [picked, pick] = useState<number | null>(null)
  const id = useId()
  if (!days.length) return null
  const end = days.length - 1
  const index = Math.min(end, picked ?? end)
  const values = days.map(d => d.cash)
  const low = Math.min(...values)
  const high = Math.max(...values)
  const x = (i: number) => i * 100 / Math.max(1, end)
  const y = (v: number) => high === low ? 50 : 90 - 80 * (v - low) / (high - low)
  const points = values.map((v, i) => `${x(i)},${y(v)}`).join(' ')
  const current = days[index]
  return <section className="forecast card">
    <div className="section-heading"><h2>Прогноз остатка</h2><time dateTime={current.day}>{day(current.day)}</time></div>
    <strong className={current.cash < 0 ? 'negative' : ''}>{money(current.cash)}</strong>
    <div className="plot-area">
      <div className="plot-scale" aria-hidden="true"><span>{money(high)}</span>{low !== high && <span>{money(low)}</span>}</div>
      <div className="forecast-plot">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
            <stop stopColor="#2BCFAA" stopOpacity=".36" /><stop offset="1" stopColor="#2BCFAA" stopOpacity=".02" />
          </linearGradient></defs>
          <path d="M0 10H100M0 50H100M0 90H100" stroke="#dee9e3" vectorEffect="non-scaling-stroke" strokeDasharray="3 4" />
          <polygon points={`0,100 ${points} 100,100`} fill={`url(#${id})`} />
          {low < 0 && high >= 0 && <path d={`M0 ${y(0)}H100`} stroke="#ba3529" vectorEffect="non-scaling-stroke" />}
          <polyline points={points} fill="none" stroke="currentColor" strokeLinejoin="round" strokeWidth="2.5" vectorEffect="non-scaling-stroke" />
        </svg>
        <i style={{ left: x(index) + '%', top: y(current.cash) + '%', translate: `-${x(index)}% -50%` }} />
        <input type="range" min="0" max={end} value={index} aria-label="Дата прогноза"
          aria-valuetext={day(current.day) + ', ' + money(current.cash)} onChange={e => pick(e.target.valueAsNumber)} />
      </div>
      <div className="plot-dates">{days.map((d, i) => !(i % 7) && <button key={d.day} onClick={() => pick(i)}>{shortDay(d.day)}</button>)}</div>
    </div>
  </section>
}

// Align calendar dates with the server, including short months for the 29th–31st.
export function nextDate(event: CalendarEvent, from: string) {
  if (event.day >= from) return event.day
  if (event.frequency === 'once') return null
  if (event.frequency === 'weekly') {
    const diff = (Date.parse(from) - Date.parse(event.day)) / 86400000
    return addDays(event.day, Math.ceil(diff / 7) * 7)
  }
  const month = new Date(from)
  const due = (offset: number) => {
    const last = new Date(Date.UTC(month.getUTCFullYear(), month.getUTCMonth() + offset + 1, 0))
    last.setUTCDate(Math.min(last.getUTCDate(), Number(event.day.slice(-2))))
    return last.toISOString().slice(0, 10)
  }
  return due(0) >= from ? due(0) : due(1)
}

export function Agenda({ overview, events, selected, select, edit, pending }: {
  overview: Overview; events: CalendarEvent[]; selected: string | null; select: (date: string | null) => void
  edit: (event: CalendarEvent) => void; pending: boolean
}) {
  const { today, forecast, payments, orders } = overview
  const date = selected ?? today
  const month = date.slice(0, 7) + '-01'
  const start = new Date(month)
  const adjacent = (n: number) => new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + n, 1)).toISOString().slice(0, 10)
  const length = new Date(addDays(adjacent(1), -1)).getUTCDate()
  const offset = (start.getUTCDay() + 6) % 7
  const current = forecast.days.find(d => d.day === date)
  const plans = events.filter(e => !e.locked)
  const due = payments.filter(p => p.status !== 'paid')
  const rows = [
    ...plans.flatMap(event => {
      const when = event.mandatory === false ? event.day : nextDate(event, selected ?? addDays(today, 1))
      if (!when || (when <= today && event.mandatory !== false) || (selected && when !== selected)) return []
      return [{ when, event, label: event.label, amount: event.amount, kind: eventKinds[event.kind],
        description: eventKindLabel(event) + (event.frequency === 'once' ? '' : ' · ' + frequencies[event.frequency]) + (event.status === 'planned' ? ' · Предварительно' : '') }]
    }),
    ...due.filter(p => !selected || p.due === selected).map(p => ({
      when: p.due, event: null, label: orders.find(o => o.id === p.order_id)?.items.map(i => i.name).join(', ') || 'Рассрочка',
      amount: p.amount, kind: 'installment', description: p.status === 'overdue' ? 'Просроченный взнос' : `Взнос №${p.number} · Partly`,
    })),
  ].sort((a, b) => a.when.localeCompare(b.when))
  return <div className="agenda">
    <div className="month">
      <div className="month-nav">
        <button className="icon" aria-label="Предыдущий месяц" onClick={() => select(adjacent(-1))}><ChevronLeft /></button>
        <h3 aria-live="polite">{start.toLocaleDateString('ru-RU', { month: 'long', year: 'numeric', timeZone: 'UTC' })}</h3>
        <button className="icon" aria-label="Следующий месяц" onClick={() => select(adjacent(1))}><ChevronRight /></button>
      </div>
      <div className="budget-grid">
        {['Пн','Вт','Ср','Чт','Пт','Сб','Вс'].map(d => <small key={d}>{d}</small>)}
        {Array.from({ length }, (_, i) => {
          const iso = addDays(month, i)
          const marked = (iso > today && plans.some(e => nextDate(e, iso) === iso)) || due.some(p => p.due === iso)
          const cash = forecast.days.find(d => d.day === iso)?.cash
          return <button key={iso} style={!i ? { gridColumnStart: offset + 1 } : undefined}
            aria-label={fullDate(iso) + (marked ? ', есть платежи или события' : '') + (cash == null ? '' : ', ' + money(cash))}
            aria-pressed={selected === iso} aria-current={today === iso ? 'date' : undefined}
            className={cash != null && cash < 0 ? 'deficit' : ''} onClick={() => select(iso)}>
            {i + 1}{marked && <i />}
          </button>
        })}
      </div>
      <div className="date-nav"><button onClick={() => select(today)}>Сегодня</button>
        <button aria-pressed={!selected} onClick={() => select(null)}>Все планы</button>
      </div>
      {current ? <div className="budget-detail" aria-live="polite">
        <div><span>Остаток на {day(date)}</span><strong>{money(current.cash)}</strong></div>
        <div><span>Расходы к этой дате</span><b>{money(current.expenses + forecast.reserved_expenses)}</b></div>
        <div><span>Долги к этой дате</span><b>{money(current.debts)}</b></div>
        <div><span>Резерв</span><b>{money(current.reserve)}</b></div>
      </div> : <p className="fine muted">На эту дату прогноза нет.</p>}
    </div>
    <div className="plans-list">
      <h3>{selected ? fullDate(date) : 'Запланированные операции'}</h3>
      {rows.length ? <>
        {!selected && plans.some(e => e.frequency !== 'once') && <p className="muted fine">Для повторяющихся событий показана ближайшая дата.</p>}
        <ul className="finance-events">{rows.map((row, i) => {
          const Icon = icons[row.kind]
          return <li key={i} className="event-line">
            <Icon size={20} aria-hidden="true" />
            <div><strong>{row.label}</strong><small>{fullDate(row.when)} · {row.description}</small></div>
            <b className={row.event?.kind}>{money(row.amount)}</b>
            {row.event ? <button className="icon" disabled={pending} aria-label={'Изменить: ' + row.label} onClick={() => row.event && edit(row.event)}><Pencil size={17} /></button>
              : <a className="icon" href="#payments" aria-label="Перейти к платежам"><ChevronRight size={18} /></a>}
          </li>
        })}</ul>
      </> : <p className="muted agenda-empty"><CalendarDays size={28} />{selected ? 'На эту дату ничего не запланировано.' : 'Пока нет запланированных операций.'}</p>}
      {events.some(e => e.locked) && <details><summary>Прошедшие записи</summary>
        <ul className="finance-events">{events.filter(e => e.locked).map(e => <li key={e.id}>
          <div><strong>{e.label}</strong><small>{fullDate(e.day)} · {eventKindLabel(e)} · {e.settled_on ? 'Проведено' : statuses[e.status]}</small></div><b>{money(e.amount)}</b>
        </li>)}</ul>
      </details>}
    </div>
  </div>
}

export function Spending({ categories }: Pick<Overview, 'categories'>) {
  const entries = Object.entries(categories).filter(([, value]) => value > 0).sort((a, b) => b[1] - a[1])
  const total = entries.reduce((sum, [, amount]) => sum + amount, 0)
  return <section className="card spending">
    <h2>Куда уходят деньги</h2>
    <p className="period">За всё время · {money(total)}</p>
    <ul className="bars">{entries.map(([name, value], index) => {
      const percent = value / total * 100
      return <li key={name}><span>{name} <small>{percent < 1 ? '<1' : Math.round(percent)}%</small></span><b>{money(value)}</b>
        <i style={{ width: `${percent}%`, animationDelay: `${index * 15}ms` }} /></li>
    })}</ul>
  </section>
}
