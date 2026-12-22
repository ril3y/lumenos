// The public agent documents (no keys in any of them).

const DOCS: readonly { href: string; title: string; about: string }[] = [
  {
    href: '/agent/skill.md',
    title: 'Mirror skill',
    about:
      'Markdown instructions an agent reads to use the Mirror: tools, limits, privacy rules and ' +
      'card formats.',
  },
  {
    href: '/openapi.json',
    title: 'OpenAPI 3.1',
    about: 'The machine-readable description of every route and the display schema.',
  },
  {
    href: '/agent/',
    title: 'Guide for agents',
    about: 'A short page explaining how keys, certificates and approval work.',
  },
];

export function AgentDocs() {
  return (
    <ul className="docs">
      {DOCS.map((doc) => (
        <li key={doc.href}>
          <a href={doc.href}>{doc.title}</a>
          <span>{doc.about}</span>
        </li>
      ))}
    </ul>
  );
}
