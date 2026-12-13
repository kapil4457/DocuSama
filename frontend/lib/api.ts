import { getUser, setUser } from "./auth";
import { API_BASE } from "./config";
import { notifyRateLimit, parseRetryAfter, RateLimitError } from "./rate-limit";

/** Dispatched when the backend refuses a call because the user's monthly AI
 *  credits are exhausted (402). The credits banner listens for this. */
export const CREDITS_EXHAUSTED_EVENT = "docusama:credits-exhausted";

function notifyCreditsExhausted() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(CREDITS_EXHAUSTED_EVENT));
  }
}

let refreshPromise: Promise<boolean> | null = null;

/** AbortSignal that fires after `ms` or when the caller's signal aborts.
 *  `cleanup` must be called once the request settles. */
export function timeoutSignal(ms: number, caller?: AbortSignal | null) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), ms);
  const onAbort = () => controller.abort();
  if (caller) {
    if (caller.aborted) controller.abort();
    else caller.addEventListener("abort", onAbort, { once: true });
  }
  return {
    signal: controller.signal,
    cleanup: () => {
      clearTimeout(timer);
      caller?.removeEventListener("abort", onAbort);
    },
  };
}

export async function tryRefreshToken(): Promise<boolean> {
  const current = getUser();
  if (!current?.refreshToken) return false;

  if (!refreshPromise) {
    refreshPromise = (async () => {
      const { signal, cleanup } = timeoutSignal(10_000);
      try {
        const res = await fetch(`${API_BASE}/user/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refreshToken: current.refreshToken }),
          signal,
        });
        if (!res.ok) return false;
        const data = await res.json();
        // Re-read the store: if the user logged out (or a different
        // account logged in) while this refresh was in flight, applying
        // the stale snapshot would resurrect the old session.
        const latest = getUser();
        if (
          !latest ||
          latest.userId !== current.userId ||
          latest.refreshToken !== current.refreshToken
        ) {
          return false;
        }
        setUser({
          ...latest,
          accessToken: data.accessToken,
          refreshToken: data.refreshToken,
          passwordChangeRequired:
            data.passwordChangeRequired ?? latest.passwordChangeRequired,
        });
        return true;
      } catch {
        return false;
      } finally {
        cleanup();
        refreshPromise = null;
      }
    })();
  }
  return refreshPromise;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const execute = async (): Promise<Response> => {
    const current = getUser();
    const headers = new Headers(init?.headers);
    if (!headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    if (current?.accessToken) {
      headers.set("Authorization", `Bearer ${current.accessToken}`);
    }
    const { signal, cleanup } = timeoutSignal(30_000, init?.signal);
    try {
      return await fetch(`${API_BASE}${path}`, { ...init, headers, signal });
    } finally {
      cleanup();
    }
  };

  let res = await execute();

  if (res.status === 401 && (await tryRefreshToken())) {
    res = await execute();
  }

  // Temporary-password accounts are confined to the change-password flow
  // by the backend; bounce the browser there instead of surfacing a 403.
  if (
    res.status === 403 &&
    typeof window !== "undefined" &&
    !path.startsWith("/user/change-password") &&
    !path.startsWith("/user/logout")
  ) {
    try {
      const probe = (await res.clone().json()) as { detail?: unknown };
      if (
        typeof probe?.detail === "string" &&
        probe.detail.includes("temporary password")
      ) {
        // Full navigation: this lib has no router, and a hard load drops
        // any half-rendered app state behind the forced-change gate.
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.href = "/change-password";
      }
    } catch {
      // Non-JSON 403 body: fall through to the normal error handling.
    }
  }

  if (!res.ok) {
    if (res.status === 401) {
      setUser(null);
      // Send the browser to login (once, centrally) with a return URL,
      // instead of leaving each page to improvise an expired state.
      if (
        typeof window !== "undefined" &&
        !window.location.pathname.startsWith("/login") &&
        !window.location.pathname.startsWith("/change-password")
      ) {
        const next = encodeURIComponent(
          window.location.pathname + window.location.search
        );
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.href = `/login?next=${next}`;
      }
    }
    if (res.status === 402) {
      let detail = "Monthly AI credits exhausted";
      try {
        const body = await res.json();
        if (typeof body?.detail === "string") detail = body.detail;
      } catch {}
      notifyCreditsExhausted();
      throw new Error(detail);
    }
    if (res.status === 429) {
      const retryAfter = parseRetryAfter(res);
      let detail = "Too many requests";
      try {
        const body = await res.json();
        if (typeof body?.detail === "string") detail = body.detail;
      } catch {}
      notifyRateLimit(retryAfter, "api");
      throw new RateLimitError(detail, retryAfter);
    }
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
      else if (body?.detail) detail = JSON.stringify(body.detail);
    } catch {
      // non-JSON error body
    }
    throw new Error(detail);
  }
  if (res.status === 204 || res.headers.get("content-length") === "0") {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}
