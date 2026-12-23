import { FormEvent, ReactNode, useEffect, useState } from "react";
import {
  AuthUser,
  PublicAuthConfig,
  QuotaSnapshot,
  fetchAuthConfig,
  fetchMe,
  login,
  logout,
  register,
} from "./authApi";

interface AuthGateProps {
  children: ReactNode;
}

export default function AuthGate({ children }: AuthGateProps) {
  const [loading, setLoading] = useState(true);
  const [config, setConfig] = useState<PublicAuthConfig>({
    auth_required: false,
    allow_registration: true,
    invite_code_required: false,
  });
  const [user, setUser] = useState<AuthUser | null>(null);
  const [quota, setQuota] = useState<QuotaSnapshot | null>(null);
  const [mode, setMode] = useState<"login" | "register">("login");

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [username, setUsername] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [cfg, me] = await Promise.all([fetchAuthConfig(), fetchMe()]);
        if (!active) return;
        setConfig(cfg);
        if (me?.authenticated && me.user) {
          setUser(me.user);
          setQuota(me.quota);
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const session =
        mode === "login"
          ? await login(email.trim(), password)
          : await register({
              email: email.trim(),
              password,
              username: username.trim(),
              invite_code: inviteCode.trim(),
            });
      setUser(session.user);
      setQuota(session.quota);
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleLogout() {
    await logout();
    setUser(null);
    setQuota(null);
    window.location.reload();
  }

  if (loading) {
    return (
      <div className="auth-shell">
        <div className="auth-card">正在加载工作台…</div>
      </div>
    );
  }

  if (config.auth_required && !user) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <h1>AI 钢琴伴奏工作台</h1>
          <p className="auth-subtitle">
            {mode === "login"
              ? "登录以查看和管理你的专属乐谱与伴奏"
              : "注册内测账号，拥有独立私有曲库"}
          </p>

          {config.allow_registration && (
            <div className="auth-tabs" role="tablist">
              <button
                type="button"
                className={mode === "login" ? "auth-tab active" : "auth-tab"}
                onClick={() => {
                  setMode("login");
                  setError(null);
                }}
              >
                登录
              </button>
              <button
                type="button"
                className={mode === "register" ? "auth-tab active" : "auth-tab"}
                onClick={() => {
                  setMode("register");
                  setError(null);
                }}
              >
                注册
              </button>
            </div>
          )}

          <form onSubmit={handleSubmit} className="auth-form">
            <label>
              <span>邮箱</span>
              <input
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
              />
            </label>

            {mode === "register" && (
              <label>
                <span>昵称（可选）</span>
                <input
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="默认取邮箱前缀"
                />
              </label>
            )}

            <label>
              <span>密码</span>
              <input
                type="password"
                required
                minLength={mode === "register" ? 6 : 1}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "register" ? "至少 6 位" : "请输入密码"}
              />
            </label>

            {mode === "register" && config.invite_code_required && (
              <label>
                <span>内测邀请码</span>
                <input
                  type="text"
                  required
                  value={inviteCode}
                  onChange={(e) => setInviteCode(e.target.value)}
                  placeholder="请输入邀请码"
                />
              </label>
            )}

            {error && <div className="auth-error">{error}</div>}

            <button type="submit" className="auth-submit" disabled={submitting}>
              {submitting ? "处理中…" : mode === "login" ? "登录" : "创建账号"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <>
      {user && (
        <div className="auth-user-bar">
          <span className="auth-user-name">{user.username || user.email}</span>
          {quota && (
            <span className="auth-user-quota">
              今日识别 {quota.recognition_used_today}/{quota.recognition_daily_limit || "∞"}
              {" · "}
              编配 {quota.arrangement_used_today}/{quota.arrangement_daily_limit || "∞"}
            </span>
          )}
          <button type="button" className="auth-logout-btn" onClick={handleLogout}>
            退出
          </button>
        </div>
      )}
      {children}
    </>
  );
}
