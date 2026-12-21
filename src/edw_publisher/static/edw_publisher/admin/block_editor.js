/* ==========================================================================
   EDW Publisher — Visual ContentBlock Editor for Django 6.1 Admin
   Covers all 24 built-in ContentBlock types + universal schema fallback,
   two-way JSONField synchronization, WYSIWYG/HTML rich_text editor,
   django-filer modal media browser + direct WebP upload, and block reordering.
   ========================================================================== */
(function () {
  'use strict';

  const CONTEXT_URL = '/api/publisher/editorial/block-editor-context/';
  const MEDIA_LIB_URL = '/api/publisher/editorial/media-library/';
  const MEDIA_UPLOAD_URL = '/api/publisher/editorial/media-upload/';
  const ENTITY_SEARCH_URL = '/api/publisher/editorial/entity-ref-search/';

  const CTX = {
    loaded: false,
    loadingPromise: null,
    schemasByType: new Map(),
    datamarts: [],
    forms: [],
    polls: [],
    persons: [],
    files: new Map(),
    entities: new Map(),
  };

  const TYPE_LABELS = {
    rich_text: 'Текст (HTML / WYSIWYG)',
    markdown: 'Текст (Markdown)',
    figure: 'Изображение',
    gallery: 'Галерея изображений',
    file_attachments: 'Файлы для скачивания',
    embed: 'Видео / карта по ссылке',
    metrics_kpi: 'Ключевые показатели (KPI)',
    callout: 'Акцентная врезка',
    datamart_embed: 'Витрина данных EDW',
    faq: 'Вопросы и ответы (FAQ)',
    lead_form: 'Баннер обратной связи (CTA)',
    related_incut: 'Врезка «Читайте также»',
    official_comment: 'Официальный комментарий',
    expert_quote: 'Цитата эксперта',
    poll_embed: 'Опрос читателей',
    form_embed: 'Форма (Дизайнер форм)',
    cv_experience: 'CV: Опыт и роли в проектах',
    cv_credentials: 'CV: Патенты и свидетельства Реестра ПО',
    cv_education: 'CV: Образование и публикации',
    feature_cards: 'Секция: Сетка карточек преимуществ',
    comparison_table: 'Секция: Сравнительная таблица',
    step_timeline: 'Секция: Этапы и процесс',
    doc_links: 'Секция: Документы, репозитории и ссылки',
    video: 'Секция: Видеоплеер и демо-витрина',
  };

  const ALLOWED_KEYS = {
    rich_text: ['html'],
    markdown: ['text'],
    figure: ['file_id', 'caption', 'author', 'alt', 'align'],
    gallery: ['title', 'items'],
    file_attachments: ['title', 'items'],
    embed: ['provider', 'url', 'title', 'caption'],
    metrics_kpi: ['title', 'items'],
    callout: ['style', 'title', 'text'],
    datamart_embed: ['data_mart_id', 'title', 'limit', 'view', 'ordering', 'template_name', 'show_tree', 'date_filter', 'date_label', 'grid_class'],
    faq: ['title', 'items'],
    lead_form: ['title', 'text', 'button'],
    related_incut: ['publication_ids', 'side', 'title'],
    official_comment: ['origin_name', 'text', 'origin_url', 'logo_file_id', 'bind_to', 'person_id'],
    expert_quote: ['text', 'person_id', 'name', 'position'],
    poll_embed: ['poll_id', 'title'],
    form_embed: ['form_slug', 'title'],
    cv_experience: ['title', 'items'],
    cv_credentials: ['title', 'items'],
    cv_education: ['title', 'items'],
    feature_cards: ['title', 'subtitle', 'columns', 'items'],
    comparison_table: ['title', 'caption', 'headers', 'rows'],
    step_timeline: ['title', 'subtitle', 'items'],
    doc_links: ['title', 'text', 'items'],
    video: [
      'file_id', 'video_url', 'poster_file_id', 'aspect', 'layout', 'anchor',
      'badge', 'title', 'subtitle', 'caption', 'duration', 'upload_date',
      'chapters', 'youtube_url', 'vk_url', 'rutube_url', 'repo_url', 'repo_label',
    ],
  };

  function getCsrfToken() {
    const inp = document.querySelector('input[name="csrfmiddlewaretoken"]');
    if (inp && inp.value) return inp.value;
    const m = document.cookie.match(/(?:^|;\s*)[A-Za-z0-9_]*csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  function isTemplateRow(node) {
    if (!node) return true;
    const id = node.id || '';
    if (id.includes('__prefix__') || node.classList.contains('empty-form')) return true;
    return Boolean(node.closest && node.closest('.empty-form'));
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v === undefined || v === null) return;
        if (k === 'className') node.className = v;
        else if (k === 'textContent') node.textContent = v;
        else if (k === 'innerHTML') node.innerHTML = v;
        else if (k.startsWith('on') && typeof v === 'function') {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else {
          node.setAttribute(k, String(v));
        }
      });
    }
    if (children != null) {
      const list = Array.isArray(children) ? children : [children];
      list.forEach((ch) => {
        if (ch == null) return;
        node.appendChild(typeof ch === 'string' ? document.createTextNode(ch) : ch);
      });
    }
    return node;
  }

  function collectInitialIdsFromDom() {
    const fileIds = new Set();
    const entityIds = new Set();
    document.querySelectorAll('.inline-related textarea[name$="-data"]').forEach((ta) => {
      if (isTemplateRow(ta)) return;
      try {
        const d = JSON.parse(ta.value || '{}');
        if (!d || typeof d !== 'object') return;
        ['file_id', 'poster_file_id', 'logo_file_id'].forEach((fk) => {
          if (Number.isInteger(Number(d[fk])) && Number(d[fk]) > 0) fileIds.add(Number(d[fk]));
        });
        if (Array.isArray(d.items)) {
          d.items.forEach((it) => {
            if (it && Number(it.file_id) > 0) fileIds.add(Number(it.file_id));
            if (it && Number(it.project_entity_id) > 0) entityIds.add(Number(it.project_entity_id));
          });
        }
        if (Array.isArray(d.publication_ids)) {
          d.publication_ids.forEach((pid) => {
            if (Number(pid) > 0) entityIds.add(Number(pid));
          });
        }
      } catch (_) {
        // ignore invalid JSON on initial scan
      }
    });
    return {
      fileIds: Array.from(fileIds),
      entityIds: Array.from(entityIds),
    };
  }

  function ensureContextLoaded() {
    if (CTX.loaded) return Promise.resolve(CTX);
    if (CTX.loadingPromise) return CTX.loadingPromise;
    const { fileIds, entityIds } = collectInitialIdsFromDom();
    const qs = new URLSearchParams();
    if (fileIds.length) qs.set('file_ids', fileIds.join(','));
    if (entityIds.length) qs.set('entity_ids', entityIds.join(','));
    const url = qs.toString() ? CONTEXT_URL + '?' + qs.toString() : CONTEXT_URL;

    CTX.loadingPromise = fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data && data.ok) {
          (data.schemas || []).forEach((s) => CTX.schemasByType.set(s.block_type, s));
          CTX.datamarts = data.datamarts || [];
          CTX.forms = data.forms || [];
          CTX.polls = data.polls || [];
          CTX.persons = data.persons || [];
          Object.entries(data.files || {}).forEach(([k, v]) => CTX.files.set(Number(k), v));
          Object.entries(data.entities || {}).forEach(([k, v]) => CTX.entities.set(Number(k), v));
        }
        CTX.loaded = true;
        return CTX;
      })
      .catch(() => {
        CTX.loaded = true;
        return CTX;
      });
    return CTX.loadingPromise;
  }

  async function ensureFileMeta(fileId) {
    const id = Number(fileId);
    if (!id || id <= 0) return null;
    if (CTX.files.has(id)) return CTX.files.get(id);
    try {
      const resp = await fetch(MEDIA_LIB_URL + '?ids=' + id, {
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
      });
      if (!resp.ok) return null;
      const data = await resp.json();
      if (data && data.files && data.files[String(id)]) {
        CTX.files.set(id, data.files[String(id)]);
        return data.files[String(id)];
      }
    } catch (_) {
      // ignore
    }
    return null;
  }

  function defaultDataForType(type, prevData) {
    const prev = prevData && typeof prevData === 'object' ? prevData : {};
    switch (type) {
      case 'rich_text':
        return { html: typeof prev.html === 'string' ? prev.html : (prev.text ? '<p>' + prev.text + '</p>' : '') };
      case 'markdown':
        return { text: typeof prev.text === 'string' ? prev.text : '' };
      case 'figure':
        return { file_id: prev.file_id || null, align: prev.align || 'wide', caption: prev.caption || '', alt: prev.alt || '', author: prev.author || '' };
      case 'gallery':
        return { title: prev.title || '', layout: prev.layout || 'showcase', items: Array.isArray(prev.items) ? prev.items : [] };
      case 'file_attachments':
        return { title: prev.title || '', items: Array.isArray(prev.items) ? prev.items : [] };
      case 'embed':
        return { provider: prev.provider || 'vk_video', url: prev.url || '', title: prev.title || '', caption: prev.caption || '' };
      case 'metrics_kpi':
        return { title: prev.title || '', items: Array.isArray(prev.items) && prev.items.length ? prev.items : [{ value: '', unit: '', label: '', note: '' }] };
      case 'callout':
        return { style: prev.style || 'info', title: prev.title || '', text: prev.text || '' };
      case 'datamart_embed':
        return {
          data_mart_id: prev.data_mart_id || (CTX.datamarts[0] ? CTX.datamarts[0].id : null),
          title: prev.title || '',
          view: prev.view || 'tile',
          template_name: prev.template_name || 'data_mart',
          show_tree: prev.show_tree !== undefined ? Boolean(prev.show_tree) : true,
          date_filter: prev.date_filter || '',
          date_label: prev.date_label || '',
          limit: prev.limit || null,
          ordering: prev.ordering || '',
          grid_class: prev.grid_class || '',
        };
      case 'faq':
        return { title: prev.title || '', items: Array.isArray(prev.items) && prev.items.length ? prev.items : [{ question: '', answer: '' }] };
      case 'lead_form':
        return { title: prev.title || '', text: prev.text || '', button: prev.button || 'Обсудить проект' };
      case 'related_incut':
        return { title: prev.title || 'Читайте также', side: prev.side || 'auto', publication_ids: Array.isArray(prev.publication_ids) ? prev.publication_ids : [] };
      case 'official_comment':
        return { origin_name: prev.origin_name || '', text: prev.text || '', origin_url: prev.origin_url || '', logo_file_id: prev.logo_file_id || null, person_id: prev.person_id || null, bind_to: prev.bind_to || '' };
      case 'expert_quote':
        return { text: prev.text || '', person_id: prev.person_id || null, name: prev.name || '', position: prev.position || '' };
      case 'poll_embed':
        return { poll_id: prev.poll_id || (CTX.polls[0] ? CTX.polls[0].id : null), title: prev.title || '' };
      case 'form_embed':
        return { form_slug: prev.form_slug || (CTX.forms[0] ? CTX.forms[0].slug : ''), title: prev.title || '' };
      case 'cv_experience':
        return { title: prev.title || '', items: Array.isArray(prev.items) && prev.items.length ? prev.items : [{ period: '', role: '', organization: '', summary: '', highlights: [], project_entity_id: null, project_url: '', project_label: '' }] };
      case 'cv_credentials':
        return { title: prev.title || '', items: Array.isArray(prev.items) && prev.items.length ? prev.items : [{ kind: 'software_registry', title: '', number: '', issuer: '', year: '', role: '', url: '', file_id: null }] };
      case 'cv_education':
        return { title: prev.title || '', items: Array.isArray(prev.items) && prev.items.length ? prev.items : [{ kind: 'education', title: '', organization: '', year: '', details: '', url: '' }] };
      case 'feature_cards':
        return { title: prev.title || '', subtitle: prev.subtitle || '', columns: prev.columns || '3', items: Array.isArray(prev.items) && prev.items.length ? prev.items : [{ badge: '', icon: '', title: '', text: '', tags: [], url: '', link_label: '' }] };
      case 'comparison_table':
        return {
          title: prev.title || '',
          caption: prev.caption || '',
          headers: Array.isArray(prev.headers) && prev.headers.length ? prev.headers : ['Критерий', 'Вариант А', 'Вариант Б'],
          rows: Array.isArray(prev.rows) && prev.rows.length ? prev.rows : [{ cells: ['', '', ''], highlight: false }],
        };
      case 'step_timeline':
        return { title: prev.title || '', subtitle: prev.subtitle || '', items: Array.isArray(prev.items) && prev.items.length ? prev.items : [{ step: '01', badge: '', title: '', text: '' }] };
      case 'doc_links':
        return { title: prev.title || '', text: prev.text || '', items: Array.isArray(prev.items) && prev.items.length ? prev.items : [{ title: '', url: '', file_id: null, icon: '', badge: '' }] };
      case 'video':
        return {
          file_id: prev.file_id || null,
          video_url: prev.video_url || '',
          poster_file_id: prev.poster_file_id || null,
          aspect: prev.aspect || '16:9',
          layout: prev.layout || 'auto',
          anchor: prev.anchor || '',
          badge: prev.badge || '',
          title: prev.title || '',
          subtitle: prev.subtitle || '',
          caption: prev.caption || '',
          duration: prev.duration || '',
          upload_date: prev.upload_date || '',
          chapters: Array.isArray(prev.chapters) ? prev.chapters : [],
          vk_url: prev.vk_url || '',
          rutube_url: prev.rutube_url || '',
          youtube_url: prev.youtube_url || '',
          repo_url: prev.repo_url || '',
          repo_label: prev.repo_label || '',
        };
      default: {
        const schema = CTX.schemasByType.get(type);
        if (!schema || !schema.fields) return { ...prev };
        const clean = {};
        Object.entries(schema.fields).forEach(([fk, fm]) => {
          if (prev[fk] !== undefined) clean[fk] = prev[fk];
          else if (fm.default !== undefined) clean[fk] = fm.default;
          else if (fm.type === 'array') clean[fk] = [];
          else if (fm.type === 'integer') clean[fk] = null;
          else clean[fk] = '';
        });
        return clean;
      }
    }
  }

  function cleanPayloadForSave(type, rawObj) {
    const src = rawObj && typeof rawObj === 'object' ? rawObj : {};
    const allowed = ALLOWED_KEYS[type];
    if (!allowed) return src;
    const out = {};
    allowed.forEach((k) => {
      if (src[k] === undefined) return;
      const v = src[k];
      if (k === 'limit' && (v === '' || v === null || Number(v) <= 0)) {
        return;
      }
      if ((k === 'file_id' || k === 'poster_file_id' || k === 'logo_file_id' || k === 'person_id') && (v === '' || v === null || Number(v) <= 0)) {
        if (type === 'figure' && k === 'file_id') out[k] = null;
        return;
      }
      out[k] = v;
    });
    return out;
  }

  /* ==========================================================================
     Shared Modal Media Library & Direct Uploader (`django-filer`)
     ========================================================================== */
  function openMediaModal({ kind = 'all', onSelect }) {
    const backdrop = el('div', { className: 'edwbe-modal-backdrop' });
    const modal = el('div', { className: 'edwbe-modal' });
    let activeKind = kind;
    let searchQuery = '';

    const close = () => backdrop.remove();
    backdrop.addEventListener('click', (ev) => {
      if (ev.target === backdrop) close();
    });

    const titleEl = el('strong', { style: 'font-size:15px;' }, 'Медиатека django-filer и загрузка файлов');
    const closeBtn = el('button', { type: 'button', className: 'edwbe-btn is-sm', onClick: close }, '✕ Закрыть');
    const head = el('div', { className: 'edwbe-modal-head' }, [titleEl, closeBtn]);

    const searchIn = el('input', {
      type: 'search',
      className: 'edwbe-input',
      style: 'max-width:290px;',
      placeholder: 'Поиск по имени файла, папке или ID…',
    });

    const kindPills = el('div', { className: 'edwbe-pills' });
    const kinds = [
      ['all', 'Все'],
      ['image', 'Изображения'],
      ['video', 'Видео'],
      ['document', 'Документы'],
    ];

    const uploadInput = el('input', { type: 'file', style: 'display:none;' });
    if (kind === 'image') uploadInput.setAttribute('accept', 'image/*');
    else if (kind === 'video') uploadInput.setAttribute('accept', 'video/*');

    const statusMsg = el('span', { className: 'edwbe-hint', style: 'margin-left:auto;' }, '');
    const uploadBtn = el(
      'button',
      {
        type: 'button',
        className: 'edwbe-btn is-primary',
        onClick: () => uploadInput.click(),
      },
      '⬆ Загрузить новый файл'
    );

    const grid = el('div', { className: 'edwbe-modal-grid' });

    function paintKindPills() {
      kindPills.innerHTML = '';
      kinds.forEach(([kCode, kLabel]) => {
        const b = el(
          'button',
          {
            type: 'button',
            className: 'edwbe-pill' + (activeKind === kCode ? ' is-active' : ''),
            onClick: () => {
              activeKind = kCode;
              paintKindPills();
              loadItems();
            },
          },
          kLabel
        );
        kindPills.appendChild(b);
      });
    }

    async function loadItems() {
      statusMsg.textContent = 'Загрузка…';
      grid.innerHTML = '';
      try {
        const qs = new URLSearchParams({ kind: activeKind, q: searchQuery, limit: '36' });
        const resp = await fetch(MEDIA_LIB_URL + '?' + qs.toString(), {
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
        });
        const data = await resp.json();
        const items = (data && data.items) || [];
        statusMsg.textContent = 'Найдено: ' + items.length;
        if (!items.length) {
          grid.appendChild(el('div', { className: 'edwbe-hint', style: 'grid-column:1/-1;padding:20px;' }, 'Файлы не найдены. Нажмите «Загрузить новый файл», чтобы добавить в медиатеку.'));
          return;
        }
        items.forEach((f) => {
          CTX.files.set(Number(f.id), f);
          const prev = el('div', { className: 'edwbe-mcard-preview' });
          if (f.is_image && (f.thumb_url || f.url)) {
            prev.appendChild(el('img', { src: f.thumb_url || f.url, alt: f.name, loading: 'lazy' }));
          } else {
            prev.textContent = (f.ext || 'FILE').toUpperCase();
          }
          const metaParts = ['#' + f.id];
          if (f.width && f.height) metaParts.push(f.width + '×' + f.height);
          if (f.size_kb) metaParts.push(f.size_kb + ' КБ');
          const card = el(
            'div',
            {
              className: 'edwbe-mcard',
              onClick: () => {
                onSelect(f);
                close();
              },
            },
            [
              prev,
              el('div', { className: 'edwbe-mcard-title', title: f.name }, f.name),
              el('div', { className: 'edwbe-mcard-sub' }, metaParts.join(' · ')),
            ]
          );
          grid.appendChild(card);
        });
      } catch (err) {
        statusMsg.textContent = 'Ошибка загрузки медиатеки';
      }
    }

    uploadInput.addEventListener('change', async () => {
      const file = uploadInput.files && uploadInput.files[0];
      if (!file) return;
      uploadBtn.disabled = true;
      statusMsg.textContent = 'Загрузка «' + file.name + '»…';
      try {
        const fd = new FormData();
        fd.append('file', file);
        fd.append('folder', 'Редакция');
        const resp = await fetch(MEDIA_UPLOAD_URL, {
          method: 'POST',
          headers: { 'X-CSRFToken': getCsrfToken(), Accept: 'application/json' },
          body: fd,
          credentials: 'same-origin',
        });
        const data = await resp.json();
        if (data && data.ok && data.file) {
          CTX.files.set(Number(data.file.id), data.file);
          onSelect(data.file);
          close();
          return;
        }
        statusMsg.textContent = 'Ошибка: ' + ((data && data.error) || resp.statusText);
      } catch (err) {
        statusMsg.textContent = 'Ошибка загрузки: ' + err;
      } finally {
        uploadBtn.disabled = false;
        uploadInput.value = '';
      }
    });

    let timer = null;
    searchIn.addEventListener('input', () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        searchQuery = searchIn.value.trim();
        loadItems();
      }, 180);
    });

    paintKindPills();
    const controls = el('div', { className: 'edwbe-modal-controls' }, [
      searchIn,
      kindPills,
      uploadBtn,
      uploadInput,
      statusMsg,
    ]);
    modal.append(head, controls, grid);
    backdrop.appendChild(modal);
    document.body.appendChild(backdrop);
    loadItems();
    requestAnimationFrame(() => searchIn.focus());
  }

  /* ==========================================================================
     Reusable Field Widget Builders
     ========================================================================== */
  function makeField(label, control, { required = false, hint = '', col = 12 } = {}) {
    const lbl = el('label', { className: 'edwbe-label' }, [label]);
    if (required) lbl.appendChild(el('span', { className: 'edwbe-req' }, '*'));
    const box = el('div', { className: 'edwbe-field edwbe-col-' + col }, [lbl, control]);
    if (hint) box.appendChild(el('div', { className: 'edwbe-hint' }, hint));
    return box;
  }

  function makeTextInput(val, onChange, placeholder = '', type = 'text') {
    const inp = el('input', {
      type,
      className: 'edwbe-input',
      value: val == null ? '' : String(val),
      placeholder,
    });
    inp.addEventListener('input', () => onChange(inp.value));
    return inp;
  }

  function makeTextarea(val, onChange, { rows = 3, placeholder = '', mono = false } = {}) {
    const ta = el('textarea', {
      className: 'edwbe-textarea' + (mono ? ' is-mono' : ''),
      rows: String(rows),
      placeholder,
    });
    ta.value = val == null ? '' : String(val);
    ta.addEventListener('input', () => onChange(ta.value));
    return ta;
  }

  function makePills(currentValue, optionsList, onChange) {
    const wrap = el('div', { className: 'edwbe-pills' });
    function render(val) {
      wrap.innerHTML = '';
      optionsList.forEach(([code, label]) => {
        const b = el(
          'button',
          {
            type: 'button',
            className: 'edwbe-pill' + (String(val) === String(code) ? ' is-active' : ''),
            onClick: () => {
              onChange(code);
              render(code);
            },
          },
          label
        );
        wrap.appendChild(b);
      });
    }
    render(currentValue);
    return wrap;
  }

  function makeSelect(currentValue, optionsList, onChange) {
    const sel = el('select', { className: 'edwbe-select', 'data-gs2-skip': '1' });
    optionsList.forEach(([val, label]) => {
      const opt = el('option', { value: String(val) }, label);
      if (String(currentValue ?? '') === String(val)) opt.selected = true;
      sel.appendChild(opt);
    });
    sel.addEventListener('change', () => onChange(sel.value));
    return sel;
  }

  function makeFilerPicker(fileId, onChange, { kind = 'image', allowClear = true } = {}) {
    const card = el('div', { className: 'edwbe-media-card' });
    const thumb = el('div', { className: 'edwbe-media-thumb' }, 'Нет файла');
    const nameLine = el('div', { className: 'edwbe-media-name' }, 'Файл не выбран');
    const metaLine = el('div', { className: 'edwbe-media-meta' }, 'Выберите из медиатеки Filer или загрузите с компьютера');

    const pickBtn = el(
      'button',
      {
        type: 'button',
        className: 'edwbe-btn is-sm is-primary',
        onClick: () => {
          openMediaModal({
            kind,
            onSelect: (f) => {
              onChange(Number(f.id), f);
              paint(Number(f.id));
            },
          });
        },
      },
      '📁 Медиатека / Загрузить'
    );

    const directUploadInput = el('input', { type: 'file', style: 'display:none;' });
    if (kind === 'image') directUploadInput.setAttribute('accept', 'image/*');
    else if (kind === 'video') directUploadInput.setAttribute('accept', 'video/*');

    const quickUpBtn = el(
      'button',
      {
        type: 'button',
        className: 'edwbe-btn is-sm',
        onClick: () => directUploadInput.click(),
      },
      '⬆ С диска'
    );

    directUploadInput.addEventListener('change', async () => {
      const file = directUploadInput.files && directUploadInput.files[0];
      if (!file) return;
      quickUpBtn.disabled = true;
      metaLine.textContent = 'Загрузка «' + file.name + '»…';
      try {
        const fd = new FormData();
        fd.append('file', file);
        fd.append('folder', 'Редакция');
        const resp = await fetch(MEDIA_UPLOAD_URL, {
          method: 'POST',
          headers: { 'X-CSRFToken': getCsrfToken(), Accept: 'application/json' },
          body: fd,
          credentials: 'same-origin',
        });
        const res = await resp.json();
        if (res && res.ok && res.file) {
          CTX.files.set(Number(res.file.id), res.file);
          onChange(Number(res.file.id), res.file);
          paint(Number(res.file.id));
        } else {
          metaLine.textContent = 'Ошибка загрузки: ' + ((res && res.error) || 'не удалось сохранить');
        }
      } catch (err) {
        metaLine.textContent = 'Ошибка загрузки: ' + err;
      } finally {
        quickUpBtn.disabled = false;
        directUploadInput.value = '';
      }
    });

    const clearBtn = el(
      'button',
      {
        type: 'button',
        className: 'edwbe-btn is-sm is-danger',
        onClick: () => {
          onChange(null, null);
          paint(null);
        },
      },
      '✕ Очистить'
    );

    const openLink = el('a', {
      className: 'edwbe-btn is-sm',
      target: '_blank',
      rel: 'noopener',
      style: 'display:none;',
    }, '↗ Открыть');

    const actions = el('div', { className: 'edwbe-media-actions' }, [
      pickBtn,
      quickUpBtn,
      directUploadInput,
      openLink,
    ]);
    if (allowClear) actions.appendChild(clearBtn);

    const info = el('div', { className: 'edwbe-media-info' }, [nameLine, metaLine, actions]);
    card.append(thumb, info);

    async function paint(fid) {
      const id = Number(fid);
      thumb.innerHTML = '';
      if (!id || id <= 0) {
        thumb.textContent = 'Нет файла';
        nameLine.textContent = 'Файл не выбран';
        metaLine.textContent = 'Выберите файл из медиатеки Filer или загрузите с диска';
        openLink.style.display = 'none';
        clearBtn.style.display = 'none';
        return;
      }
      clearBtn.style.display = allowClear ? '' : 'none';
      nameLine.textContent = 'Файл Filer #' + id;
      metaLine.textContent = 'Загрузка сведений…';
      const meta = await ensureFileMeta(id);
      if (!meta) {
        thumb.textContent = '#' + id;
        metaLine.textContent = 'ID: ' + id;
        return;
      }
      if (meta.is_image && (meta.thumb_url || meta.url)) {
        thumb.appendChild(el('img', { src: meta.thumb_url || meta.url, alt: meta.name }));
      } else {
        thumb.textContent = (meta.ext || 'FILE').toUpperCase();
      }
      nameLine.textContent = meta.name + ' (#' + meta.id + ')';
      const bits = [];
      if (meta.folder) bits.push('Папка: ' + meta.folder);
      if (meta.width && meta.height) bits.push(meta.width + '×' + meta.height + ' px');
      if (meta.size_kb) bits.push(meta.size_kb + ' КБ');
      metaLine.textContent = bits.join(' · ') || ('ID: ' + meta.id);
      if (meta.url) {
        openLink.href = meta.url;
        openLink.style.display = '';
      } else {
        openLink.style.display = 'none';
      }
    }

    paint(fileId);
    return card;
  }

  /* ==========================================================================
     Rich Text (`rich_text`) Visual WYSIWYG + Clean HTML Source Editor
     ========================================================================== */
  function buildRichTextEditor(data, commit) {
    const wrap = el('div', { className: 'edwbe-rte' });
    let subMode = 'wysiwyg'; // 'wysiwyg' | 'html'
    let savedRange = null;

    const toolbar = el('div', { className: 'edwbe-rte-toolbar' });
    const popoverSlot = el('div');
    const canvas = el('div', { className: 'edwbe-rte-canvas', contenteditable: 'true' });
    const sourceTa = el('textarea', {
      className: 'edwbe-rte-source',
      style: 'display:none;',
      placeholder: '<p>Введите текст или HTML-разметку…</p>',
    });

    const initialHtml = (data && typeof data.html === 'string') ? data.html : '';
    canvas.innerHTML = initialHtml || '<p><br></p>';
    sourceTa.value = initialHtml;

    function saveSelection() {
      const sel = window.getSelection();
      if (sel && sel.rangeCount > 0 && canvas.contains(sel.anchorNode)) {
        savedRange = sel.getRangeAt(0).cloneRange();
      }
    }
    function restoreSelection() {
      canvas.focus();
      if (savedRange) {
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(savedRange);
      }
    }

    canvas.addEventListener('keyup', saveSelection);
    canvas.addEventListener('mouseup', saveSelection);
    canvas.addEventListener('input', () => {
      const htmlVal = canvas.innerHTML;
      sourceTa.value = htmlVal;
      data.html = htmlVal;
      commit();
    });

    sourceTa.addEventListener('input', () => {
      data.html = sourceTa.value;
      commit();
    });

    function insertHtmlAtCursor(snippet) {
      if (subMode === 'html') {
        const start = sourceTa.selectionStart || 0;
        const end = sourceTa.selectionEnd || 0;
        sourceTa.value = sourceTa.value.slice(0, start) + snippet + sourceTa.value.slice(end);
        data.html = sourceTa.value;
        commit();
        return;
      }
      restoreSelection();
      document.execCommand('insertHTML', false, snippet);
      sourceTa.value = canvas.innerHTML;
      data.html = canvas.innerHTML;
      commit();
    }

    function execCmd(cmd, arg = null) {
      if (subMode === 'html') return;
      restoreSelection();
      document.execCommand(cmd, false, arg);
      sourceTa.value = canvas.innerHTML;
      data.html = canvas.innerHTML;
      commit();
    }

    const cmds = [
      ['P', 'Обычный абзац', () => execCmd('formatBlock', 'P')],
      ['H2', 'Подзаголовок H2', () => execCmd('formatBlock', 'H2')],
      ['H3', 'Подзаголовок H3', () => execCmd('formatBlock', 'H3')],
      ['H4', 'Подзаголовок H4', () => execCmd('formatBlock', 'H4')],
      ['sep'],
      ['B', 'Жирный', () => execCmd('bold')],
      ['I', 'Курсив', () => execCmd('italic')],
      ['U', 'Подчёркнутый', () => execCmd('underline')],
      ['sep'],
      ['• Список', 'Маркированный список', () => execCmd('insertUnorderedList')],
      ['1. Список', 'Нумерованный список', () => execCmd('insertOrderedList')],
      ['❝ Цитата', 'Цитата (blockquote)', () => execCmd('formatBlock', 'BLOCKQUOTE')],
      ['Таблица', 'Вставить таблицу 3×3', () => insertHtmlAtCursor('<table><thead><tr><th>Колонка 1</th><th>Колонка 2</th><th>Колонка 3</th></tr></thead><tbody><tr><td>Ячейка</td><td>Ячейка</td><td>Ячейка</td></tr><tr><td>Ячейка</td><td>Ячейка</td><td>Ячейка</td></tr></tbody></table><p><br></p>')],
      ['sep'],
      ['🔗 Ссылка', 'Вставить внешнюю или внутреннюю ссылку', () => {
        saveSelection();
        popoverSlot.innerHTML = '';
        const urlIn = makeTextInput('https://', () => {}, 'https://… или /sozdaem/');
        const txtIn = makeTextInput((window.getSelection() || '').toString(), () => {}, 'Текст ссылки');
        const insBtn = el('button', {
          type: 'button',
          className: 'edwbe-btn is-sm is-primary',
          onClick: () => {
            const href = urlIn.value.trim();
            const label = txtIn.value.trim() || href;
            if (href) {
              const ext = href.startsWith('http') ? ' target="_blank" rel="noopener"' : '';
              insertHtmlAtCursor('<a href="' + href.replace(/"/g, '&quot;') + '"' + ext + '>' + label + '</a>');
            }
            popoverSlot.innerHTML = '';
          },
        }, 'Вставить ссылку');
        const cancelBtn = el('button', { type: 'button', className: 'edwbe-btn is-sm', onClick: () => { popoverSlot.innerHTML = ''; } }, 'Отмена');
        const row = el('div', { style: 'display:flex;flex-wrap:wrap;gap:6px;align-items:center;' }, [urlIn, txtIn, insBtn, cancelBtn]);
        urlIn.style.maxWidth = '280px';
        txtIn.style.maxWidth = '220px';
        popoverSlot.appendChild(el('div', { className: 'edwbe-rte-popover' }, [row]));
        urlIn.focus();
      }],
      ['⚡ Ссылка EDW', 'Умная ссылка на публикацию/страницу/персону (data-entity-ref)', () => {
        saveSelection();
        const selectedTxt = (window.getSelection() || '').toString().trim();
        popoverSlot.innerHTML = '';
        const qIn = makeTextInput(selectedTxt, () => {}, 'Введите название статьи, раздела или имя сотрудника…');
        const resBox = el('div', { style: 'display:flex;flex-wrap:wrap;gap:6px;' });
        const closeP = el('button', { type: 'button', className: 'edwbe-btn is-sm', onClick: () => { popoverSlot.innerHTML = ''; } }, '✕');

        async function runSearch(q) {
          resBox.innerHTML = '<span class="edwbe-hint">Поиск…</span>';
          try {
            const r = await fetch(ENTITY_SEARCH_URL + '?q=' + encodeURIComponent(q) + '&limit=8', {
              headers: { Accept: 'application/json' },
              credentials: 'same-origin',
            });
            const j = await r.json();
            const items = (j && j.results) || [];
            resBox.innerHTML = '';
            if (!items.length) {
              resBox.appendChild(el('span', { className: 'edwbe-hint' }, 'Ничего не найдено'));
              return;
            }
            items.forEach((it) => {
              const b = el('button', {
                type: 'button',
                className: 'edwbe-btn is-sm',
                onClick: () => {
                  const anchorText = selectedTxt || it.title;
                  const url = it.url || '#';
                  insertHtmlAtCursor('<a href="' + url.replace(/"/g, '&quot;') + '" data-entity-ref="' + it.id + '">' + anchorText + '</a>');
                  popoverSlot.innerHTML = '';
                },
              }, '#' + it.id + ' · ' + it.title);
              resBox.appendChild(b);
            });
          } catch (_) {
            resBox.innerHTML = '<span class="edwbe-hint">Ошибка поиска</span>';
          }
        }
        let tm = null;
        qIn.addEventListener('input', () => {
          clearTimeout(tm);
          tm = setTimeout(() => runSearch(qIn.value.trim()), 180);
        });
        const topRow = el('div', { style: 'display:flex;gap:6px;align-items:center;' }, [qIn, closeP]);
        popoverSlot.appendChild(el('div', { className: 'edwbe-rte-popover' }, [topRow, resBox]));
        runSearch(selectedTxt);
        qIn.focus();
      }],
      ['📩 Кнопка формы', 'Вставить кнопку вызова модальной формы (data-open-form)', () => {
        saveSelection();
        popoverSlot.innerHTML = '';
        const formOpts = CTX.forms.length
          ? CTX.forms.map((f) => [f.slug, f.title + ' (' + f.slug + ')'])
          : [['contact_main', 'contact_main']];
        let pickedSlug = formOpts[0][0];
        const sel = makeSelect(pickedSlug, formOpts, (v) => { pickedSlug = v; });
        sel.style.maxWidth = '280px';
        const btnLabelIn = makeTextInput('Обсудить проект', () => {}, 'Текст кнопки');
        btnLabelIn.style.maxWidth = '220px';
        const insBtn = el('button', {
          type: 'button',
          className: 'edwbe-btn is-sm is-primary',
          onClick: () => {
            const lbl = btnLabelIn.value.trim() || 'Обсудить проект';
            insertHtmlAtCursor('<a href="#form-' + pickedSlug + '" data-open-form="' + pickedSlug + '">' + lbl + '</a>');
            popoverSlot.innerHTML = '';
          },
        }, 'Вставить кнопку');
        const closeP = el('button', { type: 'button', className: 'edwbe-btn is-sm', onClick: () => { popoverSlot.innerHTML = ''; } }, 'Отмена');
        popoverSlot.appendChild(el('div', { className: 'edwbe-rte-popover' }, [
          el('div', { style: 'display:flex;flex-wrap:wrap;gap:6px;align-items:center;' }, [sel, btnLabelIn, insBtn, closeP]),
        ]));
      }],
      ['🧹 Очистить', 'Очистить инлайн-форматирование выделенного текста', () => execCmd('removeFormat')],
    ];

    cmds.forEach((item) => {
      if (item[0] === 'sep') {
        toolbar.appendChild(el('span', { className: 'edwbe-rte-sep' }));
        return;
      }
      const [lbl, title, fn] = item;
      const b = el('button', {
        type: 'button',
        className: 'edwbe-rte-tbtn',
        title,
        onMousedown: (ev) => ev.preventDefault(),
        onClick: fn,
      }, lbl);
      toolbar.appendChild(b);
    });

    const htmlToggleBtn = el('button', {
      type: 'button',
      className: 'edwbe-btn is-sm',
      style: 'margin-left:auto;',
      onClick: () => {
        if (subMode === 'wysiwyg') {
          subMode = 'html';
          sourceTa.value = canvas.innerHTML;
          canvas.style.display = 'none';
          sourceTa.style.display = 'block';
          htmlToggleBtn.textContent = '👁 Визуальный режим';
          sourceTa.focus();
        } else {
          subMode = 'wysiwyg';
          canvas.innerHTML = sourceTa.value || '<p><br></p>';
          sourceTa.style.display = 'none';
          canvas.style.display = 'block';
          htmlToggleBtn.textContent = '</> HTML-код';
        }
      },
    }, '</> HTML-код');
    toolbar.appendChild(htmlToggleBtn);

    wrap.append(toolbar, popoverSlot, canvas, sourceTa);
    return wrap;
  }

  /* ==========================================================================
     Markdown (`markdown`) Editor
     ========================================================================== */
  function buildMarkdownEditor(data, commit) {
    const wrap = el('div', { className: 'edwbe-rte' });
    const toolbar = el('div', { className: 'edwbe-rte-toolbar' });
    const ta = el('textarea', {
      className: 'edwbe-rte-source',
      rows: '9',
      placeholder: '## Подзаголовок\n\nТекст в формате **Markdown**…',
    });
    ta.value = data.text || '';
    ta.addEventListener('input', () => {
      data.text = ta.value;
      commit();
    });

    function wrapSel(before, after, placeholder) {
      const s = ta.selectionStart || 0;
      const e = ta.selectionEnd || 0;
      const mid = ta.value.slice(s, e) || placeholder;
      ta.value = ta.value.slice(0, s) + before + mid + after + ta.value.slice(e);
      data.text = ta.value;
      commit();
      ta.focus();
    }

    [
      ['## H2', () => wrapSel('\n## ', '\n', 'Заголовок раздела')],
      ['### H3', () => wrapSel('\n### ', '\n', 'Подзаголовок')],
      ['**B**', () => wrapSel('**', '**', 'жирный текст')],
      ['*I*', () => wrapSel('*', '*', 'курсив')],
      ['• Список', () => wrapSel('\n- ', '', 'Пункт списка')],
      ['❝ Цитата', () => wrapSel('\n> ', '', 'Текст цитаты')],
      ['`Код`', () => wrapSel('`', '`', 'code')],
      ['🔗 Ссылка', () => wrapSel('[', '](https://)', 'текст ссылки')],
    ].forEach(([lbl, fn]) => {
      toolbar.appendChild(el('button', { type: 'button', className: 'edwbe-rte-tbtn', onClick: fn }, lbl));
    });

    wrap.append(toolbar, ta);
    return wrap;
  }

  /* ==========================================================================
     Repeatable Card List Helper (Gallery, FAQ, KPI, CV, Feature Cards, etc.)
     ========================================================================== */
  function buildRepeatableList({ items, makeDefaultItem, renderItem, addLabel, onMutate }) {
    const container = el('div', { className: 'edwbe-col-12' });
    const listEl = el('div', { className: 'edwbe-list' });

    function redraw() {
      listEl.innerHTML = '';
      items.forEach((item, idx) => {
        const card = el('div', { className: 'edwbe-item-card' });
        const titleSpan = el('span', { className: 'edwbe-item-title' }, 'Элемент #' + (idx + 1));
        const upBtn = el('button', {
          type: 'button',
          className: 'edwbe-btn is-sm',
          title: 'Переместить выше',
          onClick: () => {
            if (idx === 0) return;
            const tmp = items[idx - 1];
            items[idx - 1] = items[idx];
            items[idx] = tmp;
            onMutate();
            redraw();
          },
        }, '↑');
        const downBtn = el('button', {
          type: 'button',
          className: 'edwbe-btn is-sm',
          title: 'Переместить ниже',
          onClick: () => {
            if (idx >= items.length - 1) return;
            const tmp = items[idx + 1];
            items[idx + 1] = items[idx];
            items[idx] = tmp;
            onMutate();
            redraw();
          },
        }, '↓');
        const delBtn = el('button', {
          type: 'button',
          className: 'edwbe-btn is-sm is-danger',
          title: 'Удалить элемент',
          onClick: () => {
            items.splice(idx, 1);
            onMutate();
            redraw();
          },
        }, '✕ Удалить');

        const head = el('div', { className: 'edwbe-item-head' }, [
          titleSpan,
          el('div', { className: 'edwbe-item-tools' }, [upBtn, downBtn, delBtn]),
        ]);
        const bodyGrid = el('div', { className: 'edwbe-grid' });
        renderItem(item, idx, bodyGrid, titleSpan);
        card.append(head, bodyGrid);
        listEl.appendChild(card);
      });
    }

    const addBtn = el('button', {
      type: 'button',
      className: 'edwbe-btn is-primary',
      style: 'margin-top:10px;',
      onClick: () => {
        items.push(makeDefaultItem(items.length));
        onMutate();
        redraw();
      },
    }, addLabel || '+ Добавить элемент');

    redraw();
    container.append(listEl, addBtn);
    return container;
  }

  /* ==========================================================================
     Interactive Spreadsheet Editor for `comparison_table`
     ========================================================================== */
  function buildComparisonTableEditor(data, commit) {
    if (!Array.isArray(data.headers) || !data.headers.length) {
      data.headers = ['Критерий', 'Вариант 1', 'Вариант 2'];
    }
    if (!Array.isArray(data.rows) || !data.rows.length) {
      data.rows = [{ cells: data.headers.map(() => ''), highlight: false }];
    }

    const root = el('div', { className: 'edwbe-grid' });
    root.appendChild(makeField('Заголовок таблицы', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Сравнение редакций и возможностей'), { col: 6 }));
    root.appendChild(makeField('Подпись / примечание под таблицей', makeTextInput(data.caption, (v) => { data.caption = v; commit(); }, 'Необязательное примечание'), { col: 6 }));

    const tableHolder = el('div', { className: 'edwbe-col-12' });

    function normalizeRowWidths() {
      const cols = data.headers.length;
      data.rows.forEach((r) => {
        if (!Array.isArray(r.cells)) r.cells = [];
        while (r.cells.length < cols) r.cells.push('');
        if (r.cells.length > cols) r.cells.length = cols;
      });
    }

    function paintMatrix() {
      normalizeRowWidths();
      tableHolder.innerHTML = '';
      const wrap = el('div', { className: 'edwbe-table-wrap' });
      const tbl = el('table', { className: 'edwbe-matrix' });

      const thead = el('thead');
      const htr = el('tr');
      data.headers.forEach((hText, cIdx) => {
        const th = el('th');
        const hBox = el('div', { style: 'display:flex;gap:4px;align-items:center;' });
        const inp = makeTextInput(hText, (v) => {
          data.headers[cIdx] = v;
          commit();
        }, 'Столбец ' + (cIdx + 1));
        inp.style.fontWeight = '700';
        hBox.appendChild(inp);
        if (data.headers.length > 1) {
          hBox.appendChild(el('button', {
            type: 'button',
            className: 'edwbe-btn is-sm is-danger',
            title: 'Удалить столбец',
            onClick: () => {
              data.headers.splice(cIdx, 1);
              data.rows.forEach((r) => r.cells.splice(cIdx, 1));
              commit();
              paintMatrix();
            },
          }, '×'));
        }
        th.appendChild(hBox);
        htr.appendChild(th);
      });
      htr.appendChild(el('th', { style: 'width:130px;text-align:center;font-size:11.5px;' }, 'Строка'));
      thead.appendChild(htr);

      const tbody = el('tbody');
      data.rows.forEach((row, rIdx) => {
        const tr = el('tr', { className: row.highlight ? 'is-highlighted' : '' });
        row.cells.forEach((cellVal, cIdx) => {
          const td = el('td');
          td.appendChild(makeTextInput(cellVal, (v) => {
            row.cells[cIdx] = v;
            commit();
          }, 'Значение…'));
          tr.appendChild(td);
        });
        const ctrlTd = el('td', { style: 'white-space:nowrap;text-align:center;' });
        const hlCb = el('input', { type: 'checkbox', title: 'Выделить строку акцентом' });
        hlCb.checked = Boolean(row.highlight);
        hlCb.addEventListener('change', () => {
          row.highlight = hlCb.checked;
          tr.classList.toggle('is-highlighted', row.highlight);
          commit();
        });
        const hlLbl = el('label', { style: 'font-size:11px;margin-right:6px;cursor:pointer;' }, [hlCb, ' ★']);
        const delRowBtn = el('button', {
          type: 'button',
          className: 'edwbe-btn is-sm is-danger',
          onClick: () => {
            if (data.rows.length <= 1) return;
            data.rows.splice(rIdx, 1);
            commit();
            paintMatrix();
          },
        }, '✕');
        ctrlTd.append(hlLbl, delRowBtn);
        tr.appendChild(ctrlTd);
        tbody.appendChild(tr);
      });

      tbl.append(thead, tbody);
      wrap.appendChild(tbl);

      const btnBar = el('div', { style: 'display:flex;gap:8px;margin-top:8px;' }, [
        el('button', {
          type: 'button',
          className: 'edwbe-btn is-primary',
          onClick: () => {
            data.rows.push({ cells: data.headers.map(() => ''), highlight: false });
            commit();
            paintMatrix();
          },
        }, '+ Добавить строку'),
        el('button', {
          type: 'button',
          className: 'edwbe-btn',
          onClick: () => {
            data.headers.push('Столбец ' + (data.headers.length + 1));
            data.rows.forEach((r) => r.cells.push(''));
            commit();
            paintMatrix();
          },
        }, '+ Добавить столбец'),
      ]);

      tableHolder.append(wrap, btnBar);
    }

    paintMatrix();
    root.appendChild(tableHolder);
    return root;
  }

  /* ==========================================================================
     Type-Specific Visual Renderers (All 24 Block Types + Fallback)
     ========================================================================== */
  function renderVisualBody(type, data, commit) {
    if (type === 'rich_text') return buildRichTextEditor(data, commit);
    if (type === 'markdown') return buildMarkdownEditor(data, commit);
    if (type === 'comparison_table') return buildComparisonTableEditor(data, commit);

    const grid = el('div', { className: 'edwbe-grid' });

    switch (type) {
      case 'figure': {
        grid.appendChild(makeField('Файл изображения в Filer', makeFilerPicker(data.file_id, (id) => { data.file_id = id; commit(); }, { kind: 'image', allowClear: true }), { required: true, col: 7 }));
        grid.appendChild(makeField('Выравнивание на странице', makePills(data.align || 'wide', [
          ['wide', '↔ Широкое'],
          ['center', '▣ По центру'],
          ['left', '◧ Слева'],
          ['right', '◨ Справа'],
        ], (v) => { data.align = v; commit(); }), { col: 5 }));
        grid.appendChild(makeField('Подпись под изображением (caption)', makeTextInput(data.caption, (v) => { data.caption = v; commit(); }, 'Что изображено на иллюстрации…'), { col: 5 }));
        grid.appendChild(makeField('Alt-текст (для SEO / GEO / доступности)', makeTextInput(data.alt, (v) => { data.alt = v; commit(); }, 'Краткое описание изображения…'), { col: 4 }));
        grid.appendChild(makeField('Автор / источник фото', makeTextInput(data.author, (v) => { data.author = v; commit(); }, 'Пресс-служба / Инфолабс'), { col: 3 }));
        return grid;
      }

      case 'gallery': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок фотогалереи', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Фоторепортаж / Интерфейсы системы'), { col: 5 }));
        grid.appendChild(makeField('Режим отображения по умолчанию', makeSelect(data.layout || 'showcase', [
          ['showcase', 'Слайдер с лентой миниатюр (рекомендуется)'],
          ['grid', 'Адаптивная плитка с лайтбоксом'],
        ], (v) => { data.layout = v; commit(); }), { col: 4 }));
        const quickMultiBtn = el('button', {
          type: 'button',
          className: 'edwbe-btn is-primary',
          style: 'margin-top:21px;',
          onClick: () => openMediaModal({
            kind: 'image',
            onSelect: (f) => {
              data.items.push({ file_id: Number(f.id), caption: '', alt: f.name || '', author: '' });
              commit();
              rebuildGalleryList();
            },
          }),
        }, '📁 Добавить кадр');
        grid.appendChild(el('div', { className: 'edwbe-col-3' }, [quickMultiBtn]));
        const holder = el('div', { className: 'edwbe-col-12' });
        function rebuildGalleryList() {
          holder.innerHTML = '';
          holder.appendChild(buildRepeatableList({
            items: data.items,
            addLabel: '+ Добавить пустой слот кадра',
            makeDefaultItem: () => ({ file_id: null, caption: '', alt: '', author: '' }),
            onMutate: commit,
            renderItem: (it, idx, g, titleSpan) => {
              titleSpan.textContent = 'Кадр #' + (idx + 1) + (it.caption ? ' — ' + it.caption.slice(0, 40) : '');
              g.appendChild(makeField('Изображение', makeFilerPicker(it.file_id, (id) => { it.file_id = id; commit(); }, { kind: 'image' }), { required: true, col: 6 }));
              g.appendChild(makeField('Подпись к кадру', makeTextInput(it.caption, (v) => { it.caption = v; commit(); }, 'Описание кадра…'), { col: 6 }));
              g.appendChild(makeField('Alt-текст', makeTextInput(it.alt, (v) => { it.alt = v; commit(); }, 'Alt…'), { col: 6 }));
              g.appendChild(makeField('Автор / источник', makeTextInput(it.author, (v) => { it.author = v; commit(); }, 'Автор…'), { col: 6 }));
            },
          }));
        }
        rebuildGalleryList();
        grid.appendChild(holder);
        return grid;
      }

      case 'file_attachments': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок блока документов', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Документация и материалы для скачивания'), { col: 12 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить файл для скачивания',
          makeDefaultItem: () => ({ file_id: null, title: '', description: '' }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = 'Документ #' + (idx + 1) + (it.title ? ' — ' + it.title : '');
            g.appendChild(makeField('Файл в Filer', makeFilerPicker(it.file_id, (id, meta) => {
              it.file_id = id;
              if (!it.title && meta && meta.name) it.title = meta.name;
              commit();
            }, { kind: 'all' }), { required: true, col: 6 }));
            g.appendChild(makeField('Отображаемое название файла', makeTextInput(it.title, (v) => { it.title = v; titleSpan.textContent = 'Документ #' + (idx + 1) + (v ? ' — ' + v : ''); commit(); }, 'Руководство администратора (PDF)'), { col: 6 }));
            g.appendChild(makeField('Краткое описание', makeTextInput(it.description, (v) => { it.description = v; commit(); }, 'Редакция 2026 года…'), { col: 12 }));
          },
        }));
        return grid;
      }

      case 'embed': {
        grid.appendChild(makeField('Платформа виджета', makePills(data.provider || 'vk_video', [
          ['vk_video', 'VK Видео'],
          ['rutube', 'Rutube'],
          ['youtube', 'YouTube'],
          ['yandex_maps', 'Яндекс Карты'],
        ], (v) => { data.provider = v; commit(); }), { col: 6 }));
        grid.appendChild(makeField('URL встраиваемого плеера / карты', makeTextInput(data.url, (v) => { data.url = v; commit(); }, 'https://vkvideo.ru/video_ext.php?… или https://rutube.ru/play/embed/…'), { required: true, col: 6 }));
        grid.appendChild(makeField('Заголовок', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Демонстрация работы платформы'), { col: 6 }));
        grid.appendChild(makeField('Подпись под виджетом', makeTextInput(data.caption, (v) => { data.caption = v; commit(); }, 'Подпись…'), { col: 6 }));
        return grid;
      }

      case 'video': {
        if (!Array.isArray(data.chapters)) data.chapters = [];
        grid.appendChild(makeField('Видеофайл в Filer (MP4 / WebM)', makeFilerPicker(data.file_id, (id) => { data.file_id = id; commit(); }, { kind: 'video' }), { col: 6 }));
        grid.appendChild(makeField('Обложка-постер (poster_file_id)', makeFilerPicker(data.poster_file_id, (id) => { data.poster_file_id = id; commit(); }, { kind: 'image' }), { col: 6 }));
        grid.appendChild(makeField('Или прямой URL видеофайла (video_url)', makeTextInput(data.video_url, (v) => { data.video_url = v; commit(); }, '/media/uploads/demo.mp4 или https://…'), { col: 6 }));
        grid.appendChild(makeField('Пропорции кадра', makePills(data.aspect || '16:9', [
          ['16:9', '16:9 (Горизонт.)'],
          ['9:16', '9:16 (Смартфон)'],
          ['4:3', '4:3'],
          ['1:1', '1:1'],
        ], (v) => { data.aspect = v; commit(); }), { col: 3 }));
        grid.appendChild(makeField('Макет секции', makePills(data.layout || 'auto', [
          ['auto', 'Авто'],
          ['split', 'Две колонки'],
          ['stacked', 'Друг под другом'],
        ], (v) => { data.layout = v; commit(); }), { col: 3 }));
        grid.appendChild(makeField('Заголовок видеосекции', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Живая демонстрация работы контура'), { col: 6 }));
        grid.appendChild(makeField('Надзаголовок-бейдж', makeTextInput(data.badge, (v) => { data.badge = v; commit(); }, 'LIVE DEMO · 02:10'), { col: 3 }));
        grid.appendChild(makeField('HTML-якорь секции (#anchor)', makeTextInput(data.anchor, (v) => { data.anchor = v; commit(); }, 'live-ai-demo'), { col: 3 }));
        grid.appendChild(makeField('Подзаголовок / лид секции', makeTextarea(data.subtitle, (v) => { data.subtitle = v; commit(); }, { rows: 2, placeholder: 'Поясняющий абзац…' }), { col: 8 }));
        grid.appendChild(makeField('Длительность (MM:SS)', makeTextInput(data.duration, (v) => { data.duration = v; commit(); }, '02:10'), { col: 2 }));
        grid.appendChild(makeField('Дата публикации', makeTextInput(data.upload_date, (v) => { data.upload_date = v; commit(); }, '2026-12-19'), { col: 2 }));
        grid.appendChild(makeField('Зеркало VK Видео', makeTextInput(data.vk_url, (v) => { data.vk_url = v; commit(); }, 'https://vkvideo.ru/…'), { col: 4 }));
        grid.appendChild(makeField('Зеркало Rutube', makeTextInput(data.rutube_url, (v) => { data.rutube_url = v; commit(); }, 'https://rutube.ru/…'), { col: 4 }));
        grid.appendChild(makeField('Зеркало YouTube', makeTextInput(data.youtube_url, (v) => { data.youtube_url = v; commit(); }, 'https://youtu.be/…'), { col: 4 }));
        grid.appendChild(makeField('Ссылка на репозиторий / док', makeTextInput(data.repo_url, (v) => { data.repo_url = v; commit(); }, 'https://github.com/infolabs/edw-publisher'), { col: 4 }));
        grid.appendChild(makeField('Подпись кнопки репозитория', makeTextInput(data.repo_label, (v) => { data.repo_label = v; commit(); }, 'Открыть репозиторий на GitHub'), { col: 4 }));
        grid.appendChild(makeField('Нижняя подпись (caption)', makeTextInput(data.caption, (v) => { data.caption = v; commit(); }, 'Без сторонних трекеров…'), { col: 4 }));
        grid.appendChild(buildRepeatableList({
          items: data.chapters,
          addLabel: '+ Добавить таймкод / главу видео',
          makeDefaultItem: () => ({ time: '00:00', title: '', note: '' }),
          onMutate: commit,
          renderItem: (ch, idx, g, titleSpan) => {
            titleSpan.textContent = 'Глава #' + (idx + 1) + (ch.time ? ' (' + ch.time + ')' : '');
            g.appendChild(makeField('Таймкод (MM:SS)', makeTextInput(ch.time, (v) => { ch.time = v; commit(); }, '00:14'), { required: true, col: 2 }));
            g.appendChild(makeField('Название эпизода', makeTextInput(ch.title, (v) => { ch.title = v; commit(); }, 'Постановка задачи голосом'), { required: true, col: 4 }));
            g.appendChild(makeField('Краткое пояснение', makeTextInput(ch.note, (v) => { ch.note = v; commit(); }, 'Что происходит в кадре…'), { col: 6 }));
          },
        }));
        return grid;
      }

      case 'metrics_kpi': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок блока показателей', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Ключевые показатели эффективности'), { col: 12 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить KPI-показатель',
          makeDefaultItem: () => ({ value: '', unit: '', label: '', note: '' }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = 'KPI #' + (idx + 1) + (it.label ? ' — ' + it.label : '');
            g.appendChild(makeField('Цифра / значение', makeTextInput(it.value, (v) => { it.value = v; commit(); }, '94,4'), { required: true, col: 3 }));
            g.appendChild(makeField('Ед. измерения', makeTextInput(it.unit, (v) => { it.unit = v; commit(); }, '% / мс / тыс.'), { col: 2 }));
            g.appendChild(makeField('Название показателя', makeTextInput(it.label, (v) => { it.label = v; titleSpan.textContent = 'KPI #' + (idx + 1) + (v ? ' — ' + v : ''); commit(); }, 'Точность маршрутизации'), { required: true, col: 4 }));
            g.appendChild(makeField('Пояснение (note)', makeTextInput(it.note, (v) => { it.note = v; commit(); }, 'На отложенной выборке'), { col: 3 }));
          },
        }));
        return grid;
      }

      case 'callout': {
        grid.appendChild(makeField('Стиль врезки', makePills(data.style || 'info', [
          ['info', 'ℹ️ Информация'],
          ['accent', '✨ Акцент'],
          ['warning', '⚠️ Важно'],
          ['quote', '❝ Цитата'],
        ], (v) => { data.style = v; commit(); }), { col: 6 }));
        grid.appendChild(makeField('Заголовок врезки', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Ключевой тезис'), { col: 6 }));
        grid.appendChild(makeField('Текст врезки', makeTextarea(data.text, (v) => { data.text = v; commit(); }, { rows: 3, placeholder: 'Основной текст акцентного блока…' }), { required: true, col: 12 }));
        return grid;
      }

      case 'datamart_embed': {
        const dmOpts = [['', '— Выберите витрину данных DataMart —']].concat(
          CTX.datamarts.map((d) => [String(d.id), '#' + d.id + ' · ' + d.name + (d.slug ? ' (' + d.slug + ')' : '')])
        );
        if (data.data_mart_id && !CTX.datamarts.some((d) => Number(d.id) === Number(data.data_mart_id))) {
          dmOpts.push([String(data.data_mart_id), '#' + data.data_mart_id + ' (текущая витрина)']);
        }
        grid.appendChild(makeField('Витрина данных EDW (DataMart)', makeSelect(data.data_mart_id || '', dmOpts, (v) => {
          data.data_mart_id = v ? Number(v) : null;
          commit();
        }), { required: true, col: 6 }));
        grid.appendChild(makeField('Заголовок секции витрины', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Реализованные проекты'), { col: 6 }));
        grid.appendChild(makeField('Режим отображения карточек', makePills(data.view || 'tile', [
          ['tile', '▦ Плитка'],
          ['list', '☰ Список'],
        ], (v) => { data.view = v; commit(); }), { col: 4 }));
        grid.appendChild(makeField('Шаблон витрины', makeSelect(data.template_name || 'data_mart', [
          ['data_mart', 'Полноценная витрина с фасетами (data_mart)'],
          ['data_mart_no_tree', 'Витрина без бокового рубрикатора (data_mart_no_tree)'],
          ['related', 'Компактная лента связанных карточек (related)'],
          ['ssr_list', 'Статический серверный список (ssr_list)'],
        ], (v) => { data.template_name = v; commit(); }), { col: 5 }));
        const treeCb = el('input', { type: 'checkbox' });
        treeCb.checked = data.show_tree !== false;
        treeCb.addEventListener('change', () => { data.show_tree = treeCb.checked; commit(); });
        grid.appendChild(makeField('Дерево терминов', el('label', { style: 'display:flex;gap:6px;align-items:center;padding-top:6px;cursor:pointer;' }, [treeCb, 'Показывать фильтр рубрик']), { col: 3 }));
        grid.appendChild(makeField('Темпоральный фасет (шкала периодов v0.2)', makeSelect(data.date_filter || '', [
          ['', 'По умолчанию (из настроек витрины)'],
          ['auto', 'Авто (сайдбар либо панель над лентой)'],
          ['toolbar', 'Хронологическая панель над карточками (toolbar)'],
          ['sidebar', 'В боковом рубрикаторе (sidebar)'],
          ['off', 'Скрыть фильтр дат (off)'],
        ], (v) => { data.date_filter = v; commit(); }), { col: 6 }));
        grid.appendChild(makeField('Подпись шкалы периодов', makeTextInput(data.date_label, (v) => { data.date_label = v; commit(); }, 'Например: Период публикации'), { col: 6 }));
        grid.appendChild(makeField('Лимит карточек на странице', makeTextInput(data.limit || '', (v) => { data.limit = v ? Number(v) : null; commit(); }, 'По умолчанию из настроек витрины', 'number'), { col: 4 }));
        grid.appendChild(makeField('Сортировка (ordering)', makeTextInput(data.ordering, (v) => { data.ordering = v; commit(); }, 'Например: -created_at или sort_order'), { col: 4 }));
        grid.appendChild(makeField('Доп. CSS-класс сетки', makeTextInput(data.grid_class, (v) => { data.grid_class = v; commit(); }, 'Необязательно'), { col: 4 }));
        return grid;
      }

      case 'faq': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок блока FAQ (автоматически формирует Schema.org FAQPage)', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Часто задаваемые вопросы'), { col: 12 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить вопрос и ответ',
          makeDefaultItem: () => ({ question: '', answer: '' }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = 'Вопрос #' + (idx + 1) + (it.question ? ' — ' + it.question.slice(0, 50) : '');
            g.appendChild(makeField('Вопрос', makeTextInput(it.question, (v) => { it.question = v; titleSpan.textContent = 'Вопрос #' + (idx + 1) + (v ? ' — ' + v.slice(0, 50) : ''); commit(); }, 'Как развёртывается система в закрытом контуре?'), { required: true, col: 12 }));
            g.appendChild(makeField('Ответ', makeTextarea(it.answer, (v) => { it.answer = v; commit(); }, { rows: 3, placeholder: 'Развёрнутый ответ…' }), { required: true, col: 12 }));
          },
        }));
        return grid;
      }

      case 'lead_form': {
        grid.appendChild(makeField('Заголовок CTA-блока', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Готовы обсудить внедрение?'), { col: 6 }));
        grid.appendChild(makeField('Текст кнопки', makeTextInput(data.button, (v) => { data.button = v; commit(); }, 'Обсудить проект'), { col: 6 }));
        grid.appendChild(makeField('Описание под заголовком', makeTextarea(data.text, (v) => { data.text = v; commit(); }, { rows: 2, placeholder: 'Краткое приглашение к диалогу…' }), { col: 12 }));
        return grid;
      }

      case 'related_incut': {
        if (!Array.isArray(data.publication_ids)) data.publication_ids = [];
        grid.appendChild(makeField('Заголовок врезки', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Читайте также'), { col: 6 }));
        grid.appendChild(makeField('Расположение врезки', makePills(data.side || 'auto', [
          ['auto', 'Авто'],
          ['inline', 'По ширине текста'],
          ['left', 'Слева'],
          ['right', 'Справа'],
        ], (v) => { data.side = v; commit(); }), { col: 6 }));

        const chipsBox = el('div', { className: 'edwbe-list' });
        function paintSelectedPubs() {
          chipsBox.innerHTML = '';
          data.publication_ids.forEach((pid, idx) => {
            const meta = CTX.entities.get(Number(pid));
            const label = meta ? ('#' + pid + ' · ' + meta.title) : ('Материал #' + pid);
            chipsBox.appendChild(el('div', {
              className: 'edwbe-item-card',
              style: 'display:flex;justify-content:space-between;align-items:center;padding:6px 10px;',
            }, [
              el('span', { style: 'font-size:12.5px;font-weight:600;' }, label),
              el('button', {
                type: 'button',
                className: 'edwbe-btn is-sm is-danger',
                onClick: () => {
                  data.publication_ids.splice(idx, 1);
                  commit();
                  paintSelectedPubs();
                },
              }, '✕ Убрать'),
            ]));
          });
        }
        const searchIn = makeTextInput('', () => {}, 'Поиск публикации по заголовку или тексту для добавления во врезку…');
        const resultsRow = el('div', { style: 'display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;' });
        let tm = null;
        searchIn.addEventListener('input', () => {
          clearTimeout(tm);
          tm = setTimeout(async () => {
            const q = searchIn.value.trim();
            if (!q) { resultsRow.innerHTML = ''; return; }
            const r = await fetch(ENTITY_SEARCH_URL + '?q=' + encodeURIComponent(q) + '&limit=6', {
              headers: { Accept: 'application/json' },
              credentials: 'same-origin',
            });
            const j = await r.json();
            resultsRow.innerHTML = '';
            ((j && j.results) || []).forEach((it) => {
              resultsRow.appendChild(el('button', {
                type: 'button',
                className: 'edwbe-btn is-sm',
                onClick: () => {
                  if (!data.publication_ids.includes(Number(it.id)) && data.publication_ids.length < 6) {
                    CTX.entities.set(Number(it.id), { id: Number(it.id), title: it.title, url: it.url || '' });
                    data.publication_ids.push(Number(it.id));
                    commit();
                    paintSelectedPubs();
                  }
                  searchIn.value = '';
                  resultsRow.innerHTML = '';
                },
              }, '+ #' + it.id + ' · ' + it.title));
            });
          }, 180);
        });
        paintSelectedPubs();
        grid.appendChild(makeField('Выбранные материалы (до 6)', el('div', {}, [chipsBox, el('div', { style: 'margin-top:8px;' }, [searchIn, resultsRow])]), { col: 12 }));
        return grid;
      }

      case 'official_comment': {
        const personOpts = [['', '— Не привязано к персоне —']].concat(
          CTX.persons.map((p) => [String(p.id), p.name + (p.position ? ' (' + p.position + ')' : '')])
        );
        grid.appendChild(makeField('Ведомство / организация (origin_name)', makeTextInput(data.origin_name, (v) => { data.origin_name = v; commit(); }, 'Минцифры Белгородской области'), { required: true, col: 6 }));
        grid.appendChild(makeField('Спикер из базы Персон (необязательно)', makeSelect(data.person_id || '', personOpts, (v) => { data.person_id = v ? Number(v) : null; commit(); }), { col: 6 }));
        grid.appendChild(makeField('Текст официального комментария', makeTextarea(data.text, (v) => { data.text = v; commit(); }, { rows: 3 }), { required: true, col: 12 }));
        grid.appendChild(makeField('Логотип ведомства / источника', makeFilerPicker(data.logo_file_id, (id) => { data.logo_file_id = id; commit(); }, { kind: 'image' }), { col: 6 }));
        grid.appendChild(makeField('Ссылка на первоисточник (origin_url)', makeTextInput(data.origin_url, (v) => { data.origin_url = v; commit(); }, 'https://…'), { col: 6 }));
        return grid;
      }

      case 'expert_quote': {
        const personOpts = [['', '— Внешний эксперт (указать вручную ниже) —']].concat(
          CTX.persons.map((p) => [String(p.id), p.name + (p.position ? ' — ' + p.position : '')])
        );
        let nameIn;
        let posIn;
        grid.appendChild(makeField('Текст цитаты эксперта', makeTextarea(data.text, (v) => { data.text = v; commit(); }, { rows: 3, placeholder: 'Прямая речь эксперта…' }), { required: true, col: 12 }));
        grid.appendChild(makeField('Профиль эксперта в EDW (Person)', makeSelect(data.person_id || '', personOpts, (v) => {
          data.person_id = v ? Number(v) : null;
          if (v) {
            const found = CTX.persons.find((p) => String(p.id) === String(v));
            if (found) {
              if (!data.name) { data.name = found.name; if (nameIn) nameIn.value = found.name; }
              if (!data.position && found.position) { data.position = found.position; if (posIn) posIn.value = found.position; }
            }
          }
          commit();
        }), { col: 4 }));
        nameIn = makeTextInput(data.name, (v) => { data.name = v; commit(); }, 'Имя и фамилия');
        posIn = makeTextInput(data.position, (v) => { data.position = v; commit(); }, 'Должность, компания');
        grid.appendChild(makeField('Имя спикера', nameIn, { col: 4 }));
        grid.appendChild(makeField('Должность / регалии', posIn, { col: 4 }));
        return grid;
      }

      case 'poll_embed': {
        const pollOpts = [['', '— Выберите опрос —']].concat(
          CTX.polls.map((p) => [String(p.id), '#' + p.id + ' · ' + p.title + (p.is_active ? '' : ' [закрыт]')])
        );
        grid.appendChild(makeField('Опрос читателей', makeSelect(data.poll_id || '', pollOpts, (v) => { data.poll_id = v ? Number(v) : null; commit(); }), { required: true, col: 6 }));
        grid.appendChild(makeField('Заголовок блока (необязательно)', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Мнение читателей'), { col: 6 }));
        return grid;
      }

      case 'form_embed': {
        const formOpts = [['', '— Выберите форму обратной связи —']].concat(
          CTX.forms.map((f) => [f.slug, f.title + ' (' + f.slug + ')' + (f.is_active ? '' : ' [выкл.]')])
        );
        grid.appendChild(makeField('Форма из Дизайнера форм', makeSelect(data.form_slug || '', formOpts, (v) => { data.form_slug = v; commit(); }), { required: true, col: 6 }));
        grid.appendChild(makeField('Заголовок над формой (необязательно)', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Оставить заявку'), { col: 6 }));
        return grid;
      }

      case 'feature_cards': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок секции карточек', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Ключевые возможности платформы'), { col: 6 }));
        grid.appendChild(makeField('Число колонок на Desktop', makePills(data.columns || '3', [
          ['2', '2 колонки'],
          ['3', '3 колонки'],
          ['4', '4 колонки'],
        ], (v) => { data.columns = v; commit(); }), { col: 6 }));
        grid.appendChild(makeField('Подзаголовок секции', makeTextInput(data.subtitle, (v) => { data.subtitle = v; commit(); }, 'Краткое пояснение…'), { col: 12 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить карточку преимущества',
          makeDefaultItem: () => ({ badge: '', icon: '', title: '', text: '', tags: [], url: '', link_label: '' }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = 'Карточка #' + (idx + 1) + (it.title ? ' — ' + it.title : '');
            g.appendChild(makeField('Заголовок карточки', makeTextInput(it.title, (v) => { it.title = v; titleSpan.textContent = 'Карточка #' + (idx + 1) + (v ? ' — ' + v : ''); commit(); }, 'Защищённый контур'), { required: true, col: 6 }));
            g.appendChild(makeField('Бейдж сверху', makeTextInput(it.badge, (v) => { it.badge = v; commit(); }, 'Безопасность'), { col: 3 }));
            g.appendChild(makeField('Иконка (emoji / код)', makeTextInput(it.icon, (v) => { it.icon = v; commit(); }, '🛡️'), { col: 3 }));
            g.appendChild(makeField('Описание', makeTextarea(it.text, (v) => { it.text = v; commit(); }, { rows: 2 }), { required: true, col: 12 }));
            g.appendChild(makeField('Теги (через запятую)', makeTextInput((it.tags || []).join(', '), (v) => {
              it.tags = v.split(',').map((s) => s.trim()).filter(Boolean);
              commit();
            }, 'On-Premise, Реестр ПО, ФСТЭК'), { col: 4 }));
            g.appendChild(makeField('Ссылка (URL)', makeTextInput(it.url, (v) => { it.url = v; commit(); }, '/sozdaem/osk/'), { col: 4 }));
            g.appendChild(makeField('Текст ссылки', makeTextInput(it.link_label, (v) => { it.link_label = v; commit(); }, 'Подробнее →'), { col: 4 }));
          },
        }));
        return grid;
      }

      case 'step_timeline': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок этапов', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Этапы внедрения'), { col: 6 }));
        grid.appendChild(makeField('Подзаголовок', makeTextInput(data.subtitle, (v) => { data.subtitle = v; commit(); }, 'От обследования до промышленного запуска'), { col: 6 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить шаг / этап',
          makeDefaultItem: (n) => ({ step: String(n + 1).padStart(2, '0'), badge: '', title: '', text: '' }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = 'Этап #' + (idx + 1) + (it.title ? ' — ' + it.title : '');
            g.appendChild(makeField('Номер / код шага', makeTextInput(it.step, (v) => { it.step = v; commit(); }, '01'), { col: 2 }));
            g.appendChild(makeField('Срок / бейдж', makeTextInput(it.badge, (v) => { it.badge = v; commit(); }, '1–2 недели'), { col: 3 }));
            g.appendChild(makeField('Название этапа', makeTextInput(it.title, (v) => { it.title = v; titleSpan.textContent = 'Этап #' + (idx + 1) + (v ? ' — ' + v : ''); commit(); }, 'Аудит и развёртывание стенда'), { required: true, col: 7 }));
            g.appendChild(makeField('Описание работ', makeTextarea(it.text, (v) => { it.text = v; commit(); }, { rows: 2 }), { required: true, col: 12 }));
          },
        }));
        return grid;
      }

      case 'doc_links': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок блока ссылок и документов', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Документация и открытые репозитории'), { col: 6 }));
        grid.appendChild(makeField('Поясняющий текст', makeTextInput(data.text, (v) => { data.text = v; commit(); }, 'Материалы для архитекторов и заказчиков'), { col: 6 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить ссылку или документ',
          makeDefaultItem: () => ({ title: '', url: '', file_id: null, icon: '', badge: '' }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = 'Ссылка #' + (idx + 1) + (it.title ? ' — ' + it.title : '');
            g.appendChild(makeField('Название материала', makeTextInput(it.title, (v) => { it.title = v; titleSpan.textContent = 'Ссылка #' + (idx + 1) + (v ? ' — ' + v : ''); commit(); }, 'Инструкция по эксплуатации (PDF)'), { required: true, col: 6 }));
            g.appendChild(makeField('Бейдж', makeTextInput(it.badge, (v) => { it.badge = v; commit(); }, 'PDF · 1,2 МБ или GitHub'), { col: 3 }));
            g.appendChild(makeField('Иконка', makeTextInput(it.icon, (v) => { it.icon = v; commit(); }, '📄'), { col: 3 }));
            g.appendChild(makeField('Файл в Filer (если локальный документ)', makeFilerPicker(it.file_id, (id) => { it.file_id = id; commit(); }, { kind: 'all' }), { col: 6 }));
            g.appendChild(makeField('Или внешняя/внутренняя ссылка (URL)', makeTextInput(it.url, (v) => { it.url = v; commit(); }, 'https://github.com/infolabs/…'), { col: 6 }));
          },
        }));
        return grid;
      }

      case 'cv_experience': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок раздела опыта CV', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Опыт и ключевые роли в проектах'), { col: 12 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить позицию опыта / проект',
          makeDefaultItem: () => ({ period: '', role: '', organization: '', summary: '', highlights: [], project_entity_id: null, project_url: '', project_label: '' }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = (it.period ? it.period + ' · ' : '') + (it.role || ('Опыт #' + (idx + 1)));
            g.appendChild(makeField('Период', makeTextInput(it.period, (v) => { it.period = v; commit(); }, '2022 — н.в.'), { required: true, col: 3 }));
            g.appendChild(makeField('Роль / должность', makeTextInput(it.role, (v) => { it.role = v; commit(); }, 'Ведущий архитектор'), { required: true, col: 5 }));
            g.appendChild(makeField('Организация / контур', makeTextInput(it.organization, (v) => { it.organization = v; commit(); }, 'Инфолабс'), { col: 4 }));
            g.appendChild(makeField('Краткое описание зоны ответственности', makeTextarea(it.summary, (v) => { it.summary = v; commit(); }, { rows: 2 }), { col: 12 }));
            g.appendChild(makeField('Ключевые достижения (по одному пункту на строку)', makeTextarea((it.highlights || []).join('\n'), (v) => {
              it.highlights = v.split('\n').map((s) => s.trim()).filter(Boolean);
              commit();
            }, { rows: 3, placeholder: 'Спроектировал ядро витрин данных\nВывел продукт в промышленную эксплуатацию' }), { col: 12 }));
            g.appendChild(makeField('Название связанного проекта', makeTextInput(it.project_label, (v) => { it.project_label = v; commit(); }, 'Платформа ДЖИНН'), { col: 5 }));
            g.appendChild(makeField('URL проекта', makeTextInput(it.project_url, (v) => { it.project_url = v; commit(); }, '/sozdaem/djinn/'), { col: 4 }));
            g.appendChild(makeField('ID сущности проекта в EDW', makeTextInput(it.project_entity_id || '', (v) => { it.project_entity_id = v ? Number(v) : null; commit(); }, 'Необязательно', 'number'), { col: 3 }));
          },
        }));
        return grid;
      }

      case 'cv_credentials': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок раздела свидетельств и патентов', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Реестр отечественного ПО, патенты и сертификаты'), { col: 12 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить свидетельство / сертификат',
          makeDefaultItem: () => ({ kind: 'software_registry', title: '', number: '', issuer: '', year: '', role: '', url: '', file_id: null }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = it.title || ('Свидетельство #' + (idx + 1));
            g.appendChild(makeField('Тип записи', makeSelect(it.kind || 'rospatent_evm', [
              ['software_registry', 'Реестр отечественного ПО Минцифры РФ'],
              ['rospatent_evm', 'Свидетельство Роспатента (программа для ЭВМ / БД)'],
              ['patent', 'Патент на изобретение / ПМ'],
              ['certificate', 'Профессиональный сертификат'],
              ['award', 'Отраслевая награда / премия'],
            ], (v) => { it.kind = v; commit(); }), { col: 5 }));
            g.appendChild(makeField('Наименование ПО / документа', makeTextInput(it.title, (v) => { it.title = v; titleSpan.textContent = v || ('Свидетельство #' + (idx + 1)); commit(); }, 'Омниканальная диалоговая система «ДЖИНН»'), { required: true, col: 7 }));
            g.appendChild(makeField('Реестровый № / номер', makeTextInput(it.number, (v) => { it.number = v; commit(); }, '№ 26902'), { col: 3 }));
            g.appendChild(makeField('Орган выдачи', makeTextInput(it.issuer, (v) => { it.issuer = v; commit(); }, 'Минцифры России'), { col: 4 }));
            g.appendChild(makeField('Год', makeTextInput(it.year, (v) => { it.year = v; commit(); }, '2025'), { col: 2 }));
            g.appendChild(makeField('Роль автора', makeTextInput(it.role, (v) => { it.role = v; commit(); }, 'Соавтор'), { col: 3 }));
            g.appendChild(makeField('Скан / PDF в Filer', makeFilerPicker(it.file_id, (id) => { it.file_id = id; commit(); }, { kind: 'all' }), { col: 6 }));
            g.appendChild(makeField('Внешняя ссылка на реестр (URL)', makeTextInput(it.url, (v) => { it.url = v; commit(); }, 'https://reestr.digital.gov.ru/…'), { col: 6 }));
          },
        }));
        return grid;
      }

      case 'cv_education': {
        if (!Array.isArray(data.items)) data.items = [];
        grid.appendChild(makeField('Заголовок раздела образования и публикаций', makeTextInput(data.title, (v) => { data.title = v; commit(); }, 'Образование, курсы и научные публикации'), { col: 12 }));
        grid.appendChild(buildRepeatableList({
          items: data.items,
          addLabel: '+ Добавить образование / публикацию',
          makeDefaultItem: () => ({ kind: 'education', title: '', organization: '', year: '', details: '', url: '' }),
          onMutate: commit,
          renderItem: (it, idx, g, titleSpan) => {
            titleSpan.textContent = it.title || ('Запись #' + (idx + 1));
            g.appendChild(makeField('Категория', makeSelect(it.kind || 'education', [
              ['education', 'Высшее образование / учёная степень'],
              ['course', 'Повышение квалификации / курс'],
              ['publication', 'Научная статья / доклад'],
            ], (v) => { it.kind = v; commit(); }), { col: 4 }));
            g.appendChild(makeField('Специальность / название работы', makeTextInput(it.title, (v) => { it.title = v; titleSpan.textContent = v || ('Запись #' + (idx + 1)); commit(); }), { required: true, col: 8 }));
            g.appendChild(makeField('ВУЗ / издание / площадка', makeTextInput(it.organization, (v) => { it.organization = v; commit(); }), { col: 6 }));
            g.appendChild(makeField('Год', makeTextInput(it.year, (v) => { it.year = v; commit(); }, '2020'), { col: 2 }));
            g.appendChild(makeField('Ссылка (URL)', makeTextInput(it.url, (v) => { it.url = v; commit(); }, 'https://…'), { col: 4 }));
            g.appendChild(makeField('Детали / выходные данные', makeTextarea(it.details, (v) => { it.details = v; commit(); }, { rows: 2 }), { col: 12 }));
          },
        }));
        return grid;
      }

      default: {
        // Universal schema-driven fallback for custom host-registered BlockTypes
        const schema = CTX.schemasByType.get(type);
        if (!schema || !schema.fields) {
          grid.appendChild(el('div', { className: 'edwbe-hint edwbe-col-12' }, 'Для этого типа блока используйте вкладку JSON в правом верхнем углу.'));
          return grid;
        }
        Object.entries(schema.fields).forEach(([fk, fm]) => {
          if (fm.enum) {
            grid.appendChild(makeField(fk, makeSelect(data[fk] || fm.default || '', fm.enum.map((e) => [e, e]), (v) => { data[fk] = v; commit(); }), { required: fm.required, col: 6 }));
          } else if (fm.type === 'boolean') {
            const cb = el('input', { type: 'checkbox' });
            cb.checked = Boolean(data[fk]);
            cb.addEventListener('change', () => { data[fk] = cb.checked; commit(); });
            grid.appendChild(makeField(fk, cb, { col: 4 }));
          } else if (fm.type === 'integer') {
            grid.appendChild(makeField(fk, makeTextInput(data[fk] ?? '', (v) => { data[fk] = v === '' ? null : Number(v); commit(); }, '', 'number'), { required: fm.required, col: 4 }));
          } else if (fm.type === 'string') {
            const ctrl = (fm.max_length && fm.max_length > 400)
              ? makeTextarea(data[fk] || '', (v) => { data[fk] = v; commit(); }, { rows: 3 })
              : makeTextInput(data[fk] || '', (v) => { data[fk] = v; commit(); });
            grid.appendChild(makeField(fk, ctrl, { required: fm.required, col: (fm.max_length && fm.max_length > 400) ? 12 : 6 }));
          }
        });
        return grid;
      }
    }
  }

  /* ==========================================================================
     Inline Row Mounting, Header Summary & Block Move Up / Down
     ========================================================================== */
  function summarizeBlockData(type, d) {
    if (!d || typeof d !== 'object') return '';
    if (type === 'rich_text' && d.html) {
      return d.html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 75);
    }
    if (type === 'markdown' && d.text) return d.text.replace(/\s+/g, ' ').trim().slice(0, 75);
    if (d.title) return String(d.title).slice(0, 75);
    if (d.caption) return String(d.caption).slice(0, 75);
    if (d.origin_name) return String(d.origin_name).slice(0, 75);
    if (d.text) return String(d.text).slice(0, 75);
    if (d.form_slug) return 'Форма: ' + d.form_slug;
    if (d.data_mart_id) return 'Витрина #' + d.data_mart_id;
    if (d.file_id) {
      const f = CTX.files.get(Number(d.file_id));
      return f ? f.name : ('Файл #' + d.file_id);
    }
    if (Array.isArray(d.items) && d.items.length) return 'Элементов: ' + d.items.length;
    return '';
  }

  function renumberAllBlockPositions(groupEl) {
    if (!groupEl) return;
    const rows = Array.from(groupEl.querySelectorAll('.inline-related:not(.empty-form)'));
    rows.forEach((row, idx) => {
      const delCb = row.querySelector('input[name$="-DELETE"]');
      if (delCb && delCb.checked) return;
      const posIn = row.querySelector('input[name$="-position"]');
      if (posIn) posIn.value = String(idx);
    });
  }

  function moveInlineBlock(inlineEl, dir) {
    const parent = inlineEl.parentElement;
    if (!parent) return;
    const siblings = Array.from(parent.querySelectorAll(':scope > .inline-related:not(.empty-form)'));
    const idx = siblings.indexOf(inlineEl);
    if (idx < 0) return;
    const targetIdx = idx + dir;
    if (targetIdx < 0 || targetIdx >= siblings.length) return;
    const target = siblings[targetIdx];
    if (dir < 0) {
      parent.insertBefore(inlineEl, target);
    } else {
      parent.insertBefore(inlineEl, target.nextSibling);
    }
    renumberAllBlockPositions(parent);
  }

  const mountedRows = new WeakSet();

  async function mountInlineRow(inlineEl, { isNewlyAdded = false } = {}) {
    if (!inlineEl || isTemplateRow(inlineEl) || mountedRows.has(inlineEl)) return;
    const typeSelect = inlineEl.querySelector('select[name$="-block_type"]');
    const dataTextarea = inlineEl.querySelector('textarea[name$="-data"]');
    if (!typeSelect || !dataTextarea) return;
    mountedRows.add(inlineEl);

    await ensureContextLoaded();

    // Ensure dynamic select2 is active on block_type
    if (window.GoGenSelect2 && typeof window.GoGenSelect2.enhanceSelect === 'function') {
      window.GoGenSelect2.enhanceSelect(typeSelect, {
        searchPlaceholder: 'Найти тип блока (текст, фото, галерея, таблица, видео…)',
      });
    }

    if (isNewlyAdded || inlineEl.querySelector('.errorlist')) {
      // Uncollapse newly added or errored inline block
      inlineEl.classList.remove('collapsed');
      const fs = inlineEl.querySelector('fieldset.collapse');
      if (fs) fs.classList.remove('collapsed');
    }

    if (isNewlyAdded) {
      // Auto-assign next sequential position
      const groupEl = inlineEl.closest('.inline-group');
      if (groupEl) {
        let maxPos = -1;
        groupEl.querySelectorAll('.inline-related:not(.empty-form) input[name$="-position"]').forEach((inp) => {
          if (inp.closest('.inline-related') === inlineEl) return;
          const n = parseInt(inp.value, 10);
          if (!Number.isNaN(n) && n > maxPos) maxPos = n;
        });
        const myPos = inlineEl.querySelector('input[name$="-position"]');
        if (myPos) myPos.value = String(maxPos + 1);
      }
    }

    // Add summary + move ↑ / ↓ buttons to the inline <h3> header
    const h3 = inlineEl.querySelector(':scope > h3');
    let summarySpan = null;
    if (h3 && !h3.querySelector('.edwbe-inline-move')) {
      const collapseBtn = el('button', {
        type: 'button',
        className: 'edwbe-card-collapse-btn',
        title: 'Свернуть / развернуть карточку блока',
        'aria-expanded': 'true',
      }, '▾');
      function toggleCardCollapse(forceCollapsed) {
        const nextCollapsed = typeof forceCollapsed === 'boolean'
          ? forceCollapsed
          : !inlineEl.classList.contains('is-block-collapsed');
        inlineEl.classList.toggle('is-block-collapsed', nextCollapsed);
        collapseBtn.textContent = nextCollapsed ? '▸' : '▾';
        collapseBtn.setAttribute('aria-expanded', nextCollapsed ? 'false' : 'true');
      }
      inlineEl._edwbeSetCollapsed = toggleCardCollapse;
      collapseBtn.addEventListener('click', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        toggleCardCollapse();
      });
      h3.classList.add('edwbe-collapsible-h3');
      h3.addEventListener('click', (ev) => {
        if (ev.target.closest('button, input, label, a, .delete')) return;
        toggleCardCollapse();
      });
      h3.insertBefore(collapseBtn, h3.firstChild);

      summarySpan = el('span', { className: 'edwbe-inline-summary' });
      const moveBox = el('span', { className: 'edwbe-inline-move' }, [
        el('button', {
          type: 'button',
          className: 'edwbe-btn is-sm',
          title: 'Поднять блок выше',
          onClick: (ev) => { ev.preventDefault(); ev.stopPropagation(); moveInlineBlock(inlineEl, -1); },
        }, '↑'),
        el('button', {
          type: 'button',
          className: 'edwbe-btn is-sm',
          title: 'Опустить блок ниже',
          onClick: (ev) => { ev.preventDefault(); ev.stopPropagation(); moveInlineBlock(inlineEl, 1); },
        }, '↓'),
      ]);
      const delSpan = h3.querySelector('span.delete');
      if (delSpan) {
        h3.insertBefore(summarySpan, delSpan);
        h3.insertBefore(moveBox, delSpan);
      } else {
        h3.append(summarySpan, moveBox);
      }
    } else if (h3) {
      summarySpan = h3.querySelector('.edwbe-inline-summary');
    }

    let currentMode = 'visual'; // 'visual' | 'json'
    let currentType = typeSelect.value || 'rich_text';
    let currentData = {};
    let initialParseFailed = false;

    try {
      const raw = (dataTextarea.value || '').trim();
      const parsed = raw ? JSON.parse(raw) : {};
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        const isEmptyObj = Object.keys(parsed).length === 0;
        currentData = isEmptyObj ? defaultDataForType(currentType, {}) : defaultDataForType(currentType, parsed);
      } else {
        currentData = defaultDataForType(currentType, {});
      }
    } catch (_) {
      initialParseFailed = true;
      currentMode = 'json';
    }

    dataTextarea.classList.add('edwbe-native-hidden');

    const root = el('div', { className: 'edwbe-root' });
    const typeLabelSpan = el('span');
    const typeCodeSpan = el('span', { className: 'edwbe-type-code' });
    const chip = el('div', { className: 'edwbe-type-chip' }, [typeLabelSpan, typeCodeSpan]);

    const btnVisual = el('button', { type: 'button', className: 'edwbe-mode-btn' }, 'Визуально');
    const btnJson = el('button', { type: 'button', className: 'edwbe-mode-btn' }, 'JSON');
    const modeSwitch = el('div', { className: 'edwbe-mode-switch' }, [btnVisual, btnJson]);

    const topbar = el('div', { className: 'edwbe-topbar' }, [
      chip,
      el('div', { className: 'edwbe-topbar-actions' }, [modeSwitch]),
    ]);

    const visualPane = el('div', { className: 'edwbe-body' });
    const jsonPane = el('div', { className: 'edwbe-json-pane', style: 'display:none;' });
    const jsonTa = el('textarea', { className: 'edwbe-json-textarea', spellcheck: 'false' });
    const jsonErr = el('div', { className: 'edwbe-json-error', style: 'display:none;' });
    jsonPane.append(jsonTa, jsonErr);

    root.append(topbar, visualPane, jsonPane);
    dataTextarea.parentNode.insertBefore(root, dataTextarea.nextSibling);

    function updateHeaderSummary() {
      typeLabelSpan.textContent = 'Содержимое блока: ' + (TYPE_LABELS[currentType] || currentType);
      typeCodeSpan.textContent = currentType;
      if (summarySpan) {
        const brief = summarizeBlockData(currentType, currentData);
        summarySpan.textContent = '— [' + (TYPE_LABELS[currentType] || currentType) + ']' + (brief ? ' «' + brief + '»' : '');
      }
    }

    function syncHiddenTextarea() {
      const clean = cleanPayloadForSave(currentType, currentData);
      const serialized = JSON.stringify(clean, null, 2);
      dataTextarea.value = serialized;
      if (currentMode === 'visual') {
        jsonTa.value = serialized;
      }
      updateHeaderSummary();
    }

    function rebuildVisual() {
      visualPane.innerHTML = '';
      visualPane.appendChild(renderVisualBody(currentType, currentData, syncHiddenTextarea));
      syncHiddenTextarea();
    }

    function setMode(nextMode) {
      if (nextMode === 'visual' && currentMode === 'json') {
        try {
          const parsed = JSON.parse(jsonTa.value || '{}');
          if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            throw new Error('Ожидался JSON-объект {...}');
          }
          currentData = defaultDataForType(currentType, parsed);
          jsonErr.style.display = 'none';
        } catch (err) {
          jsonErr.textContent = 'Невозможно переключиться в визуальный режим — ошибка в JSON: ' + err.message;
          jsonErr.style.display = 'block';
          return;
        }
      }
      currentMode = nextMode;
      btnVisual.classList.toggle('is-active', currentMode === 'visual');
      btnJson.classList.toggle('is-active', currentMode === 'json');
      if (currentMode === 'visual') {
        jsonPane.style.display = 'none';
        visualPane.style.display = 'block';
        rebuildVisual();
      } else {
        visualPane.style.display = 'none';
        jsonPane.style.display = 'block';
        if (!initialParseFailed) {
          jsonTa.value = JSON.stringify(cleanPayloadForSave(currentType, currentData), null, 2);
        } else {
          jsonTa.value = dataTextarea.value;
          initialParseFailed = false;
        }
      }
    }

    btnVisual.addEventListener('click', () => setMode('visual'));
    btnJson.addEventListener('click', () => setMode('json'));

    jsonTa.addEventListener('input', () => {
      dataTextarea.value = jsonTa.value;
      try {
        const parsed = JSON.parse(jsonTa.value || '{}');
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          throw new Error('Ожидается JSON-объект {...}');
        }
        currentData = parsed;
        jsonErr.style.display = 'none';
        updateHeaderSummary();
      } catch (err) {
        jsonErr.textContent = 'Синтаксическая ошибка JSON: ' + err.message;
        jsonErr.style.display = 'block';
      }
    });

    typeSelect.addEventListener('change', () => {
      const nextType = typeSelect.value || 'rich_text';
      if (nextType === currentType) return;
      currentType = nextType;
      currentData = defaultDataForType(currentType, currentData);
      if (currentMode === 'visual') {
        rebuildVisual();
      } else {
        jsonTa.value = JSON.stringify(cleanPayloadForSave(currentType, currentData), null, 2);
        dataTextarea.value = jsonTa.value;
        updateHeaderSummary();
      }
    });

    setMode(currentMode);
  }

  function collectLiveDraftFromDom(metaEl) {
    const entityKind = (metaEl && metaEl.dataset.entityKind) || 'publication';
    const rawId = metaEl && metaEl.dataset.entityId ? parseInt(metaEl.dataset.entityId, 10) : 0;

    const blocks = [];
    document.querySelectorAll('.inline-related').forEach((row) => {
      if (isTemplateRow(row)) return;
      const typeSel = row.querySelector('select[name$="-block_type"]');
      const dataTa = row.querySelector('textarea[name$="-data"]');
      if (!typeSel || !dataTa) return;
      const delCb = row.querySelector('input[type="checkbox"][name$="-DELETE"]');
      if (delCb && delCb.checked) return;
      const skipCb = row.querySelector('input[type="checkbox"][name$="-skip_routing"]');
      let parsed = {};
      try {
        const v = JSON.parse(dataTa.value || '{}');
        if (v && typeof v === 'object' && !Array.isArray(v)) parsed = v;
      } catch (_e) {
        parsed = {};
      }
      blocks.push({
        block_type: typeSel.value || 'rich_text',
        data: parsed,
        skip_routing: !!(skipCb && skipCb.checked),
      });
    });

    if (entityKind === 'layout') {
      const keyEl = document.getElementById('id_key');
      const titleEl = document.getElementById('id_title');
      const targetEl = document.getElementById('id_target');
      const defEl = document.getElementById('id_is_default');
      const descEl = document.getElementById('id_description');
      const codeEl = document.getElementById('id_template_code');
      const keyVal = keyEl ? keyEl.value.trim() : '';
      const titleVal = titleEl ? titleEl.value.trim() : '';
      const descVal = descEl ? descEl.value.trim() : '';
      return {
        entity_id: rawId > 0 ? rawId : null,
        entity_kind: 'layout',
        key: keyVal,
        title: titleVal || keyVal,
        target: targetEl ? targetEl.value : 'publication',
        is_default: Boolean(defEl && defEl.checked),
        description: descVal,
        lead: descVal,
        template_code: codeEl ? codeEl.value : '',
        blocks: [],
      };
    }

    if (entityKind === 'person') {
      const nameEl = document.getElementById('id_name');
      const posEl = document.getElementById('id_position');
      const expEl = document.getElementById('id_experience_years');
      const headEl = document.getElementById('id_headline');
      const bioEl = document.getElementById('id_bio');
      const geoEl = document.getElementById('id_geo_summary');
      const kfEl = document.getElementById('id_key_facts');
      let keyFacts = [];
      if (kfEl && kfEl.value) {
        try {
          const parsedKf = JSON.parse(kfEl.value);
          if (Array.isArray(parsedKf)) keyFacts = parsedKf;
        } catch (_e) {
          keyFacts = [];
        }
      }
      const nameVal = nameEl ? nameEl.value : '';
      const posVal = posEl ? posEl.value : '';
      const headVal = headEl ? headEl.value : '';
      const bioVal = bioEl ? bioEl.value : '';
      const geoVal = geoEl ? geoEl.value : '';
      const expVal = expEl && expEl.value !== '' ? parseInt(expEl.value, 10) : null;
      return {
        entity_id: rawId > 0 ? rawId : null,
        entity_kind: 'person',
        name: nameVal,
        position: posVal,
        experience_years: Number.isFinite(expVal) ? expVal : null,
        headline: headVal,
        bio: bioVal,
        geo_summary: geoVal,
        key_facts: keyFacts,
        title: (nameVal || posVal),
        subtitle: headVal,
        lead: (bioVal || geoVal),
        blocks: blocks,
      };
    }

    const titleEl = document.getElementById('id_title');
    const subEl = document.getElementById('id_subtitle') || document.getElementById('id_menu_title');
    const leadEl = document.getElementById('id_lead');

    return {
      entity_id: rawId > 0 ? rawId : null,
      entity_kind: entityKind,
      title: titleEl ? titleEl.value : '',
      subtitle: subEl ? subEl.value : '',
      lead: leadEl ? leadEl.value : '',
      blocks: blocks,
    };
  }

  function clearWorkingTreeAiMarkers(treeWrap) {
    if (!treeWrap) return;
    treeWrap.querySelectorAll('.edw-tree-row.is-ai-applied, .edw-tree-row.is-ai-new, .edw-tree-row.is-ai-confirmed').forEach((r) => {
      r.classList.remove('is-ai-applied', 'is-ai-new', 'is-ai-confirmed');
    });
    treeWrap.querySelectorAll('.edwpub-tree-ai-badge').forEach((b) => b.remove());
  }

  function expandTreeAncestorsForCheckbox(cb) {
    let cur = cb ? cb.closest('ul.edw-tree-children') : null;
    while (cur) {
      if (cur.hidden) {
        cur.hidden = false;
        const parentLi = cur.parentElement;
        const toggle = parentLi
          ? parentLi.querySelector(':scope > .edw-tree-row > .edw-tree-toggle')
          : null;
        if (toggle) toggle.textContent = '▾';
      }
      cur = cur.parentElement ? cur.parentElement.closest('ul.edw-tree-children') : null;
    }
  }

  function attachTreeAiBadge(cb, kind, pct) {
    const row = cb ? cb.closest('.edw-tree-row') : null;
    const lbl = cb ? cb.closest('.edw-tree-label') : null;
    if (!row || !lbl) return;
    row.classList.remove('is-ai-applied', 'is-ai-new', 'is-ai-confirmed');
    lbl.querySelectorAll('.edwpub-tree-ai-badge').forEach((b) => b.remove());
    if (!kind) return;

    const isNew = kind === 'new';
    row.classList.add('is-ai-applied', isNew ? 'is-ai-new' : 'is-ai-confirmed');
    const text = isNew
      ? ('✨ Новая отметка ИИ' + (pct != null ? ' · ' + pct + '%' : ''))
      : ('✓ Подтверждено ИИ' + (pct != null ? ' · ' + pct + '%' : ''));
    const badge = el('span', {
      className: 'edwpub-tree-ai-badge ' + (isNew ? 'is-new' : 'is-confirmed'),
    }, text);
    lbl.appendChild(badge);
  }

  function scrollTreeRowIntoContainer(treeWrap, targetRow) {
    if (!treeWrap || !targetRow) return;
    const wrapRect = treeWrap.getBoundingClientRect();
    const rowRect = targetRow.getBoundingClientRect();
    if (rowRect.top < wrapRect.top + 16 || rowRect.bottom > wrapRect.bottom - 16) {
      const offset = rowRect.top - wrapRect.top + treeWrap.scrollTop - Math.max(24, wrapRect.height * 0.28);
      treeWrap.scrollTo({ top: Math.max(0, offset), behavior: 'smooth' });
    }
  }

  function initLiveS1Autotagger() {
    const metaEl = document.getElementById('edwpub-ai-form-meta');
    const widget = document.querySelector('.edw-working-terms-widget');
    if (!metaEl || !widget || widget.dataset.s1AutotagMounted === '1') return;
    const toolbar = widget.querySelector('.edw-tree-toolbar');
    const treeWrap = widget.querySelector('[data-role="tree"]');
    if (!toolbar || !treeWrap) return;
    widget.dataset.s1AutotagMounted = '1';

    const entityKind = metaEl.dataset.entityKind || 'publication';
    const counterEl = toolbar.querySelector('[data-role="counter"]');
    let btnResetTimer = null;

    const aiBtnIcon = el('span', { className: 'edwpub-ai-btn-icon', 'aria-hidden': 'true' }, '✨');
    const aiBtnLabel = el('span', { className: 'edwpub-ai-btn-label' }, 'Авторазметка ИИ (S1)');
    const aiBtn = el('button', {
      type: 'button',
      id: 'edwpub-ai-btn',
      className: 'edwpub-ai-autotag-btn',
      title: entityKind === 'layout'
        ? 'Проанализировать название, тип, аннотацию «Когда применять» и код шаблона через System-One (Laya) и расставить профиль терминов маршрутизации'
        : 'Проанализировать текущий текст и блоки на экране через System-One и сразу расставить отметки в дереве',
    }, [aiBtnIcon, aiBtnLabel]);

    const aiStatus = el('span', {
      id: 'edwpub-ai-status',
      className: 'edwpub-ai-inline-status',
    });

    if (counterEl) {
      toolbar.insertBefore(aiBtn, counterEl);
      toolbar.insertBefore(aiStatus, counterEl);
    } else {
      toolbar.append(aiBtn, aiStatus);
    }

    const progressTrack = el('div', { className: 'edwpub-ai-progress-track', 'aria-hidden': 'true' }, [
      el('div', { className: 'edwpub-ai-progress-bar' }),
    ]);
    progressTrack.hidden = true;
    widget.insertBefore(progressTrack, treeWrap);

    const drawer = el('div', {
      id: 'edwpub-ai-panel',
      className: 'edwpub-ai-drawer',
    });
    drawer.hidden = true;
    widget.insertBefore(drawer, treeWrap);
    let activeRunId = 0;

    function setButtonState(mode, labelText) {
      if (btnResetTimer) {
        clearTimeout(btnResetTimer);
        btnResetTimer = null;
      }
      aiBtn.classList.remove('is-loading', 'is-success');
      if (mode === 'loading') {
        aiBtn.disabled = true;
        aiBtn.setAttribute('aria-busy', 'true');
        aiBtn.classList.add('is-loading');
        aiBtnIcon.className = 'edwpub-ai-spinner';
        aiBtnIcon.textContent = '';
        aiBtnLabel.textContent = labelText || 'Идёт ИИ-разметка…';
        progressTrack.hidden = false;
        widget.classList.add('is-ai-loading');
      } else if (mode === 'success') {
        aiBtn.disabled = false;
        aiBtn.removeAttribute('aria-busy');
        aiBtn.classList.add('is-success');
        aiBtnIcon.className = 'edwpub-ai-btn-icon';
        aiBtnIcon.textContent = '✓';
        aiBtnLabel.textContent = labelText || 'Отметки расставлены';
        progressTrack.hidden = true;
        widget.classList.remove('is-ai-loading');
        btnResetTimer = setTimeout(() => {
          aiBtn.classList.remove('is-success');
          aiBtnIcon.textContent = '✨';
          aiBtnLabel.textContent = 'Переразметить ИИ (S1)';
        }, 4200);
      } else {
        aiBtn.disabled = false;
        aiBtn.removeAttribute('aria-busy');
        aiBtnIcon.className = 'edwpub-ai-btn-icon';
        aiBtnIcon.textContent = '✨';
        aiBtnLabel.textContent = labelText || 'Авторазметка ИИ (S1)';
        progressTrack.hidden = true;
        widget.classList.remove('is-ai-loading');
      }
    }

    function captureTreeSnapshot() {
      const checked = new Set();
      treeWrap.querySelectorAll('input[type="checkbox"]:checked').forEach((c) => {
        const v = parseInt(c.value, 10);
        if (v > 0) checked.add(v);
      });
      const pinEl = document.getElementById('id_pinned_layout');
      const pageLayoutEl = document.getElementById('id_layout_key');
      const autoRo = document.querySelector('.field-layout_key .readonly');
      return {
        checkedIds: checked,
        pinnedLayout: pinEl ? pinEl.value : '',
        pageLayout: pageLayoutEl ? pageLayoutEl.value : '',
        autoReadonlyText: autoRo ? autoRo.textContent : '',
      };
    }

    function restoreTreeSnapshot(snap) {
      activeRunId += 1;
      clearWorkingTreeAiMarkers(treeWrap);
      treeWrap.querySelectorAll('input[type="checkbox"]').forEach((c) => {
        const v = parseInt(c.value, 10);
        const want = snap.checkedIds.has(v);
        if (c.checked !== want) {
          c.checked = want;
          c.dispatchEvent(new Event('change', { bubbles: true }));
        }
      });
      const pinEl = document.getElementById('id_pinned_layout');
      if (pinEl) pinEl.value = snap.pinnedLayout;
      const pageLayoutEl = document.getElementById('id_layout_key');
      if (pageLayoutEl) pageLayoutEl.value = snap.pageLayout;
      const autoRo = document.querySelector('.field-layout_key .readonly');
      if (autoRo) autoRo.textContent = snap.autoReadonlyText;
    }

    function applyAndRenderS1Result(report, preSnapshot) {
      const myRunId = ++activeRunId;
      drawer.replaceChildren();
      if (report.error) {
        aiStatus.textContent = 'Ошибка S1: ' + report.error;
        drawer.hidden = true;
        setButtonState('idle');
        return;
      }

      clearWorkingTreeAiMarkers(treeWrap);

      // Clear active search filter so newly ticked branches are visible
      const searchInput = widget.querySelector('[data-role="search"]');
      if (searchInput && searchInput.value) {
        searchInput.value = '';
        searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      }

      const allTerms = Array.isArray(report.terms) ? report.terms : [];
      const selectableItems = [];
      const readonlyTerms = [];
      let addedCount = 0;
      let confirmedCount = 0;
      let firstNewRow = null;
      let firstConfirmedRow = null;

      // Apply accepted terms in reverse order so highest-confidence term wins XOR_RULE branches
      allTerms
        .filter((t) => t && t.accepted)
        .slice()
        .reverse()
        .forEach((t) => {
          const tid = Number(t.term_id);
          const treeCb = treeWrap.querySelector('input[type="checkbox"][value="' + String(tid) + '"]');
          if (!treeCb) return;
          expandTreeAncestorsForCheckbox(treeCb);
          if (!treeCb.checked) {
            treeCb.checked = true;
            treeCb.dispatchEvent(new Event('change', { bubbles: true }));
          }
        });

      // Now inspect settled checkbox state so XOR-displaced siblings are never miscounted
      allTerms.forEach((t) => {
        const tid = Number(t.term_id);
        const treeCb = treeWrap.querySelector('input[type="checkbox"][value="' + String(tid) + '"]');
        const pct = Math.round((Number(t.confidence) || 0) * 100);
        if (!treeCb) {
          if (t.accepted) readonlyTerms.push(t);
          return;
        }
        const wasChecked = preSnapshot.checkedIds.has(tid);
        let statusKind = null;
        if (treeCb.checked) {
          expandTreeAncestorsForCheckbox(treeCb);
          if (!wasChecked) {
            addedCount += 1;
            statusKind = 'new';
            attachTreeAiBadge(treeCb, 'new', pct);
            if (!firstNewRow) firstNewRow = treeCb.closest('.edw-tree-row');
          } else {
            confirmedCount += 1;
            statusKind = 'confirmed';
            attachTreeAiBadge(treeCb, 'confirmed', pct);
            if (!firstConfirmedRow) firstConfirmedRow = treeCb.closest('.edw-tree-row');
          }
        }
        selectableItems.push({ term: t, treeCb: treeCb, pct: pct, wasChecked: wasChecked, statusKind: statusKind });
      });

      // Auto-preview routed layout on Publication when pinned_layout is empty
      const layouts = Array.isArray(report.layouts) ? report.layouts : [];
      if (layouts.length && entityKind === 'publication') {
        const pinInput = document.getElementById('id_pinned_layout');
        const autoReadonly = document.querySelector('.field-layout_key .readonly');
        if ((!pinInput || !pinInput.value.trim()) && autoReadonly) {
          autoReadonly.textContent = String(layouts[0].key);
        }
      }

      scrollTreeRowIntoContainer(treeWrap, firstNewRow || firstConfirmedRow);

      const backendLabel = [
        report.backend || 's1',
        report.worker ? report.worker : '',
        report.latency_ms != null ? Math.round(report.latency_ms) + ' мс' : '',
      ].filter(Boolean).join(' · ');

      let summaryHeadline = '';
      let summaryClass = 'edwpub-ai-summary-badge';
      if (addedCount > 0) {
        summaryHeadline = '✓ Расставлено новых отметок: +' + addedCount +
          (confirmedCount > 0 ? ' (подтверждено существующих: ' + confirmedCount + ')' : '');
        summaryClass += ' is-added';
        setButtonState('success', 'Расставлено новых: +' + addedCount);
      } else if (confirmedCount > 0) {
        summaryHeadline = '✓ Проверено ИИ: все ' + confirmedCount + ' рекоменд. отметки уже стояли в дереве';
        summaryClass += ' is-confirmed';
        setButtonState('success', 'Проверено ИИ (' + confirmedCount + ')');
      } else {
        summaryHeadline = 'Новых уверенных отметок не добавлено — при необходимости отметьте кандидатов ниже';
        summaryClass += ' is-neutral';
        setButtonState('idle', 'Переразметить ИИ (S1)');
      }
      aiStatus.textContent = summaryHeadline + ' · ' + backendLabel;

      const headLeft = el('div', { className: 'edwpub-ai-drawer-title' }, [
        el('span', { className: summaryClass }, summaryHeadline),
        el('span', { className: 'edwbe-type-code' }, backendLabel),
      ]);

      const shapeLabels = Array.isArray(report.shape_labels) && report.shape_labels.length
        ? report.shape_labels
        : (report.shape || []);
      shapeLabels.forEach((lbl) => {
        headLeft.appendChild(el('span', { className: 'edwpub-ai-shape-chip' }, String(lbl)));
      });

      const undoBtn = el('button', {
        type: 'button',
        className: 'edwbe-btn is-sm',
        title: 'Вернуть выбор терминов к состоянию до нажатия ИИ-авторазметки',
      }, '↩ Отменить разметку ИИ');
      undoBtn.addEventListener('click', () => {
        restoreTreeSnapshot(preSnapshot);
        drawer.hidden = true;
        aiStatus.textContent = 'Авторазметка отменена.';
        setButtonState('idle', 'Авторазметка ИИ (S1)');
      });

      const closeBtn = el('button', {
        type: 'button',
        className: 'edwbe-btn is-sm',
        title: 'Скрыть панель сводки (выставленные в дереве галочки сохранятся)',
      }, 'Скрыть ×');
      closeBtn.addEventListener('click', () => {
        drawer.hidden = true;
      });

      drawer.appendChild(
        el('div', { className: 'edwpub-ai-drawer-head' }, [
          headLeft,
          el('div', { className: 'edwpub-ai-head-btns' }, [undoBtn, closeBtn]),
        ])
      );

      // Two-way live-synced term pills (toggling a pill immediately toggles the tree checkbox and vice versa)
      const termsWrap = el('div', { className: 'edwpub-ai-terms-grid' });
      const pillBindings = [];
      const syncAllDrawerPills = () => {
        if (myRunId !== activeRunId) return;
        pillBindings.forEach((b) => {
          const isChecked = b.treeCb.checked;
          if (b.pillCb.checked !== isChecked) {
            b.pillCb.checked = isChecked;
          }
          b.pill.classList.toggle('is-selected', isChecked);
          b.pill.classList.toggle('is-newly-added', isChecked && !b.wasChecked);
          if (isChecked) {
            attachTreeAiBadge(b.treeCb, b.wasChecked ? 'confirmed' : 'new', b.pct);
          } else {
            attachTreeAiBadge(b.treeCb, null, null);
          }
        });
      };

      if (!selectableItems.length) {
        termsWrap.appendChild(
          el('span', { className: 'edwbe-hint' }, 'Подходящих рабочих терминов для выбора не найдено.')
        );
      } else {
        selectableItems.forEach((item) => {
          const { term, treeCb, pct, wasChecked } = item;
          const pillCb = el('input', {
            type: 'checkbox',
            className: 'edwpub-term-cb',
            value: String(term.term_id),
          });
          pillCb.checked = treeCb.checked;

          let tagNode = null;
          if (pillCb.checked && !wasChecked) {
            tagNode = el('span', { className: 'edwpub-ai-term-new' }, '✨ новая');
          } else if (pillCb.checked && wasChecked) {
            tagNode = el('span', { className: 'edwpub-ai-term-already' }, '✓ стояла');
          }

          const pill = el(
            'label',
            {
              className:
                'edwpub-ai-term-pill' +
                (pillCb.checked ? ' is-selected' : '') +
                (pillCb.checked && !wasChecked ? ' is-newly-added' : ''),
            },
            [
              pillCb,
              el('span', { className: 'edwpub-ai-term-name' }, String(term.name || term.slug || term.term_id)),
              el('span', { className: 'edwpub-ai-term-conf' }, pct + '%'),
              tagNode,
            ]
          );

          pillBindings.push({ pill: pill, pillCb: pillCb, treeCb: treeCb, wasChecked: wasChecked, pct: pct });

          pillCb.addEventListener('change', () => {
            expandTreeAncestorsForCheckbox(treeCb);
            if (treeCb.checked !== pillCb.checked) {
              treeCb.checked = pillCb.checked;
              treeCb.dispatchEvent(new Event('change', { bubbles: true }));
            }
            syncAllDrawerPills();
            if (pillCb.checked) {
              scrollTreeRowIntoContainer(treeWrap, treeCb.closest('.edw-tree-row'));
            }
          });

          treeCb.addEventListener('change', () => {
            if (!drawer.hidden) syncAllDrawerPills();
          });

          termsWrap.appendChild(pill);
        });
      }
      drawer.appendChild(termsWrap);

      if (readonlyTerms.length) {
        drawer.appendChild(
          el('div', { className: 'edwbe-hint' },
            'Системные признаки (обновляются автоматически при сохранении): ' +
              readonlyTerms.map((t) => t.name || t.slug).join(', ')
          )
        );
      }

      if (layouts.length && entityKind !== 'layout') {
        const layoutRow = el('div', { className: 'edwpub-ai-layout-row' }, [
          el('span', { className: 'edwpub-ai-layout-label' }, 'Шаблон вёрстки:'),
        ]);

        const applyLayoutChoice = (val) => {
          if (entityKind === 'page' || entityKind === 'person') {
            const pageLayoutInput = document.getElementById('id_layout_key');
            if (pageLayoutInput) {
              pageLayoutInput.value = val === '__keep__' ? preSnapshot.pageLayout : val;
            }
          } else {
            const pinInput = document.getElementById('id_pinned_layout');
            const autoReadonly = document.querySelector('.field-layout_key .readonly');
            if (val.startsWith('__auto__:')) {
              const autoKey = val.slice('__auto__:'.length);
              if (pinInput) pinInput.value = '';
              if (autoReadonly && autoKey) autoReadonly.textContent = autoKey;
            } else if (val.startsWith('pin:')) {
              const pinKey = val.slice('pin:'.length);
              if (pinInput) pinInput.value = pinKey;
            }
          }
        };

        if (entityKind === 'page' || entityKind === 'person') {
          const curVal = preSnapshot.pageLayout.trim();
          if (curVal) {
            const keepRb = el('input', { type: 'radio', name: 'edwpub_layout_pick', value: '__keep__' });
            keepRb.checked = true;
            keepRb.addEventListener('change', () => { if (keepRb.checked) applyLayoutChoice('__keep__'); });
            layoutRow.appendChild(
              el('label', { className: 'edwpub-ai-layout-opt' }, [
                keepRb,
                el('span', {}, 'Оставить текущий ('),
                el('code', {}, curVal),
                el('span', {}, ')'),
              ])
            );
          }
          layouts.forEach((l, idx) => {
            const rb = el('input', { type: 'radio', name: 'edwpub_layout_pick', value: String(l.key) });
            if (!curVal && idx === 0) {
              rb.checked = true;
              applyLayoutChoice(String(l.key));
            }
            rb.addEventListener('change', () => { if (rb.checked) applyLayoutChoice(String(l.key)); });
            layoutRow.appendChild(
              el('label', { className: 'edwpub-ai-layout-opt' }, [
                rb,
                el('code', {}, String(l.key)),
                el('span', { className: 'edwbe-hint' }, '(' + (l.title || l.key) + ')'),
              ])
            );
          });
        } else {
          const top = layouts[0];
          const autoVal = '__auto__:' + String(top.key);
          const autoRb = el('input', { type: 'radio', name: 'edwpub_layout_pick', value: autoVal });
          autoRb.checked = !preSnapshot.pinnedLayout.trim();
          autoRb.addEventListener('change', () => { if (autoRb.checked) applyLayoutChoice(autoVal); });
          layoutRow.appendChild(
            el('label', { className: 'edwpub-ai-layout-opt' }, [
              autoRb,
              el('span', {}, 'Авто ('),
              el('code', {}, String(top.key)),
              el('span', { className: 'edwbe-hint' }, ' — ' + (top.title || top.key) + ')'),
            ])
          );
          layouts.forEach((l) => {
            const pinVal = 'pin:' + String(l.key);
            const rb = el('input', { type: 'radio', name: 'edwpub_layout_pick', value: pinVal });
            if (preSnapshot.pinnedLayout.trim() === String(l.key)) rb.checked = true;
            rb.addEventListener('change', () => { if (rb.checked) applyLayoutChoice(pinVal); });
            layoutRow.appendChild(
              el('label', { className: 'edwpub-ai-layout-opt' }, [
                rb,
                el('span', {}, 'Закрепить '),
                el('code', {}, String(l.key)),
              ])
            );
          });
        }
        drawer.appendChild(layoutRow);
      }

      drawer.hidden = false;
    }

    aiBtn.addEventListener('click', async () => {
      if (aiBtn.disabled) return;
      const draft = collectLiveDraftFromDom(metaEl);
      if (!draft.title.trim() && !draft.lead.trim() && !draft.blocks.length) {
        if (entityKind === 'layout') {
          aiStatus.textContent = 'Сначала укажите название шаблона или заполните поле «Когда применять».';
        } else if (entityKind === 'person') {
          aiStatus.textContent = 'Сначала заполните имя, должность, резюме или добавьте блок CV.';
        } else {
          aiStatus.textContent = 'Сначала заполните заголовок, лид или добавьте блок контента.';
        }
        return;
      }
      const preSnapshot = captureTreeSnapshot();
      setButtonState('loading', 'Идёт ИИ-разметка…');
      aiStatus.textContent = 'Анализируем текст и блоки через System-One…';
      try {
        const resp = await fetch('/api/publisher/ai/analyze-live/', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'X-CSRFToken': getCsrfToken(),
            'Content-Type': 'application/json',
            'Accept': 'application/json',
          },
          body: JSON.stringify(draft),
        });
        if (!resp.ok) {
          throw new Error('HTTP ' + resp.status);
        }
        const report = await resp.json();
        applyAndRenderS1Result(report, preSnapshot);
      } catch (err) {
        setButtonState('idle');
        aiStatus.textContent = 'Ошибка анализа: ' + (err && err.message ? err.message : err);
      }
    });
  }

  function initSmartEntityRefDrawer() {
    const refBtn = document.getElementById('edwpub-ref-btn');
    const refInput = document.getElementById('edwpub-ref-q');
    const refBox = document.getElementById('edwpub-ref-results');
    const metaEl = document.getElementById('edwpub-ai-form-meta');
    if (!refBtn || !refInput || !refBox || refBtn.dataset.refMounted === '1') return;
    refBtn.dataset.refMounted = '1';

    const excludeId = (metaEl && metaEl.dataset.entityId) || '';

    async function runSearch() {
      const q = refInput.value.trim();
      const url =
        '/api/publisher/editorial/entity-ref-search/?q=' +
        encodeURIComponent(q) +
        (excludeId ? '&exclude_id=' + encodeURIComponent(excludeId) : '');
      const resp = await fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
      if (!resp.ok) return;
      const data = await resp.json();
      const items = data.results || [];
      refBox.replaceChildren();
      if (!items.length) {
        refBox.appendChild(el('div', { class: 'edwbe-hint' }, ['Подходящих опубликованных материалов не найдено.']));
        refBox.hidden = false;
        return;
      }
      items.forEach((it) => {
        const snippet = String(it.html_snippet || '');
        const incutJson = JSON.stringify({ publication_ids: [it.id], side: 'auto' });

        const copyLinkBtn = el('button', { type: 'button', class: 'edwbe-btn is-sm' }, ['Копировать <a data-entity-ref>']);
        copyLinkBtn.addEventListener('click', () => {
          if (navigator.clipboard) navigator.clipboard.writeText(snippet);
          copyLinkBtn.textContent = '✓ Скопировано';
          setTimeout(() => { copyLinkBtn.textContent = 'Копировать <a data-entity-ref>'; }, 1500);
        });

        const copyIncutBtn = el('button', { type: 'button', class: 'edwbe-btn is-sm' }, ['JSON врезки']);
        copyIncutBtn.addEventListener('click', () => {
          if (navigator.clipboard) navigator.clipboard.writeText(incutJson);
          copyIncutBtn.textContent = '✓ Скопировано';
          setTimeout(() => { copyIncutBtn.textContent = 'JSON врезки'; }, 1500);
        });

        const row = el('div', { class: 'edwpub-ref-item' }, [
          el('div', { class: 'edwpub-ref-item-info' }, [
            el('div', {}, [
              el('strong', {}, ['#' + it.id + ' · ' + (it.title || '')]),
              el('span', { class: 'edwbe-hint' }, [' [' + (it.source || '') + ' · ' + (it.section_path || '/') + ']']),
            ]),
            el('code', { class: 'edwpub-ref-code' }, [snippet]),
          ]),
          el('div', { class: 'edwpub-ref-item-btns' }, [copyLinkBtn, copyIncutBtn]),
        ]);
        refBox.appendChild(row);
      });
      refBox.hidden = false;
    }

    refBtn.addEventListener('click', runSearch);
    refInput.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        runSearch();
      }
    });
  }

  function initFsmTopbarGuard() {
    const commentInput = document.getElementById('edwpub-fsm-comment');
    if (!commentInput) return;
    document.querySelectorAll('.edwpub-fsm-btn[data-comment-required="1"]').forEach((btn) => {
      btn.addEventListener('click', (ev) => {
        if (!commentInput.value.trim()) {
          ev.preventDefault();
          commentInput.classList.add('is-missing');
          commentInput.focus();
          commentInput.placeholder = 'Укажите причину возврата или снятия с публикации перед переходом!';
        }
      });
    });
    commentInput.addEventListener('input', () => {
      if (commentInput.value.trim()) commentInput.classList.remove('is-missing');
    });
  }

  function initCollapsibleAdminSections() {
    // 1. Ensure any native collapsed `<details>` containing validation errors opens automatically
    document.querySelectorAll('fieldset.module > details').forEach((det) => {
      if (det.querySelector('.errors, .errorlist')) {
        det.open = true;
      }
    });

    // 2. Make all non-`<details>` top-level blue section bars (`h2.fieldset-heading`, `h2.inline-heading`) collapsible on click (open by default)
    document.querySelectorAll('fieldset.module').forEach((fs) => {
      if (fs.closest('.inline-related')) return;
      const h2 = fs.querySelector(':scope > h2.fieldset-heading, :scope > h2.inline-heading');
      if (!h2 || h2.dataset.edwpubCollapsible === '1') return;
      h2.dataset.edwpubCollapsible = '1';
      h2.classList.add('edwpub-collapsible-heading');
      h2.setAttribute('role', 'button');
      h2.setAttribute('tabindex', '0');
      h2.setAttribute('aria-expanded', 'true');

      const caret = el('span', { className: 'edwpub-sec-caret', 'aria-hidden': 'true' }, '▾');
      h2.insertBefore(caret, h2.firstChild);

      function toggleSection() {
        const collapsed = fs.classList.toggle('edwpub-sec-collapsed');
        caret.textContent = collapsed ? '▸' : '▾';
        h2.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
      }

      h2.addEventListener('click', (ev) => {
        if (ev.target.closest('button, a, input, .edwpub-blocks-bulk-tools')) return;
        toggleSection();
      });
      h2.addEventListener('keydown', (ev) => {
        if (ev.target !== h2) return;
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          toggleSection();
        }
      });
    });

    // 3. Add bulk "Свернуть карточки / Развернуть карточки" buttons on the ContentBlocks section header
    const blocksHeading = document.getElementById('content_blocks-heading');
    if (blocksHeading && !blocksHeading.querySelector('.edwpub-blocks-bulk-tools')) {
      const setAllCards = (collapsed) => {
        const fs = blocksHeading.closest('fieldset.module');
        if (!collapsed && fs && fs.classList.contains('edwpub-sec-collapsed')) {
          fs.classList.remove('edwpub-sec-collapsed');
          const caret = blocksHeading.querySelector('.edwpub-sec-caret');
          if (caret) caret.textContent = '▾';
          blocksHeading.setAttribute('aria-expanded', 'true');
        }
        document.querySelectorAll('#content_blocks-group .inline-related').forEach((row) => {
          if (isTemplateRow(row)) return;
          if (typeof row._edwbeSetCollapsed === 'function') {
            row._edwbeSetCollapsed(collapsed);
          }
        });
      };

      const btnCollapseCards = el('button', {
        type: 'button',
        className: 'edwpub-head-mini-btn',
        title: 'Свернуть все карточки блоков контента до одной строки',
        onClick: (ev) => { ev.preventDefault(); ev.stopPropagation(); setAllCards(true); },
      }, 'Свернуть карточки');

      const btnExpandCards = el('button', {
        type: 'button',
        className: 'edwpub-head-mini-btn',
        title: 'Развернуть все карточки блоков контента',
        onClick: (ev) => { ev.preventDefault(); ev.stopPropagation(); setAllCards(false); },
      }, 'Развернуть карточки');

      const bulkTools = el('span', { className: 'edwpub-blocks-bulk-tools' }, [
        btnCollapseCards,
        btnExpandCards,
      ]);
      blocksHeading.appendChild(bulkTools);
    }
  }

  function initAllBlockInlines() {
    const rows = document.querySelectorAll('.inline-related');
    rows.forEach((row) => {
      if (!isTemplateRow(row) && row.querySelector('select[name$="-block_type"]')) {
        mountInlineRow(row, { isNewlyAdded: false });
      }
    });
    initCollapsibleAdminSections();
    initLiveS1Autotagger();
    initSmartEntityRefDrawer();
    initFsmTopbarGuard();
  }

  document.addEventListener('formset:added', (ev) => {
    const row = (ev && ev.detail && ev.detail.row) || (ev && ev.target);
    if (row && row.querySelector && row.querySelector('select[name$="-block_type"]')) {
      mountInlineRow(row, { isNewlyAdded: true });
    }
  });

  if (window.django && window.django.jQuery) {
    window.django.jQuery(document).on('formset:added', function (_ev, $row) {
      const row = $row && $row[0] ? $row[0] : null;
      if (row && row.querySelector && row.querySelector('select[name$="-block_type"]')) {
        mountInlineRow(row, { isNewlyAdded: true });
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAllBlockInlines);
  } else {
    initAllBlockInlines();
  }
})();
