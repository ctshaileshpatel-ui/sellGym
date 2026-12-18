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
} from 'react-icons/ri';
import { useAuth } from '../../context/AuthContext';
import { useUniboxNotifications } from '../../context/UniboxNotificationsContext';
import { useNotifications } from '../../context/NotificationsContext';
import { useOnboarding } from '../../context/OnboardingContext';
import { useSystemHealth } from '../../context/SystemHealthContext';

// links including icons
const links = [
  { to: '/analytics', label: 'Analytics', icon: <RiLineChartLine size={20} /> },
  { to: '/campaigns', label: 'Campaigns', icon: <RiSendPlaneLine size={20} /> },
  { to: '/leads', label: 'Leads', icon: <RiContactsLine size={20} /> },
  { to: '/inboxes', label: 'Inboxes', icon: <RiMailLine size={20} /> },
  { to: '/unibox', label: 'Unibox', icon: <RiInboxLine size={20} /> },
  { to: '/schedule', label: 'Schedule', icon: <RiCalendarScheduleLine size={20} /> },
  { to: '/notifications', label: 'Notifications', icon: <RiNotification3Line size={20} /> },
  { to: '/billing', label: 'Billing', icon: <RiBankCardLine size={20} /> },
  { to: '/settings#general', label: 'Settings', icon: <RiSettingsLine size={20} /> },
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
    '**Describe the solution you\'d like**',
    '',
    '**Describe alternatives you\'ve considered**',
    '',
    '**Additional context**',
  ].join('\n');
  return `https://github.com/ctshaileshpatel-ui/sellGym/issues/new?labels=enhancement&title=%5BFeature%5D%20&body=${encodeURIComponent(body)}`;
}

export default function Sidebar({ collapsed, onToggle }) {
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
    error:   'bg-red-500',
    warning: 'bg-yellow-400',
    ok:      'bg-green-500',
    unknown: 'bg-gray-400',
  }[overallStatus] || 'bg-gray-400';

  useEffect(() => {
    function handleClickOutside(e) {
      if (helpRef.current && !helpRef.current.contains(e.target)) {
        setHelpOpen(false);
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);
  const widthClass = collapsed ? 'w-16' : 'w-48';
  const justifyLogo = collapsed ? 'justify-center' : '';

  return (
    <nav
      className={`fixed top-0 left-0 z-40 h-full bg-[#06183D] border-r border-white/10 text-slate-300 flex flex-col p-3 transition-width duration-200 shadow-lg ${
        widthClass
      }`}
    >
      <NavLink
        to="/"
        className={`mb-7 mt-1 flex items-center gap-2 no-underline hover:no-underline ${
          justifyLogo
        }`}
        title="sellGym — Sales, on autopilot."
      >
        <BrandLogo variant="sidebar" collapsed={collapsed} />
      </NavLink>
      <div className="flex flex-col gap-1.5">
        {((user?.is_super_admin || user?.is_admin)
          ? [
              ...links,
              { to: '/admin/customers', label: 'Customer Mgmt', icon: <RiUserSettingsLine size={20} /> },
              { to: '/admin/email-marketing', label: 'Email Marketing', icon: <RiMailCheckLine size={20} /> },
              { to: '/admin/billing', label: 'Revenue Ledger', icon: <RiMoneyDollarCircleLine size={20} /> },
            ]
          : links
        ).map(l => (
          <div key={l.to} className="relative group">
            <NavLink
              to={l.to}
              end
              className={({ isActive }) => {
                const active =
                  isActive ||
                  (l.to === '/analytics' && location.pathname === '/') ||
                  (l.to.startsWith('/settings') && location.pathname === '/settings') ||
                  (l.to === '/admin/customers' && location.pathname.startsWith('/admin/customers'));
                return `flex items-center py-2.5 rounded-lg px-2.5 transition-all duration-150 whitespace-nowrap !no-underline !hover:no-underline ${
                  active
                    ? 'text-[#84F500] font-semibold bg-white/10 shadow-sm'
                    : 'text-slate-300 hover:text-white hover:bg-white/5'
                }`;
              }}
            >
              <span className="flex-shrink-0 relative inline-flex">
                {l.icon}
                {l.to === '/unibox' && unreadCount > 0 && (
                  <span className="absolute -top-1.5 -right-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-red-500 text-[10px] font-bold text-white leading-none">
                    {unreadCount > 99 ? '99+' : unreadCount}
                  </span>
                )}
                {l.to === '/notifications' && notifUnreadCount > 0 && (
                  <span className="absolute -top-1.5 -right-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-red-500 text-[10px] font-bold text-white leading-none">
                    {notifUnreadCount > 99 ? '99+' : notifUnreadCount}
                  </span>
                )}
              </span>
              {!collapsed && <span className="ml-2">{l.label}</span>}
            </NavLink>
            {collapsed && (
              <span className="absolute left-full top-1/2 transform -translate-y-1/2 ml-2 opacity-0 group-hover:opacity-100 transition-opacity bg-gray-700 text-white text-xs rounded px-2 py-1 whitespace-nowrap z-10 pointer-events-none shadow-md">
                {l.label}
              </span>
            )}
          </div>
        ))}
      </div>

      {/* Help item + Admin Panel & System Health at bottom */}
      <div className="mt-auto flex flex-col gap-2">
        {(user?.is_super_admin || user?.is_admin) && !collapsed && (
          <div className="px-2.5 py-1.5 rounded-lg bg-white/10 border border-[#84F500]/30 text-[10px] font-bold uppercase tracking-wider text-[#84F500] text-center">
            Admin — Unlimited Access
          </div>
        )}

        {/* System Health (Super-Admin only) */}
        {(user?.is_super_admin || user?.is_admin) && (
        <div className="relative group">
          <NavLink
            to="/system-health"
            className={({ isActive }) =>
              `flex items-center py-2.5 rounded-lg px-2.5 transition-all duration-150 whitespace-nowrap !no-underline !hover:no-underline ${
                isActive ? 'text-[#84F500] font-semibold bg-white/10' : 'text-slate-300 hover:text-white hover:bg-white/5'
              }`
            }
          >
            <span className="flex-shrink-0 relative inline-flex">
              <RiHeartPulseLine size={20} />
              <span
                className={`absolute -top-0.5 -right-0.5 w-2.5 h-2.5 rounded-full border-2 border-[#06183D] ${healthDotColor}`}
              />
            </span>
            {!collapsed && <span className="ml-2">System Health</span>}
          </NavLink>
          {collapsed && (
            <span className="absolute left-full top-1/2 transform -translate-y-1/2 ml-2 opacity-0 group-hover:opacity-100 transition-opacity bg-gray-700 text-white text-xs rounded px-2 py-1 whitespace-nowrap z-10 pointer-events-none shadow-md">
              System Health
            </span>
          )}
        </div>
        )}

        {/* Help — styled like nav links, popover opens to the right */}
        <div className="relative group" ref={helpRef}>
          <button
            onClick={() => { setHelpOpen(prev => !prev); }}
            className={`w-full flex items-center py-2.5 rounded-lg px-2.5 transition-all duration-150 whitespace-nowrap ${
              helpOpen ? 'text-[#84F500] font-semibold bg-white/10' : 'hover:bg-white/5 text-slate-300 hover:text-white'
            }`}
          >
            <span className="flex-shrink-0"><RiInformationLine size={20} /></span>
            {!collapsed && <span className="ml-2">Help</span>}
          </button>

          {/* Collapsed tooltip */}
          {collapsed && (
            <span className="absolute left-full top-1/2 transform -translate-y-1/2 ml-2 opacity-0 group-hover:opacity-100 transition-opacity bg-gray-700 text-white text-xs rounded px-2 py-1 whitespace-nowrap z-10 pointer-events-none shadow-md">
              Help
            </span>
          )}

          {helpOpen && (
            <div className="absolute bottom-0 left-full ml-2 w-52 bg-[#06183D] border border-white/15 rounded-lg shadow-xl z-[60] overflow-hidden">

              {/* Deliverability Tips — navigates to full page */}
              <button
                onClick={() => { setHelpOpen(false); startOnboarding(); }}
                className="w-full text-left block px-3 py-2 text-sm text-slate-200 hover:text-[#84F500] hover:bg-white/10"
              >
                App Tour
              </button>

              <div className="border-t border-white/10" />

              <NavLink
                to="/deliverability-tips"
                onClick={() => setHelpOpen(false)}
                className="block px-3 py-2 text-sm text-slate-200 hover:text-[#84F500] hover:bg-white/10 !no-underline"
              >
                Deliverability Tips
              </NavLink>

              <div className="border-t border-white/10" />

              {/* Report a Bug */}
              <a
                href={buildBugUrl(appVersion)}
                target="_blank"
                rel="noopener noreferrer"
                className="block px-3 py-2 text-sm text-slate-200 hover:text-[#84F500] hover:bg-white/10"
              >
                Report a Bug
              </a>

              <div className="border-t border-white/10" />

              {/* Suggest a Feature */}
              <a
                href={buildFeatureUrl()}
                target="_blank"
                rel="noopener noreferrer"
                className="block px-3 py-2 text-sm text-slate-200 hover:text-[#84F500] hover:bg-white/10"
              >
                Suggest a Feature
              </a>
            </div>
          )}
        </div>

        {/* Collapse toggle */}
        <div className="flex items-center justify-between mr-1">
        {!collapsed && (
          <span
            className="pl-2 text-[11px] leading-none text-slate-400 select-text"
            title={appVersion ? `sellGym ${appVersion}` : 'sellGym'}
          >
            {appVersion ? `v${appVersion}` : 'v1.0'}
          </span>
        )}
        <button
          onClick={onToggle}
          onMouseDown={e => e.preventDefault()}
          className="text-slate-400 hover:text-[#84F500] focus:outline-none focus-visible:outline-none focus:ring-0 bg-transparent focus:bg-transparent active:bg-transparent transition-transform duration-200 active:scale-90"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        >
          <RiSidebarFoldLine
            size={24}
            className={`transition-transform duration-300 ${
              collapsed ? 'rotate-180' : 'rotate-0'
            }`}
          />
        </button>
        </div>
      </div>
    </nav>
  );
}
