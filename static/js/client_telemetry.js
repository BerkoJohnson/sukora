/**
 * Client-Side Telemetry & Browser Error Forwarder
 *
 * Captures unhandled JavaScript exceptions, unhandled Promise rejections, and
 * HTMX response errors in the user's browser, deduplicates them locally, and
 * dispatches them via navigator.sendBeacon/fetch to the telemetry endpoint.
 */
(function (global) {
  'use strict';

  const reportedSignatures = new Set();
  const ENDPOINT = '/api/v1/telemetry/client-error/';

  function getSignature(message, source, lineno) {
    const raw = String(message || '') + ':' + String(source || '') + ':' + String(lineno || '');
    let hash = 0;
    for (let i = 0; i < raw.length; i++) {
      hash = (hash << 5) - hash + raw.charCodeAt(i);
      hash |= 0;
    }
    return String(hash);
  }

  function hasReported(sig, storage) {
    if (reportedSignatures.has(sig)) return true;
    try {
      const store = storage || (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
      if (store && store.getItem('shs_err_' + sig)) {
        reportedSignatures.add(sig);
        return true;
      }
    } catch (_) {}
    return false;
  }

  function markReported(sig, storage) {
    reportedSignatures.add(sig);
    try {
      const store = storage || (typeof sessionStorage !== 'undefined' ? sessionStorage : null);
      if (store) {
        store.setItem('shs_err_' + sig, '1');
      }
    } catch (_) {}
  }

  function isIgnoredMessage(message) {
    if (!message) return true;
    const msg = String(message).toLowerCase();
    // Benign browser notifications that don't indicate application bugs
    return (
      msg.includes('resizeobserver loop') ||
      msg.includes('script error.') ||
      msg.includes('extension context invalidated')
    );
  }

  function sendTelemetry(data, options) {
    const opts = options || {};
    const storage = opts.storage;
    const endpoint = opts.endpoint || ENDPOINT;
    const sender = opts.sender;

    if (!data || isIgnoredMessage(data.message)) {
      return false;
    }

    const lineno = Number(data.lineno) || 0;
    const sig = getSignature(data.message, data.source, lineno);
    if (hasReported(sig, storage)) {
      return false;
    }
    markReported(sig, storage);

    const payload = JSON.stringify({
      message: data.message,
      source: data.source || 'inline/unknown',
      lineno,
      colno: data.colno || 0,
      stack: data.stack || 'No stack trace available',
      url: data.url || (typeof location !== 'undefined' ? location.href : 'unknown'),
      timestamp: new Date().toISOString()
    });

    if (typeof sender === 'function') {
      return sender(endpoint, payload);
    }

    try {
      if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
        const blob = new Blob([payload], { type: 'application/json' });
        navigator.sendBeacon(endpoint, blob);
        return true;
      }
      if (typeof fetch === 'function') {
        fetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: payload,
          keepalive: true
        }).catch(function () {});
        return true;
      }
    } catch (_) {}
    return false;
  }

  function init() {
    if (typeof window === 'undefined') return;

    // 1. Unhandled runtime JS exceptions
    window.addEventListener('error', function (evt) {
      // Don't report static asset load failures (e.g. <img> 404s) as JS script errors
      if (evt.target && evt.target !== window && (evt.target.src || evt.target.href)) {
        return;
      }
      sendTelemetry({
        message: evt.message || (evt.error && evt.error.message) || 'Uncaught Error',
        source: evt.filename || 'unknown',
        lineno: evt.lineno || 0,
        colno: evt.colno || 0,
        stack: (evt.error && evt.error.stack) || '',
        url: window.location.href
      });
    });

    // 2. Unhandled Promise rejections
    window.addEventListener('unhandledrejection', function (evt) {
      const reason = evt.reason || {};
      sendTelemetry({
        message: 'Unhandled Promise Rejection: ' + (reason.message || String(reason)),
        source: reason.fileName || 'promise',
        lineno: reason.lineNumber || 0,
        colno: reason.columnNumber || 0,
        stack: reason.stack || '',
        url: window.location.href
      });
    });

    // 3. HTMX Response Errors (5xx, network failures on dynamic swaps)
    if (typeof document !== 'undefined') {
      const reportHtmxError = function (evt) {
        const detail = (evt && evt.detail) || {};
        const ctx = detail.ctx || {};
        const xhr = detail.xhr || ctx.xhr || null;
        const fetchResponse = detail.response || ctx.response || null;
        const path =
          (detail.pathInfo && detail.pathInfo.requestPath) ||
          (ctx.request && ctx.request.action) ||
          ctx.path ||
          '';
        const status = xhr ? xhr.status : (fetchResponse ? fetchResponse.status : 0);
        const bodyPreview = xhr ? (xhr.responseText || '').slice(0, 1500) : '';
        sendTelemetry({
          message: 'HTMX Request Error: HTTP ' + status + ' on ' + (path || 'unknown'),
          source: path || 'htmx',
          lineno: 0,
          colno: 0,
          stack: bodyPreview,
          url: window.location.href
        });
      };
      document.addEventListener('htmx:response:error', reportHtmxError);
      document.addEventListener('htmx:responseError', reportHtmxError);
    }
  }

  if (typeof window !== 'undefined') {
    init();
  }

  // Exports for Node.js unit testing
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      getSignature: getSignature,
      hasReported: hasReported,
      markReported: markReported,
      isIgnoredMessage: isIgnoredMessage,
      sendTelemetry: sendTelemetry
    };
  }
})(typeof globalThis !== 'undefined' ? globalThis : this);
