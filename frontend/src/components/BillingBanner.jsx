import { Link } from 'react-router-dom';
import { RiErrorWarningLine, RiTimeLine, RiArrowRightLine } from 'react-icons/ri';
import { useAuth } from '../context/AuthContext';

function computeDaysLeft(expiresAt) {
  if (!expiresAt) return null;
  const exp = new Date(expiresAt);
  if (Number.isNaN(exp.getTime())) return null;
  const diffMs = exp.getTime() - Date.now();
  if (diffMs <= 0) return 0;
  return Math.max(1, Math.ceil(diffMs / (1000 * 60 * 60 * 24)));
}

export default function BillingBanner() {
  const { user } = useAuth();
  if (!user) return null;
  if (user.is_super_admin || user.is_admin || user.plan_tier === 'admin_unlimited') {
    return null;
  }

  const daysLeft = computeDaysLeft(user.plan_expires_at);
  const isExpired =
    user.plan_tier === 'expired' ||
    (user.plan_expires_at && new Date(user.plan_expires_at).getTime() <= Date.now());

  if (!isExpired && (daysLeft === null || daysLeft > 7)) {
    return null;
  }

  if (isExpired) {
    return (
      <div className="shrink-0 bg-red-600 text-white px-6 py-2.5 flex flex-wrap items-center justify-between gap-3 text-xs font-medium shadow-sm">
        <div className="flex items-center gap-2">
          <RiErrorWarningLine className="text-base shrink-0 text-white" />
          <span>
            <strong>Your sellGym plan has expired.</strong> Active outbound sequences are paused, while Unibox replies, analytics, and lead history remain accessible.
          </span>
        </div>
        <Link
          to="/billing"
          className="inline-flex items-center gap-1 rounded-lg bg-white px-3 py-1.5 text-xs font-bold text-red-700 hover:bg-red-50 transition-colors no-underline hover:no-underline shrink-0"
        >
          <span>Upgrade to Resume Campaigns</span>
          <RiArrowRightLine />
        </Link>
      </div>
    );
  }

  const tierLabel = user.plan_tier === 'trial' ? 'free trial' : 'subscription';
  return (
    <div className="shrink-0 bg-amber-50 border-b border-amber-200 text-amber-950 px-6 py-2 flex flex-wrap items-center justify-between gap-3 text-xs font-medium">
      <div className="flex items-center gap-2">
        <RiTimeLine className="text-base shrink-0 text-amber-600" />
        <span>
          Your sellGym {tierLabel} expires in <strong>{daysLeft} {daysLeft === 1 ? 'day' : 'days'}</strong>. Renew before expiry to keep automated outreach running without interruption.
        </span>
      </div>
      <Link
        to="/billing"
        className="inline-flex items-center gap-1 rounded-lg bg-[#062056] px-3 py-1 text-xs font-semibold text-white hover:bg-[#0B2F70] transition-colors no-underline hover:no-underline shrink-0"
      >
        <span>Manage Billing</span>
        <RiArrowRightLine className="text-[#84F500]" />
      </Link>
    </div>
  );
}
