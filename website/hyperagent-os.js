(() => {
  document.documentElement.classList.add('js-ready');

  const header = document.querySelector('.os-header');
  const menu = document.querySelector('.os-menu');
  const nav = document.querySelector('.os-nav');

  if (header && menu && nav) {
    menu.addEventListener('click', () => {
      const isOpen = header.classList.toggle('is-open');
      menu.setAttribute('aria-expanded', String(isOpen));
    });

    nav.addEventListener('click', (event) => {
      if (event.target.closest('a')) {
        header.classList.remove('is-open');
        menu.setAttribute('aria-expanded', 'false');
      }
    });
  }

  const revealItems = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver((entries, currentObserver) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          currentObserver.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12, rootMargin: '0px 0px -40px' });
    revealItems.forEach((item) => {
      const rect = item.getBoundingClientRect();
      if (rect.top < window.innerHeight && rect.bottom > 0) {
        item.classList.add('is-visible');
      } else {
        observer.observe(item);
      }
    });
  } else {
    revealItems.forEach((item) => item.classList.add('is-visible'));
  }

  const tiltTarget = document.querySelector('[data-tilt] .stage-window');
  const tiltContainer = document.querySelector('[data-tilt]');
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (tiltTarget && tiltContainer && !reduceMotion && window.matchMedia('(pointer: fine)').matches) {
    tiltContainer.addEventListener('pointermove', (event) => {
      const rect = tiltContainer.getBoundingClientRect();
      const x = (event.clientX - rect.left) / rect.width - 0.5;
      const y = (event.clientY - rect.top) / rect.height - 0.5;
      tiltTarget.style.transform = `rotateY(${x * -7 - 4}deg) rotateX(${y * 4 + 2}deg) translateZ(3px)`;
    });
    tiltContainer.addEventListener('pointerleave', () => {
      tiltTarget.style.transform = '';
    });
  }

  const voiceStop = document.querySelector('.voice-stop');
  const liveLabel = document.querySelector('.live-label');
  const micLive = document.querySelector('.mic-live');
  if (voiceStop && liveLabel && micLive) {
    voiceStop.addEventListener('click', () => {
      const stopped = voiceStop.classList.toggle('is-stopped');
      voiceStop.innerHTML = stopped ? '<span></span>重新录入' : '<span></span>结束录入';
      liveLabel.innerHTML = stopped ? 'VOICE INPUT PAUSED' : '<i></i> LIVE TRANSCRIPTION';
      micLive.innerHTML = stopped ? '<i></i>录入已暂停' : '<i></i>实时录入中';
    });
  }
})();
