import { CalendarDays, Plus, Check, Clock3, ChevronRight } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { api, createIdempotentPost, day, money, type Overview } from './api'
import { addDays, Modal } from './ui'
import { Agenda, History, kinds, statuses, frequencies, nextDate, type CalendarEvent as Event } from './FinanceViews'

const route = '/financial-profile'
const expenseHints = {
  planned: 'Расход сохранится как неподтверждённое обязательство.',
  confirmed: 'Расход попадёт в календарь. Сейчас сумма не спишется.',
  recorded: 'Сумма спишется с виртуального кошелька и появится в истории.',
}

type FinancialProfile = {
  categories?: string[]
  subscriptions?: { id: number; title: string; amount: number; due: string; period: string }[]
  today: string; income: number | null; monthly_expenses: number | null
  obligations_complete: boolean; events: Event[]
  pending_optional_expenses?: { event_id: number; kind?: 'expense'; day: string; amount: number; confirmed: boolean; label: string }[]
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

function EventForm({ event, expenseMode, today, initialDay, save, pending, error, categories }: {
  categories?: string[]
  event: Event | null; expenseMode: boolean; today: string; initialDay: string | null; save: (data: FormData) => Promise<void>; pending: boolean; error: string
}) {
  const [status, setStatus] = useState(event?.status ?? 'confirmed')
  const [confirmed, setConfirmed] = useState(event?.status !== 'planned')
  const [kind, setKind] = useState<Event['kind']>(event?.kind ?? (expenseMode ? 'expense' : 'income'))
  const [mandatory, setMandatory] = useState(event?.mandatory ?? true)
  const expense = kind === 'expense'
  const optional = expense && !mandatory
  const firstDay = event ? nextDate(event, addDays(today, 1)) : initialDay
  const [date, setDate] = useState(firstDay && firstDay > today ? firstDay : addDays(today, 1))
  const [frequency, setFrequency] = useState(event?.frequency ?? 'once')
  const actual = status === 'recorded'
  return <form className="form" onSubmit={(e) => { e.preventDefault(); void save(new FormData(e.currentTarget)) }}>
    {expense && <div className="expense-mode" role="group" aria-label="Когда учесть расход">
      <button type="button" aria-pressed={!actual} onClick={() => { if (actual) setStatus(confirmed ? 'confirmed' : 'planned') }}>
        <Clock3 size={18} />Запланированный</button>
      <button type="button" disabled={!!event && event.frequency !== 'once'} aria-pressed={actual} onClick={() => setStatus('recorded')}>
        <Check size={18} />Фактический</button>
    </div>}
    {expense && <p className="muted fine" aria-live="polite">{optional && status === 'planned'
      ? 'План без автосписания. Баланс и лимит изменятся после подтверждения фактической траты.' : expenseHints[status]}</p>}
    <label>Название<input name="label" required maxLength={80} defaultValue={event?.label} placeholder={expense ? 'Например, оплата интернета' : 'Например, стипендия'} /></label>
    {expenseMode ? <input type="hidden" name="kind" value="expense" /> : <label>Вид события<select name="kind" value={kind} onChange={e => setKind(e.target.value as Event['kind'])}>
      {Object.entries(kinds).map(([key, title]) => <option value={key} key={key}>{title}</option>)}
    </select></label>}
    <div className="finance-fields">
      <label>Сумма, ₽<input name="amount" type="number" step="0.01" min="0.01" required defaultValue={event ? event.amount / 100 : undefined} /></label>
      <label>Дата<input name="day" type="date" min={actual ? today : addDays(today, 1)} max={actual ? today : '9999-12-31'}
        value={actual ? today : date} readOnly={actual} required onChange={(e) => setDate(e.target.value)} /></label>
    </div>
    {expense ? <>
      <label>Категория<input name="category" list="expense-categories" maxLength={80}
        defaultValue={event?.category} placeholder="Например, транспорт" /></label>
      <datalist id="expense-categories">{categories?.map(c => <option key={c} value={c} />)}</datalist>
      <input type="hidden" name="status" value={status} />
      <fieldset className="expense-kind"><legend>Тип расхода</legend>
        <label><input type="radio" name="mandatory" value="true" checked={mandatory} onChange={() => setMandatory(true)} />Обязательный</label>
        <label><input type="radio" name="mandatory" value="false" checked={optional} onChange={() => setMandatory(false)} />Необязательный</label>
      </fieldset>
      {!actual && <label className="confirm-plan"><input type="checkbox" checked={status === 'confirmed'}
        onChange={e => { setConfirmed(e.target.checked); setStatus(e.target.checked ? 'confirmed' : 'planned') }} />Подтвердить списание в указанную дату</label>}
    </> : <label>Статус<select name="status" value={status} onChange={(e) => setStatus(e.target.value as Event['status'])}>
      {Object.entries(statuses).filter(([key]) => key !== 'recorded' || !event || event.frequency === 'once').map(([key, title]) =>
        <option value={key} key={key}>{title}</option>)}
    </select></label>}
    {actual ? <input type="hidden" name="frequency" value="once" /> : <label>Периодичность<select name="frequency" value={frequency} onChange={(e) => setFrequency(e.target.value as Event['frequency'])}>
      {Object.entries(frequencies).map(([key, title]) => <option value={key} key={key}>{title}</option>)}
    </select></label>}
    {!expense && <p className="muted fine">{actual
      ? 'Операция изменит виртуальный баланс сегодня и сохранится в истории.'
      : 'Подтверждение относится к виртуальному календарю. Предварительный план не зачисляется на кошелёк.'}</p>}
    {event && <p className="muted fine">{event.frequency !== 'once' && 'Изменения затронут всю серию с выбранной даты. '}Удаление записей пока недоступно.</p>}
    {error && <p className="error" role="alert">{error}</p>}
    <button className="button primary" disabled={pending}>{expense ? actual ? 'Списать с баланса' : 'Сохранить расход' : 'Сохранить событие'}</button>
  </form>
}

export function FinancialProfile({ overview, refreshed, tab, openTab }: {
  overview: Overview; refreshed: () => Promise<void>; tab: string; openTab: (tab: 'Операции' | 'Календарь') => void
}) {
  const { today } = overview
  const compact = tab === 'Обзор'
  const [selected, select] = useState<string | null>(null)
  const [data, setData] = useState<FinancialProfile | null>(null)
  const [edit, setEdit] = useState<Event | 'expense' | 'new' | 'subscription' | null>(null)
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
  }, [overview, tab])

  useEffect(() => {
    if (!notice) return
    const timeout = window.setTimeout(() => setNotice(''), 3500)
    return () => window.clearTimeout(timeout)
  }, [notice])

  async function save(work: () => Promise<unknown>, destination?: 'Календарь' | 'Операции') {
    setPending(true); setError(''); setNotice('')
    try {
      await work()
      if (edit) select(null)
      setEdit(null)
      setNotice(edit ? 'Запись сохранена' : 'Финансовый профиль обновлён')
      const [next] = await Promise.all([api<FinancialProfile>(route), refreshed()])
      setData(next)
      if (destination) openTab(destination)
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
      const payload = {
        ...Object.fromEntries(form), amount: kopecks(form.get('amount')),
        ...(form.has('mandatory') && { mandatory: form.get('mandatory') === 'true' }),
      }
      if (editingEvent) return api(route + '/events/' + editingEvent.id, 'PUT', payload)
      return postEvent(route + '/events', payload)
    }, form.get('status') === 'recorded' ? 'Операции' : 'Календарь')
  }

  function pay(obligation: Pick<FinancialProfile['pending_obligations'][number], 'event_id' | 'day' | 'amount'>) {
    const path = `${route}/obligations/${obligation.event_id}/${obligation.day}/pay`
    if (!window.confirm(`Списать ${money(obligation.amount)} с виртуального кошелька?`)) return
    void save(() => api(path, 'POST', undefined, crypto.randomUUID()))
  }

  const history = <History overview={overview} events={data?.events ?? []} compact={compact} showAll={() => openTab('Операции')}
    pending={pending} classify={(id, mandatory) => void save(() => api(route + '/transactions/' + id + '/mandatory?mandatory=' + mandatory, 'PUT'))} />
  if (tab === 'Операции') return <>{error && <p className="error span-2" role="alert">{error}</p>}{history}</>
  return <><section className={compact ? 'card calendar compact' : 'card calendar span-2'} aria-labelledby="financial-profile-title">
    <div className="calendar-tools">
      <div className="section-heading">
        <h2 id="financial-profile-title"><CalendarDays size={20} /> {compact ? 'Календарь' : 'Финансовый календарь'}</h2>
        {compact ? <button className="link" onClick={() => { select(null); openTab('Календарь') }}>Все планы <ChevronRight size={16} /></button>
          : <time className="muted" dateTime={today}>{day(today)}</time>}
      </div>
      {data && <div className="row-actions">
        <button className="button primary small" aria-label="Добавить расход" disabled={pending} onClick={() => { setError(''); setEdit('expense') }}><Plus size={17} />Расход</button>
        <button className="button ghost small" aria-label="Добавить событие" disabled={pending} onClick={() => { setError(''); setEdit('new') }}><Plus size={17} />Событие</button>
      </div>}
    </div>
    {notice && <p className="save-notice" role="status">{notice}</p>}
    {error && !edit && <p className="error" role="alert">{error}</p>}
    {!data && !error && <p className="muted">Загружаем календарь…</p>}
    {data && <>
      {data.subscriptions && <details className="finance-baseline">
        <summary>Подписки Аиши · {data.subscriptions.length}</summary>
        <p className="fine muted">Личный бюджет. Даты по обычному календарю. Списание только по кнопке «Внести» в Telegram.</p>
        <ul className="finance-events">{data.subscriptions.map(sub => <li key={sub.id}>
          <div><strong>{sub.title}</strong><small>{day(sub.due)} · {sub.period}</small></div>
          <b>{money(sub.amount)}</b>
          <button className="link" disabled={pending} aria-label={'Удалить подписку ' + sub.title} onClick={() => {
            if (window.confirm('Удалить подписку «' + sub.title + '» в Аише?'))
              void save(() => api(route + '/subscriptions/' + sub.id, 'DELETE'))
          }}>Удалить</button>
        </li>)}</ul>
        <button className="link" disabled={pending} onClick={() => { setError(''); setEdit('subscription') }}>Добавить подписку</button>
      </details>}
      {!compact && <Agenda overview={overview} events={data.events} pending={pending} selected={selected} select={select}
        edit={event => { setError(''); setEdit(event) }} />}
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
      {!!data.pending_obligations.length && <div className="pending-obligations">
        <h3>Неоплаченные обязательства</h3>
        <ul className="finance-events">{data.pending_obligations.map((obligation) => (
          <li key={`${obligation.event_id}:${obligation.day}`}>
            <div><strong>{data.events.find(event => event.id === obligation.event_id)?.label ?? kinds[obligation.kind]}</strong>
              <small>{day(obligation.day)} · {obligation.confirmed ? 'Ожидает оплаты' : 'Требует подтверждения'}</small></div>
            <b>{money(obligation.amount)}</b>
            <button className="button ghost small" disabled={pending} onClick={() => pay(obligation)}>Оплатить</button>
          </li>
        ))}</ul>
      </div>}
      {!!data.pending_optional_expenses?.length && <div className="pending-obligations">
        <h3>Неоплаченные необязательные расходы</h3>
        <ul className="finance-events">{data.pending_optional_expenses.map(item =>
          <li key={`${item.event_id}:${item.day}`}>
            <div><strong>{item.label}</strong><small>{day(item.day)}</small></div>
            <b>{money(item.amount)}</b>
            <button className="button ghost small" disabled={pending} onClick={() => pay(item)}>Оплатить</button>
          </li>)}</ul>
      </div>}
      {edit === 'subscription' && <Modal title="Добавить подписку" close={() => { if (!pending) setEdit(null) }}>
        <form className="form" onSubmit={e => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          void save(() => postEvent(route + '/subscriptions', { title: form.get('title'), amount: kopecks(form.get('amount')),
            every: Number(form.get('every')), unit: form.get('unit') }))
        }}>
          <label>Название<input name="title" required maxLength={60} /></label>
          <label>Сумма, ₽<input name="amount" type="number" min="0.01" step="0.01" required /></label>
          <div className="finance-fields">
            <label>Интервал<input name="every" type="number" min="1" max="365" defaultValue="1" required /></label>
            <label>Период<select name="unit" defaultValue="month"><option value="day">День</option><option value="week">Неделя</option><option value="month">Месяц</option><option value="year">Год</option></select></label>
          </div>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="button primary" disabled={pending}>Сохранить подписку</button>
        </form>
      </Modal>}
      {edit && edit !== 'subscription' && <Modal title={editingEvent ? 'Изменить событие' : edit === 'expense' ? 'Добавить расход' : 'Добавить событие'} close={() => { if (!pending) { setEdit(null); setError('') } }}>
        <EventForm event={editingEvent} categories={data.categories} expenseMode={edit === 'expense'} initialDay={compact ? null : selected} today={data.today} pending={pending} error={error} save={saveEvent} />
      </Modal>}
    </>}
  </section>{compact && history}</>
}
