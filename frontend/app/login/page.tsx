"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, MessageSquare } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { setUser, useAuthState, type AuthUser } from "@/lib/auth";
import { apiFetch } from "@/lib/api";

/** Internal post-login destination from ?next= (open-redirect safe). */
function safeNextPath(): string {
  const next = new URLSearchParams(window.location.search).get("next");
  if (
    next &&
    next.startsWith("/") &&
    !next.startsWith("//") &&
    !next.startsWith("/login") &&
    !next.startsWith("/change-password")
  ) {
    return next;
  }
  return "/";
}

export default function LoginPage() {
  const router = useRouter();
  const { user, ready } = useAuthState();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // Already authenticated (e.g. navigated here after a reload): send back
  // home — or into the forced password-change flow for temporary passwords.
  useEffect(() => {
    if (!ready || !user) return;
    router.replace(user.passwordChangeRequired ? "/change-password" : safeNextPath());
  }, [ready, user, router]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      // apiFetch (not a raw fetch): same 30s timeout, structured error
      // parsing, and 429 rate-limit banner as every other call — a raw
      // fetch could hang the disabled form forever on a stalled network.
      const data = await apiFetch<{
        userId: string;
        name: string;
        email: string;
        organizationId: string | null;
        role: AuthUser["role"];
        accessToken: string;
        refreshToken: string;
        passwordChangeRequired?: boolean;
      }>("/user/login", {
        method: "POST",
        body: JSON.stringify({ email: email.trim(), password }),
      });

      const user: AuthUser = {
        userId: data.userId,
        name: data.name,
        email: data.email,
        organizationId: data.organizationId,
        role: data.role,
        accessToken: data.accessToken,
        refreshToken: data.refreshToken,
        passwordChangeRequired: Boolean(data.passwordChangeRequired),
      };
      setUser(user);
      router.push(user.passwordChangeRequired ? "/change-password" : safeNextPath());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="flex flex-1 items-center justify-center px-4 py-16">
      <Card className="w-full max-w-sm shadow-lg shadow-zinc-950/5 dark:shadow-black/30 animate-in rise-in duration-500 ease-out-soft">
        <CardHeader className="items-center text-center">
          <span className="mx-auto mb-2 flex size-10 items-center justify-center rounded-xl bg-zinc-950 text-zinc-50 dark:bg-zinc-50 dark:text-zinc-950">
            <MessageSquare className="size-5" />
          </span>
          <CardTitle as="h1" className="text-xl">Welcome back</CardTitle>
          <CardDescription>Log in to your DocuSama account</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                type="email"
                placeholder="you@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                autoComplete="email"
                disabled={loading}
                aria-describedby={error ? "login-error" : undefined}
                aria-invalid={error ? true : undefined}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                autoComplete="current-password"
                disabled={loading}
                aria-describedby={error ? "login-error" : undefined}
                aria-invalid={error ? true : undefined}
              />
            </div>
            {error && (
              <p
                id="login-error"
                role="alert"
                className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/40 dark:text-red-400"
              >
                {error}
              </p>
            )}
            <Button type="submit" className="w-full" disabled={loading}>
              {loading && <Loader2 className="size-4 animate-spin" />}
              {loading ? "Logging in…" : "Log in"}
            </Button>
          </form>
          <p className="mt-5 text-center text-sm text-zinc-500">
            Accounts are created by your organization&apos;s administrator.
          </p>
        </CardContent>
      </Card>
    </main>
  );
}
