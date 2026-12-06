"use client";

import { useState, type FormEvent } from "react";
import { signIn } from "@/lib/api";
import type { AuthCode } from "@/lib/auth";

const WHY: Record<AuthCode, string> = {
  unauthenticated: "The API needs an operator session.",
  token_expired: "The session or token expired. Issue a new operator token and sign in again.",
  signed_out: "Signed out.",
};

/**
 * Operator sign-in: the pasted token is read from the form once, posted to /api/session (which answers with an
 * HttpOnly cookie) and the field is cleared. It is never kept in React state or in storage.
 */
export function SignIn({ code, onSignedIn }: { code: AuthCode; onSignedIn: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const token = String(new FormData(form).get("token") ?? "").trim();
    form.reset();
    if (!token) return;
    setBusy(true);
    try {
      const refused = await signIn(token);
      if (refused === null) onSignedIn();
      else setError(refused === "token_expired" ? "Token expired: issue a new one (scripts/gateway_admin.py issue)."
        : refused === "operator_only" ? "That is an agent token: only the operator token can open a UI session."
        : "Token not accepted.");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="signin" role="dialog" aria-modal="true" aria-labelledby="signin-title">
      <form className="card" onSubmit={submit}>
        <h2 className="page-title" id="signin-title">Sign in</h2>
        <p className="muted">{WHY[code]}</p>
        <p className="muted small">
          Paste the operator token from <code>infra/gateway/.state/tokens/operator.token</code>. It is exchanged once for a
          session cookie and is not stored by this page.
        </p>
        <input name="token" type="password" aria-label="Operator token" autoComplete="off" spellCheck={false} required />
        {error && <div className="banner banner--bad" role="alert">{error}</div>}
        <button className="primary" type="submit" disabled={busy}>Sign in</button>
      </form>
    </div>
  );
}
