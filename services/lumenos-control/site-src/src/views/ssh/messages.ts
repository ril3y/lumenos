// Owner-readable text for SSH key refusals, and the password-dialog reasons.
import type { SshKey } from './types';

const ERRORS: Readonly<Record<string, string>> = {
  ssh_fields_invalid: 'Paste one public key on a single line.',
  ssh_key_invalid:
    'That is not a valid public key. Paste the contents of the .pub file, e.g. ~/.ssh/id_ed25519.pub.',
  ssh_key_type_refused:
    'This key type is not accepted. Use an Ed25519 key (ssh-keygen -t ed25519), ECDSA, or RSA of 3072 bits or more. Never paste a private key.',
  ssh_key_options_refused:
    'Keys with options (from=, command=, …) can’t be added here. Paste the plain key.',
  ssh_key_comment_invalid:
    'The key’s comment must be plain text of 128 characters or fewer. Remove the comment or shorten it.',
  ssh_key_too_weak: 'This RSA key is too small. Use Ed25519, or RSA of at least 3072 bits.',
  ssh_key_exists: 'This key can already log in.',
  ssh_key_limit: 'The Mirror already has the most keys it allows. Remove one first.',
  ssh_keys_full: 'The Mirror’s key file is full. Remove a key or an unused line first.',
  ssh_key_not_found: 'That key was already removed. Refresh to see the current list.',
  ssh_last_key: 'This is the last key that can log in. Confirm to remove it anyway.',
  ssh_home_untrusted:
    'The Mirror’s SSH folder has unexpected owners or permissions, so nothing was changed.',
  ssh_keys_unreadable: 'The Mirror’s key file could not be read safely, so nothing was changed.',
  ssh_audit_unavailable: 'The change could not be recorded, so it was not made. Try again.',
  ssh_password_required: 'Enter your Mirror password to change SSH access.',
  ssh_unavailable: 'SSH key settings are unavailable right now. Refresh and try again.',
};

const FALLBACK = 'The change was not confirmed. Refresh before retrying.';

export function sshErrorMessage(error: unknown): string {
  const e = error as { code?: unknown; message?: unknown } | null;
  const code = typeof e?.code === 'string' ? e.code : '';
  const message = typeof e?.message === 'string' ? e.message : '';
  return ERRORS[code] || message || FALLBACK;
}

/** The key's name on the page: its comment, else its type. */
/** Shown after a change that was made but could not be written to the audit log. */
export const UNRECORDED = ' The change was made, but it could not be written to the audit log.';

export function keyName(key: Pick<SshKey, 'comment' | 'label'>): string {
  return key.comment || key.label + ' key';
}

export function addReason(name: string): string {
  return 'Anyone with the private half of “' + name + '” will be able to log in to this Mirror.';
}

export function removeReason(name: string, last: boolean, otherLines: number): string {
  // Lines set up another way (e.g. the same key with options) may still let someone in: never
  // claim SSH is closed while any remain.
  if (otherLines > 0)
    return (
      '“' +
      name +
      '” will be removed from the keys added here. Lines in the key file set up another way are not changed and may still allow login.'
    );
  return last
    ? 'This is the last key. After it is removed, nobody can log in over SSH until you add a key here again.'
    : '“' + name + '” will no longer be able to log in to this Mirror.';
}
