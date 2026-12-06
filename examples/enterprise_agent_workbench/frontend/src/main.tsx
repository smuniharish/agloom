import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import './styles.css'
import './knowledge/styles.css'
import './chatbot/styles.css'
import './rca/styles.css'

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)