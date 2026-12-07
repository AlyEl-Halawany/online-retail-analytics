import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { App } from './app/App';
import './styles/tokens/primitive.css';
import './styles/tokens/semantic.css';
import './styles/global.css';

const container = document.getElementById('root');
if (!container) throw new Error('Missing #root');

// The router has to know the subpath the bundle was served from, or every link and every
// direct entry point resolves one directory too high.
const base = import.meta.env.BASE_URL.replace(/\/$/, '');

createRoot(container).render(
  <StrictMode>
    <BrowserRouter basename={base || '/'}>
      <App />
    </BrowserRouter>
  </StrictMode>,
);
