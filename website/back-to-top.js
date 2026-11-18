(() => {
  const button = document.querySelector('.back-to-top');
  if (!button) return;

  const updateVisibility = () => {
    button.hidden = window.scrollY <= 120;
  };

  window.addEventListener('scroll', updateVisibility, { passive: true });
  button.addEventListener('click', () => {
    const behavior = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
    window.scrollTo({ top: 0, behavior });
  });
  updateVisibility();
})();
