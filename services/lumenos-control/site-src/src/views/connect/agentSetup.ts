// What an agent host needs to reach this Mirror, built from /owner/state and this page's origin.
// None of it contains a key: the one-time key is always saved separately.
import type { OwnerState } from '../../api/types';

/** The private MCP host config; the owner replaces the absolute paths. */
export function mcpClientConfig(origin: string) {
  return {
    schema: 1,
    base_url: origin,
    token_file: '/ABSOLUTE/PATH/mirror.token',
    ca_file: '/ABSOLUTE/PATH/mirror.cert.pem',
  };
}

/** The copyable "Agent setup" block shown with a new key (Agents view). */
export function agentSetupText(state: OwnerState, origin: string): string {
  const setup = {
    base_url: origin,
    certificate_sha256: state.certificate_sha256 || 'Verify through the owner channel',
    skill_url: new URL('/agent/skill.md', origin).href,
    openapi_url: new URL('/openapi.json', origin).href,
    credential_storage:
      'Save the separate one-time key in token_file, mode 0600. It is not included here.',
    mcp_client_config: mcpClientConfig(origin),
    instructions:
      'Verify certificate_sha256 before trusting ca_file. Read skill_url and openapi_url. ' +
      'Use mcp_client_config as the private host config; replace the paths. ' +
      'Never put the key in a URL.',
  };
  return JSON.stringify(setup, null, 2);
}

/** The "Connection details" text (Connect view). */
export function connectionText(state: OwnerState, origin: string): string {
  const fingerprint = state.certificate_sha256 || 'See provisioned fingerprint';
  return [
    'API: ' + state.api_url,
    'Certificate SHA-256: ' + fingerprint,
    '',
    'MCP client config (replace the absolute paths; save mode 0600):',
    JSON.stringify(mcpClientConfig(origin), null, 2),
    '',
    'Hermes registration (on the agent host):',
    'hermes mcp add mirror --command /ABSOLUTE/PATH/venv/bin/python --args -I ' +
      '/ABSOLUTE/PATH/host/server.py --config /ABSOLUTE/PATH/mirror.json',
    '',
    'Save the one-time key to the private token file and the verified certificate to ca_file. ' +
      'Never disable TLS verification.',
  ].join('\n');
}
