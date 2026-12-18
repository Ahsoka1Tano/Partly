export type User = { id: number; name: string; email: string; is_admin: boolean; is_demo: boolean; telegram_linked: boolean }
type CatalogCard = { image_url: string; rating: number; review_count: number; stock: number; specifications: string[] }
export type Product = { id: number; name: string; category: string; price: number; detail: string; image: number; first: number; count: number; card: CatalogCard | null }
export type Item = Pick<Product, 'id' | 'name' | 'price' | 'category'>
export type Payment = { id: number; order_id: number; number: number; amount: number; due: string; paid: string | null; status: 'paid' | 'overdue' | 'upcoming' }
export type Order = {
  id: number; day: string; total: number; items: Item[]; method: 'wallet' | 'bnpl'; paid: number
  delivery_status: 'placed' | 'packing' | 'in_transit' | 'ready' | 'received'
  ready_on: string; received_on: string | null; completed: boolean
}
export type Notice = { id: number; payment_id: number | null; order_id?: number | null; day: string; kind: string; text: string; mode: 'template' | 'gigachat'; read: boolean }
export type Ledger = { id: number; event_id?: number; mandatory?: boolean; source_day?: string; can_classify?: boolean; label?: string; category?: string | null; day: string; amount: number; kind: string }
type ForecastDay = { day: string; savings: number; income: number; additional: number; expenses: number; debts: number; reserve: number; cash: number }
type RiskForecast = {
  limit: number; q: number; equal_price: number; reason: string | null; limiting_date: string | null
  history_mode: 'personal' | 'group' | 'insufficient'; wallet: number; reserved_expenses: number; days: ForecastDay[]
}
export type Decision = { id?: number; approved: boolean; limit: number; reason: string; amounts: number[]; dates?: string[]; text: string; limit_text?: string; mode: Notice['mode']; total: number }
export type Selections = { cart: number[]; favorite: number[] }
export type Overview = {
  today: string
  profile: { income: number | null; expenses: number | null; overdue: boolean }
  forecast: RiskForecast
  limit: number; active: number; next_payment: Payment | null; balance: number; debt: number
  payments: Payment[]; orders: Order[]; transactions: Ledger[]; notices: Notice[]
  months: { month: string; income: number; expenses: number }[]
  categories: Record<string, number>
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}

export async function api<T>(path: string, method = 'GET', body?: unknown, key?: string): Promise<T> {
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (key) headers['Idempotency-Key'] = key
  const response = await fetch('/api' + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
  if (response.status === 204) return undefined as T
  const data = await response.json()
  if (!response.ok) {
    const message = typeof data.detail === 'string' ? data.detail : 'Проверьте введённые данные'
    throw new ApiError(response.status, message)
  }
  return data as T
}

export function createIdempotentPost({ keepKeyOnClientError = false } = {}) {
  let operation: { fingerprint: string; key: string } | null = null

  return async function post<T>(path: string, body?: unknown): Promise<T> {
    const fingerprint = JSON.stringify([path, body])
    if (operation?.fingerprint !== fingerprint) {
      operation = { fingerprint, key: crypto.randomUUID() }
    }
    const current = operation

    try {
      const result = await api<T>(path, 'POST', body, current.key)
      if (operation === current) operation = null
      return result
    } catch (problem) {
      if (operation === current && !keepKeyOnClientError && problem instanceof ApiError && problem.status < 500) {
        operation = null
      }
      throw problem
    }
  }
}

const rubles = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB', minimumFractionDigits: 0 })
const rublesWithKopecks = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB' })
export const money = (kopecks: number) => (kopecks % 100 ? rublesWithKopecks : rubles).format(kopecks / 100)
export const day = (value: string) => new Date(value + 'T12:00:00').toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' })
export const mode = (value: string) => value === 'gigachat' ? 'GigaChat' : 'Шаблонный режим'
export const ledgerLabels: Record<string, string> = {
  income: 'Виртуальный доход', expense: 'Дополнительные расходы', salary: 'Регулярный доход', living: 'Обязательные расходы', savings: 'Перевод из накоплений', external_debt: 'Погашение внешнего долга', topup: 'Пополнение', purchase: 'Покупка', installment: 'Платёж по рассрочке',
}
