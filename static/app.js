/* SantaDraw — shared behaviour: snow, tabs, copy buttons, toasts */
(function () {
  'use strict';

  /* ------------------------------------------------------------------ snow */
  const canvas = document.getElementById('snow');
  if (canvas && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    const ctx = canvas.getContext('2d');
    let flakes = [];
    let w = 0, h = 0;

    function resize() {
      w = canvas.width = window.innerWidth;
      h = canvas.height = window.innerHeight;
      const count = Math.min(90, Math.round(w / 16));
      flakes = Array.from({ length: count }, () => ({
        x: Math.random() * w,
        y: Math.random() * h,
        r: 0.7 + Math.random() * 1.9,
        vy: 0.25 + Math.random() * 0.75,
        drift: (Math.random() - 0.5) * 0.5,
        alpha: 0.18 + Math.random() * 0.5
      }));
    }

    function frame() {
      ctx.clearRect(0, 0, w, h);
      for (const f of flakes) {
        f.y += f.vy;
        f.x += f.drift;
        if (f.y > h + 4) { f.y = -4; f.x = Math.random() * w; }
        if (f.x < -4) f.x = w + 4;
        if (f.x > w + 4) f.x = -4;
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(255,255,255,' + f.alpha + ')';
        ctx.fill();
      }
      requestAnimationFrame(frame);
    }

    resize();
    window.addEventListener('resize', resize);
    requestAnimationFrame(frame);
  }

  /* ------------------------------------------------------------------ tabs */
  document.querySelectorAll('[data-tabs]').forEach(group => {
    const scope = group.parentElement;
    group.querySelectorAll('.tab').forEach(tab => {
      tab.addEventListener('click', () => {
        group.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
        tab.classList.add('active');
        scope.querySelectorAll('[data-tab-panel]').forEach(p => {
          p.classList.toggle('active', p.dataset.tabPanel === tab.dataset.tab);
        });
      });
    });
  });

  /* ------------------------------------------------------------ copy links */
  document.querySelectorAll('[data-copy]').forEach(btn => {
    btn.addEventListener('click', async () => {
      const input = document.getElementById(btn.dataset.copy);
      if (!input) return;
      try {
        await navigator.clipboard.writeText(input.value);
      } catch (e) {
        input.select();
        document.execCommand('copy');
      }
      const old = btn.textContent;
      btn.textContent = 'Đã copy ✓';
      setTimeout(() => { btn.textContent = old; }, 1400);
    });
  });

  /* ---------------------------------------------------------------- toasts */
  document.querySelectorAll('.toast').forEach(t => {
    setTimeout(() => {
      t.style.transition = 'opacity .4s, transform .4s';
      t.style.opacity = '0';
      t.style.transform = 'translateX(14px)';
      setTimeout(() => t.remove(), 420);
    }, 5200);
  });
})();
