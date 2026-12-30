// Root: status toast, session, shared password dialog (it follows the session), then sign-in
// screen and owner shell.
import { PasswordProvider } from './password/PasswordProvider';
import { SessionProvider } from './session/SessionProvider';
import { StatusProvider } from './status/StatusProvider';
import { StatusToast } from './status/StatusToast';
import { Screens } from './shell/Screens';

export function App() {
  return (
    <StatusProvider>
      <SessionProvider>
        <PasswordProvider>
          <Screens />
          <StatusToast />
        </PasswordProvider>
      </SessionProvider>
    </StatusProvider>
  );
}
