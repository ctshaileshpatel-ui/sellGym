// Central feature toggles for Phase 2 / v2 rollout.
// Set VITE_ENABLE_EMAIL_STUDIO=true in build env to reveal Email Templates & Signature Studio.
export const ENABLE_EMAIL_STUDIO = import.meta.env.VITE_ENABLE_EMAIL_STUDIO === 'true';

// Set VITE_ENABLE_LEAD_FINDER=true in staging/preview builds to reveal the ICP Lead Finder.
export const ENABLE_LEAD_FINDER = import.meta.env.VITE_ENABLE_LEAD_FINDER === 'true';
