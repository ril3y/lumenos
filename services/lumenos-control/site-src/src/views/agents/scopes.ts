// Agent key permissions: chip labels and the phrases used in the confirmation text.
import type { Scope } from '../../api/types';

const CHIP_LABELS: Readonly<Record<string, string>> = {
  'cards:write': 'Show cards',
  'state:read': 'Read status',
};

const ABILITIES: Readonly<Record<string, string>> = {
  'cards:write': 'show cards',
  'state:read': 'read display status',
};

/** The chip text for a scope (unknown scopes show as-is). */
export function scopeLabel(scope: Scope): string {
  return CHIP_LABELS[scope] || scope;
}

/** Why a new key needs the password: what "<name>" will be able to do. */
export function createReason(name: string, scopes: readonly Scope[]): string {
  const abilities = scopes.length
    ? scopes.map((scope) => ABILITIES[scope]).join(' and ')
    : 'do nothing';
  return '“' + name + '” will be able to ' + abilities + ' on your Mirror.';
}

/** Why revoking a key needs the password. */
export function revokeReason(name: string): string {
  return (
    '“' + name + '” will stop working immediately. Agents using it lose access to your Mirror.'
  );
}
