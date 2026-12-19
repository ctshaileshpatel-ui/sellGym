import { useState, useEffect, useCallback, useRef } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import {
  RiCheckLine,
  RiShieldCheckLine,
  RiMailLine,
  RiFilePdfLine,
  RiQrCodeLine,
  RiSparklingLine,
  RiTimeLine,
  RiErrorWarningLine,
} from 'react-icons/ri';
import { api } from '../api';
import { useAuth } from '../context/AuthContext';
import { useNotify } from '../context/NotificationContext';

const CHECKOUT_SCRIPT_URL = 'https://checkout.razorpay.com/v1/checkout.js';

function loadCheckoutScript() {
  return new Promise((resolve, reject) => {
    if (window.Razorpay) {
      resolve(true);
      return;
    }
    const existing = document.querySelector(`script[src="${CHECKOUT_SCRIPT_URL}"]`);
    if (existing) {
      existing.addEventListener('load', () => resolve(true));
      existing.addEventListener('error', () => reject(new Error('Could not load secure checkout')));
      return;
    }
    const script = document.createElement('script');
    script.src = CHECKOUT_SCRIPT_URL;
    script.async = true;
    script.onload = () => resolve(true);
    script.onerror = () => reject(new Error('Could not load secure checkout'));
    document.body.appendChild(script);
  });
}

function formatDateUtc(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

const PLAN_CARDS = [
  {
    tier: 'monthly',
    title: 'Pro Monthly',
    price: '$20.99',
    cadence: '/ month',
    subtitle: '30-day billing • Up to 5 connected inboxes',
    cta: 'Subscribe — $20.99/mo',
    features: [
      'Up to 5 Gmail, Microsoft, SMTP, or HTTP API inboxes',
      'Unlimited automated follow-up sequences & warm-up ramp',
      'Unified Unibox reply detection & auto-stop',
      'Cryptographic QR & PDF GST-ready USD receipt',
    ],
    badge: null,
  },
  {
    tier: 'yearly',
    title: 'Pro Yearly',
    price: '$209.90',
    cadence: '/ year',
    subtitle: '365 days • Best value (2 months free)',
    cta: 'Activate Yearly — $209.90',
    features: [
      'Everything in Pro Monthly for 12 full months',
      'Up to 5 connected inboxes across team domains',
      'Priority deliverability alerts & expiry protection',
      'Annual USD receipt with QR verification',
    ],
    badge: 'Best Value · 2 Months Free',
  },
];

export default function Billing() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { user, checkSetup } = useAuth();
  const notify = useNotify();

  const [status, setStatus] = useState(null);
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busyTier, setBusyTier] = useState(null);
  const [errorMsg, setErrorMsg] = useState('');
  const [lastReceipt, setLastReceipt] = useState(null);
  const autoTriggeredRef = useRef(false);

  const loadBilling = useCallback(async () => {
    try {
      const [s, h] = await Promise.all([
        api.get('/billing/status'),
        api.get('/billing/history'),
      ]);
      setStatus(s);
      setHistory(h?.items || []);
    } catch (e) {
      setErrorMsg(e.message || 'Could not load billing status');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBilling();
  }, [loadBilling]);

  const startCheckout = useCallback(
    async (planTier) => {
      if (busyTier) return;
      setErrorMsg('');
      setBusyTier(planTier);
      try {
        await loadCheckoutScript();
        const order = await api.post('/billing/create-order', { plan_tier: planTier });

        if (!window.Razorpay) {
          throw new Error('Checkout modal failed to initialize. Disable ad-blockers and retry.');
        }

        const rzp = new window.Razorpay({
          key: order.key_id,
          amount: order.amount,
          currency: order.currency || 'USD',
          name: 'sellGym',
          description: `${order.plan_name} — sellGym Subscription`,
          order_id: order.order_id,
          prefill: {
            name: order.user_name || '',
            email: order.user_email || '',
          },
          theme: {
            color: '#062056',
          },
          modal: {
            ondismiss: () => {
              setBusyTier(null);
            },
          },
          handler: async (resp) => {
            try {
              const verified = await api.post('/billing/verify', {
                razorpay_order_id: resp.razorpay_order_id,
                razorpay_payment_id: resp.razorpay_payment_id,
                razorpay_signature: resp.razorpay_signature,
              });
              setLastReceipt(verified);
              notify({
                type: 'success',
                message:
                  verified.resumed_campaigns > 0
                    ? `Plan activated! ${verified.resumed_campaigns} paused campaign(s) resumed automatically.`
                    : 'Plan activated! Your receipt has been emailed.',
              });
              await checkSetup();
              await loadBilling();
            } catch (err) {
              setErrorMsg(err.message || 'Payment verification failed. Contact shaileshvpatel18@gmail.com.');
            } finally {
              setBusyTier(null);
            }
          },
        });

        rzp.on('payment.failed', (failure) => {
          setBusyTier(null);
          const msg = failure?.error?.description || 'Payment was declined or cancelled.';
          setErrorMsg(msg);
        });

        rzp.open();
      } catch (e) {
        setBusyTier(null);
        setErrorMsg(e.message || 'Unable to start checkout.');
      }
    },
    [busyTier, checkSetup, loadBilling, notify],
  );

  useEffect(() => {
    const rawPreselect = (searchParams.get('plan') || '').trim().toLowerCase();
    const preselect = rawPreselect === 'mega_3yr' ? 'yearly' : rawPreselect;
    if (!loading && status && !autoTriggeredRef.current && ['monthly', 'yearly'].includes(preselect)) {
      autoTriggeredRef.current = true;
      // Clear query param so page refresh doesn't re-open modal repeatedly
      setSearchParams({}, { replace: true });
      if (status.razorpay_configured) {
        startCheckout(preselect);
      }
    } else if (!loading && rawPreselect && !['monthly', 'yearly'].includes(preselect)) {
      setSearchParams({}, { replace: true });
    }
  }, [loading, status, searchParams, setSearchParams, startCheckout]);

  const quotaPercent = status
    ? Math.min(100, Math.round(((status.used_inboxes || 0) / Math.max(1, status.max_inboxes || 1)) * 100))
    : 0;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-8 max-w-6xl mx-auto w-full space-y-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-[#062056]">Plan &amp; Billing</h1>
          <p className="text-sm text-slate-600 mt-1">
            Manage your sellGym workspace subscription, inbox quota, and verified USD receipts.
          </p>
        </div>
        <a
          href="mailto:shaileshvpatel18@gmail.com?subject=sellGym%20Billing%20Support"
          className="text-xs font-medium text-slate-600 hover:text-[#062056] border border-slate-200 rounded-lg px-3 py-2 bg-white shadow-sm no-underline hover:no-underline"
        >
          Billing Support: shaileshvpatel18@gmail.com
        </a>
      </div>

      {errorMsg && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800 flex items-start gap-3">
          <RiErrorWarningLine className="text-lg text-red-600 shrink-0 mt-0.5" />
          <div>{errorMsg}</div>
        </div>
      )}

      {lastReceipt && (
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-5 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-start gap-3">
              <div className="h-10 w-10 rounded-xl bg-emerald-600 text-white flex items-center justify-center shrink-0">
                <RiShieldCheckLine className="text-xl" />
              </div>
              <div>
                <p className="text-sm font-bold text-emerald-950">
                  Payment Verified — Receipt #{lastReceipt.receipt_number}
                </p>
                <p className="text-xs text-emerald-800 mt-0.5">
                  {lastReceipt.plan_name || 'Pro Plan'} ({lastReceipt.amount_display || ''}) is now active. Your branded PDF receipt and QR code are ready.
                </p>
                {lastReceipt.transaction_ref && (
                  <p className="text-[11px] font-mono text-emerald-900/80 mt-1">
                    Ref: {lastReceipt.transaction_ref} · Paid {formatDateUtc(lastReceipt.payment_date)}
                  </p>
                )}
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {lastReceipt.verification_token && (
                <Link
                  to={`/verify/receipt/${lastReceipt.verification_token}`}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-white border border-emerald-300 px-3 py-1.5 text-xs font-semibold text-emerald-900 hover:bg-emerald-100 no-underline hover:no-underline"
                >
                  <RiQrCodeLine />
                  <span>Verify QR Receipt</span>
                </Link>
              )}
              {lastReceipt.pdf_url && (
                <a
                  href={lastReceipt.pdf_url}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-800 no-underline hover:no-underline"
                >
                  <RiFilePdfLine />
                  <span>Download PDF</span>
                </a>
              )}
            </div>
          </div>
          {lastReceipt.qr_data_uri && (
            <div className="flex items-center justify-between gap-4 rounded-xl bg-white/90 border border-emerald-200 px-4 py-3">
              <div className="text-xs text-emerald-950">
                Scan this QR code anytime to verify receipt <span className="font-mono font-bold">{lastReceipt.receipt_number}</span> on{' '}
                <span className="font-semibold">app.sellgym.in</span>.
              </div>
              <img
                src={lastReceipt.qr_data_uri}
                alt={`QR ${lastReceipt.receipt_number}`}
                className="h-16 w-16 rounded-lg border border-emerald-200 shrink-0 bg-white"
              />
            </div>
          )}
        </div>
      )}

      {/* Current Plan Summary */}
      {status && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Current Plan</span>
              <span
                className={`px-2.5 py-0.5 rounded-full text-xs font-bold ${
                  status.is_super_admin || status.plan_tier === 'admin_unlimited'
                    ? 'bg-[#062056] text-[#84F500]'
                    : status.is_expired
                      ? 'bg-red-100 text-red-700'
                      : status.plan_tier === 'trial'
                        ? 'bg-lime-100 text-[#062056]'
                        : 'bg-[#062056] text-[#84F500]'
                }`}
              >
                {status.is_super_admin || status.plan_tier === 'admin_unlimited'
                  ? 'Admin — Unlimited Access'
                  : status.plan_name}
              </span>
            </div>
            <div className="mt-3 text-xl font-bold text-[#062056]">
              {status.is_super_admin || status.plan_tier === 'admin_unlimited'
                ? 'Unlimited Inboxes & Campaigns'
                : status.is_expired
                  ? 'Expired — Upgrade Required'
                  : `${status.days_remaining} ${status.days_remaining === 1 ? 'day' : 'days'} remaining`}
            </div>
            <p className="text-xs text-slate-500 mt-1 flex items-center gap-1">
              <RiTimeLine />
              <span>
                {status.is_super_admin || status.plan_tier === 'admin_unlimited'
                  ? 'Super-Admin founder entitlement · Never expires'
                  : status.plan_tier === 'trial' && !status.is_expired
                    ? `1-Month Free Trial (1 inbox, $0) · Ends ${formatDateUtc(status.plan_expires_at)}`
                    : `${status.is_expired ? 'Expired on ' : 'Valid until '}${formatDateUtc(status.plan_expires_at)}`}
              </span>
            </p>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Connected Inboxes</span>
              <RiMailLine className="text-lg text-[#062056]" />
            </div>
            <div className="mt-3 flex items-baseline gap-2">
              <span className="text-2xl font-bold text-[#062056]">{status.used_inboxes}</span>
              <span className="text-sm text-slate-500">
                / {status.is_super_admin || status.plan_tier === 'admin_unlimited' ? 'Unlimited' : `${status.max_inboxes} max`}
              </span>
            </div>
            <div className="mt-2.5 h-2 w-full rounded-full bg-slate-100 overflow-hidden">
              <div
                className={`h-full rounded-full transition-all ${
                  !status.is_super_admin && status.used_inboxes >= status.max_inboxes ? 'bg-amber-500' : 'bg-[#68C800]'
                }`}
                style={{ width: status.is_super_admin ? '100%' : `${quotaPercent}%` }}
              />
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-gradient-to-br from-[#062056] to-[#0B2F70] text-white p-5 shadow-sm flex flex-col justify-between">
            <div>
              <span className="text-xs font-semibold uppercase tracking-wider text-[#84F500]">
                {status.is_super_admin || user?.is_super_admin ? 'Founder Admin Controls' : 'Autopilot Rules'}
              </span>
              <p className="text-xs text-slate-200 mt-2 leading-relaxed">
                {status.is_super_admin || user?.is_super_admin
                  ? 'Full unrestricted system visibility enabled. Billing pauses, trial countdowns, and inbox caps are bypassed for your account.'
                  : 'Unibox, analytics, and lead history never lock. Renewing extends from your current expiry date and auto-resumes paused campaigns.'}
              </p>
            </div>
            {status.is_super_admin || user?.is_super_admin ? (
              <Link
                to="/admin/billing"
                className="mt-3 inline-flex items-center justify-center rounded-lg bg-[#84F500] px-3 py-1.5 text-xs font-bold text-[#062056] hover:bg-[#75da00] no-underline hover:no-underline"
              >
                Open Admin Panel →
              </Link>
            ) : (
              <div className="text-[11px] text-slate-300 mt-3">
                All plans billed cleanly in USD.
              </div>
            )}
          </div>
        </div>
      )}

      {/* Paid Upgrade Cards (hidden for Super-Admin) */}
      {!(status?.is_super_admin || user?.is_super_admin || status?.plan_tier === 'admin_unlimited') && (
      <div>
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-bold text-[#062056]">Upgrade or Renew in USD</h2>
          {status && !status.razorpay_configured && (
            <span className="text-xs font-medium text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-1">
              Checkout keys not configured in environment yet
            </span>
          )}
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 max-w-4xl">
          {PLAN_CARDS.map((card) => {
            const isHighlighted = card.tier === 'yearly';
            const isBusy = busyTier === card.tier;
            return (
              <div
                key={card.tier}
                className={`relative rounded-2xl p-6 flex flex-col justify-between transition-all ${
                  isHighlighted
                    ? 'border-2 border-[#062056] bg-white shadow-lg'
                    : 'border border-slate-200 bg-white shadow-sm hover:shadow-md'
                }`}
              >
                {card.badge && (
                  <span
                    className={`absolute -top-3 right-5 px-3 py-0.5 rounded-full text-[11px] font-bold shadow-sm flex items-center gap-1 ${
                      card.tier === 'yearly'
                        ? 'bg-[#84F500] text-[#062056]'
                        : 'bg-[#062056] text-white'
                    }`}
                  >
                    <RiSparklingLine />
                    {card.badge}
                  </span>
                )}
                <div>
                  <h3 className="text-base font-bold text-[#062056]">{card.title}</h3>
                  <div className="mt-3 flex items-baseline gap-1.5">
                    <span className="text-3xl font-extrabold text-[#062056]">{card.price}</span>
                    <span className="text-xs font-medium text-slate-500">USD {card.cadence}</span>
                  </div>
                  <p className="text-xs text-slate-500 mt-1.5">{card.subtitle}</p>
                  <ul className="mt-5 space-y-2.5 text-xs text-slate-700">
                    {card.features.map((feat) => (
                      <li key={feat} className="flex items-start gap-2">
                        <RiCheckLine className="text-[#68C800] text-base shrink-0 mt-0.5" />
                        <span>{feat}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <button
                  type="button"
                  disabled={!!busyTier || (status && !status.razorpay_configured)}
                  onClick={() => startCheckout(card.tier)}
                  className={`mt-6 w-full py-2.5 px-4 rounded-xl text-xs font-bold transition-all shadow-sm disabled:opacity-50 ${
                    isHighlighted
                      ? 'bg-[#062056] text-white hover:bg-[#0B2F70]'
                      : 'bg-slate-900 text-white hover:bg-slate-800'
                  }`}
                >
                  {isBusy ? 'Opening Secure Checkout…' : card.cta}
                </button>
              </div>
            );
          })}
        </div>
      </div>
      )}

      {/* Billing & Receipt History */}
      <div className="rounded-2xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-200 flex items-center justify-between">
          <h2 className="text-base font-bold text-[#062056]">Payment &amp; Receipt History</h2>
          <span className="text-xs text-slate-500">{history.length} transaction(s)</span>
        </div>
        {history.length === 0 ? (
          <div className="px-6 py-10 text-center text-sm text-slate-500">
            No payments recorded yet. You start with a 30-day free trial for 1 inbox.
          </div>
        ) : (
          <>
            {/* Mobile card layout */}
            <div className="divide-y divide-slate-100 md:hidden">
              {history.map((item) => (
                <div key={item.id} className="p-4 space-y-2.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-bold text-[#062056]">{item.receipt_number || 'Pending'}</span>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-semibold uppercase ${
                        item.status === 'captured'
                          ? 'bg-emerald-100 text-emerald-700'
                          : item.status === 'refunded'
                            ? 'bg-amber-100 text-amber-800'
                            : item.status === 'failed'
                              ? 'bg-red-100 text-red-700'
                              : 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      {item.status}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-slate-700">
                    <span className="font-semibold">{item.plan_name}</span>
                    <span className="font-bold text-[#062056]">{item.amount_display}</span>
                  </div>
                  <div className="text-[11px] text-slate-500">
                    {item.billing_period_start
                      ? `${formatDateUtc(item.billing_period_start)} – ${formatDateUtc(item.billing_period_end)}`
                      : formatDateUtc(item.created_at)}
                  </div>
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    {(item.verify_url || item.verification_token) && (
                      <Link
                        to={item.verify_url || `/verify/receipt/${item.verification_token}`}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-[11px] font-semibold text-[#062056] hover:bg-slate-100 no-underline hover:no-underline"
                      >
                        <RiQrCodeLine />
                        Verify QR
                      </Link>
                    )}
                    {item.pdf_url && (
                      <a
                        href={item.pdf_url}
                        className="inline-flex items-center gap-1 rounded-md bg-[#062056] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#0B2F70] no-underline hover:no-underline"
                      >
                        <RiFilePdfLine />
                        Download PDF
                      </a>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {/* Desktop table layout */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-600 uppercase tracking-wider">
                  <tr>
                    <th className="px-6 py-3 font-semibold">Receipt #</th>
                    <th className="px-6 py-3 font-semibold">Plan</th>
                    <th className="px-6 py-3 font-semibold">Amount</th>
                    <th className="px-6 py-3 font-semibold">Payment Ref</th>
                    <th className="px-6 py-3 font-semibold">Billing Period</th>
                    <th className="px-6 py-3 font-semibold">Status</th>
                    <th className="px-6 py-3 font-semibold text-right">Receipts</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {history.map((item) => (
                    <tr key={item.id} className="hover:bg-slate-50/70">
                      <td className="px-6 py-3.5 font-mono font-semibold text-[#062056]">
                        {item.receipt_number || 'Pending'}
                      </td>
                      <td className="px-6 py-3.5 font-medium text-slate-800">{item.plan_name}</td>
                      <td className="px-6 py-3.5 font-semibold text-slate-900">{item.amount_display}</td>
                      <td className="px-6 py-3.5 font-mono text-[11px] text-slate-500">
                        {item.razorpay_payment_id || item.razorpay_order_id}
                      </td>
                      <td className="px-6 py-3.5 text-slate-600">
                        {item.billing_period_start
                          ? `${formatDateUtc(item.billing_period_start)} – ${formatDateUtc(item.billing_period_end)}`
                          : formatDateUtc(item.created_at)}
                      </td>
                      <td className="px-6 py-3.5">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] font-semibold uppercase ${
                            item.status === 'captured'
                              ? 'bg-emerald-100 text-emerald-700'
                              : item.status === 'refunded'
                                ? 'bg-amber-100 text-amber-800'
                                : item.status === 'failed'
                                  ? 'bg-red-100 text-red-700'
                                  : 'bg-slate-100 text-slate-600'
                          }`}
                        >
                          {item.status}
                        </span>
                      </td>
                      <td className="px-6 py-3.5 text-right space-x-2 whitespace-nowrap">
                        {(item.verify_url || item.verification_token) && (
                          <Link
                            to={item.verify_url || `/verify/receipt/${item.verification_token}`}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-[11px] font-semibold text-[#062056] hover:bg-slate-100 no-underline hover:no-underline"
                          >
                            <RiQrCodeLine />
                            Verify
                          </Link>
                        )}
                        {item.pdf_url && (
                          <a
                            href={item.pdf_url}
                            className="inline-flex items-center gap-1 rounded-md bg-[#062056] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#0B2F70] no-underline hover:no-underline"
                          >
                            <RiFilePdfLine />
                            PDF
                          </a>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
