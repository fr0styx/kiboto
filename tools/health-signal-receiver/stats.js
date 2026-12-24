(function () {
  'use strict';

  var root = document.documentElement;
  var metaScheme = document.querySelector('meta[name="color-scheme"]');
  var darkMq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;

  function applyTheme(val) {
    if (val === 'light' || val === 'dark') {
      root.dataset.theme = val;
      if (metaScheme) metaScheme.content = val;
    } else {
      delete root.dataset.theme;
      if (metaScheme) metaScheme.content = 'light dark';
    }
  }

  var themeBtn = document.getElementById('theme-toggle');
  if (themeBtn) {
    themeBtn.addEventListener('click', function () {
      var sys = darkMq && darkMq.matches ? 'dark' : 'light';
      var cur = root.dataset.theme || sys;
      var target = cur === 'dark' ? 'light' : 'dark';
      if (target === sys) {
        try { localStorage.removeItem('kiboto-theme'); } catch (e) {}
        applyTheme(null);
      } else {
        try { localStorage.setItem('kiboto-theme', target); } catch (e) {}
        applyTheme(target);
      }
    });
    window.addEventListener('storage', function (e) {
      if (e.key === null || e.key === 'kiboto-theme') {
        applyTheme(e.key === null ? null : e.newValue);
      }
    });
  }

  var NAMES = {
    version: 'Version',
    channel: 'Builds',
    platform: 'Platform',
    edition: 'Edition',
    arch: 'Processor',
    variant: 'Image',
    drives: 'Drives',
    age: 'Install age',
    features: 'Features in use',
    language: 'Language',
    ram: 'Memory (GB)',
    cpu_cores: 'Processor cores',
    gpu: 'Graphics',
    npu: 'NPU',
    pools: 'Pools',
    pool_fs: 'Pool file systems',
    encrypted: 'Encrypted pools',
    capacity: 'Capacity (TB)',
    shares: 'Sharing protocols',
    apps: 'Apps installed',
    catalog: 'Catalog apps',
    ai: 'AI server',
    users: 'People',
    secure_boot: 'Secure Boot',
    tpm: 'TPM',
    boot_copies: 'Boot copies',
    from_version: 'Updated from',
  };
  var FEATURE_NAMES = {
    containers: 'Apps',
    backups: 'Backups',
    ups: 'UPS',
    lcd: 'Front panel',
    leds: 'Light bar',
    ai: 'AI',
    vms: 'Virtual machines',
    sso: 'Single sign-on',
  };
  var EDITION_NAMES = { os: 'Kiboto OS', companion: 'Companion', other: 'Other', unknown: 'Unknown' };
  var CHANNEL_NAMES = { release: 'Releases', main: 'Main builds', dev: 'Checkouts', unknown: 'Legacy' };
  var SERIES_CLS = ['s-c1', 's-c2', 's-c3', 's-c4', 's-c5', 's-c6', 's-c7'];

  var lastSummary = null;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function pct(v, base) {
    return base ? Math.round((v / base) * 100) : 0;
  }

  function field(k) {
    return document.querySelector('#filters [name="' + k + '"]');
  }

  function syncChannelPills(active) {
    var pills = document.querySelectorAll('#channel-pills .s-seg-btn');
    pills.forEach(function (btn) {
      btn.setAttribute('aria-pressed', btn.dataset.channel === active ? 'true' : 'false');
    });
  }

  function updateResetBtn() {
    var btn = document.getElementById('reset-filters');
    if (!btn) return;
    var dirty = field('channel').value !== 'release' || Boolean(field('edition').value) || Boolean(field('version').value);
    btn.hidden = !dirty;
  }

  function fillSelect(sel, options, current, allLabel, rename) {
    var opts = [el('option', '', allLabel)];
    opts[0].value = '';
    for (var i = 0; i < options.length; i++) {
      var v = options[i];
      var o = el('option', '', (rename && rename[v]) || v);
      o.value = v;
      if (v === current) o.selected = true;
      opts.push(o);
    }
    sel.replaceChildren.apply(sel, opts);
    sel.value = current || '';
  }

  function kpi(num, label, pillText, pillAmber, barPct) {
    var card = el('div', 's-kpi');
    var top = el('div', 's-kpi-top');
    top.append(el('span', 's-kpi-num', String(num)));
    if (pillText) {
      top.append(el('span', 's-kpi-pill' + (pillAmber ? ' is-amber' : ''), pillText));
    }
    card.append(top, el('span', 's-kpi-lbl', label));
    if (typeof barPct === 'number') {
      var bar = el('div', 's-kpi-bar');
      var fill = el('i');
      fill.style.width = Math.max(0, Math.min(100, barPct)) + '%';
      bar.append(fill);
      card.append(bar);
    }
    return card;
  }

  function breakdown(title, counts, base, rename) {
    var card = el('article', 's-card');
    var h = el('h3', '', title);
    h.append(el('small', '', 'of ' + base + ' install' + (base === 1 ? '' : 's')));
    card.append(h);
    var entries = Object.entries(counts || {});
    if (!entries.length) {
      card.append(el('div', 's-empty', 'Nothing reported yet.'));
      return card;
    }
    var list = el('div', 's-rows');
    var shown = entries.slice(0, 12);
    for (var i = 0; i < shown.length; i++) {
      var k = shown[i][0];
      var v = shown[i][1];
      var share = pct(v, base);
      var r = el('div', 's-row');
      var track = el('div', 's-track');
      var fill = el('div', 's-fill');
      fill.style.width = share + '%';
      track.append(fill);
      var val = el('div', 's-row-v', share + '%');
      val.append(el('small', '', String(v)));
      var label = (rename && rename[k]) || k;
      r.append(el('div', 's-row-k', label), track, val);
      r.title = label + ': ' + v + ' of ' + base + ' (' + share + '%)';
      list.append(r);
    }
    card.append(list);
    return card;
  }

  function renderColumns(target, weeks, partsOf, colorClasses, inspectEl, formatInspect) {
    target.replaceChildren();
    var max = 1;
    var computed = weeks.map(function (w) {
      var parts = partsOf(w);
      var total = parts.reduce(function (a, p) { return a + p.n; }, 0);
      if (total > max) max = total;
      return { w: w, parts: parts, total: total };
    });

    var cols = [];
    function selectCol(idx) {
      cols.forEach(function (c, k) { c.classList.toggle('is-active', k === idx); });
      if (inspectEl && computed[idx]) {
        inspectEl.textContent = formatInspect(computed[idx]);
      }
    }

    var latestNonZero = -1;
    computed.forEach(function (item, idx) {
      if (item.total > 0) latestNonZero = idx;
      var col = el('button', 's-col');
      col.type = 'button';
      col.setAttribute('aria-label', formatInspect(item));
      col.append(el('span', 's-col-top', item.total > 0 ? String(item.total) : ''));

      var stack = el('span', 's-stack');
      stack.style.height = (item.total > 0 ? Math.max(5, Math.round((item.total / max) * 100)) : 0) + '%';
      item.parts.forEach(function (p, i) {
        if (!p.n) return;
        var seg = el('span', 's-seg-bar ' + colorClasses[i % colorClasses.length]);
        seg.style.height = ((p.n / item.total) * 100) + '%';
        stack.append(seg);
      });
      col.append(stack, el('span', 's-col-lbl', item.w.week.slice(5)));
      col.addEventListener('mouseenter', function () { selectCol(idx); });
      col.addEventListener('focus', function () { selectCol(idx); });
      col.addEventListener('click', function () { selectCol(idx); });
      cols.push(col);
      target.append(col);
    });

    if (latestNonZero >= 0) selectCol(latestNonZero);
  }

  function render(s) {
    lastSummary = s;
    var f = s.filters;
    field('channel').value = f.channel;
    syncChannelPills(f.channel);
    fillSelect(field('edition'), f.editions, f.edition, 'All editions', EDITION_NAMES);
    fillSelect(field('version'), f.versions, f.version, 'All versions');
    updateResetBtn();

    var shown = s.last_complete_week.installs ? s.last_complete_week : s.this_week;
    var sub = document.getElementById('sub');
    sub.classList.remove('is-err');
    sub.textContent =
      'Breakdowns for ' + shown.week +
      (shown === s.this_week ? ' (current week so far)' : ' (last complete week)') +
      ' · Updated ' + s.generated;

    var lastPill = document.getElementById('last-report-pill');
    if (lastPill) {
      lastPill.textContent = s.health.last_report ? 'Last report ' + s.health.last_report : 'No reports yet';
    }

    var accessPill = document.getElementById('access-pill');
    var footerNote = document.getElementById('footer-note');
    if (s.access && s.access.protected) {
      if (accessPill) {
        accessPill.hidden = false;
        accessPill.textContent = s.access.email ? 'Cloudflare Access · ' + s.access.email : 'Cloudflare Access';
      }
      if (footerNote) {
        footerNote.textContent = 'stats.kiboto.net · protected by Cloudflare Access · zero request logs';
      }
    } else if (accessPill) {
      accessPill.hidden = true;
    }

    var weekChip = document.getElementById('shown-week-chip');
    if (weekChip) weekChip.textContent = 'Breakdown: ' + shown.week;

    var thisWeek = s.weeks[s.weeks.length - 1] || { installs: 0, new: 0 };
    var latestShare = pct((s.behind_latest && s.behind_latest.latest) || 0, shown.installs);
    var tiles = document.getElementById('tiles');
    tiles.replaceChildren(
      kpi(
        s.this_week.installs,
        'Reporting this week (' + s.this_week.week + ')',
        thisWeek.new > 0 ? '+' + thisWeek.new + ' new' : '0 new',
        false
      ),
      kpi(
        s.last_complete_week.installs,
        'Reported in ' + s.last_complete_week.week,
        'Last full week',
        false
      ),
      kpi(
        s.installs_ever,
        'Unique installs seen (26 weeks)',
        (CHANNEL_NAMES[f.channel] || 'All builds'),
        false
      ),
      kpi(
        s.latest_version || '—',
        'Newest version in filter (' + latestShare + '% on latest)',
        latestShare + '% current',
        latestShare < 50,
        latestShare
      )
    );

    renderColumns(
      document.getElementById('chart'),
      s.weeks,
      function (w) { return [{ n: w.new, label: 'new' }, { n: w.returning, label: 'returning' }]; },
      ['s-c1', 's-c2'],
      document.getElementById('active-inspect'),
      function (item) {
        var w = item.w;
        var ret = w.last_week ? ' · ' + pct(w.kept_from_last_week, w.last_week) + '% kept from prior week' : '';
        return w.week + ': ' + item.total + ' active (' + w.returning + ' returning, ' + w.new + ' new)' + ret;
      }
    );

    var versions = s.adoption.versions;
    renderColumns(
      document.getElementById('adoption'),
      s.adoption.weeks,
      function (w) {
        return versions.map(function (v) { return { n: w.versions[v] || 0, label: v }; });
      },
      SERIES_CLS,
      document.getElementById('adoption-inspect'),
      function (item) {
        var nonZero = item.parts.filter(function (p) { return p.n > 0; });
        if (!nonZero.length) return item.w.week + ': no reports';
        return item.w.week + ': ' + nonZero.map(function (p) { return p.label + ' (' + p.n + ')'; }).join(' · ');
      }
    );

    var legend = document.getElementById('adoption-legend');
    legend.replaceChildren.apply(
      legend,
      versions.map(function (v, i) {
        var sp = el('span');
        sp.append(el('i', 's-dot ' + SERIES_CLS[i % SERIES_CLS.length]), v);
        return sp;
      })
    );

    var ret = document.getElementById('retention');
    ret.replaceChildren(el('h3', '', 'Kept from the week before'));
    var recent = s.weeks.slice(-8).filter(function (w) { return w.last_week; });
    if (!recent.length) {
      ret.append(el('div', 's-empty', 'Not enough weeks yet.'));
    } else {
      var rlist = el('div', 's-rows');
      recent.forEach(function (w) {
        var share = pct(w.kept_from_last_week, w.last_week);
        var row = el('div', 's-row');
        var track = el('div', 's-track');
        var fill = el('div', 's-fill');
        fill.style.width = share + '%';
        track.append(fill);
        var val = el('div', 's-row-v', share + '%');
        val.append(el('small', '', w.kept_from_last_week + '/' + w.last_week));
        row.append(el('div', 's-row-k', w.week), track, val);
        rlist.append(row);
      });
      ret.append(rlist);
    }

    var order = ['latest', '1', '2', '3+'];
    var behind = {};
    order.forEach(function (k) {
      if (s.behind_latest && s.behind_latest[k]) behind[k] = s.behind_latest[k];
    });
    var bcard = breakdown('Versions behind the newest', behind, shown.installs, {
      latest: 'Newest (' + (s.latest_version || '—') + ')',
      1: 'One behind',
      2: 'Two behind',
      '3+': 'Three or more',
    });
    bcard.id = 'behind';
    document.getElementById('behind').replaceWith(bcard);

    var fleetSub = document.getElementById('fleet-sub');
    if (fleetSub) {
      fleetSub.textContent = 'Core anonymous attributes across ' + shown.installs + ' install' + (shown.installs === 1 ? '' : 's') + ' in ' + shown.week + '.';
    }
    var grid = document.getElementById('breakdowns');
    grid.replaceChildren();
    var basicKeys = ['version', 'channel', 'edition', 'platform', 'arch', 'variant', 'drives', 'age'];
    basicKeys.forEach(function (key) {
      var rename = key === 'edition' ? EDITION_NAMES : key === 'channel' ? CHANNEL_NAMES : null;
      grid.append(breakdown(NAMES[key] || key, shown[key], shown.installs, rename));
    });

    var det = document.getElementById('details');
    det.replaceChildren();
    var base = shown.details_installs;
    document.getElementById('details-title').textContent =
      'Opt-in usage details from ' + base + ' install' + (base === 1 ? '' : 's') + ' that turned them on in ' + shown.week + '.';
    det.append(breakdown(NAMES.features, shown.features, shown.features_installs, FEATURE_NAMES));
    Object.entries(shown.details || {}).forEach(function (pair) {
      var key = pair[0];
      var counts = pair[1];
      det.append(breakdown(NAMES[key] || key, counts, base, key === 'features' ? FEATURE_NAMES : null));
    });

    var h = document.getElementById('health');
    h.replaceChildren();
    var theadBar = el('div', 's-table-head');
    theadBar.append(
      el('h3', '', 'Reports taken and refused (last 14 days)'),
      el('span', 's-card-note', s.health.last_report ? 'Last report: ' + s.health.last_report : 'No report taken yet.')
    );
    h.append(theadBar);

    var days = s.health.days || [];
    var totalAccepted = 0;
    var totalRefused = 0;
    var reasonSet = {};
    days.forEach(function (d) {
      totalAccepted += d.accepted || 0;
      Object.keys(d).forEach(function (k) {
        if (k !== 'day' && k !== 'accepted') {
          reasonSet[k] = true;
          totalRefused += d[k] || 0;
        }
      });
    });

    var ratePill = document.getElementById('health-rate-pill');
    if (ratePill) {
      var total = totalAccepted + totalRefused;
      if (total > 0) {
        var rate = pct(totalAccepted, total);
        ratePill.textContent = rate + '% accepted (' + totalAccepted + '/' + total + ')';
        ratePill.className = 's-health-pill ' + (totalRefused === 0 ? 'is-ok' : 'is-warn');
      } else {
        ratePill.textContent = 'No traffic in 14 days';
        ratePill.className = 's-health-pill';
      }
    }

    if (!days.length) {
      h.append(el('div', 's-table-empty', 'Nothing counted in the last 14 days yet.'));
      return;
    }

    var reasons = Object.keys(reasonSet).sort();
    var wrap = el('div', 's-table-wrap');
    var table = el('table', 's-table');
    var thead = el('thead');
    var hrow = el('tr');
    var thDay = el('th', '', 'Day');
    thDay.scope = 'col';
    var thTaken = el('th', 'num', 'Taken');
    thTaken.scope = 'col';
    hrow.append(thDay, thTaken);
    reasons.forEach(function (r) {
      var th = el('th', 'num', r);
      th.scope = 'col';
      hrow.append(th);
    });
    thead.append(hrow);

    var tbody = el('tbody');
    days.slice().reverse().forEach(function (d) {
      var tr = el('tr');
      tr.append(el('td', '', d.day), el('td', 'num is-ok', String(d.accepted || 0)));
      reasons.forEach(function (r) {
        var n = d[r] || 0;
        tr.append(el('td', 'num' + (n ? ' is-bad' : ''), String(n)));
      });
      tbody.append(tr);
    });
    table.append(thead, tbody);
    wrap.append(table);
    h.append(wrap);
  }

  function load() {
    var refreshBtn = document.getElementById('refresh-btn');
    if (refreshBtn) refreshBtn.disabled = true;
    var q = new URLSearchParams();
    ['channel', 'edition', 'version'].forEach(function (k) {
      var v = field(k).value;
      if (v) q.set(k, v);
    });
    return fetch('api/summary?' + q.toString(), { cache: 'no-store' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(render)
      .catch(function (e) {
        var sub = document.getElementById('sub');
        sub.textContent = 'The summary could not be loaded: ' + e.message;
        sub.classList.add('is-err');
      })
      .finally(function () {
        if (refreshBtn) refreshBtn.disabled = false;
      });
  }

  document.getElementById('channel-pills').addEventListener('click', function (e) {
    var btn = e.target.closest('.s-seg-btn');
    if (!btn) return;
    field('channel').value = btn.dataset.channel;
    syncChannelPills(btn.dataset.channel);
    load();
  });

  document.getElementById('filters').addEventListener('change', load);

  var resetBtn = document.getElementById('reset-filters');
  if (resetBtn) {
    resetBtn.addEventListener('click', function () {
      field('channel').value = 'release';
      field('edition').value = '';
      field('version').value = '';
      syncChannelPills('release');
      load();
    });
  }

  var refreshBtn = document.getElementById('refresh-btn');
  if (refreshBtn) refreshBtn.addEventListener('click', load);

  var exportBtn = document.getElementById('export-btn');
  if (exportBtn) {
    exportBtn.addEventListener('click', function () {
      if (!lastSummary) return;
      var blob = new Blob([JSON.stringify(lastSummary, null, 2)], { type: 'application/json' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'kiboto-telemetry-' + (lastSummary.generated || 'summary') + '.json';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    });
  }

  load();
})();
