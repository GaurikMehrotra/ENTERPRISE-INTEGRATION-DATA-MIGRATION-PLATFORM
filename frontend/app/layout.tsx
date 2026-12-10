import "./globals.css";
import type { Metadata } from "next";
import { SessionProvider } from "@/lib/session";

export const metadata: Metadata = {
  title: "Integration & Data Migration Platform",
  description: "Connect systems, map and validate data, synchronize reliably and reconcile every record.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <SessionProvider>{children}</SessionProvider>
      </body>
    </html>
  );
}
