// Interactive SellGym Email Design Studio Marketing Showcase (Homepage + /email-studio)

const STUDIO_TEMPLATES = [
  {
    slug: 'pure-minimal',
    name: 'Pure Minimal',
    category: 'minimal_editorial',
    badge: 'Minimal & Open',
    animated: false,
    summary: 'Typography-led single-column composition with open whitespace, optional hairline rule, and understated rectangular CTA.',
  },
  {
    slug: 'brand-header',
    name: 'Brand Header',
    category: 'structured_modular',
    badge: 'Custom Header Band',
    animated: false,
    summary: 'Full-width customizable header background with flexible logo positioning over a structured, high-contrast content canvas.',
  },
  {
    slug: 'split-visual',
    name: 'Split Visual',
    category: 'visual_creative',
    badge: 'Asymmetric 2-Part Hero',
    animated: true,
    gif: '/marketing/email-studio/animated-previews/visual-split-editorial.gif',
    summary: 'Balanced split hero pairing editable copy beside customizable studio artwork or subtle motion GIF that stacks on mobile.',
  },
  {
    slug: 'image-banner',
    name: 'Image Banner',
    category: 'visual_creative',
    badge: 'Wide Visual Banner',
    animated: true,
    gif: '/marketing/email-studio/animated-previews/visual-image-banner.gif',
    summary: 'Edge-to-edge adjustable banner artwork without baked-in copy, paired with clean structured body blocks underneath.',
  },
  {
    slug: 'editorial',
    name: 'Editorial',
    category: 'minimal_editorial',
    badge: 'Publication Serif',
    animated: false,
    summary: 'Magazine-inspired broadsheet design with crisp serif hierarchy, thin horizontal rules, optional pull quote, and secondary art.',
  },
  {
    slug: 'modular-cards',
    name: 'Modular Cards',
    category: 'structured_modular',
    badge: 'Add / Reorder Modules',
    animated: false,
    summary: 'Flexible multi-card grid with independent content modules you can add, remove, reorder, and restyle in 1 or 2 columns.',
  },
  {
    slug: 'dual-column',
    name: 'Dual Column',
    category: 'structured_modular',
    badge: 'Balanced 2-Column',
    animated: false,
    summary: 'Symmetrical two-column showcase with independent visuals, headings, text, and CTAs that stack cleanly on mobile screens.',
  },
  {
    slug: 'color-blocks',
    name: 'Color Blocks',
    category: 'visual_creative',
    badge: 'Geometric Color Composition',
    animated: true,
    gif: '/marketing/email-studio/animated-previews/visual-color-blocks.gif',
    summary: 'Expressive geometric layout built from independently editable color tiles, optional animated mosaic, and contrast band.',
  },
  {
    slug: 'framed-message',
    name: 'Framed Message',
    category: 'minimal_editorial',
    badge: 'Stationery Border Frame',
    animated: false,
    summary: 'Structured correspondence card featuring a customizable outer canvas, hairline border frame, and centered or left letter layout.',
  },
  {
    slug: 'creative-illustration',
    name: 'Creative Illustration',
    category: 'visual_creative',
    badge: 'Original Studio Artwork',
    animated: true,
    gif: '/marketing/email-studio/animated-previews/visual-creative-illustration.gif',
    summary: 'Original layered studio artwork centerpiece with Frame-1 static fallback and completely separate editable HTML typography.',
  },
];

const STUDIO_SIGNATURES = [
  { key: 'classic_corporate', name: 'Classic Corporate', desc: 'Crisp divider line with role, company, and structured contact bar.' },
  { key: 'modern_minimal', name: 'Modern Minimal', desc: 'Lime-green vertical rule with clean metadata & optional company logo.' },
  { key: 'profile_photo', name: 'Profile Photo Card', desc: 'Circular portrait frame + right-side executive contact stack.' },
  { key: 'executive_business', name: 'Executive Business Card', desc: 'Dark navy identity header bar with dual-tone footer & social row.' },
  { key: 'modern_saas', name: 'Modern SaaS Card', desc: 'Soft slate card container built for product-led & founder outreach.' },
  { key: 'creative_personal_brand', name: 'Creative Personal Brand', desc: 'Bold square headshot with chunky accent stripe & portfolio link.' },
  { key: 'horizontal_professional', name: 'Horizontal 3-Column', desc: 'Wide corporate directory signature separating photo, bio & contact info.' },
  { key: 'compact_minimal', name: 'Compact Ultra-Minimal', desc: 'Zero-clutter 2-line signature ideal for rapid multi-step follow-ups.' },
  { key: 'corporate_logo_social', name: 'Corporate Logo + Social', desc: 'Company logo lockup anchored above prominent @2x PNG social badges.' },
  { key: 'premium_illustrated', name: 'Premium Illustrated Brand', desc: 'Layered accent bar card uniting portrait, CTA pill, and social strip.' },
];

export function initEmailStudioShowcase() {
  const tplGrid = document.getElementById('studio-tpl-grid');
  const sigGrid = document.getElementById('studio-sig-grid');
  if (!tplGrid && !sigGrid) return;

  const prefersReduced =
    typeof window !== 'undefined' &&
    window.matchMedia &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // Lightbox Modal for full inspection (Email Output / Desktop / Mobile / Inside Editor)
  let modal = document.getElementById('studio-lightbox-modal');
  if (!modal) {
    modal = document.createElement('div');
    modal.id = 'studio-lightbox-modal';
    modal.className = 'hidden fixed inset-0 z-50 bg-slate-950/75 backdrop-blur-sm flex items-center justify-center p-4';
    modal.innerHTML = `
      <div class="bg-white rounded-3xl max-w-5xl w-full max-h-[92vh] flex flex-col overflow-hidden shadow-2xl border border-slate-200">
        <div class="flex flex-wrap items-center justify-between gap-3 px-6 py-4 bg-[#062056] text-white">
          <div>
            <h3 id="slm-title" class="text-lg font-extrabold"></h3>
            <p id="slm-sub" class="text-xs text-slate-300"></p>
          </div>
          <div class="flex items-center gap-2">
            <div id="slm-tabs" class="inline-flex rounded-xl bg-white/10 p-1 text-xs font-semibold"></div>
            <button type="button" id="slm-close" aria-label="Close lightbox" class="px-3 py-1.5 rounded-xl bg-white/15 hover:bg-white/25 text-xs font-bold">✕</button>
          </div>
        </div>
        <div id="slm-stage" class="flex-1 overflow-auto bg-slate-100 p-4 sm:p-6 flex items-center justify-center">
          <img id="slm-img" alt="" class="max-w-full rounded-xl shadow-lg border border-slate-200 bg-white" />
        </div>
      </div>
    `;
    document.body.appendChild(modal);

    const close = () => modal.classList.add('hidden');
    modal.querySelector('#slm-close')?.addEventListener('click', close);
    modal.addEventListener('click', (e) => {
      if (e.target === modal) close();
    });
    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !modal.classList.contains('hidden')) close();
    });
  }

  function openLightbox({ title, subtitle, views }) {
    const titleEl = modal.querySelector('#slm-title');
    const subEl = modal.querySelector('#slm-sub');
    const tabsEl = modal.querySelector('#slm-tabs');
    const imgEl = modal.querySelector('#slm-img');
    if (titleEl) titleEl.textContent = title;
    if (subEl) subEl.textContent = subtitle;
    if (!tabsEl || !imgEl) return;

    tabsEl.innerHTML = '';
    const renderView = (v, btn) => {
      imgEl.src = v.src;
      imgEl.alt = `${title} — ${v.label}`;
      tabsEl.querySelectorAll('button').forEach((b) => {
        const active = b === btn;
        b.className = active
          ? 'px-3 py-1 rounded-lg bg-[#84F500] text-[#062056] font-bold'
          : 'px-3 py-1 rounded-lg text-white/85 hover:text-white';
      });
    };

    views.forEach((v, idx) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.textContent = v.label;
      btn.addEventListener('click', () => renderView(v, btn));
      tabsEl.appendChild(btn);
      if (idx === 0) renderView(v, btn);
    });

    modal.classList.remove('hidden');
  }

  // Render Templates Grid
  if (tplGrid) {
    let activeCat = 'all';
    const filterBtns = document.querySelectorAll('[data-studio-cat]');

    const renderTemplates = () => {
      const filtered = STUDIO_TEMPLATES.filter((t) => {
        if (activeCat === 'all') return true;
        if (activeCat === 'animated') return t.animated;
        return t.category === activeCat;
      });

      tplGrid.innerHTML = '';
      filtered.forEach((tpl) => {
        const useGif = tpl.animated && tpl.gif && !prefersReduced;
        const cardSrc = useGif
          ? tpl.gif
          : `/marketing/email-studio/templates/${tpl.slug}-email.webp`;

        const card = document.createElement('article');
        card.className =
          'glass-panel rounded-2xl overflow-hidden flex flex-col justify-between hover:-translate-y-1 transition-all duration-200';
        card.innerHTML = `
          <div class="relative aspect-[16/10] bg-slate-100 border-b border-slate-200 overflow-hidden group cursor-pointer">
            <img
              src="${cardSrc}"
              alt="${tpl.name} email template screenshot"
              loading="lazy"
              class="w-full h-full object-cover object-top group-hover:scale-[1.03] transition-transform duration-300"
            />
            <span class="absolute top-3 left-3 px-2.5 py-1 rounded-full text-[10px] font-extrabold uppercase tracking-wide ${
              tpl.animated
                ? 'bg-[#84F500] text-[#062056]'
                : 'bg-[#062056]/90 text-white'
            } shadow-sm">${tpl.badge}</span>
          </div>
          <div class="p-4 flex-1 flex flex-col justify-between gap-3">
            <div>
              <h3 class="text-base font-extrabold text-[#062056]">${tpl.name}</h3>
              <p class="text-xs text-slate-600 mt-1 leading-relaxed">${tpl.summary}</p>
            </div>
            <div class="flex items-center justify-between pt-2 border-t border-slate-100">
              <button type="button" class="text-xs font-extrabold text-[#0B2F70] hover:underline">
                Inspect Desktop, Mobile &amp; Editor →
              </button>
            </div>
          </div>
        `;

        const open = () => {
          const views = [
            { label: 'Complete Email', src: `/marketing/email-studio/templates/${tpl.slug}-email.webp` },
            { label: 'Desktop Studio', src: `/marketing/email-studio/templates/${tpl.slug}-desktop.webp` },
            { label: 'Mobile 390px', src: `/marketing/email-studio/templates/${tpl.slug}-mobile.webp` },
            { label: 'Inside Editor', src: `/marketing/email-studio/templates/${tpl.slug}-editor.webp` },
          ];
          if (tpl.animated && tpl.gif) {
            views.push({ label: 'Motion Graphic', src: tpl.gif });
          }
          openLightbox({ title: tpl.name, subtitle: tpl.summary, views });
        };

        card.querySelector('img')?.closest('div')?.addEventListener('click', open);
        card.querySelector('button')?.addEventListener('click', open);
        tplGrid.appendChild(card);
      });
    };

    filterBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        activeCat = btn.getAttribute('data-studio-cat') || 'all';
        filterBtns.forEach((b) => {
          const on = b === btn;
          b.className = on
            ? 'px-3.5 py-2 rounded-xl text-xs font-extrabold bg-[#062056] text-white shadow-sm'
            : 'px-3.5 py-2 rounded-xl text-xs font-bold bg-white text-slate-600 border border-slate-200 hover:bg-slate-100';
        });
        renderTemplates();
      });
    });

    renderTemplates();
  }

  // Render Signatures Grid (10 Unique Layouts)
  if (sigGrid) {
    sigGrid.innerHTML = '';
    STUDIO_SIGNATURES.forEach((sig) => {
      const card = document.createElement('article');
      card.className =
        'glass-panel rounded-2xl overflow-hidden flex flex-col justify-between hover:-translate-y-1 transition-all duration-200 cursor-pointer';
      card.innerHTML = `
        <div class="bg-white border-b border-slate-200 p-3 aspect-[16/9] flex items-center justify-center overflow-hidden">
          <img
            src="/marketing/email-studio/signatures/${sig.key}-preview.webp"
            alt="${sig.name} email signature design"
            loading="lazy"
            class="max-h-full max-w-full object-contain"
          />
        </div>
        <div class="p-3.5 flex flex-col justify-between flex-1">
          <div>
            <h3 class="text-sm font-extrabold text-[#062056]">${sig.name}</h3>
            <p class="text-[11px] text-slate-600 mt-0.5 leading-relaxed">${sig.desc}</p>
          </div>
          <span class="text-[11px] font-bold text-[#0B2F70] mt-2 inline-block">View Signature Builder →</span>
        </div>
      `;
      card.addEventListener('click', () => {
        openLightbox({
          title: `${sig.name} Signature`,
          subtitle: sig.desc,
          views: [
            { label: 'Signature Output', src: `/marketing/email-studio/signatures/${sig.key}-preview.webp` },
            { label: 'Signature Studio Editor', src: `/marketing/email-studio/signatures/${sig.key}-editor.webp` },
          ],
        });
      });
      sigGrid.appendChild(card);
    });
  }

  // Lightweight Interactive Studio Switcher (Template + Device Toggle)
  const previewImg = document.getElementById('studio-interactive-img');
  const tplSelect = document.getElementById('studio-demo-tpl');
  const devBtns = document.querySelectorAll('[data-studio-device]');
  if (previewImg && tplSelect) {
    let device = 'desktop';
    const syncInteractive = () => {
      const slug = tplSelect.value || 'premium-sales-pitch';
      if (device === 'mobile') {
        previewImg.src = `/marketing/email-studio/templates/${slug}-mobile.webp`;
        previewImg.className = 'mx-auto max-h-[460px] rounded-2xl shadow-xl border-4 border-slate-800 bg-white';
      } else if (device === 'editor') {
        previewImg.src = `/marketing/email-studio/templates/${slug}-editor.webp`;
        previewImg.className = 'w-full rounded-xl shadow-lg border border-slate-200 bg-white';
      } else {
        previewImg.src = `/marketing/email-studio/templates/${slug}-desktop.webp`;
        previewImg.className = 'w-full rounded-xl shadow-lg border border-slate-200 bg-white';
      }
    };
    tplSelect.addEventListener('change', syncInteractive);
    devBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        device = btn.getAttribute('data-studio-device') || 'desktop';
        devBtns.forEach((b) => {
          const on = b === btn;
          b.className = on
            ? 'px-3 py-1.5 rounded-lg text-xs font-extrabold bg-[#84F500] text-[#062056]'
            : 'px-3 py-1.5 rounded-lg text-xs font-bold text-white/80 hover:bg-white/10';
        });
        syncInteractive();
      });
    });
  }
}
