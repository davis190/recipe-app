import { idToken, login } from "./auth";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await idToken();
  if (!token) {
    await login();
    throw new ApiError(401, "Signing in…");
  }
  const r = await fetch(`/api${path}`, { ...init, headers: { ...(init.headers || {}), authorization: `Bearer ${token}`, "content-type": "application/json" } });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, body.error || `Request failed (${r.status})`);
  return body as T;
}
