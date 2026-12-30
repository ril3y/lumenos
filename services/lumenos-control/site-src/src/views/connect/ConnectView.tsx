// Connect: where an agent learns this Mirror, and the connection details for its host. Two tiles:
// the public documents and the connection details (which scroll inside their tile if long).
import { Tile } from '../../components/Tile';
import { ViewIntro } from '../../components/ViewIntro';
import { useOwnerState } from '../../hooks/useOwnerState';
import { ViewSection } from '../../shell/ViewSection';
import { AgentDocs } from './AgentDocs';
import { connectionText } from './agentSetup';

export function ConnectView() {
  const state = useOwnerState();
  return (
    <ViewSection aria-labelledby="h-connect" className="fit connect-view">
      <h2 id="h-connect" className="view-name">
        Connect an agent
      </h2>
      <ViewIntro>
        Everything an AI agent needs to learn this Mirror. These documents are public on your
        network and contain no keys.
      </ViewIntro>
      <div className="connect-grid">
        <Tile title="Documents" titleId="connect-docs-title" className="connect-docs">
          <AgentDocs />
        </Tile>
        <Tile
          title="Connection details"
          titleId="connect-details-title"
          className="connect-details"
        >
          <pre id="connection" className="code tile-scroll">
            {connectionText(state, location.origin)}
          </pre>
          <p className="hint">
            UI updates are available in Updates. OS updates, app installation and native playback
            are not available yet.
          </p>
        </Tile>
      </div>
    </ViewSection>
  );
}
