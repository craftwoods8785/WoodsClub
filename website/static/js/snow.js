/* WoodsClub subtle snow effect. No dependencies, cookies, or network requests. */
(() => {
  'use strict';
  const reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reducedMotion || document.getElementById('wc-snow-layer')) return;

  const canvas = document.createElement('canvas');
  canvas.id = 'wc-snow-layer';
  canvas.setAttribute('aria-hidden', 'true');
  canvas.setAttribute('role', 'presentation');
  document.body.appendChild(canvas);

  const ctx = canvas.getContext('2d', { alpha: true });
  if (!ctx) { canvas.remove(); return; }

  let width = 0, height = 0, flakes = [], raf = 0, lastFrame = 0;
  const isSmall = window.matchMedia('(max-width: 600px)').matches;
  const count = Math.min(isSmall ? 38 : 72, Math.max(20, Math.floor(window.innerWidth / (isSmall ? 10 : 18))));
  const random = (min, max) => Math.random() * (max - min) + min;

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    canvas.style.width = width + 'px';
    canvas.style.height = height + 'px';
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    flakes = Array.from({ length: count }, () => ({
      x: random(0, width), y: random(-height, height), r: random(1, 2.6),
      speed: random(.35, 1.05), drift: random(-.28, .28), phase: random(0, Math.PI * 2),
      alpha: random(.35, .8)
    }));
  }

  function draw(time) {
    raf = 0;
    if (document.hidden) return;
    if (time - lastFrame < 30) { raf = requestAnimationFrame(draw); return; }
    lastFrame = time;
    ctx.clearRect(0, 0, width, height);
    for (const f of flakes) {
      f.y += f.speed;
      f.x += f.drift + Math.sin(time / 1300 + f.phase) * .25;
      if (f.y > height + 4) { f.y = -4; f.x = random(0, width); }
      if (f.x > width + 4) f.x = -4;
      else if (f.x < -4) f.x = width + 4;
      ctx.beginPath();
      ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(255,255,255,' + f.alpha + ')';
      ctx.fill();
    }
    raf = requestAnimationFrame(draw);
  }

  function start() { if (!document.hidden && !raf) raf = requestAnimationFrame(draw); }
  function stop() { if (raf) cancelAnimationFrame(raf); raf = 0; }
  window.addEventListener('resize', resize, { passive: true });
  document.addEventListener('visibilitychange', () => document.hidden ? stop() : start());
  resize();
  start();
})();
