import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

const app = new App({ name: 'EDW Publisher Studio', version: '0.2.0' }, {});

let state = null;
let activeTab = 'desktop'; // desktop | mobile | blocks | markdown | revisions
let busyMessage = '';
let toastMessage = '';
let toastKind = 'info';
let dragFromPos = null;
let hostCaps = {};

function esc(val) {
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function showToast(msg, kind = 'info') {
  toastMessage = msg;
  toastKind = kind;
  render();
  setTimeout(() => {
    if (toastMessage === msg) {
      toastMessage = '';
      render();
    }
  }, 4200);
}

function buildSrcDoc(rawHtml, baseOrigin) {
  if (!rawHtml) {
    return '<!doctype html><html><body style="font-family:sans-serif;padding:24px;color:#64748b;">Предпросмотр пуст.</body></html>';
  }
  const baseTag = baseOrigin ? `<base href="${esc(baseOrigin.replace(/\/$/, ''))}/">` : '';
  if (/<head\b[^>]*>/i.test(rawHtml)) {
    return rawHtml.replace(/<head\b[^>]*>/i, (m) => `${m}${baseTag}`);
  }
  return `<!doctype html><html><head><meta charset="utf-8">${baseTag}</head><body>${rawHtml}</body></html>`;
}

function blockSnippet(b) {
  const d = (b && b.data) || {};
  if (d.title) return String(d.title).slice(0, 90);
  if (d.text) return String(d.text).replace(/\s+/g, ' ').slice(0, 90);
  if (d.html) return String(d.html).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 90);
  if (d.form_slug) return `form: ${d.form_slug}`;
  if (d.data_mart_id) return `DataMart #${d.data_mart_id} (${d.template_name || 'data_mart'})`;
  if (Array.isArray(d.items) && d.items.length) {
    const first = d.items[0];
    return `${d.items.length} эл. · ${first.title || first.role || first.question || first.label || ''}`.slice(0, 90);
  }
  return JSON.stringify(d).slice(0, 80);
}

const QUICK_BLOCK_PRESETS = {
  callout: {
    label: 'Акцентная врезка (callout)',
    data: { style: 'accent', title: 'Ключевой тезис', text: 'Краткая выжимка для читателей и поисковых ассистентов.' },
  },
  feature_cards: {
    label: 'Сетка карточек преимуществ (feature_cards)',
    data: {
      title: 'Ключевые преимущества',
      columns: '3',
      items: [
        { badge: '01', icon: 'fa-check-circle', title: 'Единое ядро данных', text: 'Работа поверх PostgreSQL и витрин DataMart.' },
        { badge: '02', icon: 'fa-shield', title: 'Безопасный выпуск', text: 'Теневые ревизии и предпусковой контроль.' },
        { badge: '03', icon: 'fa-code', title: 'Готовность к GEO', text: 'Автоматические зеркала *.md и Schema.org.' },
      ],
    },
  },
  comparison_table: {
    label: 'Сравнительная таблица (comparison_table)',
    data: {
      title: 'Спецификация',
      headers: ['Параметр', 'Значение'],
      rows: [
        { cells: ['СУБД', 'PostgreSQL 16'], highlight: true },
        { cells: ['Лицензия', 'BSD-3-Clause'], highlight: false },
      ],
    },
  },
  step_timeline: {
    label: 'Этапы процесса (step_timeline)',
    data: {
      title: 'Этапы внедрения',
      items: [
        { step: '01', badge: 'Старт', title: 'Настройка модели', text: 'Определение рубрик и витрин данных.' },
        { step: '02', badge: 'ОПЭ', title: 'Публикация', text: 'Проверка preflight и выпуск в прод.' },
      ],
    },
  },
  faq: {
    label: 'Вопросы и ответы (faq)',
    data: {
      title: 'Частые вопросы',
      items: [
        { question: 'Как работает предпросмотр ревизий?', answer: 'Через подписанный токен /preview/ без изменения живой страницы.' },
      ],
    },
  },
};

function targetArgs() {
  if (!state || state.mode !== 'entity') return {};
  const t = state.entity || {};
  if (state.entity_kind === 'page') return { page_id: t.id, path: t.path };
  if (state.entity_kind === 'person') return { person_id: t.id, slug: t.slug };
  return { publication_id: t.id };
}

async function callStudioTool(toolName, args, loadingLabel) {
  try {
    busyMessage = loadingLabel || `Выполнение ${toolName}…`;
    render();
    const res = await app.callServerTool({ name: toolName, arguments: args || {} });
    busyMessage = '';
    if (res && res.isError) {
      const txt = (res.content && res.content[0] && res.content[0].text) || 'Ошибка выполнения инструмента';
      showToast(txt, 'danger');
      return null;
    }
    return res && res.structuredContent ? res.structuredContent : {};
  } catch (err) {
    busyMessage = '';
    showToast(`Ошибка: ${err && err.message ? err.message : String(err)}`, 'danger');
    return null;
  }
}

async function refreshEntity(extraArgs = {}) {
  const args = { ...targetArgs(), ...extraArgs };
  const sc = await callStudioTool('publisher_open_studio', args, 'Обновление студии…');
  if (sc && sc.ok !== false) {
    state = sc;
    render();
  }
}

async function openExternalUrl(url) {
  if (!url) return;
  try {
    await app.openLink({ url });
  } catch (_e) {
    window.open(url, '_blank', 'noopener');
  }
}

function renderLoading(args) {
  const root = document.getElementById('app');
  if (!root) return;
  const label = (args && (args.path || args.slug || args.publication_id || args.revision_id)) || 'портал';
  root.innerHTML = `
    <div class="studio-shell">
      <div class="card">
        <div class="loading-row">
          <span class="spinner"></span>
          <span>Загрузка EDW Publisher Studio (${esc(label)})…</span>
        </div>
      </div>
    </div>
  `;
}

function renderDashboard() {
  const health = state.health || {};
  const pages = state.pages || [];
  const persons = state.persons || [];
  const pubs = state.publications || [];
  const staged = state.staged_revisions || [];
  const policy = state.mcp_publish_policy || 'draft_only';

  const scoreCls = (health.health_score ?? 100) >= 90 ? 'pill--ok' : ((health.health_score ?? 100) >= 75 ? 'pill--warn' : 'pill--err');

  return `
    <div class="card mb-10">
      <div class="toolbar">
        <div>
          <h1 class="title">EDW Publisher Studio</h1>
          <div class="subtitle">Интерактивный холст страниц, профилей CV, теневых ревизий и GEO-контроля</div>
        </div>
        <div class="pills">
          <span class="pill ${scoreCls}">Здоровье сайта: ${esc(health.health_score ?? 100)}/100</span>
          <span class="pill">Средний GEO: ${esc(health.average_geo_score ?? 100)}/100</span>
          <span class="pill ${policy === 'allow_publish' ? 'pill--ok' : 'pill--warn'}">MCP: ${esc(policy)}</span>
          <button class="btn" data-action="reload-dashboard">↻ Обновить</button>
        </div>
      </div>
      ${staged.length ? `
        <div class="banner banner--warn mt-8">
          <div><strong>Ожидают утверждения (${staged.length} теневых ревизий):</strong></div>
          <div class="list-compact mt-6">
            ${staged.map((r) => `
              <div class="row-item">
                <span><code>Rev #${esc(r.revision_number)}</code> (${esc(r.entity_kind)} #${esc(r.entity_id)}) — ${esc(r.comment || r.operation)}</span>
                <button class="btn btn--sm btn--primary" data-open-rev="${esc(r.id)}">Открыть ревизию →</button>
              </div>
            `).join('')}
          </div>
        </div>
      ` : ''}
    </div>

    <div class="grid-2">
      <div class="card">
        <h2 class="section-title">Разделы сайта (Pages · ${pages.length})</h2>
        <div class="list-scroll">
          ${pages.map((p) => `
            <div class="row-item">
              <div>
                <div class="item-main">${esc(p.title)}</div>
                <div class="item-sub"><code>${esc(p.path)}</code> · ${p.is_published ? 'опубликована' : 'черновик'}</div>
              </div>
              <button class="btn btn--sm" data-open-page="${esc(p.path)}">Открыть</button>
            </div>
          `).join('') || '<div class="empty">Нет страниц</div>'}
        </div>
      </div>

      <div class="card">
        <h2 class="section-title">Команда и профили CV (${persons.length})</h2>
        <div class="list-scroll">
          ${persons.map((pe) => `
            <div class="row-item">
              <div>
                <div class="item-main">${esc(pe.name)}</div>
                <div class="item-sub"><code>/komanda/${esc(pe.slug)}/</code> · ${esc(pe.position || '')}</div>
              </div>
              <button class="btn btn--sm" data-open-person="${esc(pe.slug)}">Открыть</button>
            </div>
          `).join('') || '<div class="empty">Нет профилей</div>'}
        </div>

        <h2 class="section-title mt-12">Свежие публикации (${pubs.length})</h2>
        <div class="list-scroll">
          ${pubs.map((pu) => `
            <div class="row-item">
              <div>
                <div class="item-main">${esc(pu.title)}</div>
                <div class="item-sub"><code>#${esc(pu.id)}</code> · ${esc(pu.status)}</div>
              </div>
              <button class="btn btn--sm" data-open-pub="${esc(pu.id)}">Открыть</button>
            </div>
          `).join('') || '<div class="empty">Нет публикаций</div>'}
        </div>
      </div>
    </div>
  `;
}

function renderEntityStudio() {
  const ent = state.entity || {};
  const pf = state.preflight || {};
  const blocks = state.blocks || [];
  const revs = state.revisions || [];
  const activeRev = state.active_revision || null;
  const policy = state.mcp_publish_policy || 'draft_only';
  const title = ent.title || ent.name || `#${ent.id}`;
  const pathLabel = ent.path || ent.url || '';

  const pfCls = pf.passed ? 'pill--ok' : 'pill--err';
  const geoCls = (pf.geo_score ?? 100) >= 90 ? 'pill--ok' : 'pill--warn';

  let tabBody = '';
  if (activeTab === 'desktop' || activeTab === 'mobile') {
    const isMobile = activeTab === 'mobile';
    tabBody = `
      <div class="viewport-wrap ${isMobile ? 'viewport-wrap--mobile' : 'viewport-wrap--desktop'}">
        <div class="viewport-bar">
          <span>${isMobile ? '📱 iPhone 15 Pro Max (430 × 932 px)' : '🖥 Desktop (широкий адаптивный экран)'}</span>
          <span>${activeRev ? `Предпросмотр ревизии Rev #${esc(activeRev.revision_number)} (${esc(activeRev.state)})` : 'Текущая версия'}</span>
        </div>
        <div class="iframe-holder ${isMobile ? 'iframe-holder--mobile' : 'iframe-holder--desktop'}">
          <iframe id="studio-preview-frame" sandbox="allow-same-origin" title="Предпросмотр страницы"></iframe>
        </div>
      </div>
    `;
  } else if (activeTab === 'blocks') {
    const presetOpts = Object.entries(QUICK_BLOCK_PRESETS)
      .map(([k, v]) => `<option value="${esc(k)}">${esc(v.label)}</option>`)
      .join('');
    tabBody = `
      <div class="blocks-toolbar">
        <div class="subtitle">Перетаскивайте карточки мышкой или кнопками ▲/▼. Изменения сразу сохраняются в ревизию.</div>
        <div class="insert-bar">
          <select id="quick-block-select" class="select">${presetOpts}</select>
          <button class="btn btn--primary btn--sm" data-action="insert-preset">+ Добавить секцию</button>
        </div>
      </div>
      <div class="blocks-list">
        ${blocks.map((b, idx) => `
          <div class="block-card" draggable="true" data-block-pos="${idx}">
            <div class="block-card__left">
              <span class="drag-handle" title="Перетащить блок">⋮⋮</span>
              <span class="pos-badge">#${idx}</span>
              <div>
                <div class="block-type"><code>${esc(b.block_type)}</code>${b.id ? ` <span class="muted">(id=${esc(b.id)})</span>` : ''}</div>
                <div class="block-snippet">${esc(blockSnippet(b))}</div>
              </div>
            </div>
            <div class="block-card__actions">
              <button class="btn btn--sm" data-move-from="${idx}" data-move-to="${idx - 1}" ${idx === 0 ? 'disabled' : ''} title="Поднять выше">▲</button>
              <button class="btn btn--sm" data-move-from="${idx}" data-move-to="${idx + 1}" ${idx === blocks.length - 1 ? 'disabled' : ''} title="Опустить ниже">▼</button>
              ${hostCaps.updateModelContext ? `<button class="btn btn--sm" data-attach-block="${idx}" title="Прикрепить блок в контекст следующего сообщения ИИ">💬 В чат</button>` : ''}
              <button class="btn btn--sm btn--danger" data-delete-pos="${idx}" title="Удалить блок">🗑</button>
            </div>
          </div>
        `).join('') || '<div class="empty">У объекта пока нет контент-блоков.</div>'}
      </div>
    `;
  } else if (activeTab === 'markdown') {
    const errs = pf.errors || [];
    const warns = pf.warnings || [];
    const m = pf.metrics || {};
    tabBody = `
      <div class="grid-2">
        <div class="card card--inner">
          <h3 class="section-title">Предпусковой аудит (Preflight &amp; Schema.org)</h3>
          <div class="pills mb-8">
            <span class="pill ${pfCls}">Preflight: ${esc(pf.preflight_score ?? 100)}/100</span>
            <span class="pill ${geoCls}">GEO: ${esc(pf.geo_score ?? 100)}/100</span>
            <span class="pill">Картинок: ${esc(m.images_checked ?? 0)}</span>
            <span class="pill">Ссылок: ${esc(m.internal_links_checked ?? 0)}</span>
            <span class="pill">H1: ${esc(m.h1_count ?? 0)}</span>
          </div>
          <div class="subtitle mb-8">Узлы <code>@graph</code>: ${(m.jsonld_types || []).map((t) => `<code>${esc(t)}</code>`).join(', ') || '—'}</div>
          ${errs.map((e) => `<div class="issue issue--err">✗ ${esc(e)}</div>`).join('')}
          ${warns.map((w) => `<div class="issue issue--warn">⚠ ${esc(w)}</div>`).join('')}
          ${!errs.length && !warns.length ? '<div class="issue issue--ok">✓ Замечаний по вёрстке, медиафайлам, внутренним ссылкам и GEO нет.</div>' : ''}
        </div>
        <div class="card card--inner">
          <h3 class="section-title">Машиночитаемое зеркало (<code>*.md</code> для LLM)</h3>
          <pre class="md-box">${esc(state.preview_markdown || '')}</pre>
        </div>
      </div>
    `;
  } else if (activeTab === 'revisions') {
    tabBody = `
      <div class="list-scroll" style="max-height:520px;">
        ${revs.map((r) => `
          <div class="row-item">
            <div>
              <div class="item-main">
                <code>Rev #${esc(r.revision_number)}</code>
                <span class="pill ${r.state === 'applied' ? 'pill--ok' : (r.state === 'staged' ? 'pill--warn' : '')}">${esc(r.state)}</span>
                <span>${esc(r.operation)}</span>
                <span class="muted">(${esc(r.actor_name || 'system')})</span>
              </div>
              <div class="item-sub">${esc(r.comment || '')} · блоков: ${esc(r.blocks_count)} · ${esc(r.created_at ? r.created_at.slice(0, 19).replace('T', ' ') : '')}</div>
            </div>
            <div class="pills">
              <button class="btn btn--sm" data-open-rev="${esc(r.id)}">Превью в студии</button>
              <button class="btn btn--sm btn--primary" data-apply-rev="${esc(r.id)}">${r.state === 'staged' ? '✓ Утвердить' : '↺ Откатить сюда'}</button>
            </div>
          </div>
        `).join('') || '<div class="empty">История ревизий для этого объекта пока пуста.</div>'}
      </div>
    `;
  }

  return `
    <div class="card mb-10">
      <div class="toolbar">
        <div class="toolbar-left">
          <button class="btn btn--sm" data-action="back-dashboard">← Все разделы</button>
          <div>
            <h1 class="title">${esc(title)}</h1>
            <div class="subtitle"><code>${esc(state.entity_kind)} #${esc(ent.id)}</code> · <code>${esc(pathLabel)}</code></div>
          </div>
        </div>
        <div class="pills">
          <span class="pill ${pfCls}">Preflight ${esc(pf.preflight_score ?? 100)}/100</span>
          <span class="pill ${geoCls}">GEO ${esc(pf.geo_score ?? 100)}/100</span>
          <span class="pill ${policy === 'allow_publish' ? 'pill--ok' : 'pill--warn'}">${esc(policy)}</span>
          <button class="btn btn--sm" data-action="refresh-entity">↻</button>
          ${state.preview_url ? `<button class="btn btn--sm" data-open-url="${esc(state.preview_url)}">Открыть /preview/ ↗</button>` : ''}
        </div>
      </div>

      ${activeRev ? `
        <div class="banner banner--warn mt-8">
          <div>
            <strong>Просмотр ревизии <code>Rev #${esc(activeRev.revision_number)}</code> (${esc(activeRev.state)}):</strong>
            ${esc(activeRev.comment || activeRev.operation)}
          </div>
          <div class="pills">
            <button class="btn btn--sm" data-action="view-live">Сравнить с живой версией</button>
            ${policy === 'allow_publish' ? `<button class="btn btn--sm btn--primary" data-apply-rev="${esc(activeRev.id)}">✓ Применить на сайт</button>` : ''}
          </div>
        </div>
      ` : ''}

      <div class="tabs mt-10">
        <button class="tab ${activeTab === 'desktop' ? 'is-active' : ''}" data-tab="desktop">🖥 Desktop</button>
        <button class="tab ${activeTab === 'mobile' ? 'is-active' : ''}" data-tab="mobile">📱 Mobile (430px)</button>
        <button class="tab ${activeTab === 'blocks' ? 'is-active' : ''}" data-tab="blocks">🧱 Блоки (${blocks.length})</button>
        <button class="tab ${activeTab === 'markdown' ? 'is-active' : ''}" data-tab="markdown">📄 Markdown &amp; GEO</button>
        <button class="tab ${activeTab === 'revisions' ? 'is-active' : ''}" data-tab="revisions">🕓 Ревизии (${revs.length})</button>
      </div>
    </div>

    <div class="card">
      ${tabBody}
    </div>
  `;
}

function wireEvents(root) {
  root.querySelectorAll('[data-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeTab = btn.getAttribute('data-tab');
      render();
    });
  });

  const backBtn = root.querySelector('[data-action="back-dashboard"]');
  if (backBtn) {
    backBtn.addEventListener('click', async () => {
      const sc = await callStudioTool('publisher_open_studio', {}, 'Загрузка списка разделов…');
      if (sc) {
        state = sc;
        render();
      }
    });
  }

  const reloadDash = root.querySelector('[data-action="reload-dashboard"]');
  if (reloadDash) {
    reloadDash.addEventListener('click', async () => {
      const sc = await callStudioTool('publisher_open_studio', {}, 'Обновление сводки портала…');
      if (sc) {
        state = sc;
        render();
      }
    });
  }

  const refreshBtn = root.querySelector('[data-action="refresh-entity"]');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', () => {
      const revExtra = state.active_revision ? { revision_id: state.active_revision.id } : {};
      refreshEntity(revExtra);
    });
  }

  const viewLiveBtn = root.querySelector('[data-action="view-live"]');
  if (viewLiveBtn) {
    viewLiveBtn.addEventListener('click', () => refreshEntity({}));
  }

  root.querySelectorAll('[data-open-page]').forEach((b) => {
    b.addEventListener('click', async () => {
      const sc = await callStudioTool('publisher_open_studio', { path: b.getAttribute('data-open-page') }, 'Открытие страницы…');
      if (sc) {
        state = sc;
        activeTab = 'desktop';
        render();
      }
    });
  });

  root.querySelectorAll('[data-open-person]').forEach((b) => {
    b.addEventListener('click', async () => {
      const sc = await callStudioTool('publisher_open_studio', { slug: b.getAttribute('data-open-person') }, 'Открытие профиля CV…');
      if (sc) {
        state = sc;
        activeTab = 'desktop';
        render();
      }
    });
  });

  root.querySelectorAll('[data-open-pub]').forEach((b) => {
    b.addEventListener('click', async () => {
      const sc = await callStudioTool('publisher_open_studio', { publication_id: Number(b.getAttribute('data-open-pub')) }, 'Открытие публикации…');
      if (sc) {
        state = sc;
        activeTab = 'desktop';
        render();
      }
    });
  });

  root.querySelectorAll('[data-open-rev]').forEach((b) => {
    b.addEventListener('click', async () => {
      const revId = Number(b.getAttribute('data-open-rev'));
      const sc = await callStudioTool('publisher_open_studio', { revision_id: revId }, `Открытие ревизии #${revId}…`);
      if (sc) {
        state = sc;
        activeTab = 'desktop';
        render();
      }
    });
  });

  root.querySelectorAll('[data-open-url]').forEach((b) => {
    b.addEventListener('click', () => openExternalUrl(b.getAttribute('data-open-url')));
  });

  root.querySelectorAll('[data-move-from]').forEach((b) => {
    b.addEventListener('click', async () => {
      const fromPos = Number(b.getAttribute('data-move-from'));
      const toPos = Number(b.getAttribute('data-move-to'));
      const res = await callStudioTool(
        'publisher_move_block',
        { ...targetArgs(), from_position: fromPos, to_position: toPos, comment: `Studio UI: блок #${fromPos} → #${toPos}` },
        'Перестановка блока…'
      );
      if (res) {
        showToast(res.staged ? 'Сохранено в теневую ревизию (draft_only)' : 'Порядок блоков обновлён', 'ok');
        await refreshEntity(res.staged && res.revision ? { revision_id: res.revision.id } : {});
      }
    });
  });

  root.querySelectorAll('[data-block-pos]').forEach((card) => {
    const pos = Number(card.getAttribute('data-block-pos'));
    card.addEventListener('dragstart', (ev) => {
      dragFromPos = pos;
      card.classList.add('is-dragging');
      if (ev.dataTransfer) ev.dataTransfer.effectAllowed = 'move';
    });
    card.addEventListener('dragend', () => {
      dragFromPos = null;
      card.classList.remove('is-dragging');
    });
    card.addEventListener('dragover', (ev) => {
      ev.preventDefault();
      card.classList.add('is-drop-target');
    });
    card.addEventListener('dragleave', () => card.classList.remove('is-drop-target'));
    card.addEventListener('drop', async (ev) => {
      ev.preventDefault();
      card.classList.remove('is-drop-target');
      if (dragFromPos === null || dragFromPos === pos) return;
      const fromPos = dragFromPos;
      dragFromPos = null;
      const res = await callStudioTool(
        'publisher_move_block',
        { ...targetArgs(), from_position: fromPos, to_position: pos, comment: `Studio drag: #${fromPos} → #${pos}` },
        'Перемещение блока…'
      );
      if (res) {
        showToast(res.staged ? 'Перемещение сохранено в теневую ревизию' : 'Блок перемещён', 'ok');
        await refreshEntity(res.staged && res.revision ? { revision_id: res.revision.id } : {});
      }
    });
  });

  root.querySelectorAll('[data-delete-pos]').forEach((b) => {
    b.addEventListener('click', async () => {
      const pos = Number(b.getAttribute('data-delete-pos'));
      const res = await callStudioTool(
        'publisher_delete_block',
        { ...targetArgs(), position: pos, comment: `Studio UI: удаление блока #${pos}` },
        'Удаление блока…'
      );
      if (res) {
        showToast(res.staged ? 'Удаление сохранено в теневую ревизию (можно откатить)' : 'Блок удалён (снимок ревизии сохранён)', 'ok');
        await refreshEntity(res.staged && res.revision ? { revision_id: res.revision.id } : {});
      }
    });
  });

  const insBtn = root.querySelector('[data-action="insert-preset"]');
  if (insBtn) {
    insBtn.addEventListener('click', async () => {
      const sel = root.querySelector('#quick-block-select');
      const key = sel ? sel.value : 'callout';
      const preset = QUICK_BLOCK_PRESETS[key];
      if (!preset) return;
      const res = await callStudioTool(
        'publisher_insert_block',
        { ...targetArgs(), block_type: key, data: preset.data, comment: `Studio UI: добавлена секция ${key}` },
        `Вставка секции ${key}…`
      );
      if (res) {
        showToast(res.staged ? `Секция ${key} добавлена в теневую ревизию` : `Секция ${key} добавлена`, 'ok');
        await refreshEntity(res.staged && res.revision ? { revision_id: res.revision.id } : {});
      }
    });
  }

  root.querySelectorAll('[data-attach-block]').forEach((b) => {
    b.addEventListener('click', async () => {
      const pos = Number(b.getAttribute('data-attach-block'));
      const blk = (state.blocks || [])[pos];
      if (!blk || !hostCaps.updateModelContext) return;
      const payloadText = JSON.stringify({
        target: targetArgs(),
        position: pos,
        block_id: blk.id,
        block_type: blk.block_type,
        data: blk.data,
      }, null, 2);
      await app.updateModelContext({
        content: [
          {
            type: 'text',
            text: `Выбран контент-блок #${pos} (${blk.block_type}) для точечной правки через publisher_patch_block:\n${payloadText}`,
            _meta: { 'com.google.antigravity/ui': { label: `Блок #${pos}: ${blk.block_type}` } },
          },
        ],
      });
      showToast(`Блок #${pos} (${blk.block_type}) прикреплён к следующему сообщению в чат`, 'ok');
    });
  });

  root.querySelectorAll('[data-apply-rev]').forEach((b) => {
    b.addEventListener('click', async () => {
      const revId = Number(b.getAttribute('data-apply-rev'));
      const res = await callStudioTool(
        'publisher_rollback_revision',
        { revision_id: revId, comment: `Studio UI: применение ревизии #${revId}` },
        `Применение ревизии #${revId}…`
      );
      if (res) {
        showToast(res.staged ? 'Подготовлена теневая ревизия на утверждение главреду' : `Ревизия #${revId} применена на сайт!`, 'ok');
        await refreshEntity({});
      }
    });
  });

  const frame = root.querySelector('#studio-preview-frame');
  if (frame && state && state.mode === 'entity') {
    frame.srcdoc = buildSrcDoc(state.preview_html || '', state.site_origin || '');
  }
}

function render() {
  const root = document.getElementById('app');
  if (!root) return;
  if (!state) {
    renderLoading({});
    return;
  }

  const busyBar = busyMessage ? `<div class="busy-bar"><span class="spinner"></span><span>${esc(busyMessage)}</span></div>` : '';
  const toastBar = toastMessage ? `<div class="toast toast--${esc(toastKind)}">${esc(toastMessage)}</div>` : '';
  const bodyHtml = state.mode === 'entity' ? renderEntityStudio() : renderDashboard();

  root.innerHTML = `<div class="studio-shell">${busyBar}${toastBar}${bodyHtml}</div>`;
  wireEvents(root);
}

app.ontoolinput = ({ arguments: args }) => {
  if (!state) renderLoading(args);
};

app.ontoolresult = (result) => {
  busyMessage = '';
  if (result && result.structuredContent) {
    state = result.structuredContent;
    render();
  }
};

app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

(async () => {
  await app.connect();
  hostCaps = app.getHostCapabilities() || {};
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
})();
