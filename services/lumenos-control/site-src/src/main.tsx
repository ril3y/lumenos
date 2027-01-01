// Entry point. Styles keep the old per-file split and load in a fixed order.
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import './styles/owner.css';
import './styles/primitives.css';
import './styles/shell.css';
import './styles/views.css';
import './styles/face.css';
import './styles/schedule.css';
import './styles/mirror.css';
import './styles/camera.css';
import './styles/system.css';
import './styles/services.css';
import './styles/updates.css';
import './styles/privacy.css';
import './styles/agents.css';
import './styles/ssh.css';
import './styles/networks.css';
import './styles/voice.css';
import './styles/connect.css';
import './styles/apps.css';

const root = document.getElementById('root');
if (!root) throw new Error('Missing #root');
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
