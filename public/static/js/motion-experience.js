(() => {
  const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const intro = document.getElementById('wc-intro');
  const closeIntro = () => {
    if (!intro || intro.classList.contains('is-leaving')) return;
    intro.classList.add('is-leaving');
    document.body.classList.remove('wc-intro-active');
    window.setTimeout(() => intro.remove(), 850);
    try { sessionStorage.setItem('wc-intro-seen', '1'); } catch (_) {}
  };
  let seen = false;
  try { seen = sessionStorage.getItem('wc-intro-seen') === '1'; } catch (_) {}
  if (intro) {
    const isHomePage = window.location.pathname === "/";
    if (!isHomePage || reduceMotion || seen) {
      intro.remove();
    } else {
      document.body.classList.add('wc-intro-active');
      const timer = window.setTimeout(closeIntro, 2100);
      const skip = document.getElementById('wc-intro-skip');
      if (skip) skip.addEventListener('click', () => { window.clearTimeout(timer); closeIntro(); });
      intro.addEventListener('click', event => {
        if (event.target === intro) { window.clearTimeout(timer); closeIntro(); }
      });
    }
  }

  const progress = document.getElementById('wc-scroll-progress');
  let ticking = false;
  const updateProgress = () => {
    if (!progress) return;
    const max = document.documentElement.scrollHeight - window.innerHeight;
    progress.style.width = (max > 0 ? Math.min(100, (window.scrollY / max) * 100) : 0) + '%';
    ticking = false;
  };
  window.addEventListener('scroll', () => {
    if (!ticking) { window.requestAnimationFrame(updateProgress); ticking = true; }
  }, { passive: true });
  updateProgress();

  const revealTargets = [
    '.wc-public-section-head', '.wc-public-system-card', '.wc-public-global',
    '.wc-public-final-card', '.wc-auth-main > *', '.wc-auth-main .card',
    '.wc-auth-main .panel', '.wc-auth-main .stat-card'
  ];
  const nodes = document.querySelectorAll(revealTargets.join(','));
  if (!reduceMotion && 'IntersectionObserver' in window) {
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          entry.target.classList.add('wc-visible');
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12, rootMargin: '0px 0px -35px 0px' });
    nodes.forEach((node, index) => {
      node.classList.add('wc-reveal');
      if (node.matches('.wc-public-system-card')) node.classList.add('wc-reveal-delay-' + (index % 4 + 1));
      observer.observe(node);
    });
  }

  const hero = document.querySelector('.wc-public-hero');
  if (hero && !reduceMotion && window.matchMedia('(pointer:fine)').matches) {
    let raf = 0;
    hero.addEventListener('pointermove', event => {
      if (raf) return;
      raf = window.requestAnimationFrame(() => {
        const rect = hero.getBoundingClientRect();
        const x = ((event.clientX - rect.left) / rect.width - .5) * 2;
        const y = ((event.clientY - rect.top) / rect.height - .5) * 2;
        hero.style.setProperty('--wc-pointer-x', x.toFixed(3));
        hero.style.setProperty('--wc-pointer-y', y.toFixed(3));
        raf = 0;
      });
    }, { passive: true });
  }
})();