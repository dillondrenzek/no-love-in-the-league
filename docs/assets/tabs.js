// Tabbed switcher. Any [data-tabs] container whose children are
// [data-tab-panel] elements (each with a data-tab-label) gets a row of tabs,
// one per panel, showing one panel at a time. Without JavaScript the panels
// just stack, so nothing is lost. A URL hash naming a panel's id (or anything
// inside it) opens that tab, and picking a tab updates the hash so the view
// can be shared. Runs deferred (DOM is already parsed).
(function () {
  document.querySelectorAll('[data-tabs]').forEach(function (box, n) {
    var panels = Array.prototype.filter.call(box.children, function (el) {
      return el.hasAttribute('data-tab-panel');
    });
    if (panels.length < 2) return;

    var list = document.createElement('div');
    list.className = 'tabs__list';
    list.setAttribute('role', 'tablist');
    var tabs = panels.map(function (panel, i) {
      if (!panel.id) panel.id = 'tabs-' + n + '-' + i;
      var tab = document.createElement('button');
      tab.type = 'button';
      tab.className = 'tabs__tab';
      tab.id = panel.id + '-tab';
      tab.textContent = panel.getAttribute('data-tab-label') || 'Tab ' + (i + 1);
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-controls', panel.id);
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', tab.id);
      tab.addEventListener('click', function () { select(i, true); });
      tab.addEventListener('keydown', function (e) {
        var step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
        if (e.key === 'Home') step = -i;
        if (e.key === 'End') step = panels.length - 1 - i;
        if (step === undefined) return;
        e.preventDefault();
        var j = (i + step + panels.length) % panels.length;
        select(j, true);
        tabs[j].focus();
      });
      list.appendChild(tab);
      return tab;
    });
    box.insertBefore(list, box.firstChild);
    box.classList.add('tabs--ready');

    function select(i, fromUser) {
      panels.forEach(function (panel, j) {
        var on = i === j;
        panel.hidden = !on;
        tabs[j].setAttribute('aria-selected', on ? 'true' : 'false');
        tabs[j].tabIndex = on ? 0 : -1;
      });
      if (fromUser && history.replaceState) {
        history.replaceState(null, '', '#' + panels[i].id);
      }
    }

    function fromHash() {
      var id = decodeURIComponent(location.hash.slice(1));
      var el = id && document.getElementById(id);
      if (!el) return -1;
      for (var i = 0; i < panels.length; i++) {
        if (panels[i] === el || panels[i].contains(el)) return i;
      }
      return -1;
    }

    var start = fromHash();
    select(start < 0 ? 0 : start, false);
    if (start >= 0) box.scrollIntoView();
    window.addEventListener('hashchange', function () {
      var i = fromHash();
      if (i >= 0) select(i, false);
    });
  });
})();
