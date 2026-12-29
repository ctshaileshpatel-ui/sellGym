import { writeFileSync } from 'fs';
import { resolve } from 'path';
import { defineConfig } from 'vite';

const SITE_URL = 'https://www.sellgym.in';

const ROUTES = [
  { key: 'main', file: 'index.html', path: '/', changefreq: 'weekly', priority: '1.0' },
  { key: 'solutions', file: 'solutions/index.html', path: '/solutions', changefreq: 'weekly', priority: '0.95' },
  { key: 'about', file: 'about/index.html', path: '/about', changefreq: 'monthly', priority: '0.85' },
  { key: 'altInstantly', file: 'alternatives/instantly/index.html', path: '/alternatives/instantly', changefreq: 'weekly', priority: '0.9' },
  { key: 'altLemlist', file: 'alternatives/lemlist/index.html', path: '/alternatives/lemlist', changefreq: 'weekly', priority: '0.9' },
  { key: 'altSmartlead', file: 'alternatives/smartlead/index.html', path: '/alternatives/smartlead', changefreq: 'weekly', priority: '0.9' },
  { key: 'altMailshake', file: 'alternatives/mailshake/index.html', path: '/alternatives/mailshake', changefreq: 'weekly', priority: '0.9' },
  { key: 'featGmail', file: 'features/gmail-cold-email/index.html', path: '/features/gmail-cold-email', changefreq: 'weekly', priority: '0.9' },
  { key: 'featJitter', file: 'features/send-jitter/index.html', path: '/features/send-jitter', changefreq: 'weekly', priority: '0.9' },
  { key: 'featAutoStop', file: 'features/auto-stop-follow-ups/index.html', path: '/features/auto-stop-follow-ups', changefreq: 'weekly', priority: '0.9' },
  // Phase 2 (v2): { key: 'emailStudio', file: 'email-studio/index.html', path: '/email-studio', changefreq: 'weekly', priority: '0.95' },
  { key: 'ucAgencies', file: 'use-cases/b2b-agencies/index.html', path: '/use-cases/b2b-agencies', changefreq: 'weekly', priority: '0.85' },
  { key: 'ucFounders', file: 'use-cases/saas-founders/index.html', path: '/use-cases/saas-founders', changefreq: 'weekly', priority: '0.85' },
  { key: 'toolRoi', file: 'tools/cold-email-roi-calculator/index.html', path: '/tools/cold-email-roi-calculator', changefreq: 'weekly', priority: '0.85' },
  { key: 'toolSpam', file: 'tools/spam-word-checker/index.html', path: '/tools/spam-word-checker', changefreq: 'weekly', priority: '0.85' },
  { key: 'toolTemplates', file: 'tools/cold-email-templates/index.html', path: '/tools/cold-email-templates', changefreq: 'weekly', priority: '0.85' },
  { key: 'toolDns', file: 'tools/deliverability-checker/index.html', path: '/tools/deliverability-checker', changefreq: 'weekly', priority: '0.85' },
  { key: 'guide', file: 'guide/index.html', path: '/guide', changefreq: 'weekly', priority: '0.8' },
  { key: 'privacy', file: 'privacy/index.html', path: '/privacy', changefreq: 'monthly', priority: '0.6' },
  { key: 'terms', file: 'terms/index.html', path: '/terms', changefreq: 'monthly', priority: '0.6' },
  { key: 'refundPolicy', file: 'refund-policy/index.html', path: '/refund-policy', changefreq: 'monthly', priority: '0.6' },
  { key: 'acceptableUse', file: 'acceptable-use/index.html', path: '/acceptable-use', changefreq: 'monthly', priority: '0.5' },
  { key: 'dataDeletion', file: 'data-deletion/index.html', path: '/data-deletion', changefreq: 'monthly', priority: '0.5' },
  { key: 'security', file: 'security/index.html', path: '/security', changefreq: 'monthly', priority: '0.5' },
  { key: 'contact', file: 'contact/index.html', path: '/contact', changefreq: 'monthly', priority: '0.5' },
];

function buildSitemapXml() {
  const lastmod = new Date().toISOString().slice(0, 10);
  const urls = ROUTES.map(
    (r) => `  <url>
    <loc>${SITE_URL}${r.path}</loc>
    <lastmod>${lastmod}</lastmod>
    <changefreq>${r.changefreq}</changefreq>
    <priority>${r.priority}</priority>
  </url>`
  ).join('\n');

  return `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${urls}
</urlset>
`;
}

function dynamicSitemapPlugin() {
  return {
    name: 'sellgym-dynamic-sitemap',
    buildStart() {
      writeFileSync(resolve(__dirname, 'public/sitemap.xml'), buildSitemapXml(), 'utf8');
    },
    configureServer(server) {
      server.middlewares.use('/sitemap.xml', (_req, res) => {
        res.setHeader('Content-Type', 'application/xml; charset=utf-8');
        res.end(buildSitemapXml());
      });
    },
  };
}

const input = Object.fromEntries(ROUTES.map((r) => [r.key, resolve(__dirname, r.file)]));

export default defineConfig({
  plugins: [dynamicSitemapPlugin()],
  build: {
    rollupOptions: {
      input,
    },
  },
});
