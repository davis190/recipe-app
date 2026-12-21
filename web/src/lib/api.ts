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

/** A file from the API (e.g. the recipe card), named as the server's Content-Disposition says. `auth: false` for
 *  the public routes. */
export async function apiFile(path: string, { auth = true }: { auth?: boolean } = {}): Promise<File> {
  const headers: Record<string, string> = {};
  if (auth) {
    const token = await idToken();
    if (!token) {
      await login();
      throw new ApiError(401, "Signing in…");
    }
    headers.authorization = `Bearer ${token}`;
  }
  const r = await fetch(`/api${path}`, { headers });
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    throw new ApiError(r.status, body.error || `Request failed (${r.status})`);
  }
  const blob = await r.blob();
  const name = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "")?.[1] || "recipe";
  return new File([blob], name, { type: blob.type });
}
