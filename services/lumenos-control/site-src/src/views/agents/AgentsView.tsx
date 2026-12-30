// Agents: one key per agent with only the permissions it needs, and the one-time key display.
import { useOwnerState } from '../../hooks/useOwnerState';
import { ViewSection } from '../../shell/ViewSection';
import { CreateKeyForm } from './CreateKeyForm';
import { KeyList } from './KeyList';
import { OneTimeKey } from './OneTimeKey';
import { useOneTimeKey } from './useOneTimeKey';

export function AgentsView() {
  const { keys } = useOwnerState();
  const { secret, setup, hide, reveal } = useOneTimeKey();
  return (
    <ViewSection aria-labelledby="h-agents">
      <header className="view-head">
        <h2 id="h-agents" className="view-name">
          Agents
        </h2>
        <p className="lede">
          Give each agent its own key with only the permissions it needs. Revoking a key also clears
          what it is showing.
        </p>
      </header>
      <OneTimeKey secret={secret} setup={setup} onHide={hide} />
      <h2>Keys</h2>
      <KeyList keys={keys} />
      <h2>Add an agent key</h2>
      <CreateKeyForm onBeforeCreate={hide} onCreated={reveal} />
    </ViewSection>
  );
}
