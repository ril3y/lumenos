// Services: owner-only controls for the fixed background services, grouped by purpose into tiles,
// one compact row each. Turning on a camera or microphone service asks for the Mirror password in
// the shared confirm dialog; nothing else does. On laptops the tiles scroll inside their area, so
// the page itself never does.
import { ViewIntro } from '../../components/ViewIntro';
import { ViewSection } from '../../shell/ViewSection';
import { ServiceList } from './ServiceList';
import { ServicesBar } from './ServicesBar';
import { useServices } from './useServices';

export function ServicesView() {
  const services = useServices();
  return (
    <ViewSection
      aria-label="Services"
      aria-busy={services.busy ? 'true' : undefined}
      className="fit svc-view"
    >
      <h2 className="view-name">Services</h2>
      <ViewIntro
        actions={
          <button
            type="button"
            className="secondary svc-refresh"
            aria-label="Refresh services"
            disabled={services.refreshLocked}
            onClick={() => void services.read()}
          >
            Refresh
          </button>
        }
      >
        Background services on your Mirror. Off stops a service. Manual lets you start it yourself.
        Automatic also starts it at boot.
      </ViewIntro>
      <ServicesBar result={services.result} busy={services.busy} onChange={services.change} />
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
