import { useEffect, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import {
  RiShieldCheckLine,
  RiErrorWarningLine,
  RiFilePdfLine,
  RiRefund2Line,
} from 'react-icons/ri';
import BrandLogo from '../components/BrandLogo';

function formatDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

export default function VerifyReceipt() {
  const { token } = useParams();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    fetch(`/api/billing/verify-receipt/${encodeURIComponent(token || '')}`)
      .then((r) => (r.ok ? r.json() : { valid: false, verification_status: 'INVALID' }))
      .then((json) => {
        if (!cancelled) setData(json);
      })
      .catch(() => {
        if (!cancelled) setData({ valid: false, verification_status: 'INVALID' });
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const vStatus =
    data?.verification_status ||
    (data?.valid ? (data?.status === 'REFUNDED' ? 'REFUNDED' : 'VALID') : 'INVALID');
  const isRefunded = vStatus === 'REFUNDED' || data?.status === 'REFUNDED';
  const isValid = vStatus === 'VALID' && Boolean(data?.valid) && !isRefunded;
  const showReceiptCard = isValid || isRefunded;

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-white to-lime-50/40 flex flex-col items-center justify-center px-4 py-8 sm:py-12">
      <div className="max-w-lg w-full bg-white rounded-2xl border border-slate-200 shadow-xl p-5 sm:p-8 space-y-6">
        <div className="flex justify-center">
          <BrandLogo variant="full" />
        </div>

        {loading ? (
          <div className="py-10 text-center text-sm text-slate-500">
            Verifying cryptographic receipt token…
          </div>
        ) : showReceiptCard ? (
          <div className="space-y-5">
            {isRefunded ? (
              <div className="rounded-xl bg-amber-50 border border-amber-300 p-4 flex items-start gap-3">
                <div className="h-10 w-10 rounded-full bg-amber-600 text-white flex items-center justify-center shrink-0">
                  <RiRefund2Line className="text-2xl" />
                </div>
                <div>
                  <h1 className="text-base font-bold text-amber-950">
                    Refunded / Reversed Payment Receipt
                  </h1>
                  <p className="text-xs text-amber-900 mt-0.5 leading-relaxed">
                    This transaction has been refunded or reversed and is no longer an active paid sellGym subscription.
                  </p>
                </div>
              </div>
            ) : (
              <div className="rounded-xl bg-emerald-50 border border-emerald-200 p-4 flex items-center gap-3">
                <div className="h-10 w-10 rounded-full bg-emerald-600 text-white flex items-center justify-center shrink-0">
                  <RiShieldCheckLine className="text-2xl" />
                </div>
                <div>
                  <h1 className="text-base font-bold text-emerald-950">
                    Valid Payment Receipt
                  </h1>
                  <p className="text-xs text-emerald-800">
                    Verified directly against sellGym production payment records.
                  </p>
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs bg-slate-50 rounded-xl p-4 sm:p-5 border border-slate-200">
              <div>
                <div className="text-slate-500">Receipt ID</div>
                <div className="font-mono font-bold text-[#062056] text-sm mt-0.5">{data.receipt_number}</div>
              </div>
              <div>
                <div className="text-slate-500">Verification Status</div>
                <div className="mt-0.5">
                  <span
                    className={`inline-block px-2.5 py-0.5 rounded-full font-bold text-[11px] ${
                      isRefunded
                        ? 'bg-amber-100 text-amber-900 border border-amber-300'
                        : 'bg-emerald-100 text-emerald-800'
                    }`}
                  >
                    {isRefunded ? 'REFUNDED / REVERSED' : 'VALID · CAPTURED'}
                  </span>
                </div>
              </div>
              <div>
                <div className="text-slate-500">Account</div>
                <div className="font-semibold text-slate-900 mt-0.5">{data.masked_email}</div>
              </div>
              <div>
                <div className="text-slate-500">Amount &amp; Currency</div>
                <div className="font-bold text-[#062056] text-sm mt-0.5">{data.amount_display}</div>
              </div>
              <div>
                <div className="text-slate-500">Plan</div>
                <div className="font-semibold text-slate-900 mt-0.5">{data.plan_name}</div>
              </div>
              <div>
                <div className="text-slate-500">Payment Date</div>
                <div className="font-semibold text-slate-900 mt-0.5">
                  {formatDate(data.payment_date || data.issued_at)}
                </div>
              </div>
              <div>
                <div className="text-slate-500">Payment Provider</div>
                <div className="font-semibold text-slate-900 mt-0.5">{data.provider || 'Razorpay'}</div>
              </div>
              <div>
                <div className="text-slate-500">Billing Coverage</div>
                <div className="font-semibold text-slate-900 mt-0.5">
                  {formatDate(data.billing_period_start)} – {formatDate(data.billing_period_end)}
                </div>
              </div>
              {isRefunded && data.refunded_at && (
                <div className="sm:col-span-2">
                  <div className="text-slate-500">Refunded Date</div>
                  <div className="font-semibold text-amber-900 mt-0.5">{formatDate(data.refunded_at)}</div>
                </div>
              )}
              {data.transaction_ref && (
                <div className="sm:col-span-2">
                  <div className="text-slate-500">Payment Reference</div>
                  <div className="font-mono text-slate-700 mt-0.5 break-all">{data.transaction_ref}</div>
                </div>
              )}
            </div>

            {data.qr_data_uri && (
              <div className="flex items-center justify-between gap-4 border border-slate-200 rounded-xl p-4">
                <div className="text-xs text-slate-600">
                  Scan this QR code anytime to verify live receipt status on{' '}
                  <span className="font-semibold text-[#062056]">app.sellgym.in</span>.
                </div>
                <img
                  src={data.qr_data_uri}
                  alt={`QR Verification ${data.receipt_number}`}
                  className="w-20 h-20 rounded-lg border border-slate-200 shrink-0"
                />
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
              {data.pdf_url && (
                <a
                  href={data.pdf_url}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-[#062056] px-4 py-2.5 text-xs font-bold text-white hover:bg-[#0B2F70] no-underline hover:no-underline"
                >
                  <RiFilePdfLine className="text-base" />
                  <span>Download Official PDF</span>
                </a>
              )}
              <Link
                to="/billing"
                className="text-xs font-semibold text-slate-600 hover:text-[#062056] no-underline hover:underline"
              >
                Open sellGym Billing →
              </Link>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="rounded-xl bg-red-50 border border-red-200 p-5 flex items-start gap-3">
              <RiErrorWarningLine className="text-2xl text-red-600 shrink-0 mt-0.5" />
              <div>
                <h1 className="text-base font-bold text-red-900">
                  Invalid Receipt
                </h1>
                <p className="text-xs text-red-800 mt-1 leading-relaxed">
                  No verified payment receipt matches this verification token. The link may have been mistyped, revoked, or altered.
                </p>
              </div>
            </div>
            <div className="text-center text-xs text-slate-500">
              Need assistance? Email{' '}
              <a href="mailto:ct.shaileshpatel@gmail.com" className="font-semibold text-[#062056]">
                ct.shaileshpatel@gmail.com
              </a>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
