"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
    Coins, MessageSquare, FolderOpen, LogIn, LogOut, ChevronDown, FileText, Building2, Users, Sparkles, UserRound, Settings, BookOpen, Menu, X, KeyRound } from "lucide-react";
import { Button, buttonClassName } from "@/components/ui/button";
import { ThemeToggle } from "@/components/theme-toggle";
import { useAuth, logoutUser, canUploadDocuments, type AuthUser } from "@/lib/auth";

type NavItem = {
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  visible: (user: AuthUser | null) => boolean;
};

const NAV_ITEMS: NavItem[] = [
  {
    href: "/workspaces",
    label: "Workspaces",
    icon: FolderOpen,
    visible: (user) => !!user && user.role !== "super_admin",
  },
  {
    href: "/chat",
    label: "Chat",
    icon: Sparkles,
    visible: (user) => !!user && !!user.organizationId,
  },
  {
    href: "/doc-guide",
    label: "Doc Guide",
    icon: BookOpen,
    visible: (user) => canUploadDocuments(user),
  },
  {
    href: "/admin/ai-gateways",
    label: "AI Gateways",
    icon: Coins,
    visible: (user) => user?.role === "super_admin",
  },
  {
    href: "/manage-organizations",
    label: "Manage Organizations",
    icon: Building2,
    visible: (user) => user?.role === "super_admin",
  },
  {
    href: "/my-organization",
    label: "My Organization",
    icon: Users,
    visible: (user) => user?.role === "org_super_admin",
  },
  {
    href: "/global-documents",
    label: "Global Documents",
    icon: FileText,
    visible: (user) =>
      user?.role === "org_admin" ||
      user?.role === "org_super_admin" ||
      user?.role === "participant",
  },
];

export function Navbar() {
  const user = useAuth();
  const [accountOpen, setAccountOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  // Temporary-password accounts are confined to the change-password flow.
  const items = NAV_ITEMS.filter(
    (item) => item.visible(user) && !user?.passwordChangeRequired
  );

  // Close both menus when any nav link is activated.
  const closeMenus = () => {
    setMobileOpen(false);
    setAccountOpen(false);
  };

  useEffect(() => {
    if (!accountOpen && !mobileOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeMenus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [accountOpen, mobileOpen]);

  return (
    <header className="sticky top-0 z-40 border-b border-zinc-200/60 bg-white/70 backdrop-blur-xl dark:border-zinc-800/60 dark:bg-zinc-950/70">
      <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-3 px-4">
        <Link href="/" className="flex shrink-0 items-center gap-2 font-semibold tracking-tight text-zinc-950 dark:text-zinc-50">
          <span className="flex size-7 items-center justify-center rounded-lg bg-zinc-950 text-zinc-50 dark:bg-zinc-50 dark:text-zinc-950">
            <MessageSquare className="size-4" />
          </span>
          DocuSama
        </Link>

        {/* Right side: theme picker (all breakpoints) + auth/nav controls */}
        <div className="flex items-center gap-1">
          <ThemeToggle />
          {/* Desktop nav */}
          <nav aria-label="Primary" className="hidden items-center gap-1.5 md:flex">
            {items.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                onClick={closeMenus}
                className={buttonClassName({ variant: "ghost", size: "sm" })}
              >
                <item.icon className="size-4" />
                {item.label}
              </Link>
            ))}
            {user ? (
              <AccountButton user={user} open={accountOpen} onOpenChange={setAccountOpen} />
            ) : (
              <AuthButtons />
            )}
          </nav>

          {/* Mobile: account + hamburger */}
          <div className="flex items-center gap-1 md:hidden">
            {user ? (
              <AccountButton user={user} open={accountOpen} onOpenChange={setAccountOpen} />
            ) : (
              <Link
                href="/login"
                aria-label="Log in"
                className={buttonClassName({ size: "sm" })}
              >
                <LogIn className="size-4" />
              </Link>
            )}
            <Button
              variant="ghost"
              size="sm"
              aria-expanded={mobileOpen}
              aria-controls="mobile-nav-panel"
              aria-label="Toggle navigation menu"
              className="cursor-pointer"
              onClick={() => setMobileOpen((v) => !v)}
            >
              {mobileOpen ? <X className="size-4" /> : <Menu className="size-4" />}
            </Button>
          </div>
        </div>
      </div>

      {/* Mobile menu panel */}
      {mobileOpen && (
        <div
          id="mobile-nav-panel"
          className="border-t border-zinc-200/60 bg-white/95 backdrop-blur-xl animate-in drop-in duration-200 ease-out-soft md:hidden dark:border-zinc-800/60 dark:bg-zinc-950/95"
        >
          <nav aria-label="Mobile" className="mx-auto flex max-w-6xl flex-col gap-0.5 px-4 py-2">
            {items.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                onClick={closeMenus}
                className="flex items-center gap-2.5 rounded-lg px-3 py-2.5 text-sm font-medium text-zinc-700 motion-safe:transition-colors hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800/70"
              >
                <item.icon className="size-4 text-zinc-400" />
                {item.label}
              </Link>
            ))}
          </nav>
        </div>
      )}
    </header>
  );
}

function AuthButtons() {
  return (
    <div className="flex items-center gap-2">
      <Link href="/login" className={buttonClassName({ size: "sm" })}>
        <LogIn className="size-4" />
        Log in
      </Link>
    </div>
  );
}

function AccountButton({
  user,
  open,
  onOpenChange,
}: {
  user: AuthUser;
  open: boolean;
  onOpenChange: (v: boolean) => void;
}) {
  const router = useRouter();
  const initials = user.name
    .split(" ")
    .filter(Boolean)
    .map((p) => p[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();

  const menuItemClassName =
    "flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800 motion-safe:transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/30 dark:text-zinc-300 dark:focus-visible:ring-zinc-300/30";

  return (
    <div className="relative">
      <Button
        variant="ghost"
        size="sm"
        onClick={() => onOpenChange(!open)}
        aria-expanded={open}
        aria-haspopup="menu"
        aria-controls="account-menu"
        aria-label="Account menu"
        className="cursor-pointer"
      >
        <span className="flex size-6 items-center justify-center rounded-full bg-zinc-950 text-[10px] font-semibold text-zinc-50 dark:bg-zinc-100 dark:text-zinc-950">
          {initials}
        </span>
        <ChevronDown className="size-3.5 text-zinc-400" />
      </Button>
      {open && (
        <>
          <div className="fixed inset-0 z-40" onClick={() => onOpenChange(false)} />
          <div
            id="account-menu"
            role="menu"
            aria-label="Account"
            className="absolute right-0 z-50 mt-2 w-60 rounded-xl border border-zinc-200/80 bg-white p-1.5 shadow-xl dark:border-zinc-700 dark:bg-zinc-800 origin-top-right animate-in drop-in duration-200 ease-out-soft"
          >
            <div className="border-b border-zinc-100 px-3 py-2.5 dark:border-zinc-800">
              <p className="truncate text-sm font-medium text-zinc-950 dark:text-zinc-50">{user.name}</p>
              <p className="truncate text-xs text-zinc-500">{user.email}</p>
            </div>
            <div className="px-3 py-1.5">
              <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                {user.role.replace(/_/g, " ")}
              </span>
            </div>
            <Link
              href="/profile"
              role="menuitem"
              onClick={() => onOpenChange(false)}
              className={menuItemClassName}
            >
              <UserRound className="size-4 text-zinc-400" />
              Profile
            </Link>
            <Link
              href="/settings"
              role="menuitem"
              onClick={() => onOpenChange(false)}
              className={menuItemClassName}
            >
              <Settings className="size-4 text-zinc-400" />
              Settings
            </Link>
            {user.passwordChangeRequired && (
              <Link
                href="/change-password"
                role="menuitem"
                onClick={() => onOpenChange(false)}
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-amber-700 hover:bg-amber-50 dark:text-amber-300 cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/30 dark:focus-visible:ring-zinc-300/30"
              >
                <KeyRound className="size-4" />
                Change temporary password
              </Link>
            )}
            <button
              type="button"
              role="menuitem"
              onClick={async () => {
                onOpenChange(false);
                await logoutUser();
                router.push("/login");
              }}
              className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/40 motion-safe:transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-600/40"
            >
              <LogOut className="size-4" />
              Log out
            </button>
          </div>
        </>
      )}
    </div>
  );
}
