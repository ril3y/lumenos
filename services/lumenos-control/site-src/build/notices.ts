// The license notices of the third-party code bundled into app.js. The minifier drops every
// comment, so the notices are prepended after minification (rolldown's output.postBanner) and
// travel with the bundle into the image. MIT requires the notice in all copies.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));

interface Bundled {
  /** What the notice covers, e.g. "react 19.3.1, react-dom 19.3.1". */
  covers: string;
  text: string;
}

function version(name: string): string {
  const manifest = JSON.parse(readFileSync(here(`../node_modules/${name}/package.json`), 'utf8'));
  return `${name} ${manifest.version as string}`;
}

/** The vendored qrcode-generator keeps its notice in its first block comment. */
function qrcodeNotice(): string {
  const source = readFileSync(here('../../server/site/qrcode.js'), 'utf8');
  const match = /^\/\*([\s\S]*?)\*\//.exec(source);
  if (!match?.[1] || !match[1].includes('Kazuhiko Arase')) {
    throw new Error('server/site/qrcode.js lost its license notice');
  }
  return match[1].trim();
}

function bundled(): Bundled[] {
  // react, react-dom and scheduler ship the same MIT license file.
  const react = ['react', 'react-dom', 'scheduler'];
  const license = readFileSync(here('../node_modules/react/LICENSE'), 'utf8').trim();
  for (const name of react) {
    if (readFileSync(here(`../node_modules/${name}/LICENSE`), 'utf8').trim() !== license) {
      throw new Error(`${name} has a different LICENSE; list it separately`);
    }
  }
  return [
    { covers: react.map(version).join(', '), text: license },
    { covers: 'qrcode-generator (server/site/qrcode.js)', text: qrcodeNotice() },
  ];
}

/** One block comment, safe to prepend to the minified bundle. */
export function noticesBanner(): string {
  const sections = bundled().map(({ covers, text }) => `${covers}\n\n${text}`);
  const body = ['LumenOS owner site. Third-party code in this bundle:', ...sections]
    .join('\n\n')
    .replaceAll('*/', '* /');
  const lines = body.split('\n').map((line) => (line ? ' * ' + line : ' *'));
  return ['/*!', ...lines, ' */'].join('\n');
}
