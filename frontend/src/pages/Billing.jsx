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
  RiSendPlaneLine,
  RiContactsLine,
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

const PLAN_TIERS = [
  {
    key: 'solo',
    title: 'Solo',
    subtitle: 'For founders, consultants, and solo outbound operators.',
    badge: null,
    tiers: {
      monthly: {
        tier: 'solo_monthly',
        price: '$20.99',
        cadence: '/ month',
        billingNote: 'Billed $20.99 USD every 30 days',
        cta: 'Subscribe Solo — $20.99/mo',
      },
      yearly: {
        tier: 'solo_yearly',
        price: '$209',
        cadence: '/ year',
        equiv: '$17.42/mo equivalent · Save $42.88/yr',
        billingNote: 'Billed $209.00 USD once per year (2 months free)',
        cta: 'Activate Solo Yearly — $209/yr',
      },
    },
    features: [
      'Up to 5 connected Gmail, Microsoft, SMTP, or HTTP API inboxes',
      '7,500 outbound emails / month',
      '2,500 active contacts across campaigns',
      'Unlimited multi-step sequences & human send jitter',
      'Unified Unibox reply detection & auto-stop on reply',
      'Cryptographic QR & PDF USD billing receipts',
    ],
  },
  {
    key: 'agency',
    title: 'Agency',
    subtitle: 'Built for growing lead-gen agencies and multi-inbox teams.',
    badge: 'Best Value · 10 Inboxes',
    tiers: {
      monthly: {
        tier: 'agency_monthly',
        price: '$49',
        cadence: '/ month',
        billingNote: 'Billed $49.00 USD every 30 days',
        cta: 'Subscribe Agency — $49/mo',
      },
      yearly: {
        tier: 'agency_yearly',
        price: '$490',
        cadence: '/ year',
        equiv: '$40.83/mo equivalent · Save $98/yr',
        billingNote: 'Billed $490.00 USD once per year (2 months free)',
        cta: 'Activate Agency Yearly — $490/yr',
      },
    },
    features: [
      'Up to 10 connected Gmail, Microsoft, SMTP, or HTTP API inboxes',
      '25,000 outbound emails / month',
      '10,000 active contacts across campaigns',
      'Unlimited multi-step sequences & round-robin inbox rotation',
      'Unified Unibox reply detection & auto-stop on reply',
      'Cryptographic QR & PDF USD billing receipts',
    ],
  },
];

const SUPPORTED_CHECKOUT_TIERS = new Set([
  'solo_monthly',
  'solo_yearly',
  'agency_monthly',
  'agency_yearly',
]);

function normalizeRequestedTier(raw) {
  const key = (raw || '').trim().toLowerCase();
  if (key === 'monthly') return 'solo_monthly';
  if (key === 'yearly' || key === 'mega_3yr') return 'solo_yearly';
  return SUPPORTED_CHECKOUT_TIERS.has(key) ? key : '';
}

function usagePct(used, limit) {
  if (!limit || limit <= 0) return 0;
  return Math.min(100, Math.round((Number(used || 0) / Number(limit)) * 100));
}

export default function Billing() {
  const [searchParams, setSearchParams] = useSearchParams();
  const { user, checkSetup } = useAuth();
  const notify = useNotify();

  const [status, setStatus] = useState(null);
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);
  const [billingCycle, setBillingCycle] = useState('monthly');
  const [busyTier, setBusyTier] = useState(null);
  const [busyPaypalTier, setBusyPaypalTier] = useState(null);
  const [cancellingSub, setCancellingSub] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [lastReceipt, setLastReceipt] = useState(null);
  const autoTriggeredRef = useRef(false);
  const paypalHandledRef = useRef(false);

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

  // Handle PayPal approval return / cancel callbacks (Orders v2 & Subscriptions) via server verification only
  useEffect(() => {
    const ppState = searchParams.get('paypal');
    const ppOrderId = searchParams.get('token');
    const ppSubState = searchParams.get('paypal_sub');
    const ppSubId = searchParams.get('subscription_id');
    if ((!ppState || !ppOrderId) && (!ppSubState || !ppSubId)) return;
    if (paypalHandledRef.current) return;
    paypalHandledRef.current = true;

    const cleanParams = () => {
      const next = new URLSearchParams(searchParams);
      next.delete('paypal');
      next.delete('paypal_sub');
      next.delete('token');
      next.delete('subscription_id');
      next.delete('ba_token');
      next.delete('PayerID');
      next.delete('tier');
      setSearchParams(next, { replace: true });
    };

    if (ppSubState === 'cancel') {
      notify({ type: 'info', message: 'PayPal subscription checkout was cancelled. No charge was made.' });
      cleanParams();
      return;
    }

    if (ppSubState === 'return' && ppSubId) {
      setBusyPaypalTier('capturing');
      api
        .post('/billing/paypal/verify-subscription', { subscription_id: ppSubId })
        .then(async (verified) => {
          setLastReceipt(verified);
          notify({ type: 'success', message: 'PayPal recurring subscription active! Receipt emailed.' });
          await checkSetup();
          await loadBilling();
        })
        .catch((err) => {
          setErrorMsg(err.message || 'PayPal subscription could not be verified. Contact sellgym.support@gmail.com.');
        })
        .finally(() => {
          setBusyPaypalTier(null);
          cleanParams();
        });
      return;
    }

    if (ppState === 'cancel') {
      api.post('/billing/paypal/cancel-order', { paypal_order_id: ppOrderId }).catch(() => {});
      notify({ type: 'info', message: 'PayPal checkout was cancelled. No charge was made.' });
      cleanParams();
      return;
    }

    if (ppState === 'return') {
      setBusyPaypalTier('capturing');
      api
        .post('/billing/paypal/capture-order', { paypal_order_id: ppOrderId })
        .then(async (verified) => {
          setLastReceipt(verified);
          notify({
            type: 'success',
            message:
              verified.resumed_campaigns > 0
                ? `PayPal payment verified! ${verified.resumed_campaigns} paused campaign(s) resumed.`
                : 'PayPal payment verified! Your PDF receipt has been emailed.',
          });
          await checkSetup();
          await loadBilling();
        })
        .catch((err) => {
          setErrorMsg(err.message || 'PayPal payment could not be verified. Contact sellgym.support@gmail.com.');
        })
        .finally(() => {
          setBusyPaypalTier(null);
          cleanParams();
        });
    }
  }, [searchParams, setSearchParams, notify, checkSetup, loadBilling]);

  const startPaypalCheckout = useCallback(
    async (planTier) => {
      if (busyPaypalTier || busyTier) return;
      setErrorMsg('');
      setBusyPaypalTier(planTier);
      try {
        const useSub = Boolean(status?.paypal?.subscriptions_enabled);
        const endpoint = useSub ? '/billing/paypal/create-subscription' : '/billing/paypal/create-order';
        const res = await api.post(endpoint, { plan_tier: planTier });
        if (!res?.approve_url) {
          throw new Error('PayPal checkout URL was not returned.');
        }
        window.location.assign(res.approve_url);
      } catch (err) {
        setErrorMsg(err.message || 'Could not start PayPal checkout.');
        setBusyPaypalTier(null);
      }
    },
    [busyPaypalTier, busyTier, status],
  );

  const startCheckout = useCallback(
    async (planTier) => {
      if (busyTier) return;
      setErrorMsg('');
      setBusyTier(planTier);
      try {
        await loadCheckoutScript();
        const planMeta = (status?.plans || []).find((p) => p.tier === planTier);
        const useSubscription = Boolean(planMeta?.subscription_enabled);

        if (!window.Razorpay) {
          throw new Error('Checkout modal failed to initialize. Disable ad-blockers and retry.');
        }

        const rzpConfig = {
          key: '',
          name: 'sellGym',
          theme: { color: '#062056' },
          modal: {
            ondismiss: () => {
              setBusyTier(null);
            },
          },
        };

        if (useSubscription) {
          const sub = await api.post('/billing/create-subscription', { plan_tier: planTier });
          rzpConfig.key = sub.key_id;
          rzpConfig.subscription_id = sub.subscription_id;
          rzpConfig.description = `${sub.plan_name} — Recurring sellGym Subscription`;
          rzpConfig.prefill = { name: sub.user_name || '', email: sub.user_email || '' };
          rzpConfig.handler = async (resp) => {
            try {
              const verified = await api.post('/billing/verify-subscription', {
                razorpay_subscription_id: resp.razorpay_subscription_id || sub.subscription_id,
                razorpay_payment_id: resp.razorpay_payment_id,
                razorpay_signature: resp.razorpay_signature,
                plan_tier: planTier,
              });
              setLastReceipt(verified);
              notify({
                type: 'success',
                message:
                  verified.resumed_campaigns > 0
                    ? `Subscription active! ${verified.resumed_campaigns} paused campaign(s) resumed automatically.`
                    : 'Subscription active! Your receipt has been emailed.',
              });
              await checkSetup();
              await loadBilling();
            } catch (err) {
              setErrorMsg(err.message || 'Subscription verification failed. Contact sellgym.support@gmail.com.');
            } finally {
              setBusyTier(null);
            }
          };
        } else {
          const order = await api.post('/billing/create-order', { plan_tier: planTier });
          rzpConfig.key = order.key_id;
          rzpConfig.amount = order.amount;
          rzpConfig.currency = order.currency || 'USD';
          rzpConfig.order_id = order.order_id;
          rzpConfig.description = `${order.plan_name} — sellGym Plan`;
          rzpConfig.prefill = { name: order.user_name || '', email: order.user_email || '' };
          rzpConfig.handler = async (resp) => {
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
              setErrorMsg(err.message || 'Payment verification failed. Contact sellgym.support@gmail.com.');
            } finally {
              setBusyTier(null);
            }
          };
        }

        const rzp = new window.Razorpay(rzpConfig);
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
    [busyTier, checkSetup, loadBilling, notify, status],
  );

  const handleCancelSubscription = async () => {
    if (cancellingSub) return;
    setCancellingSub(true);
    setErrorMsg('');
    try {
      await api.post('/billing/cancel-subscription', {});
      notify({
        type: 'success',
        message: 'Auto-renewal cancelled. Your access continues until the end of your paid period.',
      });
      await loadBilling();
    } catch (e) {
      setErrorMsg(e.message || 'Unable to cancel subscription.');
    } finally {
      setCancellingSub(false);
    }
  };

  useEffect(() => {
    const rawPreselect = (searchParams.get('plan') || '').trim().toLowerCase();
    const preselect = normalizeRequestedTier(rawPreselect);
    if (!loading && status && !autoTriggeredRef.current && preselect) {
      autoTriggeredRef.current = true;
      setBillingCycle(preselect.endsWith('_monthly') ? 'monthly' : 'yearly');
      setSearchParams({}, { replace: true });
      if (status.razorpay_configured) {
        startCheckout(preselect);
      }
    } else if (!loading && rawPreselect && !preselect) {
      setSearchParams({}, { replace: true });
    }
  }, [loading, status, searchParams, setSearchParams, startCheckout]);

  const inboxPct = status ? usagePct(status.used_inboxes, status.max_inboxes) : 0;
  const sendPct = status ? usagePct(status.used_sends, status.max_emails_limit) : 0;
  const contactPct = status ? usagePct(status.used_contacts, status.max_contacts_limit) : 0;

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
          href="mailto:sellgym.support@gmail.com?subject=sellGym%20Billing%20Support"
          className="text-xs font-medium text-slate-600 hover:text-[#062056] border border-slate-200 rounded-lg px-3 py-2 bg-white shadow-sm no-underline hover:no-underline"
        >
          Billing Support: sellgym.support@gmail.com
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
                    ? `Free Trial (no card required) · Ends ${formatDateUtc(status.plan_expires_at)}`
                    : `${status.is_expired ? 'Expired on ' : 'Valid until '}${formatDateUtc(status.plan_expires_at)}`}
              </span>
            </p>
            {status.razorpay_subscription_id && (
              <div className="mt-2.5 flex items-center justify-between text-[11px] text-slate-600 pt-2 border-t border-slate-100">
                <span>Auto-renew: <strong className="uppercase">{status.subscription_status || 'active'}</strong></span>
                {status.subscription_status !== 'cancelled' && (
                  <button
                    type="button"
                    disabled={cancellingSub}
                    onClick={handleCancelSubscription}
                    className="text-red-600 hover:underline font-semibold"
                  >
                    {cancellingSub ? 'Cancelling…' : 'Cancel Renewal'}
                  </button>
                )}
              </div>
            )}
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-3">
            <div>
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wider text-slate-500">Inboxes</span>
                <span className="text-xs font-bold text-[#062056]">
                  {status.used_inboxes} / {status.is_super_admin ? '∞' : status.max_inboxes}
                </span>
              </div>
              <div className="mt-1.5 h-1.5 w-full rounded-full bg-slate-100 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${!status.is_super_admin && status.used_inboxes >= status.max_inboxes ? 'bg-amber-500' : 'bg-[#68C800]'}`}
                  style={{ width: status.is_super_admin ? '100%' : `${inboxPct}%` }}
                />
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1">
                  <RiSendPlaneLine /> Emails {status.plan_tier === 'trial' ? '(Trial)' : '/ Mo'}
                </span>
                <span className="text-xs font-bold text-[#062056]">
                  {(status.used_sends ?? 0).toLocaleString()} / {status.is_super_admin ? '∞' : (status.max_emails_limit ?? 0).toLocaleString()}
                </span>
              </div>
              <div className="mt-1.5 h-1.5 w-full rounded-full bg-slate-100 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${!status.is_super_admin && sendPct >= 90 ? 'bg-amber-500' : 'bg-[#062056]'}`}
                  style={{ width: status.is_super_admin ? '100%' : `${sendPct}%` }}
                />
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1">
                  <RiContactsLine /> Active Contacts
                </span>
                <span className="text-xs font-bold text-[#062056]">
                  {(status.used_contacts ?? 0).toLocaleString()} / {status.is_super_admin ? '∞' : (status.max_contacts_limit ?? 0).toLocaleString()}
                </span>
              </div>
              <div className="mt-1.5 h-1.5 w-full rounded-full bg-slate-100 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all ${!status.is_super_admin && contactPct >= 90 ? 'bg-amber-500' : 'bg-emerald-600'}`}
                  style={{ width: status.is_super_admin ? '100%' : `${contactPct}%` }}
                />
              </div>
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-gradient-to-br from-[#062056] to-[#0B2F70] text-white p-5 shadow-sm flex flex-col justify-between">
            <div>
              <span className="text-xs font-semibold uppercase tracking-wider text-[#84F500]">
                {status.is_super_admin || user?.is_super_admin ? 'Founder Admin Controls' : 'Autopilot Rules'}
              </span>
              <p className="text-xs text-slate-200 mt-2 leading-relaxed">
                {status.is_super_admin || user?.is_super_admin
                  ? 'Full unrestricted system visibility enabled. Billing pauses, trial countdowns, and quotas are bypassed for your account.'
                  : 'Unibox, analytics, and lead history never lock. Upgrading immediately increases your inbox, email, and contact limits and resumes paused campaigns.'}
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
              <div className="text-[11px] text-slate-300 mt-3 flex items-center gap-1.5">
                <RiMailLine />
                <span>All plans billed cleanly in USD.</span>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Paid Upgrade Cards (hidden for Super-Admin) */}
      {!(status?.is_super_admin || user?.is_super_admin || status?.plan_tier === 'admin_unlimited') && (
      <div>
        <div className="flex flex-wrap items-center justify-between gap-4 mb-5">
          <div>
            <h2 className="text-lg font-bold text-[#062056]">Choose Your Plan in USD</h2>
            <p className="text-xs text-slate-500 mt-0.5">Switch anytime. Yearly plans give you 2 months free.</p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {status && !status.razorpay_configured && !status.paypal?.checkout_enabled && (
              <span className="text-xs font-medium text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-1">
                {status.live_collection_blocked
                  ? 'Live payment collection paused pending payment provider eligibility approval'
                  : 'Checkout keys not configured in environment yet'}
              </span>
            )}
            {status?.paypal?.checkout_enabled && (
              <span className="text-[11px] font-medium text-[#003087] bg-[#0070BA]/5 border border-[#0070BA]/20 rounded-lg px-3 py-1">
                PayPal accepts international USD payments
                {status.paypal.subscriptions_enabled ? ' (auto-renewing)' : ' (one-time 30d / 365d pass)'}
              </span>
            )}
            <div className="inline-flex items-center rounded-xl border border-slate-200 bg-white p-1 shadow-sm">
              <button
                type="button"
                onClick={() => setBillingCycle('monthly')}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-colors ${
                  billingCycle === 'monthly'
                    ? 'bg-[#062056] text-white'
                    : 'text-slate-600 hover:text-[#062056]'
                }`}
              >
                Monthly
              </button>
              <button
                type="button"
                onClick={() => setBillingCycle('yearly')}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-colors flex items-center gap-1.5 ${
                  billingCycle === 'yearly'
                    ? 'bg-[#062056] text-white'
                    : 'text-slate-600 hover:text-[#062056]'
                }`}
              >
                <span>Yearly</span>
                <span className="rounded-full bg-[#84F500] px-2 py-0.5 text-[10px] font-extrabold text-[#062056]">
                  2 Months Free
                </span>
              </button>
            </div>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 max-w-4xl">
          {PLAN_TIERS.map((plan) => {
            const tierInfo = plan.tiers[billingCycle];
            const isHighlighted = plan.key === 'agency';
            const isCurrent = status?.plan_tier === tierInfo.tier && !status?.is_expired;
            const isBusy = busyTier === tierInfo.tier;
            return (
              <div
                key={plan.key}
                className={`relative rounded-2xl p-6 flex flex-col justify-between transition-all ${
                  isHighlighted
                    ? 'border-2 border-[#062056] bg-white shadow-lg'
                    : 'border border-slate-200 bg-white shadow-sm hover:shadow-md'
                }`}
              >
                {plan.badge && (
                  <span className="absolute -top-3 right-5 px-3 py-0.5 rounded-full text-[11px] font-bold shadow-sm flex items-center gap-1 bg-[#84F500] text-[#062056]">
                    <RiSparklingLine />
                    {plan.badge}
                  </span>
                )}
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-lg font-bold text-[#062056]">{plan.title}</h3>
                    {isCurrent && (
                      <span className="rounded-full bg-emerald-100 text-emerald-800 px-2.5 py-0.5 text-[11px] font-bold">
                        Current Plan
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-slate-500 mt-1">{plan.subtitle}</p>
                  <div className="mt-4 flex items-baseline gap-1.5">
                    <span className="text-3xl font-extrabold text-[#062056]">{tierInfo.price}</span>
                    <span className="text-xs font-medium text-slate-500">USD {tierInfo.cadence}</span>
                  </div>
                  {tierInfo.equiv ? (
                    <p className="text-xs font-semibold text-emerald-700 mt-1">{tierInfo.equiv}</p>
                  ) : (
                    <p className="text-xs text-slate-500 mt-1">{tierInfo.billingNote}</p>
                  )}
                  <ul className="mt-5 space-y-2.5 text-xs text-slate-700">
                    {plan.features.map((feat) => (
                      <li key={feat} className="flex items-start gap-2">
                        <RiCheckLine className="text-[#68C800] text-base shrink-0 mt-0.5" />
                        <span>{feat}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                {/* Show Razorpay only when configured on the backend; hide dead button when PayPal is the active provider */}
                {(!status || status.razorpay_configured || !status?.paypal?.checkout_enabled) && (
                  <button
                    type="button"
                    disabled={!!busyTier || (status && !status.razorpay_configured)}
                    onClick={() => startCheckout(tierInfo.tier)}
                    className={`mt-6 w-full py-2.5 px-4 rounded-xl text-xs font-bold transition-all shadow-sm disabled:opacity-50 ${
                      isHighlighted
                        ? 'bg-[#062056] text-white hover:bg-[#0B2F70]'
                        : 'bg-slate-900 text-white hover:bg-slate-800'
                    }`}
                  >
                    {isBusy
                      ? 'Opening Secure Checkout…'
                      : status?.paypal?.checkout_enabled
                        ? `${isCurrent ? `Renew ${plan.title}` : tierInfo.cta} (Razorpay)`
                        : isCurrent
                          ? `Renew ${plan.title}`
                          : tierInfo.cta}
                  </button>
                )}
                {status?.paypal?.checkout_enabled && (
                  <button
                    type="button"
                    disabled={Boolean(busyPaypalTier || busyTier)}
                    onClick={() => startPaypalCheckout(tierInfo.tier)}
                    className={`w-full py-2.5 px-4 rounded-xl font-bold text-xs transition-all disabled:opacity-60 ${
                      status?.razorpay_configured
                        ? 'mt-2 border border-[#0070BA]/30 bg-[#0070BA]/5 text-[#003087] hover:bg-[#0070BA]/10'
                        : 'mt-6 bg-[#0070BA] text-white hover:bg-[#005EA6] shadow-sm'
                    }`}
                  >
                    {busyPaypalTier === tierInfo.tier
                      ? 'Redirecting to PayPal…'
                      : status.paypal.subscriptions_enabled
                        ? `Subscribe with PayPal (USD) — ${tierInfo.price}`
                        : `Pay Once with PayPal (USD) — ${tierInfo.price}`}
                  </button>
                )}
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
            No payments recorded yet. You start with a 14-day free trial for 2 inboxes.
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
