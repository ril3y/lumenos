// GET /owner/ssh and the replies of its changes.

export interface SshKey {
  fingerprint: string;
  kind: string;
  /** e.g. "Ed25519", "RSA". */
  label: string;
  bits: number;
  comment: string;
}

export interface HostKey {
  kind: string;
  label: string;
  fingerprint: string;
}

export interface SshState {
  account: string;
  keys: SshKey[];
  /** Lines in authorized_keys this page does not manage (kept as they are). */
  other_lines: number;
  limit: number;
  host_keys: HostKey[];
  rsa_min_bits: number;
  /** false when a change was made but its audit record could not be written. */
  audit_recorded?: boolean;
}

const isString = (value: unknown): value is string => typeof value === 'string';

function isKey(value: unknown): value is SshKey {
  const v = value as SshKey | null;
  return (
    !!v &&
    isString(v.fingerprint) &&
    isString(v.kind) &&
    isString(v.label) &&
    typeof v.bits === 'number' &&
    isString(v.comment)
  );
}

function isHostKey(value: unknown): value is HostKey {
  const v = value as HostKey | null;
  return !!v && isString(v.kind) && isString(v.label) && isString(v.fingerprint);
}

export function isSshState(value: unknown): value is SshState {
  const v = value as SshState | null;
  return (
    !!v &&
    isString(v.account) &&
    Array.isArray(v.keys) &&
    v.keys.every(isKey) &&
    typeof v.other_lines === 'number' &&
    typeof v.limit === 'number' &&
    Array.isArray(v.host_keys) &&
    v.host_keys.every(isHostKey) &&
    typeof v.rsa_min_bits === 'number'
  );
}
