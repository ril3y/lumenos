// Where on this site a release note points. The signed notes are plain sentences with no
// structure, so this only recognises the site's own section names in an item and offers a link.
export interface FeatureLink {
  hash: string;
  label: string;
}

const FEATURES: readonly { match: RegExp; link: FeatureLink }[] = [
  {
    match: /\b(camera view|look in|look inside)\b/i,
    link: { hash: '#mirror/look', label: 'Open Camera view' },
  },
  { match: /\bapp store\b|\bapps?\b/i, link: { hash: '#apps', label: 'Open Apps' } },
  { match: /\bmotion\b/i, link: { hash: '#schedule/motion', label: 'Open Motion' } },
  { match: /\b(schedules?|sleep hours)\b/i, link: { hash: '#schedule', label: 'Open Schedule' } },
  { match: /\bprivacy\b/i, link: { hash: '#privacy', label: 'Open Privacy' } },
  { match: /\bvoice\b/i, link: { hash: '#system/voice', label: 'Open Voice' } },
  { match: /\bagents?\b/i, link: { hash: '#agents', label: 'Open Agents' } },
];

/** The owner-site page an item names, if any. */
export function featureLink(item: string): FeatureLink | null {
  return FEATURES.find((feature) => feature.match.test(item))?.link ?? null;
}
