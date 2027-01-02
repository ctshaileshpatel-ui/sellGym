import { Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { Suspense, useEffect } from 'react';
import Layout from './components/Layout';
import ErrorBoundary from './components/ErrorBoundary';
import PageSkeleton from './components/PageSkeleton';
import { lazyWithRetry } from './utils/lazyWithRetry';
import { api } from './api';
import { AuthProvider, useAuth } from './context/AuthContext';
import SplashScreen from './components/SplashScreen';
import { DarkModeProvider } from './context/DarkModeContext';
import { SystemHealthProvider } from './context/SystemHealthContext';
import { NotificationsProvider } from './context/NotificationsContext';
import { ENABLE_EMAIL_STUDIO } from './config/features';

// Route-level code splitting with retry protection keeps initial paint fast
// and recovers cleanly from stale deploy chunks without blank screens.
const Campaigns = lazyWithRetry(() => import('./pages/Campaigns'));
const AddCampaign = lazyWithRetry(() => import('./pages/AddCampaign'));
const CampaignDetail = lazyWithRetry(() => import('./pages/CampaignDetail'));
const Inboxes = lazyWithRetry(() => import('./pages/Inboxes'));
const Schedule = lazyWithRetry(() => import('./pages/Schedule'));
const Settings = lazyWithRetry(() => import('./pages/Settings'));
const Analytics = lazyWithRetry(() => import('./pages/Analytics'));
const Unibox = lazyWithRetry(() => import('./pages/Unibox'));
const DeliverabilityTips = lazyWithRetry(() => import('./pages/DeliverabilityTips'));
const EmailStudio = lazyWithRetry(() => import('./pages/EmailStudio'));
const SystemHealth = lazyWithRetry(() => import('./pages/SystemHealth'));
const Leads = lazyWithRetry(() => import('./pages/Leads'));
const LeadDetail = lazyWithRetry(() => import('./pages/LeadDetail'));
const ClientDates = lazyWithRetry(() => import('./pages/ClientDates'));
const Checklists = lazyWithRetry(() => import('./pages/Checklists'));
const TemplateLibrary = lazyWithRetry(() => import('./pages/TemplateLibrary'));
const Automations = lazyWithRetry(() => import('./pages/Automations'));
const TodayHub = lazyWithRetry(() => import('./pages/TodayHub'));
const EmailHealth = lazyWithRetry(() => import('./pages/EmailHealth'));
const Notifications = lazyWithRetry(() => import('./pages/Notifications'));
const Login = lazyWithRetry(() => import('./pages/Login'));
const ForgotPassword = lazyWithRetry(() => import('./pages/ForgotPassword'));
const ResetPassword = lazyWithRetry(() => import('./pages/ResetPassword'));
const Billing = lazyWithRetry(() => import('./pages/Billing'));
const AdminBilling = lazyWithRetry(() => import('./pages/AdminBilling'));
const AdminCustomers = lazyWithRetry(() => import('./pages/AdminCustomers'));
const AdminCustomerDetail = lazyWithRetry(() => import('./pages/AdminCustomerDetail'));
const AdminEmailMarketing = lazyWithRetry(() => import('./pages/AdminEmailMarketing'));
const AdminMarketingTemplates = lazyWithRetry(() => import('./pages/AdminMarketingTemplates'));
const VerifyReceipt = lazyWithRetry(() => import('./pages/VerifyReceipt'));
const DomainCheck = lazyWithRetry(() => import('./pages/DomainCheck'));
const SupportFeedback = lazyWithRetry(() => import('./pages/SupportFeedback'));
const Referrals = lazyWithRetry(() => import('./pages/Referrals'));
const SharedReport = lazyWithRetry(() => import('./pages/SharedReport'));

function ProtectedRoute({ children }) {
  const { user, loading } = useAuth();
  if (loading) {
    return <SplashScreen />;
  }
  if (!user) {
    return <Navigate to="/login" replace />;
  }
  return children;
}

function AdminRoute({ children }) {
  const { user, loading } = useAuth();
  if (loading) {
    return <SplashScreen />;
  }
  if (!user) {
    return <Navigate to="/login" replace />;
  }
  if (!user.is_super_admin && !user.is_admin) {
    return <Navigate to="/dashboard" replace />;
  }
  return children;
}

function AppRoutes() {
  const { user, loading } = useAuth();
  const location = useLocation();

  // Capture ?ref=<code> on arrival and auto-attribute once authenticated
  useEffect(() => {
    try {
      const params = new URLSearchParams(location.search);
      const refCode = (params.get('ref') || '').trim().toUpperCase();
      if (refCode && refCode.length >= 4 && refCode.length <= 32) {
        localStorage.setItem('sg_pending_ref', refCode);
      }
    } catch {}
  }, [location.search]);

  // Register this browser's IP as a known IP (auto-expires after 1 week)
  useEffect(() => {
    if (user) {
      api.post('/settings/known-ips/heartbeat', {}).catch(() => {});
      try {
        const pendingRef = localStorage.getItem('sg_pending_ref');
        if (pendingRef) {
          api
            .post('/referrals/claim', { code: pendingRef })
            .then(() => localStorage.removeItem('sg_pending_ref'))
            .catch(() => localStorage.removeItem('sg_pending_ref'));
        }
      } catch {}
    }
  }, [user]);

  if (loading) {
    return <SplashScreen />;
  }

  return (
    <Suspense fallback={<SplashScreen />}>
      <Routes>
        <Route path="/login" element={
          user ? <Navigate to="/" replace /> : <Login initialTab="signin" />
        } />
        <Route path="/signup" element={
          user ? <Navigate to="/billing" replace /> : <Login initialTab="signup" />
        } />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/verify/receipt/:token" element={<VerifyReceipt />} />
        <Route path="/verify-receipt/:token" element={<VerifyReceipt />} />
        <Route path="/domain-check" element={<DomainCheck />} />
        <Route path="/support" element={<SupportFeedback />} />
        <Route path="/report/:token" element={<SharedReport />} />
        <Route path="/*" element={
          <ProtectedRoute>
            <Layout>
              <ErrorBoundary scope="route" resetKey={location.pathname}>
                <Suspense fallback={<PageSkeleton />}>
                  <Routes>
                    <Route path="/" element={<TodayHub />} />
                    <Route path="/dashboard" element={<TodayHub />} />
                    <Route path="/campaigns" element={<Campaigns />} />
                    <Route path="/campaigns/add" element={<AddCampaign />} />
                    <Route path="/campaigns/:id" element={<CampaignDetail />} />
                    <Route path="/studio" element={ENABLE_EMAIL_STUDIO ? <EmailStudio /> : <Navigate to="/campaigns" replace />} />
                    <Route path="/studio/templates" element={ENABLE_EMAIL_STUDIO ? <EmailStudio /> : <Navigate to="/campaigns" replace />} />
                    <Route path="/studio/signatures" element={ENABLE_EMAIL_STUDIO ? <EmailStudio /> : <Navigate to="/campaigns" replace />} />
                    <Route path="/leads" element={<Leads />} />
                    <Route path="/leads/:id" element={<LeadDetail />} />
                    <Route path="/today" element={<TodayHub />} />
                    <Route path="/clients" element={<Navigate to="/leads" replace />} />
                    <Route path="/checklists" element={<Checklists />} />
                    <Route path="/templates" element={<TemplateLibrary />} />
                    <Route path="/automations" element={<Automations />} />
                    <Route path="/email-health" element={<EmailHealth />} />
                    <Route path="/inboxes" element={<Inboxes />} />
                    <Route path="/unibox" element={<Unibox />} />
                    <Route path="/schedule" element={<Schedule />} />
                    <Route path="/analytics" element={<Analytics />} />
                    <Route path="/settings" element={<Settings />} />
                    <Route path="/deliverability-tips" element={<DeliverabilityTips />} />
                    <Route path="/system-health" element={<AdminRoute><SystemHealth /></AdminRoute>} />
                    <Route path="/notifications" element={<Notifications />} />
                    <Route path="/referrals" element={<Referrals />} />
                    <Route path="/billing" element={<Billing />} />
                    <Route path="/admin/customers" element={<AdminRoute><AdminCustomers /></AdminRoute>} />
                    <Route path="/admin/customers/:id" element={<AdminRoute><AdminCustomerDetail /></AdminRoute>} />
                    <Route path="/admin/email-marketing" element={<AdminRoute><AdminEmailMarketing /></AdminRoute>} />
                    <Route path="/admin/marketing-templates" element={<AdminRoute><AdminMarketingTemplates /></AdminRoute>} />
                    <Route path="/admin/billing" element={<AdminRoute><AdminBilling /></AdminRoute>} />
                    <Route path="/admin/*" element={<Navigate to="/admin/billing" replace />} />
                    <Route path="*" element={<Navigate to="/dashboard" replace />} />
                  </Routes>
                </Suspense>
              </ErrorBoundary>
            </Layout>
          </ProtectedRoute>
        } />
      </Routes>
    </Suspense>
  );
}

export default function App() {
  return (
    <ErrorBoundary scope="app">
      <DarkModeProvider>
        <AuthProvider>
          <SystemHealthProvider>
            <NotificationsProvider>
              <AppRoutes />
            </NotificationsProvider>
          </SystemHealthProvider>
        </AuthProvider>
      </DarkModeProvider>
    </ErrorBoundary>
  );
}
