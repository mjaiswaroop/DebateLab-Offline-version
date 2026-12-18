import type { Metadata, Viewport } from "next";
import "./globals.css";
import { ToastProvider } from "@/components/Toast";

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
};

export const metadata: Metadata = {
  title: "CrossEx — Offline Debate Adjudicator & Speech Coach",
  description:
    "100% offline debate speech adjudicator powered by local Whisper and First-Order Logic. Analyze delivery confidence, hesitations, filler words, premise validity, logical fallacies, and counter-rebuttals.",
  keywords: [
    "debate coaching",
    "speech adjudication",
    "parliamentary debate",
    "logical fallacies",
    "vocal delivery",
    "first-order logic",
    "speech analysis",
  ],
  authors: [{ name: "CrossEx DebateLab" }],
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark">
      <body className="font-sans antialiased selection:bg-pink-500/30 selection:text-pink-200">
        <ToastProvider>{children}</ToastProvider>
      </body>
    </html>
  );
}
