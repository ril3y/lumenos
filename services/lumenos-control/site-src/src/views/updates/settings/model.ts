// GET/POST /owner/updates/settings, /automatic and /developer (contract
// developer-owner-controls-v1). Pure data: no React, no imports, so tests run it with plain Node.
// Root is the authority for every value here. Validation in this file only catches typing
// mistakes before the password prompt; it never decides what the Mirror trusts.

export type UpdateComponent = 'ui' | 'os';
export const COMPONENTS: readonly UpdateComponent[] = ['ui', 'os'];

export const COMPONENT_NAMES: Readonly<Record<UpdateComponent, string>> = {
  ui: 'Display software',
  os: 'Operating system',
};

export interface AutomaticComponent {
  auto_install: boolean;
  /** "" means any time; otherwise strict "HH-HH" (00..23). */
  install_hours: string;
}

export interface Endpoint {
  url: string;
  key: string;
  ca: { pem: string; sha256: string };
}

export interface Fingerprints {
  /** OpenSSH SHA256 fingerprint of the signing key, measured by root. */
  key: string;
  /** SHA-256 of the CA certificate's DER bytes, lower-case hex, measured by root. */
  ca: string;
}

export interface InstalledOrigin {
  component: string;
  version: string;
  role: string;
  namespace: string;
  signer: string;
  raw_sha256: string;
  revision: number;
  source_id: string;
  policy_revision: number;
}

export interface UpdateSettings {
  schema: 1;
  automatic: {
    revision: number;
    components: Record<UpdateComponent, AutomaticComponent>;
  };
  developer: {
    schema: 1;
    revision: number;
    enabled: boolean;
    components: Record<UpdateComponent, Endpoint | null>;
  };
  fingerprints: Record<UpdateComponent, Fingerprints | null>;
  installed_origin: Record<UpdateComponent, InstalledOrigin | null>;
}

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v);
const isStr = (v: unknown): v is string => typeof v === 'string';
const isRev = (v: unknown): v is number => Number.isSafeInteger(v) && (v as number) >= 0;

function exactKeys(v: Obj, keys: readonly string[]): boolean {
  const have = Object.keys(v);
  return have.length === keys.length && keys.every((k) => Object.hasOwn(v, k));
}

function perComponent<T>(
  v: unknown,
  item: (x: unknown) => T | undefined,
): Record<UpdateComponent, T> | undefined {
  if (!isObj(v) || !exactKeys(v, COMPONENTS)) return undefined;
  const ui = item(v.ui);
  const os = item(v.os);
  return ui === undefined || os === undefined ? undefined : { ui, os };
}

function automatic(v: unknown): AutomaticComponent | undefined {
  if (!isObj(v) || !exactKeys(v, ['auto_install', 'install_hours'])) return undefined;
  if (typeof v.auto_install !== 'boolean' || !isStr(v.install_hours)) return undefined;
  return { auto_install: v.auto_install, install_hours: v.install_hours };
}

function endpoint(v: unknown): Endpoint | null | undefined {
  if (v === null) return null;
  if (!isObj(v) || !exactKeys(v, ['url', 'key', 'ca'])) return undefined;
  if (!isStr(v.url) || !isStr(v.key) || !isObj(v.ca) || !exactKeys(v.ca, ['pem', 'sha256']))
    return undefined;
  if (!isStr(v.ca.pem) || !isStr(v.ca.sha256)) return undefined;
  return { url: v.url, key: v.key, ca: { pem: v.ca.pem, sha256: v.ca.sha256 } };
}

function fingerprints(v: unknown): Fingerprints | null | undefined {
  if (v === null) return null;
  if (!isObj(v) || !exactKeys(v, ['key', 'ca']) || !isStr(v.key) || !isStr(v.ca)) return undefined;
  return { key: v.key, ca: v.ca };
}

const ORIGIN_TEXT = [
  'component',
  'version',
  'role',
  'namespace',
  'signer',
  'raw_sha256',
  'source_id',
];
function origin(v: unknown): InstalledOrigin | null | undefined {
  if (v === null) return null;
  if (!isObj(v) || !exactKeys(v, [...ORIGIN_TEXT, 'revision', 'policy_revision'])) return undefined;
  if (!ORIGIN_TEXT.every((k) => isStr(v[k])) || !isRev(v.revision) || !isRev(v.policy_revision))
    return undefined;
  return v as unknown as InstalledOrigin;
}

/** The settings document, or null when the reply is not exactly the contract's shape. */
export function parseSettings(v: unknown): UpdateSettings | null {
  if (!isObj(v) || v.schema !== 1) return null;
  if (!exactKeys(v, ['schema', 'automatic', 'developer', 'fingerprints', 'installed_origin']))
    return null;
  const a = v.automatic;
  const d = v.developer;
  if (!isObj(a) || !exactKeys(a, ['revision', 'components']) || !isRev(a.revision)) return null;
  if (!isObj(d) || !exactKeys(d, ['schema', 'revision', 'enabled', 'components'])) return null;
  if (d.schema !== 1 || !isRev(d.revision) || typeof d.enabled !== 'boolean') return null;
  const autoComponents = perComponent(a.components, automatic);
  const devComponents = perComponent(d.components, endpoint);
  const prints = perComponent(v.fingerprints, fingerprints);
  const origins = perComponent(v.installed_origin, origin);
  if (!autoComponents || !devComponents || !prints || !origins) return null;
  return {
    schema: 1,
    automatic: { revision: a.revision, components: autoComponents },
    developer: { schema: 1, revision: d.revision, enabled: d.enabled, components: devComponents },
    fingerprints: prints,
    installed_origin: origins,
  };
}

/** True when root will take this component from the developer source (manual-only). */
export function developerSelected(s: UpdateSettings, c: UpdateComponent): boolean {
  return s.developer.enabled && s.developer.components[c] !== null;
}

/** True when the installed build of this component came from a developer source. */
export function developerInstalled(s: UpdateSettings, c: UpdateComponent): boolean {
  return s.installed_origin[c]?.role === 'developer';
}

/** Components the persistent Developer channel badge names, in display order. */
export function badgeComponents(s: UpdateSettings): UpdateComponent[] {
  return COMPONENTS.filter((c) => developerSelected(s, c) || developerInstalled(s, c));
}

const HOURS = /^([01][0-9]|2[0-3])-([01][0-9]|2[0-3])$/;

/** "" when the hours text is acceptable, else what is wrong with it. */
export function hoursProblem(text: string): string {
  if (text === '' || HOURS.test(text)) return '';
  return 'Use two hours from 00 to 23, like 02-05, or leave it empty for any time.';
}

/** "Any time" or "02:00 to 05:00" for an accepted hours text. */
export function hoursText(text: string): string {
  const m = HOURS.exec(text);
  return m ? `${m[1]}:00 to ${m[2]}:00` : 'Any time';
}

export interface EndpointDraft {
  url: string;
  key: string;
  pem: string;
  /** The CA fingerprint the owner copied from the build server's helper. */
  sha256: string;
}

export const EMPTY_DRAFT: EndpointDraft = { url: '', key: '', pem: '', sha256: '' };

export function draftFrom(e: Endpoint | null): EndpointDraft {
  return e ? { url: e.url, key: e.key, pem: e.ca.pem, sha256: e.ca.sha256 } : { ...EMPTY_DRAFT };
}

/** Lower-case hex with ":" and whitespace removed, as helpers print it either way. */
export function normalizeDigest(text: string): string {
  return text.replace(/[\s:]/g, '').toLowerCase();
}

/** The key's type and base64 body only: a .pub file's trailing comment is dropped. */
export function normalizeKey(text: string): string {
  return text.trim().split(/\s+/).slice(0, 2).join(' ');
}

export function normalizePem(text: string): string {
  return text.replace(/\r\n?/g, '\n').trim() + '\n';
}

export type DraftProblems = Partial<Record<keyof EndpointDraft, string>>;

const PEM = /^-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+\n-----END CERTIFICATE-----\n$/;

function parseUrl(text: string): URL | null {
  try {
    return new URL(text);
  } catch {
    return null;
  }
}

/** Typing mistakes in one endpoint draft; an empty object means "send it to root". */
export function draftProblems(d: EndpointDraft): DraftProblems {
  const out: DraftProblems = {};
  const url = d.url.trim();
  const parsed = parseUrl(url);
  if (!parsed || parsed.protocol !== 'https:')
    out.url = 'Enter the full https:// address of the build server’s channel file.';
  else if (parsed.username || parsed.password || parsed.hash || parsed.search)
    out.url = 'Use a plain https:// address: no user name, password, ? query or # part.';
  if (!/^ssh-ed25519 [A-Za-z0-9+/]+={0,2}$/.test(normalizeKey(d.key)))
    out.key = 'Paste the build server’s ed25519 public key (it starts with ssh-ed25519).';
  const pem = normalizePem(d.pem);
  if (!PEM.test(pem) || pem.split('-----BEGIN CERTIFICATE-----').length !== 2)
    out.pem = 'Paste exactly one certificate, from BEGIN CERTIFICATE to END CERTIFICATE.';
  if (!/^[0-9a-f]{64}$/.test(normalizeDigest(d.sha256)))
    out.sha256 = 'Copy the 64-character SHA-256 fingerprint the build server’s helper prints.';
  return out;
}

export function endpointFrom(d: EndpointDraft): Endpoint {
  return {
    url: d.url.trim(),
    key: normalizeKey(d.key),
    ca: { pem: normalizePem(d.pem), sha256: normalizeDigest(d.sha256) },
  };
}

export function automaticBody(
  password: string,
  revision: number,
  components: Record<UpdateComponent, AutomaticComponent>,
) {
  return {
    password,
    expected_revision: revision,
    components: {
      ui: { auto_install: components.ui.auto_install, install_hours: components.ui.install_hours },
      os: { auto_install: components.os.auto_install, install_hours: components.os.install_hours },
    },
  };
}

export function developerBody(
  password: string,
  revision: number,
  enabled: boolean,
  components: Record<UpdateComponent, Endpoint | null>,
) {
  return {
    password,
    expected_revision: revision,
    enabled,
    components: { ui: components.ui, os: components.os },
  };
}

function list(cs: UpdateComponent[]): string {
  return cs.map((c) => COMPONENT_NAMES[c].toLowerCase()).join(' and ');
}

/** What root says is now in force for automatic installs, from its returned document. */
export function automaticSaved(s: UpdateSettings): string {
  const on = COMPONENTS.filter((c) => s.automatic.components[c].auto_install);
  const body = on.length
    ? 'Automatic installs on for ' +
      on
        .map(
          (c) =>
            `${COMPONENT_NAMES[c].toLowerCase()} (${hoursText(s.automatic.components[c].install_hours)})`,
        )
        .join(' and ') +
      '.'
    : 'Automatic installs are off. Updates install only when you choose Install.';
  return `Saved, settings revision ${s.automatic.revision}. ${body}`;
}

/** What root says is now in force for the developer channel, from its returned document. */
export function developerSaved(s: UpdateSettings): string {
  const on = COMPONENTS.filter((c) => developerSelected(s, c));
  const body = on.length
    ? `Developer channel on for ${list(on)}. These install only when you choose Install.`
    : 'Developer channel is off. Updates come from the official signed channel.';
  return `Saved, developer revision ${s.developer.revision}. ${body}`;
}

/** Root's refusal codes for these routes (contract v1). */
const REFUSALS: Readonly<Record<string, string>> = {
  // 409
  update_settings_conflict: 'Not saved: these settings changed in another window.',
  update_busy:
    'Not saved: an update is queued or running, or the Mirror is trying a new system build. Wait until it finishes, then save again.',
  // 422
  update_developer_manual_only:
    'Not saved: a part that takes builds from your build server can only be installed by hand, so it cannot install automatically.',
  update_settings_invalid: 'Not saved: the Mirror did not accept these values.',
};

/** Owner text for a refused save, or undefined when the code is not one of ours. Never announces a save. */
export function refusalText(code: string | undefined): string | undefined {
  return code !== undefined && Object.hasOwn(REFUSALS, code) ? REFUSALS[code] : undefined;
}

/** What follows a refusal, depending on whether the settings could be read again afterwards. */
export function afterRefusal(refreshed: boolean): string {
  return refreshed
    ? ' The settings shown are the ones now in force; check them before saving again.'
    : ' The current settings could not be read. Refresh before another change.';
}

/**
 * Orders reads and saves: every read or save takes a ticket, and only the newest ticket may
 * apply its result. A GET that started before a save and answers after it is dropped instead
 * of overwriting the document the save confirmed.
 */
export function createFence() {
  let latest = 0;
  return {
    take: (): number => ++latest,
    isLatest: (ticket: number): boolean => ticket === latest,
  };
}
