"use client";

// Replaces the root layout when it fails to render, so it must provide
// its own <html> and <body>. Inline styles only — globals.css (imported
// by the root layout) is not guaranteed to be present here — but an
// embedded <style> block still lets dark-mode users get a dark page
// instead of a blinding white one.
const styles = `
  @media (prefers-color-scheme: dark) {
    body { background: #18181b !important; color: #fafafa !important; }
    p[style] { color: #a1a1aa !important; }
    button[style] { background: #fafafa !important; color: #18181b !important; }
  }
`;

export default function GlobalError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="en">
      <body
        style={{
          margin: 0,
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          fontFamily: "system-ui, sans-serif",
          background: "#fafafa",
          color: "#09090b",
          padding: "0 1rem",
          textAlign: "center",
        }}
      >
        <style>{styles}</style>
        <div>
          <h1 style={{ fontSize: "1.25rem", fontWeight: 600 }}>Something went wrong</h1>
          <p style={{ color: "#71717a", fontSize: "0.875rem", marginTop: "0.5rem" }}>
            DocuSama hit an unexpected error. Please try again.
          </p>
          <button
            onClick={reset}
            style={{
              marginTop: "1.5rem",
              padding: "0.5rem 1rem",
              borderRadius: "0.5rem",
              border: "none",
              background: "#09090b",
              color: "#fafafa",
              fontSize: "0.875rem",
              fontWeight: 500,
              cursor: "pointer",
            }}
          >
            Try again
          </button>
        </div>
      </body>
    </html>
  );
}
