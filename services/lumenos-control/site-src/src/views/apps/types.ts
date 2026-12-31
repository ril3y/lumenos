// The /owner/apps replies. Every string in here except `status`, `kind` and `surface` was written
// by an app or store publisher: render it as plain text only, never as HTML or a link.

export type AppStatus = 'pending_consent' | 'granted' | 'revoked';
export type MediaKind = 'audio' | 'video';
export type Surface = 'audio' | 'stage';

export interface AppLimits {
  stageMaxS?: number;
  volumeMax?: number;
  recordMaxS?: number;
  clipsMax?: number;
  capturesMB?: number;
  captureBytesMax?: number;
}

export interface StoreApp {
  id: string;
  title: string;
  summary: string;
  version: string;
  publisher: string;
  capabilities: string[];
  limits: AppLimits;
  installed: boolean;
}

export interface StoreState {
  revision: number | null;
  checked_utc: string | null;
  /** An error code from the last store check, or null. */
  error: string | null;
  apps: StoreApp[];
}

/** One block of an app tab. Only `type` is common; each block reads its own keys. */
export interface PanelBlock {
  type: string;
  [key: string]: unknown;
}

export interface PanelTab {
  id: string;
  label: string;
  blocks: PanelBlock[];
}

export interface AppPanel {
  schema: 1;
  tabs: PanelTab[];
}

export interface AppMedia {
  id: string;
  title: string;
  kind: MediaKind;
  seconds: number;
  poster: boolean;
  /** A video the Mirror can show full screen (it has a sound). Absent on older Mirror software. */
  stage?: boolean;
}

export interface Playing {
  media: string;
  surface: Surface;
  title: string;
}

export interface InstalledApp {
  install: string;
  id: string;
  title: string;
  version: string;
  publisher: string;
  status: AppStatus;
  capabilities: string[];
  limits: AppLimits;
  grant_revision: number;
  panel: AppPanel | null;
  media: AppMedia[];
  playing: Playing | null;
  /** Exceptions the app declares (each lifts one platform condition). */
  exceptions: string[];
  /** Tier-3 items: each approved separately, with the Mirror password. */
  consent_items: string[];
  /** What the owner granted (null unless granted). */
  granted: { capabilities: string[]; exceptions: string[] } | null;
  /** The consent wording version the Mirror defines (null on an older Mirror). */
  consent_wording: number | null;
}

export interface AppsReply {
  schema: 1;
  store: StoreState;
  installed: InstalledApp[];
}

export type AppVerb = 'media.play' | 'media.stop';

function isObject(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

function isStrings(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === 'string');
}

function isPanel(value: unknown): value is AppPanel | null {
  if (value === null) return true;
  return (
    isObject(value) &&
    Array.isArray(value.tabs) &&
    value.tabs.every(
      (tab) =>
        isObject(tab) &&
        typeof tab.id === 'string' &&
        typeof tab.label === 'string' &&
        Array.isArray(tab.blocks) &&
        tab.blocks.every((block) => isObject(block) && typeof block.type === 'string'),
    )
  );
}

function isMedia(value: unknown): value is AppMedia {
  return (
    isObject(value) &&
    typeof value.id === 'string' &&
    typeof value.title === 'string' &&
    (value.kind === 'audio' || value.kind === 'video') &&
    typeof value.seconds === 'number' &&
    typeof value.poster === 'boolean' &&
    (value.stage === undefined || typeof value.stage === 'boolean')
  );
}

function isPlaying(value: unknown): value is Playing | null {
  return (
    value === null ||
    (isObject(value) &&
      typeof value.media === 'string' &&
      (value.surface === 'audio' || value.surface === 'stage') &&
      typeof value.title === 'string')
  );
}

export function isInstalledApp(value: unknown): value is InstalledApp {
  return (
    isObject(value) &&
    typeof value.install === 'string' &&
    typeof value.id === 'string' &&
    typeof value.title === 'string' &&
    typeof value.version === 'string' &&
    typeof value.publisher === 'string' &&
    (value.status === 'pending_consent' ||
      value.status === 'granted' ||
      value.status === 'revoked') &&
    isStrings(value.capabilities) &&
    isObject(value.limits) &&
    typeof value.grant_revision === 'number' &&
    isPanel(value.panel) &&
    Array.isArray(value.media) &&
    value.media.every(isMedia) &&
    isPlaying(value.playing) &&
    isStrings(value.exceptions) &&
    (value.consent_wording === null || typeof value.consent_wording === 'number') &&
    isStrings(value.consent_items) &&
    (value.granted === null ||
      (isObject(value.granted) &&
        isStrings(value.granted.capabilities) &&
        isStrings(value.granted.exceptions)))
  );
}

function isStoreApp(value: unknown): value is StoreApp {
  return (
    isObject(value) &&
    typeof value.id === 'string' &&
    typeof value.title === 'string' &&
    typeof value.summary === 'string' &&
    typeof value.version === 'string' &&
    typeof value.publisher === 'string' &&
    isStrings(value.capabilities) &&
    isObject(value.limits) &&
    typeof value.installed === 'boolean'
  );
}

export function isAppsReply(value: unknown): value is AppsReply {
  if (!isObject(value) || value.schema !== 1 || !isObject(value.store)) return false;
  const store = value.store;
  return (
    (store.checked_utc === null || typeof store.checked_utc === 'string') &&
    (store.error === null || typeof store.error === 'string') &&
    Array.isArray(store.apps) &&
    store.apps.every(isStoreApp) &&
    Array.isArray(value.installed) &&
    value.installed.every(isInstalledApp)
  );
}

/** The {"installed": …} reply of install, consent, revoke and actions. */
export function installedOf(value: unknown): InstalledApp | null {
  return isObject(value) && isInstalledApp(value.installed) ? value.installed : null;
}
