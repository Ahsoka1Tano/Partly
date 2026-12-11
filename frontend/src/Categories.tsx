import { Backpack, Grid2X2, Headphones, Keyboard, Laptop, NotebookPen, Package, Shirt, Smartphone, Speaker, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { Product } from './api'

const icons: Record<string, typeof Package> = {
  'Смартфоны': Smartphone, 'Ноутбуки и компьютеры': Laptop, 'Наушники': Headphones,
  'Компьютерная периферия': Keyboard, 'Электроника': Speaker, 'Одежда': Shirt,
  'Аксессуары': Backpack, 'Товары для учёбы': NotebookPen,
}

export function diverseProducts(products: Product[]) {
  const groups = new Map<string, Product[]>()
  for (const product of products) {
    const group = groups.get(product.category) ?? []
    group.push(product)
    groups.set(product.category, group)
  }
  const queues = [...groups.values()]
  // Interleave the existing catalog groups so newly imported categories don't start below the fold.
  const order = queues.flatMap((queue, index) => {
    const half = Math.ceil(queues.length / 2)
    return index < half ? [queue, ...(queues[index + half] ? [queues[index + half]] : [])] : []
  })
  return Array.from({ length: Math.max(0, ...order.map((queue) => queue.length)) }, (_, index) =>
    order.flatMap((queue) => queue[index] ? [queue[index]] : []),
  ).flat()
}

export function Categories({ categories, current, onPick, close }: {
  categories: string[]; current: string; onPick: (category: string) => void; close: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => { element?.close() }
  }, [])

  return <dialog id="market-categories" className="category-dialog" ref={dialog} aria-labelledby="market-categories-title"
    onCancel={(event) => { event.preventDefault(); close() }}
    onClick={(event) => { if (event.target === event.currentTarget) close() }}>
    <div className="category-panel">
      <header className="modal-head"><h2 id="market-categories-title">Категории товаров</h2>
        <button className="icon" aria-label="Закрыть категории" onClick={close}><X size={20} /></button>
      </header>
      <ul className="category-options">
        {['', ...categories].map((name) => {
          const Icon = name ? icons[name] ?? Package : Grid2X2
          return <li key={name}><button aria-pressed={name === current} onClick={() => onPick(name)}>
            <Icon size={18} /><span>{name || 'Все товары'}</span>
          </button></li>
        })}
      </ul>
    </div>
  </dialog>
}
