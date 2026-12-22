import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { RiAddLine, RiMenuLine } from 'react-icons/ri';
import Sidebar from './ui/Sidebar';
import TestModeBanner from './TestModeBanner';
import BillingBanner from './BillingBanner';
import AppNotices from './AppNotices';
import Onboarding from './Onboarding';
import HelpChatWidget from './HelpChatWidget';
import { NotificationProvider } from '../context/NotificationContext';
import { LoadingProvider } from '../context/LoadingContext';
import { ConfirmProvider } from '../context/ConfirmContext';
import { UniboxNotificationsProvider } from '../context/UniboxNotificationsContext';
import { AppModeProvider, useAppMode } from '../context/AppModeContext';
import { OnboardingProvider } from '../context/OnboardingContext';

function LayoutInner({ children, sidebarCollapsed, setSidebarCollapsed, mobileOpen, setMobileOpen }) {
  const { isProduction } = useAppMode();
  const contentMargin = sidebarCollapsed ? 'md:ml-16' : 'md:ml-52';

  return (
    <div className="flex h-[100dvh] min-h-0 w-full overflow-hidden">
      <Sidebar
        collapsed={sidebarCollapsed}
        mobileOpen={mobileOpen}
        onMobileClose={() => setMobileOpen(false)}
        onToggle={() => {
          setSidebarCollapsed(c => {
            const next = !c;
            try {
              localStorage.setItem('sidebarCollapsed', next ? 'true' : 'false');
            } catch {}
            return next;
          });
        }}
      />
      <div
        className={`ml-0 ${contentMargin} flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden sellgym-app-canvas text-slate-900 transition-[margin] duration-200`}
      >
        <header className="glass-header sticky top-0 z-20 flex h-13 shrink-0 items-center justify-between border-b border-slate-200/80 px-4 sm:px-6 py-2">
          <div className="flex items-center gap-2.5 text-xs font-medium text-slate-600 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation menu"
              className="md:hidden -ml-1 p-1.5 rounded-lg text-[#062056] hover:bg-slate-100 shrink-0"
            >
              <RiMenuLine size={20} />
            </button>
            <span className="relative flex h-2 w-2 shrink-0">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#84F500] opacity-75" />
              <span className="relative inline-flex h-2 w-2 rounded-full bg-[#68C800]" />
            </span>
            <span className="font-semibold text-[#062056] whitespace-nowrap">Autopilot Active</span>
            <span className="hidden sm:inline text-slate-300">|</span>
            <span className="hidden md:inline text-slate-500 truncate">
              Consistency builds pipeline · sellGym Outreach Engine
            </span>
          </div>
          <Link
            to="/campaigns/add"
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#062056] px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition-all duration-150 hover:bg-[#0B2F70] hover:shadow hover:-translate-y-0.5 no-underline hover:no-underline whitespace-nowrap shrink-0"
          >
            <RiAddLine className="text-sm text-[#84F500]" />
            <span>New Campaign</span>
          </Link>
        </header>
        {!isProduction && <TestModeBanner />}
        <BillingBanner />
        <AppNotices />
        <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {children}
        </main>
      </div>
    </div>
  );
}

export default function Layout({ children }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try {
      const stored = localStorage.getItem('sidebarCollapsed');
      return stored === 'true';
    } catch {
      return false;
    }
  });

  return (
    <NotificationProvider>
      <LoadingProvider>
        <ConfirmProvider>
          <UniboxNotificationsProvider>
            <AppModeProvider>
              <OnboardingProvider>
                <Onboarding />
                <LayoutInner
                  sidebarCollapsed={sidebarCollapsed}
                  setSidebarCollapsed={setSidebarCollapsed}
                  mobileOpen={mobileOpen}
                  setMobileOpen={setMobileOpen}
                >
                  {children}
                </LayoutInner>
                <HelpChatWidget />
              </OnboardingProvider>
            </AppModeProvider>
          </UniboxNotificationsProvider>
        </ConfirmProvider>
      </LoadingProvider>
    </NotificationProvider>
  );
}
