(() => {
 const password = document.querySelector('input[type="password"]');
 if (!password) return;
 let lastTick = Date.now();
 let reloading = false;
 function checkResume() {
  const now = Date.now();
  if (document.hidden || reloading) return;
  const gap = now - lastTick;
  lastTick = now;
  if (gap < 60000) return;
  // Preserve a password the operator is actively entering.
  if (password.value && document.activeElement === password) return;
  reloading = true;
  location.reload();
 }
 setInterval(checkResume, 1500);
 window.addEventListener('focus', checkResume);
 window.addEventListener('online', checkResume);
 document.addEventListener('visibilitychange', checkResume);
})();
