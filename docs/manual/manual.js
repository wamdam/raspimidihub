/* RaspiMIDIHub User Manual — HTML build behaviour.
 *
 * Linked from <head> by `make manual` (--jsfiles=manual.js), so this
 * file must stay next to the built HTML (it is, in both
 * docs/manual/ and the deployed website/manual/<major>/).
 *
 *   1. Theme bootstrap: runs synchronously in <head> (before paint)
 *      so the right palette is never absent. Same logic and
 *      localStorage key as website/index.html, so the site and the
 *      manual share one theme preference.
 *   2. Page wiring (after DOMContentLoaded):
 *        - section numbering (the sources are unnumbered; the PDF
 *          numbers via LaTeX, the HTML mirrors that here — pandoc's
 *          HTML writer ignores --number-sections), including the TOC;
 *        - TOC moved into a sticky sidebar, content into <main>;
 *        - theme toggle button;
 *        - wide tables wrapped so they scroll instead of breaking
 *          the layout;
 *        - scroll-spy highlighting of the current TOC entry.
 *
 * Deep links: heading anchor ids are pandoc's slugs of the heading
 * text (e.g. #the-routing-matrix). Numbering is purely visual, so
 * the ids stay stable across the numbered display.
 */

/* ------------------------------------------------------------------ */
/* 1. Theme bootstrap                                                  */
/* ------------------------------------------------------------------ */
(function () {
  try {
    var saved = localStorage.getItem('raspimidihub.theme');
    var theme = saved
      || (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    document.documentElement.setAttribute('data-theme', theme);
  } catch (e) {
    document.documentElement.setAttribute('data-theme', 'light');
  }
})();

/* ------------------------------------------------------------------ */
/* 2. Page wiring                                                       */
/* ------------------------------------------------------------------ */
document.addEventListener('DOMContentLoaded', function () {
  var body = document.body;

  /* -- Theme toggle (same markup/behaviour as the website) -------- */
  var themeBtn = document.createElement('button');
  themeBtn.className = 'theme-toggle';
  themeBtn.id = 'themeToggle';
  themeBtn.setAttribute('aria-label', 'Switch theme');
  themeBtn.innerHTML =
    '<svg class="icon-dark" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>' +
    '<svg class="icon-light" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
    '<circle cx="12" cy="12" r="4"/>' +
    '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg>' +
    '<span class="theme-toggle-label" data-light="Dark" data-dark="Light">Light</span>';
  body.appendChild(themeBtn);

  var label = themeBtn.querySelector('.theme-toggle-label');
  function syncLabel() {
    var theme = document.documentElement.getAttribute('data-theme');
    label.textContent = label.getAttribute(theme === 'dark' ? 'data-dark' : 'data-light');
  }
  themeBtn.addEventListener('click', function () {
    var current = document.documentElement.getAttribute('data-theme');
    var next = current === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try { localStorage.setItem('raspimidihub.theme', next); } catch (e) {}
    syncLabel();
  });
  syncLabel();

  /* -- Section numbering -------------------------------------------
   * Pandoc's HTML writer emits a FLAT sequence of headings (no
   * <section> wrappers, and --number-sections is ignored), and it
   * puts heading attributes (id, .unnumbered class) on the heading
   * element itself. Number by walking h1–h4 in document order:
   * a heading only numbers when every shallower level has a
   * numbered ancestor (no orphan "1.3" without a "1"), and
   * {\.unnumbered} headings never number — mirroring the LaTeX
   * output. Numbering is purely visual; anchor ids stay pandoc's
   * stable slugs.                                              */
  function tocLabel(id, text) {
    if (!id) return;
    var a = document.querySelector('#TOC a[href="#' + id + '"]');
    if (a) a.insertBefore(document.createTextNode(text + ' '), a.firstChild);
  }
  function numberHeadings(container) {
    var state = [0, 0, 0, 0];
    Array.prototype.slice.call(container.querySelectorAll('h1, h2, h3, h4')).forEach(function (h) {
      var d = parseInt(h.tagName.charAt(1), 10);
      if (h.classList.contains('unnumbered')) return;
      if (h.closest('header#title-block-header')) return; /* title block */
      var ok = true;
      for (var j = 1; j < d; j++) if (!state[j]) { ok = false; break; }
      if (!ok) return;
      state[d]++;
      for (var k = d + 1; k <= 4; k++) state[k] = 0;
      var parts = [];
      for (var m = 1; m <= d; m++) parts.push(state[m]);
      var label = parts.join('.');
      var span = document.createElement('span');
      span.className = 'secnum';
      span.textContent = label;
      h.insertBefore(span, h.firstChild);
      h.insertBefore(document.createTextNode(' '), span.nextSibling);
      tocLabel(h.id, label);
    });
  }

  /* -- Layout: sticky TOC sidebar + main column ---------------------
   * Lift the flat pandoc content out of <body> into <main> and the
   * TOC into a sticky <nav>. Wrapper-agnostic: whatever pandoc
   * versions wrap or not, everything ends up in the right place.  */
  var toc = document.getElementById('TOC');
  var nav = document.createElement('nav');
  nav.className = 'manual-toc';
  var main = document.createElement('main');
  main.className = 'manual-main';

  var backdrop = document.createElement('div');
  backdrop.className = 'toc-backdrop';
  var tocBtn = document.createElement('button');
  tocBtn.className = 'toc-button';
  tocBtn.textContent = '\u2630 Contents';
  function closeToc() {
    nav.classList.remove('open');
    backdrop.classList.remove('open');
  }
  tocBtn.addEventListener('click', function () {
    nav.classList.add('open');
    backdrop.classList.add('open');
  });
  backdrop.addEventListener('click', closeToc);

  Array.prototype.slice.call(body.children).forEach(function (el) {
    if (el === nav || el === main || el === tocBtn || el === backdrop || el === themeBtn) return;
    if (el === toc) { nav.appendChild(el); return; }
    main.appendChild(el);
  });
  body.insertBefore(nav, body.firstChild);
  body.appendChild(main);
  body.appendChild(tocBtn);
  body.appendChild(backdrop);

  /* -- Section numbering ------------------------------------------- */
  numberHeadings(main);

  /* -- Wrap tables so wide ones scroll horizontally ----------------- */
  Array.prototype.slice.call(main.querySelectorAll('table')).forEach(function (t) {
    if (t.parentElement && t.parentElement.classList.contains('table-wrap')) return;
    var wrap = document.createElement('div');
    wrap.className = 'table-wrap';
    t.parentNode.insertBefore(wrap, t);
    wrap.appendChild(t);
  });

  /* -- Scroll-spy: highlight the current TOC entry ------------------ */
  var tocLinks = {};
  Array.prototype.slice.call(nav.querySelectorAll('#TOC a[href^="#"]')).forEach(function (a) {
    tocLinks[a.getAttribute('href').slice(1)] = a;
  });
  var active = null;
  function setActive(a) {
    if (active && active !== a) active.classList.remove('active');
    a.classList.add('active');
    active = a;
  }
  /* Deep links / manual hash jumps: activate the target entry
     immediately, and hold it until the smooth scroll settles, so
     the intermediate headings the scroll passes do not flicker
     through the active state. */
  var suppressUntil = 0;
  window.addEventListener('hashchange', function () {
    var id = decodeURIComponent(location.hash.slice(1));
    if (id && tocLinks[id]) {
      suppressUntil = Date.now() + 1500;
      setActive(tocLinks[id]);
    }
  });
  if ('IntersectionObserver' in window) {
    /* Band from the viewport top down to 20% of its height. */
    var io = new IntersectionObserver(function (entries) {
      if (Date.now() < suppressUntil) return;
      entries.forEach(function (e) {
        var a = tocLinks[e.target.id];
        if (!a || !e.isIntersecting) return;
        setActive(a);
      });
    }, { rootMargin: '0px 0px -80% 0px', threshold: 0 });
    Object.keys(tocLinks).forEach(function (id) {
      var el = document.getElementById(id);
      if (el) io.observe(el);
    });
  }
});
