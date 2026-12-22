// Sign-in form and owner shell, in the old body order (#login, #owner). The shell mounts with
// the first /owner/state and then stays mounted (hidden when signed out) so drafts survive a 401.
import { useSession } from '../hooks/useSession';
import { Shell } from './Shell';
import { SignIn } from './SignIn';

export function Screens() {
  const { state } = useSession();
  return (
    <>
      <SignIn />
      {state ? <Shell /> : null}
    </>
  );
}
