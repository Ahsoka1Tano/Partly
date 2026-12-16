import { Backpack, Diamond, Lamp, Mountain, Shield, Sparkles, Tent, Telescope, Volume2, Grid2X2, Headphones, Keyboard, Laptop, NotebookPen, Package, Shirt, Smartphone, Speaker, X } from 'lucide-react'
import { useDialog } from './ui'
import type { Product } from './api'

const icons: Record<string, typeof Package> = {
  'Снаряжение и маскировка': Tent, 'Артефакты и освещение': Sparkles, 'Броня и защита': Shield,
  'Снаряжение и стрельба': Mountain, 'Снаряжение и освещение': Lamp, 'Реликвии и ювелирные изделия': Diamond,
  'Оружие и защита': Shield, 'Магические артефакты и снаряжение': Sparkles, 'Артефакты и прорицание': Telescope,
  'Сигнальное и походное снаряжение': Volume2,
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
  // Show one item per category before repeating a category.
  const order = [...groups.values()]
  return Array.from({ length: Math.max(0, ...order.map((queue) => queue.length)) }, (_, index) =>
    order.flatMap((queue) => queue[index] ? [queue[index]] : []),
  ).flat()
}

export function Categories({ categories, products, current, onPick, close: onDismiss }: {
  categories: string[]; products: Product[]; current: string; onPick: (category: string) => void; close: () => void
}) {
  const { ref: dialog, close } = useDialog(onDismiss)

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
          const count = name ? products.filter(product => product.category === name).length : products.length
          const label = name || 'Все товары'
          return <li key={name}><button aria-label={`${label} · ${count}`} aria-pressed={name === current} onClick={() => onPick(name)}>
            <Icon size={18} /><span>{label}</span><small>{count}</small>
          </button></li>
        })}
      </ul>
    </div>
  </dialog>
}
