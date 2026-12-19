import { Routes, Route, Navigate } from 'react-router-dom';
import { lazy, Suspense, useEffect } from 'react';
import Layout from './components/Layout';
import { api } from './api';
import { AuthProvider, useAuth } from './context/AuthContext';
import SplashScreen from './components/SplashScreen';
import { DarkModeProvider } from './context/DarkModeContext';
import { SystemHealthProvider } from './context/SystemHealthContext';
import { NotificationsProvider } from './context/NotificationsContext';

// Route-level code splitting keeps the first paint to the shell plus the page
// in view; the heavier pages (CampaignDetail, Settings, Unibox) load on demand.
const Campaigns = lazy(() => import('./pages/Campaigns'));
const AddCampaign = lazy(() => import('./pages/AddCampaign'));
const CampaignDetail = lazy(() => import('./pages/CampaignDetail'));
const Inboxes = lazy(() => import('./pages/Inboxes'));
const Schedule = lazy(() => import('./pages/Schedule'));
const Settings = lazy(() => import('./pages/Settings'));
const Analytics = lazy(() => import('./pages/Analytics'));
const Unibox = lazy(() => import('./pages/Unibox'));
const DeliverabilityTips = lazy(() => import('./pages/DeliverabilityTips'));
const SystemHealth = lazy(() => import('./pages/SystemHealth'));
const Leads = lazy(() => import('./pages/Leads'));
const LeadDetail = lazy(() => import('./pages/LeadDetail'));
const Notifications = lazy(() => import('./pages/Notifications'));
const Login = lazy(() => import('./pages/Login'));
const ForgotPassword = lazy(() => import('./pages/ForgotPassword'));
const ResetPassword = lazy(() => import('./pages/ResetPassword'));
const Billing = lazy(() => import('./pages/Billing'));
const AdminBilling = lazy(() => import('./pages/AdminBilling'));
const AdminCustomers = lazy(() => import('./pages/AdminCustomers'));
const AdminCustomerDetail = lazy(() => import('./pages/AdminCustomerDetail'));
const AdminEmailMarketing = lazy(() => import('./pages/AdminEmailMarketing'));
const VerifyReceipt = lazy(() => import('./pages/VerifyReceipt'));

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

  // Register this browser's IP as a known IP (auto-expires after 1 week)
  useEffect(() => {
    if (user) {
      api.post('/settings/known-ips/heartbeat', {}).catch(() => {});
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
        <Route path="/*" element={
          <ProtectedRoute>
            <Layout>
              <Suspense fallback={<SplashScreen />}>
                <Routes>
                  <Route path="/" element={<Analytics />} />
                  <Route path="/dashboard" element={<Analytics />} />
                  <Route path="/campaigns" element={<Campaigns />} />
                  <Route path="/campaigns/add" element={<AddCampaign />} />
                  <Route path="/campaigns/:id" element={<CampaignDetail />} />
                  <Route path="/leads" element={<Leads />} />
                  <Route path="/leads/:id" element={<LeadDetail />} />
                  <Route path="/inboxes" element={<Inboxes />} />
                  <Route path="/unibox" element={<Unibox />} />
                  <Route path="/schedule" element={<Schedule />} />
                  <Route path="/analytics" element={<Analytics />} />
                  <Route path="/settings" element={<Settings />} />
                  <Route path="/deliverability-tips" element={<DeliverabilityTips />} />
                  <Route path="/system-health" element={<AdminRoute><SystemHealth /></AdminRoute>} />
                  <Route path="/notifications" element={<Notifications />} />
                  <Route path="/billing" element={<Billing />} />
                  <Route path="/admin/customers" element={<AdminRoute><AdminCustomers /></AdminRoute>} />
                  <Route path="/admin/customers/:id" element={<AdminRoute><AdminCustomerDetail /></AdminRoute>} />
                  <Route path="/admin/email-marketing" element={<AdminRoute><AdminEmailMarketing /></AdminRoute>} />
                  <Route path="/admin/billing" element={<AdminRoute><AdminBilling /></AdminRoute>} />
                  <Route path="/admin/*" element={<Navigate to="/admin/billing" replace />} />
                  <Route path="*" element={<Navigate to="/dashboard" replace />} />
                </Routes>
              </Suspense>
            </Layout>
          </ProtectedRoute>
        } />
      </Routes>
    </Suspense>
  );
}

export default function App() {
  return (
    <DarkModeProvider>
      <AuthProvider>
        <SystemHealthProvider>
          <NotificationsProvider>
            <AppRoutes />
          </NotificationsProvider>
        </SystemHealthProvider>
      </AuthProvider>
    </DarkModeProvider>
  );
}
