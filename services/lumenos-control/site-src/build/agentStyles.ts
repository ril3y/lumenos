// agent.html (the static "For AI agents" page, not part of the React app) links /owner.css.
// src/styles/owner.css is the one source of those styles: the build writes it out verbatim as
// owner.css next to app.css, so a token changed for the app reaches the agent guide too.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import type { Plugin } from 'vite';

const SOURCE = fileURLToPath(new URL('../src/styles/owner.css', import.meta.url));

export function agentStyles(): Plugin {
  return {
    name: 'lumenos-agent-styles',
    apply: 'build',
    buildStart() {
      this.addWatchFile(SOURCE);
    },
    generateBundle() {
      this.emitFile({ type: 'asset', fileName: 'owner.css', source: readFileSync(SOURCE, 'utf8') });
    },
  };
}
