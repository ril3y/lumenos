import { useMotionStatus } from './useMotionStatus';

export function MotionSensorStatus() {
  const { value, busy, expired, error, checked, read } = useMotionStatus();
  let text = 'Checking motion sensor…';
  let state = 'unknown';
  if (error) text = 'Status not confirmed. ' + error;
  else if (value && expired) text = 'Status is out of date. Checking motion sensor…';
  else if (value) {
    const { service: s, presence: p } = value;
    const running = ['active', 'activating', 'reloading', 'deactivating'].includes(s.active);
    if (!s.available) text = 'Motion sensor is not available on this install.';
    else if (s.privacy_blocked?.includes('camera'))
      text = running
        ? 'Camera access is blocked, but the sensor is still running. Stop camera users in Camera & microphone.'
        : 'Camera access is off. Allow it in Camera & microphone before starting the sensor.';
    else if (s.active === 'failed') text = 'Motion sensor failed. Check Services.';
    else if (s.active === 'activating') text = 'Starting — waiting for motion readings.';
    else if (s.active === 'deactivating') text = 'Stopping motion sensor…';
    else if (s.active === 'reloading') text = 'Reloading motion sensor…';
    else if (s.active === 'active' && (s.mode === 'off' || !s.requires_ok))
      text = 'Running while switched off here. Choose Off in Services to stop it.';
    else if (s.active === 'active') {
      if (p.status === 'fresh') {
        text = 'Running · motion signal ' + Math.floor(p.motion_age_s!) + ' s ago';
        state = 'fresh';
      } else
        text =
          p.reading_age_s === null
            ? 'Running, but no valid motion readings.'
            : 'Running, but no readings for ' + Math.floor(p.reading_age_s) + ' s.';
    } else if (s.mode === 'off') text = 'Off — turn it on in Services.';
    else if (s.active === 'inactive')
      text =
        'Stopped · ' +
        (s.mode === 'automatic' ? 'Automatic at boot' : 'Manual start') +
        '. Start it in Services.';
    else text = 'Motion sensor state is not confirmed. Check Services.';
  }
  return (
    <div className="fe-motion-status" aria-busy={busy}>
      <p className="fe-sensor" role="status">
        <i className="fe-dot" data-state={state} />
        {text}
      </p>
      <p className="fe-help">
        <a href="#services">Services</a> · <a href="#privacy">Camera & microphone</a>
        {checked && !error ? ' · Checked ' + checked : ''}
      </p>
      <button type="button" className="btn secondary" disabled={busy} onClick={() => void read()}>
        Refresh motion status
      </button>
    </div>
  );
}
