// Services: owner-only controls for the fixed background services, one compact row each,
// grouped by purpose. Turning on a camera or microphone service asks for the Mirror password in
// the shared confirm dialog; nothing else does.
import { ViewSection } from '../../shell/ViewSection';
import { ServiceList } from './ServiceList';
import { ServicesBar } from './ServicesBar';
import { useServices } from './useServices';

export function ServicesView() {
  const services = useServices();
  return (
    <ViewSection aria-label="Services" aria-busy={services.busy ? 'true' : undefined}>
      <header className="view-head">
        <h2 className="view-name">Services</h2>
        <p className="lede">
          Background services on your Mirror. Off stops a service. Manual lets you start it
          yourself. Automatic also starts it at boot.
        </p>
      </header>
      <ServicesBar
        result={services.result}
        busy={services.busy}
        refreshLocked={services.refreshLocked}
        onRefresh={() => void services.read()}
        onChange={services.change}
      />
      <ServiceList
        rows={services.rows}
        locked={services.locked}
        unchecked={services.unchecked}
        feedback={services.feedback}
        openDetails={services.openDetails}
        onToggleDetails={services.toggleDetails}
        onChange={services.change}
      />
    </ViewSection>
  );
}
