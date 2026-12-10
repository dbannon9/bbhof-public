// Search box on each player and voter page: suggests names as you type.
// The list ([name, slug, first year, last year]) is window.BBHOF_PLAYERS (static/players.js)
// or, when the input has data-list="BBHOF_VOTERS", window.BBHOF_VOTERS (static/voters.js);
// build_site.py writes both. Pages live at <section>/<slug>/, so siblings are ../<slug>/.
(function () {
  const q = document.getElementById('q'), box = document.getElementById('suggest');
  const list = q && window[q.dataset.list || 'BBHOF_PLAYERS'];
  const noun = (q && q.dataset.noun) || 'players';
  if (!q || !box || !list) return;
  const plain = s => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  const players = list.map(([name, slug, first, last]) =>
    ({ name, slug, span: first === last ? `${first}` : `${first}–${last}`, key: plain(name) }));
  let matches = [], active = 0;

  function render() {
    box.innerHTML = '';
    matches.forEach((p, i) => {
      const li = document.createElement('li');
      li.setAttribute('role', 'option');
      li.className = i === active ? 'on' : '';
      const a = document.createElement('a');
      a.href = `../${p.slug}/`;
      a.innerHTML = '<span class="name"></span><span class="span"></span>';
      a.firstChild.textContent = p.name;
      a.lastChild.textContent = p.span;
      li.appendChild(a);
      box.appendChild(li);
    });
    if (!matches.length && q.value.trim()) {
      box.innerHTML = `<li class="none">No ${noun} match.</li>`;
    }
    const open = q.value.trim() !== '';
    box.hidden = !open;
    q.setAttribute('aria-expanded', String(open));
  }

  q.addEventListener('input', () => {
    const t = plain(q.value.trim());
    // Names that start with the text first, then names that contain it.
    const starts = [], has = [];
    if (t) for (const p of players) {
      if (p.key.startsWith(t) || p.key.includes(' ' + t)) starts.push(p);
      else if (p.key.includes(t)) has.push(p);
    }
    matches = starts.concat(has).slice(0, 10);
    active = 0;
    render();
  });
  q.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown' && matches.length) { active = (active + 1) % matches.length; render(); e.preventDefault(); }
    else if (e.key === 'ArrowUp' && matches.length) { active = (active - 1 + matches.length) % matches.length; render(); e.preventDefault(); }
    else if (e.key === 'Enter' && matches[active]) { location.href = `../${matches[active].slug}/`; }
    else if (e.key === 'Escape') { q.value = ''; matches = []; render(); }
  });
  document.addEventListener('click', e => { if (!e.target.closest('.player-search')) box.hidden = true; });
  q.addEventListener('focus', () => { if (q.value.trim()) box.hidden = false; });
})();
