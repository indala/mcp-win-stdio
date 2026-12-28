"use client";

import { useState } from "react";
import { usePathname } from "next/navigation";
import { Navbar } from "@/components/Navbar";
import { Sidebar } from "@/components/Sidebar";
import { Footer } from "@/components/Footer";
import { FloatingTools, MobileStrip, Pager } from "@/components/PageNav";
import { ViewModeProvider } from "@/components/ViewModeProvider";

export function AppShell({ children }: { children: React.ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const pathname = usePathname();
  const isLanding = pathname === "/";
  const page = (
    <main id="main-content" className="min-w-0 flex-1">
      <div key={pathname} className="page-enter">{children}</div>
    </main>
  );

  return (
    <ViewModeProvider>
      <div className="flex min-h-screen flex-col">
        <Navbar
          sidebarOpen={sidebarOpen}
          onToggleSidebar={() => setSidebarOpen((v) => !v)}
          showSidebarToggle={!isLanding}
        />
        {isLanding ? (
          <div className="flex min-w-0 flex-1 flex-col">
            <MobileStrip />
            {page}
            <FloatingTools />
            <Footer />
          </div>
        ) : (
          <div className="mx-auto flex w-full max-w-[1440px] flex-1">
            <Sidebar mobileOpen={sidebarOpen} onClose={() => setSidebarOpen(false)} />
            <div className="flex min-w-0 flex-1 flex-col">
              {page}
              <Pager />
              <FloatingTools />
              <Footer />
            </div>
          </div>
        )}
      </div>
    </ViewModeProvider>
  );
}
