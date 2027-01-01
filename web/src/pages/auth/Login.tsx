import { useEffect, useState, type FormEvent } from "react"

const pages = {
  "/login": ["Sign in", "Sign in", "login"],
  "/signup": ["Create account", "Create account", "signup"],
  "/forgot-password": [
    "Forgot password?",
    "Send reset link",
    "password/forgot",
  ],
  "/reset-password": ["Reset password", "Save new password", "password/reset"],
  "/verify-email": ["Verify your email", "Verify email", "verify"],
} as const

type Account = {
  accounts: boolean
  signup_open: boolean
  user: unknown
  password_policy: { min_length: number }
  google_sign_in?: boolean
}

class RequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message)
  }
}

async function request(path: string, body?: Record<string, string>) {
  const response = await fetch(path, {
    cache: "no-store",
    method: body ? "POST" : "GET",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body && JSON.stringify(body),
  })
  const data = await response.json()
  if (!response.ok)
    throw new RequestError(
      typeof data.detail === "string"
        ? data.detail
        : "Please check your details and try again.",
      response.status,
    )
  return data
}

const googleStart = import.meta.env.DEV
  ? "http://127.0.0.1:8000/api/auth/google/start"
  : "/api/auth/google/start"

function GoogleButton() {
  return (
    <a href={googleStart} className="flex h-10 w-full items-center justify-center gap-3 rounded-full border border-[#747775] bg-white px-3 text-sm font-medium text-[#1f1f1f] transition-colors hover:bg-[#f2f6fc] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1a73e8]">
        <svg viewBox="0 0 18 18" width="18" height="18" aria-hidden="true">
          <path fill="#4285F4" d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z"/>
          <path fill="#34A853" d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.7H.96v2.33A9 9 0 0 0 9 18z"/>
          <path fill="#FBBC05" d="M3.97 10.72a5.4 5.4 0 0 1 0-3.44V4.95H.96a9 9 0 0 0 0 8.1l3.01-2.33z"/>
          <path fill="#EA4335" d="M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.59C13.46.89 11.43 0 9 0A9 9 0 0 0 .96 4.95l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58z"/>
        </svg>
      <span>Continue with Google</span>
    </a>
  )
}

const googleErrors = new Map([
  ["cancelled", "Google sign-in was cancelled."],
  [
    "access",
    "Enter the server access token before creating the first account.",
  ],
  ["verify", "Verify your existing account by email before linking Google."],
  ["closed", "This server is not accepting new accounts."],
  ["failed", "Google sign-in failed. Please try again."],
])
export default function Login() {
  const path = window.location.pathname as keyof typeof pages
  const token =
    new URLSearchParams(window.location.hash.slice(1)).get("token") || ""
  const [title, action, endpoint] = pages[path] ?? pages["/login"]
  const verify = path === "/verify-email"
  const reset = path === "/reset-password"
  const signup = path === "/signup"
  const login = path === "/login"
  const forgot = path === "/forgot-password"

  const googleStatus = new URLSearchParams(location.search).get("google") ?? ""

  const [account, setAccount] = useState<Account>()
  const [gate, setGate] = useState(false)
  const [error, setError] = useState(googleErrors.get(googleStatus) ?? "")
  const [notice, setNotice] = useState("")
  const [busy, setBusy] = useState(false)
  const [resend, setResend] = useState(false)
  const [email, setEmail] = useState("")

  useEffect(() => {
    document.title = title + " · ResearchAgentLab"
    async function load() {
      const [me, access] = await Promise.all([
        request("/api/auth/me"),
        request("/api/access/state"),
      ])
      if (me.user && (login || signup)) return location.replace("/app")
      if (!me.accounts && login)
        return location.replace("/signup" + location.search)
      setGate(signup && !me.accounts && access.locked && !access.signed_in)
      setAccount(me)
    }
    load().catch(() =>
      setError("Could not load your account. Refresh to retry."),
    )
  }, [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    const password = String(form.get("password") ?? "")
    const sending =
      (event.nativeEvent as SubmitEvent).submitter?.id === "resend"
    setError("")
    if ((signup || reset) && password !== form.get("confirm")) {
      setError("Passwords do not match.")
      return
    }
    setBusy(true)
    try {
      if (gate) {
        await request("/api/login", { token: String(form.get("access")) })
        setGate(false)
        return
      }
      const body: Record<string, string> = {}
      if (verify || reset) body.token = token
      else body.email = email.trim()
      if (!sending && !forgot && !verify) body.password = password
      const result = await request(
        "/api/auth/" + (sending ? "resend-verification" : endpoint),
        body,
      )
      if (sending || signup || forgot) {
        setNotice(result.message || "Check your inbox for a verification link.")
      } else {
        location.replace("/app")
      }
    } catch (err) {
      setResend(login && err instanceof RequestError && err.status === 403)
      setError(
        err instanceof RequestError
          ? err.message
          : "Connection failed. Please try again.",
      )
    } finally {
      setBusy(false)
    }
  }

  const min = account?.password_policy?.min_length ?? 8
  const blocked = signup && account?.accounts && !account.signup_open
  const missing = (reset || verify) && !token
  if (login && !notice) {
    const secondary =
      "rounded-lg border border-[#dfe3ea] bg-[#f0f2f7] px-3.5 py-[7px] text-center text-[13px] leading-normal hover:bg-[#e4e8ef] cursor-pointer"
    const field =
      "grid min-w-0 gap-1.5 text-xs leading-[1.6] font-semibold text-[#4a5168]"
    const control =
      "min-w-0 rounded-md border border-[#dfe3ea] bg-[#f7f8fc] px-[11px] py-[9px] text-[13px] font-normal leading-normal text-[#0f1117] outline-none focus:border-[#0aaa90]"
    return (
      <main className="flex min-h-dvh items-center justify-center bg-[#f7f8fc] p-6 font-sans text-[#0f1117] leading-[1.6]">
        <form
          onSubmit={submit}
          className="grid w-full max-w-[380px] grid-cols-1 gap-3.5 rounded-xl border border-[#dfe3ea] bg-white p-7"
        >
          <h1 className="text-[17px] font-bold leading-[1.6]">
            Sign in to your account
          </h1>
          <p className="text-[12.5px] leading-[1.6] text-[#4a5168]">
            Sign in to your ResearchAgentLab account.
          </p>
          <label className={field}>
            Email
            <input
              className={control}
              type="email"
              name="email"
              autoComplete="username"
              spellCheck={false}
              required
              value={email}
              onChange={(e) => {
                setEmail(e.target.value)
                setResend(false)
              }}
            />
          </label>
          <label className={field}>
            Password
            <input
              className={control}
              name="password"
              type="password"
              autoComplete="current-password"
              required
            />
          </label>
          <div role="alert" className="text-[12.5px] text-[#c3443e] empty:hidden">
            {error}
          </div>
          <button
            disabled={busy}
            className="cursor-pointer rounded-lg bg-[#0aaa90] px-4 py-2 text-[13px] leading-normal font-semibold text-white hover:bg-[#078a76] disabled:opacity-60"
          >
            {busy ? "Please wait…" : "Sign in"}
          </button>
          {account?.google_sign_in && (
            <GoogleButton />
          )}
          {resend && (
            <button
              id="resend"
              formNoValidate
              disabled={busy}
              className={secondary}
            >
              Resend verification email
            </button>
          )}
          <a className={secondary} href="/forgot-password">
            Forgot password?
          </a>
          {account?.signup_open && (
            <a className={secondary} href="/signup">
              Need an account? Create one
            </a>
          )}
        </form>
      </main>
    )
  }
  const input =
    "mt-1.5 w-full rounded-md border border-border bg-background px-3 py-2.5 text-foreground focus:outline-primary"
  return (
    <main className="public-light [--primary:#087563] flex min-h-screen items-center justify-center bg-background px-5 py-12 text-foreground">
      <section className="w-full max-w-sm text-sm">
        <div className="mb-6 flex items-center justify-center gap-2 font-medium">
          <span className="rounded bg-primary px-2 py-1 font-mono text-primary-foreground">
            R
          </span>
          ResearchAgentLab
        </div>
        <div className="rounded-xl border border-border bg-card p-7 shadow-sm">
          <h1 className="mb-5 font-display text-3xl">
            {notice
              ? "Check your email"
              : gate
                ? "Server access"
                : signup && account && !account.accounts
                  ? "Create owner account"
                  : title}
          </h1>
          {error && (
            <p role="alert" className="mb-4 text-red-700">
              {error}
            </p>
          )}
          {notice ? (
            <p role="status">{notice}</p>
          ) : !account ? (
            !error && "Loading…"
          ) : blocked ? (
            "This server is not accepting new accounts."
          ) : missing ? (
            "This link is incomplete. Open the full link from your email."
          ) : (
            <form
              onSubmit={submit}
              key={gate ? "gate" : "account"}
              className="grid gap-4"
            >
              {gate ? (
                <label>
                  Server access token
                  <input
                    className={input}
                    type="password"
                    name="access"
                    required
                  />
                </label>
              ) : (
                <>
                  {verify && (
                    <p>Confirm your email address to open your workspace.</p>
                  )}
                  {!reset && !verify && (
                    <label>
                      Email
                      <input
                        className={input}
                        type="email"
                        name="email"
                        autoComplete="email"
                        required
                        value={email}
                        onChange={(e) => {
                          setEmail(e.target.value)
                          setResend(false)
                        }}
                      />
                    </label>
                  )}
                  {!forgot && !verify && (
                    <label>
                      {reset ? "New password" : "Password"}
                      <input
                        className={input}
                        name="password"
                        type="password"
                        autoComplete={
                          login ? "current-password" : "new-password"
                        }
                        required
                        minLength={login ? undefined : min}
                      />
                      {!login && (
                        <small className="text-muted-foreground">
                          Use at least {min} characters.
                        </small>
                      )}
                    </label>
                  )}
                  {(signup || reset) && (
                    <label>
                      Confirm password
                      <input
                        className={input}
                        name="confirm"
                        type="password"
                        autoComplete="new-password"
                        required
                      />
                    </label>
                  )}
                </>
              )}
              <button
                className="rounded-md bg-primary py-3 font-medium text-primary-foreground disabled:opacity-60"
                disabled={busy}
              >
                {busy ? "Please wait…" : gate ? "Continue" : action}
              </button>
              {!gate && (signup || login) && account.google_sign_in && (
                <GoogleButton />
              )}
            </form>
          )}
          {reset && (missing || error) && (
            <a className="mt-4 block text-primary" href="/forgot-password">
              Request another link
            </a>
          )}
        </div>
        <div className="mt-5 text-center text-primary">
          <a href="/login">Back to sign in</a>
        </div>
      </section>
    </main>
  )
}
