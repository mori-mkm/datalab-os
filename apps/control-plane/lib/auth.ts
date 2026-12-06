// Operator session state (contract ANALYTICS-006 C3). Pure: no fetch here, so it is never mocked away in tests.
// The token itself never lives in JS state: the sign-in form reads it once and the API answers with an HttpOnly cookie.

/** `signed_out` = the user pressed Sign out; the others are the backend's 401 `detail.code`. */
export type AuthCode = "unauthenticated" | "token_expired" | "signed_out";

export class UnauthorizedError extends Error {
  constructor(public code: AuthCode, path: string) {
    super(`${path}: 401 ${code}`);
  }
}

const listeners = new Set<(code: AuthCode) => void>();

/** Subscribe to "the API refused us"; returns the unsubscribe function (usable as an effect cleanup). */
export function onUnauthorized(listener: (code: AuthCode) => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function reportUnauthorized(code: AuthCode) {
  for (const listener of listeners) listener(code);
}

/** The 401 body's `detail.code`; anything unknown reads as `unauthenticated`. */
export function authCode(body: unknown): AuthCode {
  const code = (body as { detail?: { code?: unknown } } | null)?.detail?.code;
  return code === "token_expired" ? "token_expired" : "unauthenticated";
}
