// Agents: one key per agent with only the permissions it needs. One screen on laptops: the key
// list (it scrolls inside its tile) beside the "add a key" form and its accent Create key tile.
// A new key opens in a sheet over the page until it is saved and hidden.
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
    <ViewSection aria-labelledby="h-agents" className="fit agents">
      <h2 id="h-agents" className="view-name">
        Agents
      </h2>
      <p className="agents-lede">
        Give each agent its own key with only the permissions it needs. Revoking a key also clears
        what it is showing.
      </p>
      <div className="agents-grid">
        <KeyList keys={keys} />
        <CreateKeyForm onBeforeCreate={hide} onCreated={reveal} />
      </div>
      <OneTimeKey secret={secret} setup={setup} onHide={hide} />
    </ViewSection>
  );
}
