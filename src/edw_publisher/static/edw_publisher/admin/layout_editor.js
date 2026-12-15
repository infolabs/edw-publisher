(function () {
  'use strict';

  function escHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function highlightHtmlAttrs(inner) {
    // Highlight tag name and attributes inside <...> (raw unescaped tag interior)
    const m = inner.match(/^(\/?\s*[a-zA-Z0-9_:-]+)([\s\S]*?)(\/?)$/);
    if (!m) return escHtml(inner);
    const tagName = '<span class="tok-tag">' + escHtml(m[1]) + '</span>';
    const rest = m[2].replace(
      /([a-zA-Z_:][a-zA-Z0-9_.:-]*)(\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?/g,
      function (_all, attr, valPart) {
        let out = '<span class="tok-attr">' + escHtml(attr) + '</span>';
        if (valPart) {
          const eqMatch = valPart.match(/^(\s*=\s*)([\s\S]*)$/);
          if (eqMatch) {
            out += escHtml(eqMatch[1]) + '<span class="tok-str">' + escHtml(eqMatch[2]) + '</span>';
          } else {
            out += escHtml(valPart);
          }
        }
        return out;
      }
    );
    return tagName + rest + '<span class="tok-tag">' + escHtml(m[3]) + '</span>';
  }

  function highlightDtlHtml(source) {
    const src = String(source || '');
    // Match DTL comment {# ... #}, DTL block {% ... %}, DTL var {{ ... }}, HTML comment <!-- ... -->, HTML tag <...>
    const tokenRe = /(\{#[\s\S]*?#\}|\{%[\s\S]*?%\}|\{\{[\s\S]*?\}\}|<!--[\s\S]*?-->|<\/?[a-zA-Z][^>]*>)/g;
    let out = '';
    let last = 0;
    let match;

    while ((match = tokenRe.exec(src)) !== null) {
      if (match.index > last) {
        out += escHtml(src.slice(last, match.index));
      }
      const tok = match[0];
      if (tok.startsWith('{#') || tok.startsWith('<!--')) {
        out += '<span class="tok-comment">' + escHtml(tok) + '</span>';
      } else if (tok.startsWith('{%')) {
        const body = tok.slice(2, -2);
        const kwMatch = body.match(/^(\s*)([a-zA-Z0-9_]+)([\s\S]*)$/);
        if (kwMatch) {
          const argsHighlighted = escHtml(kwMatch[3]).replace(
            /(&quot;[^&]*?&quot;|'[^']*?')/g,
            '<span class="tok-str">$1</span>'
          );
          out +=
            '<span class="tok-dtl-delim">{%</span>' +
            escHtml(kwMatch[1]) +
            '<span class="tok-dtl-kw">' + escHtml(kwMatch[2]) + '</span>' +
            argsHighlighted +
            '<span class="tok-dtl-delim">%}</span>';
        } else {
          out += '<span class="tok-dtl-delim">' + escHtml(tok) + '</span>';
        }
      } else if (tok.startsWith('{{')) {
        const body = tok.slice(2, -2);
        out +=
          '<span class="tok-dtl-delim">{{</span>' +
          '<span class="tok-dtl-var">' + escHtml(body) + '</span>' +
          '<span class="tok-dtl-delim">}}</span>';
      } else if (tok.startsWith('<')) {
        const inner = tok.slice(1, -1);
        out += '<span class="tok-tag">&lt;</span>' + highlightHtmlAttrs(inner) + '<span class="tok-tag">&gt;</span>';
      } else {
        out += escHtml(tok);
      }
      last = tokenRe.lastIndex;
    }
    if (last < src.length) {
      out += escHtml(src.slice(last));
    }
    return out;
  }

  function buildGutterHtml(lineCount, errorLine) {
    const count = Math.max(1, lineCount || 1);
    const parts = new Array(count);
    for (let i = 1; i <= count; i++) {
      const cls = errorLine === i ? ' class="edwpub-editor__gutter-line is-error"' : '';
      parts[i - 1] = '<div' + cls + '>' + i + '</div>';
    }
    return parts.join('');
  }

  function getCsrfToken() {
    const el = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return el ? el.value : '';
  }

  function submitDetachedPost(actionUrl, fields, openInNewTab) {
    const form = document.createElement('form');
    form.method = 'POST';
    form.action = actionUrl;
    if (openInNewTab) {
      form.target = '_blank';
    }
    form.style.display = 'none';
    const payload = Object.assign({ csrfmiddlewaretoken: getCsrfToken() }, fields || {});
    Object.keys(payload).forEach(function (name) {
      const input = document.createElement('textarea');
      input.name = name;
      input.value = payload[name] == null ? '' : String(payload[name]);
      form.appendChild(input);
    });
    document.body.appendChild(form);
    form.submit();
    setTimeout(function () {
      if (form.parentNode) form.parentNode.removeChild(form);
    }, 500);
  }

  function initLayoutStudio() {
    const dataScript = document.getElementById('edwpub-layout-studio-data');
    const studioRoot = document.getElementById('edwpub-layout-studio');
    if (!dataScript || !studioRoot) return;

    let cfg;
    try {
      cfg = JSON.parse(dataScript.textContent);
    } catch (_e) {
      return;
    }

    const keyInput = document.getElementById('id_key');
    const targetSelect = document.getElementById('id_target');
    const textarea = document.getElementById('id_template_code');

    // Elements in Studio UI
    const tabsHost = studioRoot.querySelector('[data-role="chain-tabs"]');
    const fileMetaEl = studioRoot.querySelector('[data-role="file-meta"]');
    const blocksHost = studioRoot.querySelector('[data-role="file-blocks"]');
    const viewerGutter = studioRoot.querySelector('[data-role="viewer-gutter"]');
    const viewerPre = studioRoot.querySelector('[data-role="viewer-pre"]');
    const viewerWrap = studioRoot.querySelector('[data-role="viewer-wrap"]');
    const refreshChainBtn = studioRoot.querySelector('[data-action="refresh-chain"]');
    const copyClipboardBtn = studioRoot.querySelector('[data-action="copy-clipboard"]');
    const loadActiveTabBtn = studioRoot.querySelector('[data-action="load-tab-to-editor"]');

    const sampleSelect = studioRoot.querySelector('[data-role="sample-select"]');
    const previewSavedBtn = studioRoot.querySelector('[data-action="preview-saved"]');
    const previewFileBtn = studioRoot.querySelector('[data-action="preview-file"]');
    const previewDraftBtns = studioRoot.querySelectorAll('[data-action="preview-draft"]');

    const editorHost = studioRoot.querySelector('[data-role="editor-stage"]');
    const editorGutter = studioRoot.querySelector('[data-role="editor-gutter"]');
    const editorHighlight = studioRoot.querySelector('[data-role="editor-highlight"]');
    const validateBtn = studioRoot.querySelector('[data-action="validate-code"]');
    const togglePlainBtn = studioRoot.querySelector('[data-action="toggle-plain"]');
    const clearEditorBtn = studioRoot.querySelector('[data-action="clear-editor"]');
    const resetDbBtn = studioRoot.querySelector('[data-action="reset-db"]');
    const validationBox = studioRoot.querySelector('[data-role="validation-box"]');
    const readonlyDbPre = studioRoot.querySelector('[data-role="readonly-db-pre"]');

    let chainInfo = cfg.chain_info || { chain: [] };
    let activeTabIndex = 0;
    let currentErrorLine = null;

    // Relocate native #id_template_code into our synchronized editor stage while keeping it inside <form>
    if (cfg.can_edit && textarea && editorHost) {
      const origRow = textarea.closest('.form-row, .field-template_code');
      textarea.classList.add('edwpub-editor__textarea');
      textarea.setAttribute('spellcheck', 'false');
      textarea.setAttribute('autocapitalize', 'off');
      textarea.setAttribute('autocomplete', 'off');
      textarea.setAttribute('placeholder', '{% extends "layouts/publication.html" %}\n{% load publisher_tags %}\n\n{% block content %}\n  ...\n{% endblock %}');
      editorHost.insertBefore(textarea, editorHighlight);
      if (origRow && !origRow.contains(studioRoot)) {
        // Keep any server-side Django ValidationError visible!
        const errList = origRow.querySelector('.errorlist');
        if (errList && validationBox) {
          validationBox.className = 'edwpub-validation is-visible edwpub-validation--err';
          validationBox.textContent = errList.textContent.trim();
        }
        origRow.style.display = 'none';
      }
    } else if (!cfg.can_edit && readonlyDbPre && cfg.initial_code) {
      readonlyDbPre.innerHTML = highlightDtlHtml(cfg.initial_code);
    }

    function syncEditorView() {
      if (!textarea || !editorHighlight || !editorGutter) return;
      const val = textarea.value || '';
      const lines = val.split('\n').length;
      // Trailing space ensures final newline renders an extra visual line in <pre>
      editorHighlight.innerHTML = highlightDtlHtml(val) + (val.endsWith('\n') ? ' ' : '');
      editorGutter.innerHTML = buildGutterHtml(lines, currentErrorLine);
      editorHighlight.scrollTop = textarea.scrollTop;
      editorHighlight.scrollLeft = textarea.scrollLeft;
      editorGutter.scrollTop = textarea.scrollTop;
    }

    if (cfg.can_edit && textarea) {
      textarea.addEventListener('input', function () {
        if (currentErrorLine !== null) {
          currentErrorLine = null;
        }
        syncEditorView();
      });
      textarea.addEventListener('scroll', function () {
        if (editorHighlight) {
          editorHighlight.scrollTop = textarea.scrollTop;
          editorHighlight.scrollLeft = textarea.scrollLeft;
        }
        if (editorGutter) {
          editorGutter.scrollTop = textarea.scrollTop;
        }
      });
      textarea.addEventListener('keydown', function (ev) {
        if (ev.key === 'Tab') {
          ev.preventDefault();
          const start = textarea.selectionStart;
          const end = textarea.selectionEnd;
          const val = textarea.value;
          if (!ev.shiftKey) {
            textarea.value = val.slice(0, start) + '  ' + val.slice(end);
            textarea.selectionStart = textarea.selectionEnd = start + 2;
          } else if (start >= 2 && val.slice(start - 2, start) === '  ') {
            textarea.value = val.slice(0, start - 2) + val.slice(end);
            textarea.selectionStart = textarea.selectionEnd = start - 2;
          }
          syncEditorView();
        } else if ((ev.metaKey || ev.ctrlKey) && ev.key === 'Enter') {
          ev.preventDefault();
          runSyntaxValidation();
        }
      });
      syncEditorView();
    }

    function renderActiveChainTab() {
      const chain = chainInfo.chain || [];
      if (!tabsHost || !viewerPre || !viewerGutter) return;
      tabsHost.innerHTML = '';

      if (!chain.length) {
        viewerPre.textContent = 'Файловый шаблон не найден.';
        viewerGutter.innerHTML = '<div>1</div>';
        return;
      }

      if (activeTabIndex >= chain.length) activeTabIndex = 0;

      chain.forEach(function (item, idx) {
        if (idx > 0) {
          const arrow = document.createElement('span');
          arrow.className = 'edwpub-tab__arrow';
          arrow.textContent = '→';
          tabsHost.appendChild(arrow);
        }
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'edwpub-tab' + (idx === activeTabIndex ? ' is-active' : '');
        btn.textContent = item.name + ' (' + item.line_count + ')';
        btn.addEventListener('click', function () {
          activeTabIndex = idx;
          renderActiveChainTab();
        });
        tabsHost.appendChild(btn);
      });

      const cur = chain[activeTabIndex];
      if (fileMetaEl) {
        let note = 'Файл: ' + (cur.origin_display || cur.name) + ' · строк: ' + cur.line_count;
        if (activeTabIndex === 0 && chainInfo.expected_dedicated && !chainInfo.dedicated_exists) {
          note += ' · (спец-файл ' + chainInfo.expected_dedicated + ' отсутствует, используется базовый ' + cur.name + ')';
        }
        fileMetaEl.textContent = note;
      }

      if (blocksHost) {
        blocksHost.innerHTML = '';
        const blocks = cur.blocks || [];
        if (blocks.length) {
          const lbl = document.createElement('span');
          lbl.textContent = 'Блоки {% block %}:';
          blocksHost.appendChild(lbl);
          blocks.forEach(function (b) {
            const pill = document.createElement('button');
            pill.type = 'button';
            pill.className = 'edwpub-block-pill';
            pill.title = cfg.can_edit
              ? 'Клик — перейти к строке ' + b.line + '; Shift+клик — вставить заготовку {% block ' + b.name + ' %} в редактор'
              : 'Перейти к строке ' + b.line;
            pill.textContent = b.name + ':' + b.line;
            pill.addEventListener('click', function (ev) {
              if (ev.shiftKey && cfg.can_edit && textarea) {
                const snippet = '\n{% block ' + b.name + ' %}\n  \n{% endblock %}\n';
                const pos = textarea.selectionStart || textarea.value.length;
                textarea.value = textarea.value.slice(0, pos) + snippet + textarea.value.slice(pos);
                syncEditorView();
                textarea.focus();
                return;
              }
              if (viewerWrap) {
                viewerWrap.scrollTop = Math.max(0, (b.line - 2) * 20);
              }
            });
            blocksHost.appendChild(pill);
          });
        }
      }

      viewerGutter.innerHTML = buildGutterHtml(cur.line_count, null);
      viewerPre.innerHTML = highlightDtlHtml(cur.source || '');
    }

    function refreshSampleDropdown() {
      if (!sampleSelect) return;
      const currentTarget = targetSelect ? targetSelect.value : cfg.target;
      const currentKey = keyInput ? keyInput.value.trim() : cfg.key;
      const allSamples = cfg.samples || [];
      const filtered = allSamples.filter(function (s) {
        return s.kind === currentTarget;
      });
      // Sort exact layout_key matches to top
      filtered.sort(function (a, b) {
        const aMatch = a.layout_key === currentKey ? 0 : 1;
        const bMatch = b.layout_key === currentKey ? 0 : 1;
        return aMatch - bMatch;
      });
      const prevVal = sampleSelect.value;
      sampleSelect.innerHTML = '';
      if (!filtered.length) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = 'Нет подходящих объектов для превью';
        sampleSelect.appendChild(opt);
        return;
      }
      filtered.forEach(function (s) {
        const opt = document.createElement('option');
        opt.value = String(s.id);
        opt.textContent = s.label;
        sampleSelect.appendChild(opt);
      });
      if (prevVal && filtered.some(function (s) { return String(s.id) === prevVal; })) {
        sampleSelect.value = prevVal;
      }
    }

    async function fetchChainFromServer() {
      if (!cfg.urls || !cfg.urls.inspect_chain) return;
      const t = targetSelect ? targetSelect.value : cfg.target;
      const k = keyInput ? keyInput.value.trim() : cfg.key;
      const url = cfg.urls.inspect_chain + '?target=' + encodeURIComponent(t) + '&key=' + encodeURIComponent(k);
      try {
        const resp = await fetch(url, { headers: { Accept: 'application/json' } });
        if (!resp.ok) return;
        chainInfo = await resp.json();
        activeTabIndex = 0;
        renderActiveChainTab();
      } catch (_e) {
        // Ignore transient network failures
      }
    }

    function showValidationMessage(ok, text, lineno) {
      if (!validationBox) return;
      validationBox.className = 'edwpub-validation is-visible ' + (ok ? 'edwpub-validation--ok' : 'edwpub-validation--err');
      validationBox.textContent = text;
      currentErrorLine = ok ? null : (lineno || null);
      syncEditorView();
      if (!ok && lineno && textarea) {
        textarea.scrollTop = Math.max(0, (lineno - 3) * 20);
      }
    }

    async function runSyntaxValidation() {
      if (!textarea || !cfg.urls || !cfg.urls.validate) return;
      const code = textarea.value;
      if (!code.trim()) {
        showValidationMessage(true, 'Поле пустое — при сохранении будет использоваться штатный файловый шаблон из Git.', null);
        return;
      }
      const body = new URLSearchParams();
      body.set('code', code);
      try {
        const resp = await fetch(cfg.urls.validate, {
          method: 'POST',
          headers: {
            'X-CSRFToken': getCsrfToken(),
            'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
            Accept: 'application/json'
          },
          body: body.toString()
        });
        const data = await resp.json();
        if (data.ok) {
          const parts = ['✓ Синтаксис корректен и одобрен песочницей'];
          if (data.parent) parts.push('extends: ' + data.parent);
          if (data.blocks && data.blocks.length) parts.push('блоки: ' + data.blocks.join(', '));
          parts.push('строк: ' + data.lines);
          showValidationMessage(true, parts.join(' · '), null);
        } else {
          showValidationMessage(false, '✕ ' + (data.error || 'Ошибка шаблона'), data.lineno || null);
        }
      } catch (err) {
        showValidationMessage(false, 'Ошибка обращения к серверу проверки: ' + err, null);
      }
    }

    // Wire buttons
    if (refreshChainBtn) {
      refreshChainBtn.addEventListener('click', fetchChainFromServer);
    }
    if (targetSelect) {
      targetSelect.addEventListener('change', function () {
        refreshSampleDropdown();
        fetchChainFromServer();
      });
    }
    if (keyInput) {
      keyInput.addEventListener('change', function () {
        refreshSampleDropdown();
        fetchChainFromServer();
      });
    }

    if (copyClipboardBtn) {
      copyClipboardBtn.addEventListener('click', function () {
        const cur = (chainInfo.chain || [])[activeTabIndex];
        if (!cur || !navigator.clipboard) return;
        navigator.clipboard.writeText(cur.source || '');
        const orig = copyClipboardBtn.textContent;
        copyClipboardBtn.textContent = '✓ Скопировано';
        setTimeout(function () { copyClipboardBtn.textContent = orig; }, 1400);
      });
    }

    if (loadActiveTabBtn && cfg.can_edit && textarea) {
      loadActiveTabBtn.addEventListener('click', function () {
        const cur = (chainInfo.chain || [])[activeTabIndex];
        if (!cur) return;
        if (textarea.value.trim() && textarea.value.trim() !== (cur.source || '').trim()) {
          if (!window.confirm('Заменить текущий код в редакторе кодом из вкладки «' + cur.name + '»?')) {
            return;
          }
        }
        textarea.value = cur.source || '';
        currentErrorLine = null;
        syncEditorView();
        runSyntaxValidation();
        textarea.focus();
      });
    }

    if (validateBtn) {
      validateBtn.addEventListener('click', runSyntaxValidation);
    }

    if (togglePlainBtn && textarea) {
      togglePlainBtn.addEventListener('click', function () {
        const plain = textarea.classList.toggle('is-plain-mode');
        if (editorHighlight) {
          editorHighlight.style.display = plain ? 'none' : '';
        }
        togglePlainBtn.textContent = plain ? 'Подсветка синтаксиса' : 'Обычный текст';
      });
    }

    if (clearEditorBtn && cfg.can_edit && textarea) {
      clearEditorBtn.addEventListener('click', function () {
        if (textarea.value.trim() && !window.confirm('Очистить код в редакторе? После сохранения шаблон вернётся к файловой версии из Git.')) {
          return;
        }
        textarea.value = '';
        currentErrorLine = null;
        syncEditorView();
        showValidationMessage(true, 'Код очищен — нажмите «Сохранить», чтобы переключиться на файловый шаблон.', null);
      });
    }

    if (resetDbBtn && cfg.urls && cfg.urls.reset_code) {
      resetDbBtn.addEventListener('click', function () {
        if (!window.confirm('Сбросить переопределённый код в БД и немедленно вернуться к штатному файловому шаблону из Git?')) {
          return;
        }
        submitDetachedPost(cfg.urls.reset_code, {}, false);
      });
    }

    if (previewSavedBtn && cfg.urls && cfg.urls.preview) {
      previewSavedBtn.addEventListener('click', function () {
        const sid = sampleSelect ? sampleSelect.value : '';
        const url = cfg.urls.preview + (sid ? ('?sample_id=' + encodeURIComponent(sid)) : '');
        window.open(url, '_blank', 'noopener');
      });
    }

    if (previewFileBtn && cfg.urls && cfg.urls.preview) {
      previewFileBtn.addEventListener('click', function () {
        const sid = sampleSelect ? sampleSelect.value : '';
        const params = new URLSearchParams({ source: 'file' });
        if (sid) params.set('sample_id', sid);
        window.open(cfg.urls.preview + '?' + params.toString(), '_blank', 'noopener');
      });
    }

    previewDraftBtns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        const actionUrl = (cfg.urls && (cfg.urls.preview || cfg.urls.preview_draft)) || '';
        if (!actionUrl) return;
        const sid = sampleSelect ? sampleSelect.value : '';
        const draft = textarea ? textarea.value : '';
        const curTarget = targetSelect ? targetSelect.value : cfg.target;
        const curKey = keyInput ? keyInput.value.trim() : cfg.key;
        submitDetachedPost(
          actionUrl,
          {
            sample_id: sid,
            draft_code: draft,
            target: curTarget,
            key: curKey
          },
          true
        );
      });
    });

    renderActiveChainTab();
    refreshSampleDropdown();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initLayoutStudio);
  } else {
    initLayoutStudio();
  }
})();
