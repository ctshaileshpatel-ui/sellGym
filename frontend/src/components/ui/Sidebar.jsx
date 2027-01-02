import { useState, useRef, useEffect } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import BrandLogo from '../BrandLogo';
import {
  RiSendPlaneLine,
  RiLineChartLine,
  RiMailLine,
  RiInboxLine,
  RiCalendarScheduleLine,
  RiSettingsLine,
  RiSidebarFoldLine,
  RiInformationLine,
  RiHeartPulseLine,
  RiContactsLine,
  RiNotification3Line,
  RiBankCardLine,
  RiMoneyDollarCircleLine,
  RiUserSettingsLine,
  RiMailCheckLine,
  RiCloseLine,
  RiPaletteLine,
  RiSparkling2Line,
  RiShieldCheckLine,
  RiCalendarCheckLine,
  RiCheckboxCircleLine,
  RiTimerFlashLine,
  RiSunLine,
  RiGiftLine,
} from 'react-icons/ri';
import { useAuth } from '../../context/AuthContext';
import { useUniboxNotifications } from '../../context/UniboxNotificationsContext';
import { useNotifications } from '../../context/NotificationsContext';
import { useOnboarding } from '../../context/OnboardingContext';
import { useSystemHealth } from '../../context/SystemHealthContext';
import { ENABLE_EMAIL_STUDIO } from '../../config/features';

const links = [
  { to: '/today', label: 'Dashboard', icon: <RiSunLine size={19} /> },
  { to: '/leads', label: 'Contacts & Leads', icon: <RiContactsLine size={19} /> },
  { to: '/templates', label: 'Template Studio', icon: <RiPaletteLine size={19} /> },
  { to: '/campaigns', label: 'Campaigns', icon: <RiSendPlaneLine size={19} /> },
  { to: '/automations', label: 'Automations', icon: <RiTimerFlashLine size={19} /> },
  { to: '/unibox', label: 'Unibox', icon: <RiInboxLine size={19} /> },
  { to: '/email-health', label: 'Email Health', icon: <RiShieldCheckLine size={19} /> },
  { to: '/analytics', label: 'Analytics', icon: <RiLineChartLine size={19} /> },
  { to: '/inboxes', label: 'Inboxes', icon: <RiMailLine size={19} /> },
  { to: '/checklists', label: 'Checklists', icon: <RiCheckboxCircleLine size={19} /> },
  { to: '/schedule', label: 'Schedule', icon: <RiCalendarScheduleLine size={19} /> },
  { to: '/notifications', label: 'Notifications', icon: <RiNotification3Line size={19} /> },
  { to: '/referrals', label: 'Refer & Earn', icon: <RiGiftLine size={19} /> },
  { to: '/billing', label: 'Billing', icon: <RiBankCardLine size={19} /> },
  { to: '/settings#general', label: 'Settings', icon: <RiSettingsLine size={19} /> },
];

function getOS() {
  const ua = navigator.userAgent;
  if (/Windows NT 10|Windows NT 11/.test(ua)) return 'Windows 10/11';
  if (/Windows NT/.test(ua)) return 'Windows';
  if (/Mac OS X/.test(ua)) return 'macOS';
  if (/Android/.test(ua)) return 'Android';
  if (/iPhone|iPad/.test(ua)) return 'iOS';
  if (/Linux/.test(ua)) return 'Linux';
  return 'Unknown';
}

function getBrowser() {
  const ua = navigator.userAgent;
  if (/Edg\//.test(ua)) return 'Edge';
  if (/OPR\/|Opera/.test(ua)) return 'Opera';
  if (/Chrome\//.test(ua)) return 'Chrome';
  if (/Safari\//.test(ua)) return 'Safari';
  if (/Firefox\//.test(ua)) return 'Firefox';
  return 'Unknown';
}

function buildBugUrl(version) {
  const body = [
    '## 🐛 Bug Report',
    '',
    '**Describe the bug**',
    'A clear description of what the bug is.',
    '',
    '**Steps to reproduce**',
    '1. ',
    '2. ',
    '3. ',
    '',
    '**Expected behavior**',
    '',
    '**Actual behavior**',
    '',
    '**Screenshots**',
    '',
    '**Environment**',
    `- OS: ${getOS()}`,
    `- Browser: ${getBrowser()}`,
    `- sellGym version: ${version || 'unknown'}`,
  ].join('\n');
  return `https://github.com/ctshaileshpatel-ui/sellGym/issues/new?labels=bug&title=%5BBug%5D%20&body=${encodeURIComponent(body)}`;
}

function buildFeatureUrl() {
  const body = [
    '## 💡 Feature Request',
    '',
    '**Is your feature request related to a problem?**',
    '',
    "**Describe the solution you'd like**",
    '',
    "**Describe alternatives you've considered**",
    '',
    '**Additional context**',
  ].join('\n');
  return `https://github.com/ctshaileshpatel-ui/sellGym/issues/new?labels=enhancement&title=%5BFeature%5D%20&body=${encodeURIComponent(body)}`;
}

export default function Sidebar({ collapsed, onToggle, mobileOpen = false, onMobileClose }) {
  const location = useLocation();
  const { user } = useAuth();
  const { count: unreadCount } = useUniboxNotifications();
  const { count: notifUnreadCount } = useNotifications();
  const { startOnboarding } = useOnboarding();
  const { overallStatus, rawData } = useSystemHealth();
  const appVersion = rawData?.version && rawData.version !== 'unknown' ? rawData.version : null;
  const [helpOpen, setHelpOpen] = useState(false);
  const helpRef = useRef(null);

  const healthDotColor = {
    error: 'bg-rose-500',
    warning: 'bg-amber-400',
    ok: 'bg-[#84F500]',
    unknown: 'bg-slate-400',
  }[overallStatus] || 'bg-slate-400';

  useEffect(() => {
    function handleClickOutside(e) {
      if (helpRef.current && !helpRef.current.contains(e.target)) {
        setHelpOpen(false);
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  // Close mobile drawer on route navigation or Escape key
  useEffect(() => {
    if (mobileOpen && onMobileClose) {
      onMobileClose();
    }
  }, [location.pathname, location.hash]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!mobileOpen) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') onMobileClose?.();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mobileOpen, onMobileClose]);

  const isAdmin = Boolean(user?.is_super_admin || user?.is_admin);
  const navLinks = isAdmin
    ? [
        ...links,
        { to: '/admin/customers', label: 'Customer Mgmt', icon: <RiUserSettingsLine size={19} />, section: 'Admin' },
        { to: '/admin/email-marketing', label: 'Email Marketing', icon: <RiMailCheckLine size={19} />, section: 'Admin' },
        { to: '/admin/marketing-templates', label: 'Marketing Templates', icon: <RiSparkling2Line size={19} />, section: 'Admin' },
        { to: '/admin/billing', label: 'Revenue Ledger', icon: <RiMoneyDollarCircleLine size={19} />, section: 'Admin' },
      ]
    : links;

  const isCollapsedDesktop = collapsed && !mobileOpen;
  const widthClass = isCollapsedDesktop ? 'w-16' : 'w-56 md:w-52';

  return (
    <>
      {mobileOpen && (
        <div
          className="fixed inset-0 z-30 bg-slate-950/55 backdrop-blur-sm md:hidden"
          onClick={onMobileClose}
          aria-hidden="true"
        />
      )}
      <nav
        aria-label="Sidebar Navigation"
        className={`fixed top-0 left-0 z-40 h-[100dvh] bg-[#06183D] border-r border-white/10 text-slate-300 flex flex-col p-3 transition-[transform,width] duration-200 shadow-2xl ${widthClass} ${
          mobileOpen ? 'translate-x-0' : '-translate-x-full md:translate-x-0'
        }`}
      >
        {/* Pinned top brand header */}
        <div className={`shrink-0 pb-3 mb-2 border-b border-white/10 flex items-center ${isCollapsedDesktop ? 'justify-center' : 'justify-between'}`}>
          <NavLink
            to="/"
            onClick={() => mobileOpen && onMobileClose?.()}
            className="flex items-center gap-2 no-underline hover:no-underline"
            title="sellGym — Sales, on autopilot."
          >
            <BrandLogo variant="sidebar" collapsed={isCollapsedDesktop} />
          </NavLink>
          {mobileOpen && (
            <button
              type="button"
              onClick={onMobileClose}
              aria-label="Close navigation menu"
              className="md:hidden p-1.5 rounded-lg text-slate-300 hover:text-white hover:bg-white/10"
            >
              <RiCloseLine size={20} />
            </button>
          )}
        </div>

        {/* Independently scrollable navigation links (prevents bottom dock clipping) */}
        <div className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden custom-dark-scroll py-1 pr-0.5 space-y-1">
          {navLinks.map((l, idx) => {
            const showAdminDivider = !isCollapsedDesktop && l.section === 'Admin' && navLinks[idx - 1]?.section !== 'Admin';
            return (
              <div key={l.to}>
                {showAdminDivider && (
                  <div className="pt-3 pb-1 px-2.5 text-[10px] font-bold uppercase tracking-widest text-slate-400/75">
                    Founder Admin
                  </div>
                )}
                <NavLink
                  to={l.to}
                  end
                  title={isCollapsedDesktop ? l.label : undefined}
                  onClick={() => mobileOpen && onMobileClose?.()}
                  className={({ isActive }) => {
                    const active =
                      isActive ||
                      (l.to === '/analytics' && location.pathname === '/') ||
                      (l.to === '/studio' && location.pathname.startsWith('/studio')) ||
                      (l.to.startsWith('/settings') && location.pathname === '/settings') ||
                      (l.to === '/admin/customers' && location.pathname.startsWith('/admin/customers'));
                    return `flex items-center py-2.5 rounded-xl px-2.5 text-sm transition-all duration-150 whitespace-nowrap !no-underline !hover:no-underline ${
                      isCollapsedDesktop ? 'justify-center' : ''
                    } ${
                      active
                        ? 'text-[#84F500] font-semibold bg-white/10 shadow-sm ring-1 ring-[#84F500]/25'
                        : 'text-slate-300 hover:text-white hover:bg-white/5'
                    }`;
                  }}
                >
                  <span className="flex-shrink-0 relative inline-flex">
                    {l.icon}
                    {l.to === '/unibox' && unreadCount > 0 && (
                      <span className="absolute -top-1.5 -right-1.5 flex h-4 min-w-4 px-1 items-center justify-center rounded-full bg-rose-500 text-[10px] font-bold text-white leading-none">
                        {unreadCount > 99 ? '99+' : unreadCount}
                      </span>
                    )}
                    {l.to === '/notifications' && notifUnreadCount > 0 && (
                      <span className="absolute -top-1.5 -right-1.5 flex h-4 min-w-4 px-1 items-center justify-center rounded-full bg-rose-500 text-[10px] font-bold text-white leading-none">
                        {notifUnreadCount > 99 ? '99+' : notifUnreadCount}
                      </span>
                    )}
                  </span>
                  {!isCollapsedDesktop && <span className="ml-2.5 truncate">{l.label}</span>}
                </NavLink>
              </div>
            );
          })}
        </div>

        {/* Pinned bottom utility dock (always reachable regardless of viewport height) */}
        <div className="shrink-0 pt-2.5 mt-1 border-t border-white/10 flex flex-col gap-1.5">
          {isAdmin && !isCollapsedDesktop && (
            <div className="px-2.5 py-1.5 rounded-xl bg-white/10 border border-[#84F500]/30 text-[10px] font-bold uppercase tracking-wider text-[#84F500] text-center">
              Admin — Unlimited Access
            </div>
          )}

          {isAdmin && (
            <NavLink
              to="/system-health"
              title={isCollapsedDesktop ? 'System Health' : undefined}
              onClick={() => mobileOpen && onMobileClose?.()}
              className={({ isActive }) =>
                `flex items-center py-2 rounded-xl px-2.5 text-sm transition-all duration-150 whitespace-nowrap !no-underline !hover:no-underline ${
                  isCollapsedDesktop ? 'justify-center' : ''
                } ${
                  isActive
                    ? 'text-[#84F500] font-semibold bg-white/10 ring-1 ring-[#84F500]/25'
                    : 'text-slate-300 hover:text-white hover:bg-white/5'
                }`
              }
            >
              <span className="flex-shrink-0 relative inline-flex">
                <RiHeartPulseLine size={19} />
                <span
                  className={`absolute -top-0.5 -right-0.5 w-2.5 h-2.5 rounded-full border-2 border-[#06183D] ${healthDotColor}`}
                />
              </span>
              {!isCollapsedDesktop && <span className="ml-2.5 truncate">System Health</span>}
            </NavLink>
          )}

          <div className="relative" ref={helpRef}>
            <button
              type="button"
              title={isCollapsedDesktop ? 'Help & Guides' : undefined}
              onClick={() => setHelpOpen(prev => !prev)}
              className={`w-full flex items-center py-2 rounded-xl px-2.5 text-sm transition-all duration-150 whitespace-nowrap ${
                isCollapsedDesktop ? 'justify-center' : ''
              } ${
                helpOpen
                  ? 'text-[#84F500] font-semibold bg-white/10'
                  : 'hover:bg-white/5 text-slate-300 hover:text-white'
              }`}
            >
              <span className="flex-shrink-0"><RiInformationLine size={19} /></span>
              {!isCollapsedDesktop && <span className="ml-2.5">Help</span>}
            </button>

            {helpOpen && (
              <div className="absolute bottom-full mb-2 md:bottom-0 md:mb-0 md:left-full md:ml-2 left-0 w-52 bg-[#06183D] border border-white/15 rounded-xl shadow-2xl z-[60] overflow-hidden">
                <button
                  type="button"
                  onClick={() => {
                    setHelpOpen(false);
                    onMobileClose?.();
                    startOnboarding();
                  }}
                  className="w-full text-left block px-3.5 py-2.5 text-sm text-slate-200 hover:text-[#84F500] hover:bg-white/10"
                >
                  App Tour
                </button>
                <div className="border-t border-white/10" />
                <NavLink
                  to="/deliverability-tips"
                  onClick={() => {
                    setHelpOpen(false);
                    onMobileClose?.();
                  }}
                  className="block px-3.5 py-2.5 text-sm text-slate-200 hover:text-[#84F500] hover:bg-white/10 !no-underline"
                >
                  Deliverability Tips
                </NavLink>
                <div className="border-t border-white/10" />
                <NavLink
                  to="/support"
                  onClick={() => {
                    setHelpOpen(false);
                    onMobileClose?.();
                  }}
                  className="block px-3.5 py-2.5 text-sm font-semibold text-[#84F500] hover:bg-white/10 !no-underline"
                >
                  Contact, Support &amp; Feedback
                </NavLink>
                <div className="border-t border-white/10" />
                <a
                  href={buildBugUrl(appVersion)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="block px-3.5 py-2.5 text-sm text-slate-200 hover:text-[#84F500] hover:bg-white/10 !no-underline"
                >
                  Report a Bug
                </a>
                <div className="border-t border-white/10" />
                <a
                  href={buildFeatureUrl()}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="block px-3.5 py-2.5 text-sm text-slate-200 hover:text-[#84F500] hover:bg-white/10 !no-underline"
                >
                  Suggest a Feature
                </a>
              </div>
            )}
          </div>

          <div className={`hidden md:flex items-center ${isCollapsedDesktop ? 'justify-center' : 'justify-between px-2'} pt-1`}>
            {!isCollapsedDesktop && (
              <span
                className="text-[11px] leading-none text-slate-400 select-text"
                title={appVersion ? `sellGym ${appVersion}` : 'sellGym'}
              >
                {appVersion ? `v${appVersion}` : 'v1.0'}
              </span>
            )}
            <button
              type="button"
              onClick={onToggle}
              onMouseDown={e => e.preventDefault()}
              className="p-1 rounded-lg text-slate-400 hover:text-[#84F500] hover:bg-white/5 transition-transform duration-200 active:scale-90"
              aria-label={isCollapsedDesktop ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              <RiSidebarFoldLine
                size={20}
                className={`transition-transform duration-300 ${isCollapsedDesktop ? 'rotate-180' : 'rotate-0'}`}
              />
            </button>
          </div>
        </div>
      </nav>
    </>
  );
}
