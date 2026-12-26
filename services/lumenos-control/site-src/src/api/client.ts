// Owner API client. Same behaviour as the old owner.js api(): same-origin cookies, no caching,
// JSON in and out, the session's CSRF token on every request, and a typed error for non-2xx
// replies carrying the HTTP status, the server's error code and its optional `at` path.

/** Friendly text for the session-level error codes every view can receive. */
const MESSAGES: Readonly<Record<string, string>> = {
  clock_not_synchronized:
    'Waiting for the Mirror clock to synchronize. Try again when it is online.',
  authentication_unavailable:
    'Sign-in service is busy or unavailable. Wait a moment and try again.',
  authentication_backoff: 'Sign-in is cooling down after failed attempts. Try again in a minute.',
  login_failed:
    'Password not confirmed. Use the password set in lemonshatter after first boot finishes.',
  csrf_required: 'Sign in again before making this change.',
  owner_login_required: 'Please sign in.',
  owner_session_expired: 'Your session ended. Reload to sign in.',
  rate_limited: 'Too many attempts. Wait a few minutes and try again.',
  settings_revision_changed: 'Settings changed in another window. Reload and try again.',
};

/** A refused request. `message` is already owner-readable text. */
export class ApiError extends Error {
  readonly status: number;
  /** The server's machine-readable `error` code, if it sent one. */
  readonly code: string | undefined;
  /** The server's `at` pointer (e.g. "pages[0].containers[2].w"), if it sent one. */
  readonly at: unknown;

  constructor(message: string, status: number, code: string | undefined, at: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.at = at;
  }
}

export type Method = 'GET' | 'POST' | 'PUT' | 'DELETE';

// The CSRF token is module state, not React state: it is read synchronously by every request and
// swapped temporarily by the sign-out Retry, exactly as the old global did.
let csrf = '';

export function getCsrf(): string {
  return csrf;
}

export function setCsrf(token: string): void {
  csrf = token;
}

/** Call an owner API route. Resolves with the parsed JSON body or throws an ApiError. */
export async function api<T = unknown>(
  path: string,
  method: Method = 'GET',
  body?: unknown,
  options?: { signal?: AbortSignal; passive?: boolean },
): Promise<T> {
  const controller = new AbortController();
  // A timeout never retries a mutation: it may already have reached the root helper.
  const timer = window.setTimeout(() => controller.abort(), 60000);
  const cancel = () => controller.abort();
  if (options?.signal?.aborted) controller.abort();
  else options?.signal?.addEventListener('abort', cancel, { once: true });
  try {
    const response = await fetch(path, {
      method,
      credentials: 'same-origin',
      cache: 'no-store',
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        'X-CSRF-Token': csrf,
        ...(options?.passive ? { 'X-Lumenos-Passive': '1' } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const value = (await response.json()) as Record<string, unknown>;
    if (method !== 'GET' && path.startsWith('/owner/'))
      window.dispatchEvent(new Event('lumenos:owner-change'));
    if (!response.ok) {
      const code = typeof value.error === 'string' ? value.error : undefined;
      const message =
        (code && MESSAGES[code]) ||
        'The Mirror did not confirm this request. Check its current status before retrying.';
      throw new ApiError(message, response.status, code, value.at);
    }
    return value as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError(
      controller.signal.aborted
        ? 'The Mirror took too long to reply. The change may have reached it; check its current status before retrying.'
        : 'The Mirror could not be reached or returned incomplete data. Check its current status before retrying.',
      0,
      controller.signal.aborted ? 'request_timeout' : 'request_unconfirmed',
      undefined,
    );
  } finally {
    window.clearTimeout(timer);
    options?.signal?.removeEventListener('abort', cancel);
  }
}

/** True for an ApiError (or any error) the server sent with this HTTP status. */
export function hasStatus(error: unknown, status: number): boolean {
  return error instanceof ApiError && error.status === status;
}

/** The error's code, or undefined for network/parse failures. */
export function errorCode(error: unknown): string | undefined {
  return error instanceof ApiError ? error.code : undefined;
}

/** Owner-readable text for any thrown value. */
export function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}

/** A refused password: the sign-in check failed or a route wants the password again. */
export function isRefusedPassword(error: unknown): boolean {
  const code = errorCode(error);
  return code === 'login_failed' || /_password_required$/.test(code ?? '');
}
