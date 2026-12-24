/* SantaDraw — cozy snow, twinkling stars, confetti burst, gift reveal, tabs, copy, toasts */
(function () {
  'use strict';

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* -------------------------------------------- cozy snow + golden sparkles */
  const canvas = document.getElementById('snow');
  if (canvas && !reducedMotion) {
    const ctx = canvas.getContext('2d');
    let flakes = [];
    let w = 0, h = 0;

    function resize() {
      w = canvas.width = window.innerWidth;
      h = canvas.height = window.innerHeight;
      const count = Math.min(65, Math.max(24, Math.round(w / 22)));
      flakes = Array.from({ length: count }, (_, i) => ({
        x: Math.random() * w,
        y: Math.random() * h,
        r: 1.4 + Math.random() * 2.6,
        vy: 0.35 + Math.random() * 0.75,
        sway: Math.random() * Math.PI * 2,
        swaySpeed: 0.008 + Math.random() * 0.015,
        kind: i % 5 === 0 ? 'star' : (i % 7 === 0 ? 'pink' : 'snow'),
        alpha: 0.35 + Math.random() * 0.45
      }));
    }

    function drawStar(x, y, r, alpha) {
      ctx.save();
      ctx.translate(x, y);
      ctx.fillStyle = 'rgba(232, 173, 66,' + alpha + ')';
      ctx.beginPath();
      for (let i = 0; i < 4; i++) {
        ctx.rotate(Math.PI / 2);
        ctx.moveTo(0, -r * 1.9);
        ctx.quadraticCurveTo(r * 0.35, -r * 0.35, r * 1.9, 0);
        ctx.quadraticCurveTo(r * 0.35, r * 0.35, 0, r * 1.9);
      }
      ctx.fill();
      ctx.restore();
    }

    function frame() {
      ctx.clearRect(0, 0, w, h);
      for (const f of flakes) {
        f.y += f.vy;
        f.sway += f.swaySpeed;
        f.x += Math.sin(f.sway) * 0.45;
        if (f.y > h + 8) { f.y = -8; f.x = Math.random() * w; }
        if (f.x < -8) f.x = w + 8;
        if (f.x > w + 8) f.x = -8;
        if (f.kind === 'star') {
          drawStar(f.x, f.y, f.r, f.alpha);
        } else {
          ctx.beginPath();
          ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
          ctx.fillStyle = f.kind === 'pink'
            ? 'rgba(246, 91, 114,' + (f.alpha * 0.55) + ')'
            : 'rgba(255, 255, 255,' + f.alpha + ')';
          ctx.fill();
        }
      }
      requestAnimationFrame(frame);
    }

    resize();
    window.addEventListener('resize', resize);
    requestAnimationFrame(frame);
  }

  /* --------------------------------------------------- festive confetti burst */
  window.santaBurst = function (originEl) {
    if (reducedMotion) return;
    const rect = originEl
      ? originEl.getBoundingClientRect()
      : { left: window.innerWidth / 2, top: window.innerHeight / 3, width: 0, height: 0 };
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const colors = ['#C81E2B', '#0D4A34', '#F65B72', '#E8AD42', '#F7CE68', '#FFFBF2'];

    for (let i = 0; i < 36; i++) {
      const el = document.createElement('span');
      el.className = 'confetti-piece';
      const angle = (Math.PI * 2 * i) / 36 + (Math.random() - 0.5) * 0.4;
      const dist = 70 + Math.random() * 140;
      const dx = Math.cos(angle) * dist;
      const dy = Math.sin(angle) * dist - 45;
      el.style.left = cx + 'px';
      el.style.top = cy + 'px';
      el.style.background = colors[i % colors.length];
      el.style.borderRadius = i % 3 === 0 ? '50%' : '3px';
      el.style.width = (7 + Math.random() * 6) + 'px';
      el.style.height = (7 + Math.random() * 6) + 'px';
      document.body.appendChild(el);

      el.animate([
        { transform: 'translate(0, 0) rotate(0deg) scale(1)', opacity: 1 },
        { transform: `translate(${dx}px, ${dy + 90}px) rotate(${360 + Math.random() * 360}deg) scale(0.4)`, opacity: 0 }
      ], {
        duration: 850 + Math.random() * 450,
        easing: 'cubic-bezier(.16, .84, .44, 1)',
        fill: 'forwards'
      }).onfinish = () => el.remove();
    }
  };

  /* --------------------------------------------- interactive gift box reveal */
  const giftBox = document.getElementById('giftRevealBtn');
  const assignCard = document.getElementById('assignRevealed');
  const receiverWishlist = document.getElementById('receiver-wishlist');
  const hideBtn = document.getElementById('hideAssignBtn');
  if (giftBox && assignCard) {
    const key = 'santa_open_' + (giftBox.dataset.token || '');
    const openGift = (burst) => {
      giftBox.classList.add('hidden');
      assignCard.classList.remove('hidden');
      if (receiverWishlist) receiverWishlist.classList.remove('hidden');
      try { sessionStorage.setItem(key, '1'); } catch (e) {}
      if (burst) window.santaBurst(assignCard);
    };
    const closeGift = () => {
      assignCard.classList.add('hidden');
      if (receiverWishlist) receiverWishlist.classList.add('hidden');
      giftBox.classList.remove('hidden');
      try { sessionStorage.removeItem(key); } catch (e) {}
    };
    try {
      if (sessionStorage.getItem(key) === '1') openGift(false);
    } catch (e) {}
    giftBox.addEventListener('click', () => openGift(true));
    giftBox.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openGift(true); }
    });
    if (hideBtn) hideBtn.addEventListener('click', closeGift);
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
      setTimeout(() => { btn.textContent = old; }, 1500);
    });
  });

  /* ---------------------------------------------- wishlist image preview + zoom */
  const imgInput = document.getElementById('wishImageInput');
  const imgPrev = document.getElementById('wishPreviewImg');
  const uploadCopy = document.getElementById('uploadCopy');
  if (imgInput && imgPrev) {
    imgInput.addEventListener('change', () => {
      const file = imgInput.files && imgInput.files[0];
      if (!file) return;
      const url = URL.createObjectURL(file);
      imgPrev.src = url;
      imgPrev.classList.remove('hidden');
      if (uploadCopy) {
        uploadCopy.innerHTML = '<b>Đã chọn: ' + file.name.replace(/[<>&]/g, '') + '</b><small>Chạm lại để đổi ảnh khác</small>';
      }
    });
  }

  document.querySelectorAll('[data-zoom]').forEach(img => {
    img.addEventListener('click', () => {
      const lb = document.createElement('div');
      lb.className = 'lightbox';
      const big = document.createElement('img');
      big.src = img.src;
      big.alt = img.alt || '';
      lb.appendChild(big);
      lb.addEventListener('click', () => lb.remove());
      document.body.appendChild(lb);
    });
  });

  /* ---------------------------------------------------------------- toasts */
  document.querySelectorAll('.toast').forEach(t => {
    setTimeout(() => {
      t.style.transition = 'opacity .35s, transform .35s';
      t.style.opacity = '0';
      t.style.transform = 'translateY(-10px)';
      setTimeout(() => t.remove(), 380);
    }, 5200);
  });
})();
