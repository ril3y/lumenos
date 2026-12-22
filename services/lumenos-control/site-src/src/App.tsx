// Root: status toast, shared password dialog, session, then sign-in screen and owner shell.
import { PasswordProvider } from './password/PasswordProvider';
import { SessionProvider } from './session/SessionProvider';
import { StatusProvider } from './status/StatusProvider';
import { StatusToast } from './status/StatusToast';
import { Screens } from './shell/Screens';

export function App() {
  return (
    <StatusProvider>
      <PasswordProvider>
        <SessionProvider>
          <Screens />
          <StatusToast />
        </SessionProvider>
      </PasswordProvider>
    </StatusProvider>
  );
}
