import { CalendarDays, Pencil, Plus } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { api, createIdempotentPost, day, money } from './api'
import { addDays, Modal } from './ui'

const route = '/financial-profile'
const kinds = {
  income: 'Регулярный доход', additional: 'Разовое поступление',
  expense: 'Обязательный расход', savings: 'Ликвидные накопления', debt: 'Внешний долг',
}
const frequencies = { once: 'Один раз', weekly: 'Каждую неделю', monthly: 'Каждый месяц' }
const statuses = { planned: 'Предварительный план', confirmed: 'Подтверждено в песочнице', recorded: 'Фактическая операция' }
const expenseStatuses = { planned: 'Уточнить позже', confirmed: 'Запланировать на дату', recorded: 'Списать сегодня' }
const expenseHints = {
  planned: 'Расход сохранится как неподтверждённое обязательство.',
  confirmed: 'Расход попадёт в календарь. Сейчас сумма не спишется.',
  recorded: 'Сумма спишется с виртуального кошелька и появится в истории.',
}

type Event = {
  id: number; label: string; kind: keyof typeof kinds; amount: number; day: string
  frequency: keyof typeof frequencies; status: keyof typeof statuses; settled_on: string | null; locked: boolean
}
type FinancialProfile = {
  today: string; income: number | null; monthly_expenses: number | null
  obligations_complete: boolean; events: Event[]
  pending_obligations: { event_id: number; kind: 'expense' | 'debt'; day: string; amount: number; confirmed: boolean }[]
}

function kopecks(value: FormDataEntryValue | null) {
  const raw = String(value ?? '')
  if (!raw) return null
  const [whole, fraction = ''] = raw.split('.')
  if (!/^\d+(?:\.\d{1,2})?$/.test(raw)) throw new Error('Укажите сумму в рублях с точностью до копейки')
  const result = Number(whole) * 100 + Number(fraction.padEnd(2, '0'))
  if (!Number.isSafeInteger(result)) throw new Error('Сумма превышает допустимый диапазон')
  return result
}

function EventForm({ event, expenseMode, today, save, pending, error }: {
  event: Event | null; expenseMode: boolean; today: string; save: (data: FormData) => Promise<void>; pending: boolean; error: string
}) {
  const [status, setStatus] = useState(event?.status ?? 'confirmed')
  const [date, setDate] = useState(event && event.day > today ? event.day : addDays(today, 1))
  const [frequency, setFrequency] = useState(event?.frequency ?? 'once')
  const actual = status === 'recorded'
  return <form className="form" onSubmit={(e) => { e.preventDefault(); void save(new FormData(e.currentTarget)) }}>
    <label>Название<input name="label" required maxLength={80} defaultValue={event?.label} placeholder={expenseMode ? 'Например, оплата интернета' : 'Например, стипендия'} /></label>
    {expenseMode ? <input type="hidden" name="kind" value="expense" /> : <label>Вид события<select name="kind" defaultValue={event?.kind ?? 'income'}>
      {Object.entries(kinds).map(([key, title]) => <option value={key} key={key}>{title}</option>)}
    </select></label>}
    <div className="finance-fields">
      <label>Сумма, ₽<input name="amount" type="number" step="0.01" min="0.01" required defaultValue={event ? event.amount / 100 : undefined} /></label>
      <label>Дата<input name="day" type="date" min={actual ? today : addDays(today, 1)} max={actual ? today : '9999-12-31'}
        value={actual ? today : date} readOnly={actual} required onChange={(e) => setDate(e.target.value)} /></label>
    </div>
    <label>{expenseMode ? 'Когда учесть расход' : 'Статус'}<select name="status" value={status} onChange={(e) => setStatus(e.target.value as Event['status'])}>
      {Object.entries(expenseMode ? expenseStatuses : statuses).filter(([key]) => key !== 'recorded' || !event || event.frequency === 'once').map(([key, title]) =>
        <option value={key} key={key}>{title}</option>)}
    </select></label>
    {actual ? <input type="hidden" name="frequency" value="once" /> : <label>Периодичность<select name="frequency" value={frequency} onChange={(e) => setFrequency(e.target.value as Event['frequency'])}>
      {Object.entries(frequencies).map(([key, title]) => <option value={key} key={key}>{title}</option>)}
    </select></label>}
    <p className="muted fine">{expenseMode
      ? expenseHints[status]
      : actual
      ? 'Операция изменит виртуальный баланс сегодня и сохранится в истории.'
      : 'Подтверждение относится к виртуальному календарю. Предварительный план не зачисляется на кошелёк.'}</p>
    {error && <p className="error" role="alert">{error}</p>}
    <button className="button primary" disabled={pending}>{expenseMode ? actual ? 'Списать с баланса' : 'Сохранить расход' : 'Сохранить событие'}</button>
  </form>
}

export function FinancialProfile({ today, refreshed, compact }: { today: string; compact: boolean; refreshed: () => Promise<void> }) {
  const [data, setData] = useState<FinancialProfile | null>(null)
  const [edit, setEdit] = useState<Event | 'expense' | 'new' | null>(null)
  const editingEvent = typeof edit === 'object' ? edit : null
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [postEvent] = useState(() => createIdempotentPost({ keepKeyOnClientError: true }))

  useEffect(() => {
    let active = true
    void api<FinancialProfile>(route).then((next) => {
      if (active) setData(next)
    }).catch((problem: Error) => { if (active) setError(problem.message) })
    return () => { active = false }
  }, [today])

  async function save(work: () => Promise<unknown>) {
    setPending(true); setError(''); setNotice('')
    try {
      await work()
      setEdit(null)
      setNotice('Финансовый профиль обновлён')
      const [next] = await Promise.all([api<FinancialProfile>(route), refreshed()])
      setData(next)
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Не удалось сохранить')
    } finally { setPending(false) }
  }

  function settings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void save(() => api(route, 'PUT', {
      income: kopecks(form.get('income')), monthly_expenses: kopecks(form.get('expenses')),
      obligations_complete: form.has('complete'),
    }))
  }

  function saveEvent(form: FormData) {
    return save(async () => {
      const payload = { ...Object.fromEntries(form), amount: kopecks(form.get('amount')) }
      if (editingEvent) return api(route + '/events/' + editingEvent.id, 'PUT', payload)
      return postEvent(route + '/events', payload)
    })
  }

  function pay(obligation: FinancialProfile['pending_obligations'][number]) {
    const path = `${route}/obligations/${obligation.event_id}/${obligation.day}/pay`
    if (!window.confirm(`Списать ${money(obligation.amount)} с виртуального кошелька?`)) return
    void save(() => api(path, 'POST', undefined, crypto.randomUUID()))
  }

  return <section className={compact ? 'card calendar compact' : 'card calendar span-2'} aria-labelledby="financial-profile-title">
    <div className="section-heading">
      <h2 id="financial-profile-title"><CalendarDays size={20} /> Финансовый календарь</h2>
      <time className="muted">{day(today)}</time>
    </div>
    {data && <div className="row-actions">
      <button className="button primary small" aria-label="Добавить расход" disabled={pending} onClick={() => { setError(''); setEdit('expense') }}><Plus size={17} />Расход</button>
      <button className="button ghost small" aria-label="Добавить событие" disabled={pending} onClick={() => { setError(''); setEdit('new') }}><Plus size={17} />Событие</button>
    </div>}
    {notice && <p className="muted" role="status">{notice}</p>}
    {error && !edit && <p className="error" role="alert">{error}</p>}
    {!data && !error && <p className="muted">Загружаем календарь…</p>}
    {data && <>
      <details className="finance-baseline">
        <summary>Базовый ежемесячный план</summary>
        <form className="form" key={JSON.stringify([data.income, data.monthly_expenses, data.obligations_complete])} onSubmit={settings}>
          <div className="finance-fields">
            <label>Доход, ₽<input name="income" type="number" min="0" step="0.01" defaultValue={data.income == null ? '' : data.income / 100} /></label>
            <label>Обязательные расходы, ₽<input name="expenses" type="number" min="0" step="0.01" defaultValue={data.monthly_expenses == null ? '' : data.monthly_expenses / 100} /></label>
          </div>
          <p className="muted">Базовый план и события суммируются. Если перенесли сумму в события, исключите её из базового плана. Оставьте сумму пустой, если она неизвестна.</p>
          <label className="finance-check"><input name="complete" type="checkbox" defaultChecked={data.obligations_complete} /> Все обязательные расходы и долги учтены</label>
          <button className="button ghost small" disabled={pending}>Сохранить базовый план</button>
        </form>
      </details>
      {!compact && (data.events.length ? <ul className="finance-events" aria-label="События финансового календаря">
        {data.events.map((event) => <li key={event.id}>
          <div><strong>{event.label}</strong><small>{day(event.day)} · {frequencies[event.frequency]}</small>
            <small>{kinds[event.kind]}</small>
            <small>{event.settled_on ? `Проведено ${day(event.settled_on)}` : statuses[event.status]}</small></div>
          <b className={event.kind}>{money(event.amount)}</b>
          {!event.locked && <button className="icon" aria-label={`Изменить: ${event.label}`} onClick={() => { setError(''); setEdit(event) }}><Pencil size={17} /></button>}
        </li>)}
      </ul> : <p className="muted">Добавьте доходы, расходы, накопления или внешние обязательства.</p>)}
      {!!data.pending_obligations.length && <div className="pending-obligations">
        <h3>Неоплаченные обязательства</h3>
        <ul className="finance-events">{data.pending_obligations.map((obligation) => (
          <li key={`${obligation.event_id}:${obligation.day}`}>
            <div><strong>{kinds[obligation.kind]}</strong>
              <small>{day(obligation.day)} · {obligation.confirmed ? 'Ожидает оплаты' : 'Требует подтверждения'}</small></div>
            <b>{money(obligation.amount)}</b>
            <button className="button ghost small" disabled={pending} onClick={() => pay(obligation)}>Оплатить</button>
          </li>
        ))}</ul>
      </div>}
      {edit && <Modal title={editingEvent ? 'Изменить событие' : edit === 'expense' ? 'Добавить расход' : 'Добавить событие'} close={() => { if (!pending) { setEdit(null); setError('') } }}>
        <EventForm event={editingEvent} expenseMode={edit === 'expense'} today={data.today} pending={pending} error={error} save={saveEvent} />
      </Modal>}
    </>}
  </section>
}
