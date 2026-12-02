import { createRoot } from 'react-dom/client'
import '@fontsource-variable/unbounded'
import '@fontsource-variable/golos-text'
import { App } from './App'
import './style.css'

createRoot(document.getElementById('root')!).render(<App />)
