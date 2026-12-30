import type { Metadata } from "next";
// Fonts ship with the app (latin + cyrillic): Manrope for text, JetBrains Mono for numbers and code
import "@fontsource/manrope/400.css";
import "@fontsource/manrope/500.css";
import "@fontsource/manrope/600.css";
import "@fontsource/manrope/700.css";
import "@fontsource/manrope/800.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "./globals.css";
import { THEME_BOOT } from "@/lib/themeBoot";

export const metadata: Metadata = {
  title: "Swarm. · Terminal", description: "Multi-agent trading terminal",
  // Home Screen app: on iPhone, push notifications work only when the dashboard is opened from its icon
  manifest: "/manifest.webmanifest",
  appleWebApp: { capable: true, title: "Swarm", statusBarStyle: "default" },
  icons: { icon: "/icon-192.png", apple: "/apple-touch-icon.png" },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ru" data-scroll-behavior="smooth" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: THEME_BOOT }} /></head>
      <body>{children}</body>
    </html>
  );
}
