export interface AuthUser {
  id: string;
  email: string;
  username: string;
  role: string;
  is_active: boolean;
  created_at: string;
}

export interface QuotaSnapshot {
  recognition_used_today: number;
  recognition_daily_limit: number;
  arrangement_used_today: number;
  arrangement_daily_limit: number;
}

export interface PublicAuthConfig {
  auth_required: boolean;
  allow_registration: boolean;
  invite_code_required: boolean;
}

export interface MeResponse {
  authenticated: boolean;
  auth_required: boolean;
  user: AuthUser | null;
  quota: QuotaSnapshot | null;
}

export interface AuthSessionResponse {
  user: AuthUser;
  token: string;
  expires_at: string;
  quota: QuotaSnapshot;
}

async function readErrorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data?.detail === "string" && data.detail.trim()) return data.detail;
    if (typeof data?.error?.message === "string" && data.error.message.trim()) {
      return data.error.message;
    }
  } catch {
    // ignore non-JSON error bodies
  }
  return fallback;
}

export async function fetchAuthConfig(): Promise<PublicAuthConfig> {
  const res = await fetch("/api/v1/auth/config", { credentials: "same-origin" });
  if (!res.ok) {
    return {
      auth_required: false,
      allow_registration: false,
      invite_code_required: false,
    };
  }
  return res.json();
}

export async function fetchMe(): Promise<MeResponse | null> {
  const res = await fetch("/api/v1/auth/me", { credentials: "same-origin" });
  if (res.status === 401) {
    return { authenticated: false, auth_required: true, user: null, quota: null };
  }
  if (!res.ok) return null;
  return res.json();
}

export async function login(email: string, password: string): Promise<AuthSessionResponse> {
  const res = await fetch("/api/v1/auth/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, "登录失败，请检查邮箱和密码"));
  }
  return res.json();
}

export async function register(payload: {
  email: string;
  password: string;
  username: string;
  invite_code: string;
}): Promise<AuthSessionResponse> {
  const res = await fetch("/api/v1/auth/register", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, "注册失败，请稍后重试"));
  }
  return res.json();
}

export async function logout(): Promise<void> {
  await fetch("/api/v1/auth/logout", {
    method: "POST",
    credentials: "same-origin",
  });
}
