// A sandboxed screen only knows its own links. The parent owns the board and checks every destination.
(() => {
  if (parent === window) return;
  function configure(event) {
    if (event.source !== parent || event.data?.type !== 'imprint:canvas:configure') return;
    const { links, play } = event.data;
    if (!Array.isArray(links)) return;
    window.removeEventListener('message', configure);
    const send = (data) => parent.postMessage(data, '*');
    let last = '';
    function check() {
      const missing = [];
      links.forEach(({ selector }, index) => {
        let matches;
        try { matches = document.querySelectorAll(selector); } catch { /* invalid selector */ }
        if (!matches?.length) missing.push(index);
        else if (play) for (const element of matches) {
          if (element.tabIndex < 0) element.setAttribute('tabindex', '0');
          if (!element.hasAttribute('role') && !element.matches('a,button,input,select,textarea')) element.setAttribute('role', 'link');
        }
      });
      const key = JSON.stringify(missing);
      if (key !== last) send({ type: 'imprint:canvas:checked', missing });
      last = key;
    }
    if (links.length) {
      check();
      let pending = false;
      new MutationObserver(() => {
        if (pending) return;
        pending = true;
        requestAnimationFrame(() => { pending = false; check(); });
      }).observe(document, { subtree: true, childList: true, attributes: true });
    }
    if (!play) return;
    function follow(event) {
      if (event.type === 'keydown') {
        if (event.key === 'Escape') {
          event.preventDefault();
          send({ type: 'imprint:canvas:exit' });
          return;
        }
        if (event.key !== 'Enter' && event.key !== ' ') return;
      }
      for (let element = event.target; element instanceof Element; element = element.parentElement) {
        for (const link of links) {
          try { if (!element.matches(link.selector)) continue; } catch { continue; }
          event.preventDefault();
          event.stopImmediatePropagation();
          send({ type: 'imprint:canvas:open', to: link.to });
          return;
        }
      }
    }
    window.addEventListener('click', follow, true);
    window.addEventListener('keydown', follow, true);
  }
  window.addEventListener('message', configure);
})();
