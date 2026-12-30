// Connect: where an agent learns this Mirror, and the connection details for its host.
import { useOwnerState } from '../../hooks/useOwnerState';
import { ViewSection } from '../../shell/ViewSection';
import { AgentDocs } from './AgentDocs';
import { connectionText } from './agentSetup';

export function ConnectView() {
  const state = useOwnerState();
  return (
    <ViewSection aria-labelledby="h-connect">
      <header className="view-head">
        <h2 id="h-connect" className="view-name">
          Connect an agent
        </h2>
        <p className="lede">
          Everything an AI agent needs to learn this Mirror. These documents are public on your
          network and contain no keys.
        </p>
      </header>
      <AgentDocs />
      <h2>Connection details</h2>
      <pre id="connection" className="code">
        {connectionText(state, location.origin)}
      </pre>
      <p className="hint">
        UI updates are available in Updates. OS updates, app installation and native playback are
        not available yet.
      </p>
    </ViewSection>
  );
}
