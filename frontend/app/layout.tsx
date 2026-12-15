import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { Navbar } from "@/components/navbar";
import { Footer } from "@/components/footer";
import { ToastProvider } from "@/components/ui/toast";
import { RateLimitBanner } from "@/components/ui/rate-limit-banner";
import { CreditsExhaustedBanner } from "@/components/ui/credits-banner";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: {
    default: "DocuSama",
    template: "%s · DocuSama",
  },
  description: "Chat with your organization's documents",
  openGraph: {
    title: "DocuSama",
    description: "Chat with your organization's documents",
    type: "website",
    siteName: "DocuSama",
  },
  twitter: {
    card: "summary",
    title: "DocuSama",
    description: "Chat with your organization's documents",
  },
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#fafafa" },
    { media: "(prefers-color-scheme: dark)", color: "#09090b" },
  ],
  colorScheme: "light dark",
};

// Runs before first paint: mirrors the stored preference (light | dark |
// system; system/default when unset — written by components/theme-toggle)
// into the `.dark` class on <html> so the first paint is already themed —
// no flash of the wrong mode — and keeps it in sync when the OS preference
// changes. `apply` re-reads storage on every run so a preference changed
// mid-session (theme toggle) is honored by the OS-change listener too.
// Kept inline so it executes before hydration.
const themeInitScript = `(function(){try{var mq=window.matchMedia("(prefers-color-scheme: dark)");function apply(){var stored=null;try{stored=localStorage.getItem("docusama.theme");}catch(e){}var dark=stored==="dark"||((!stored||stored==="system")&&mq.matches);document.documentElement.classList.toggle("dark",dark);}apply();if(mq.addEventListener){mq.addEventListener("change",apply);}}catch(e){}})();`;

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col bg-zinc-50 font-sans text-zinc-950 dark:bg-zinc-900 dark:text-zinc-50">
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-[60] focus:rounded-lg focus:bg-white focus:px-3 focus:py-2 focus:text-sm focus:font-medium focus:text-zinc-950 focus:shadow-lg dark:focus:bg-zinc-800 dark:focus:text-zinc-50"
        >
          Skip to content
        </a>
        <ToastProvider>
          <Navbar />
          {/* Content sits in its own stacking layer above the footer: dropdown
              menus positioned near the page bottom must never paint under it. */}
          <div id="main-content" tabIndex={-1} className="relative z-10 flex-1 focus-visible:outline-none">
            {children}
          </div>
          <RateLimitBanner />
          <CreditsExhaustedBanner />
          <Footer />
        </ToastProvider>
      </body>
    </html>
  );
}
