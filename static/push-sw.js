self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (_) {}
  const urgent = data.stage === 'next';
  event.waitUntil(self.registration.showNotification(data.title || 'Bandaoke turn alert', {
    body: data.body || 'Check the live singer queue.',
    tag: `bandaoke-${data.show_id || 'show'}-${data.entry_id || 'entry'}-${data.stage || 'alert'}`,
    renotify: false,
    vibrate: urgent ? [450, 120, 450, 120, 450] : [150, 120, 150],
    data: { url: '/guest' }
  }));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(clients.openWindow('/guest'));
});
