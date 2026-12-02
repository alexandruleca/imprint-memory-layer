'use strict';

function dashboardURL(value) {
  const url = new URL(value);
  if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)
      || url.username || url.password) {
    throw new Error('The Imprint dashboard URL must use HTTP on loopback.');
  }
  return url;
}

/** Put the person-acting secret in the fragment (ADR 0320); never sent on HTTP. */
function withDashboardSecret(value, secret) {
  const url = dashboardURL(value);
  const params = new URLSearchParams(url.hash.replace(/^#/, ''));
  params.set('dashboard', secret);
  url.hash = params.toString();
  return url.toString();
}

/** True when the address already carries a non-empty dashboard fragment. */
function hasDashboardSecret(value) {
  try {
    const params = new URLSearchParams(new URL(value).hash.replace(/^#/, ''));
    return !!params.get('dashboard');
  } catch {
    return false;
  }
}

function sameOrigin(value, origin) {
  try { return new URL(value).origin === origin; } catch { return false; }
}

function externalURL(value) {
  try { return ['https:', 'http:'].includes(new URL(value).protocol); } catch { return false; }
}

module.exports = { dashboardURL, withDashboardSecret, hasDashboardSecret, sameOrigin, externalURL };
