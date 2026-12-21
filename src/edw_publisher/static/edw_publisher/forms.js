/* edw-publisher Dynamic Form Designer client:
 * - Non-blocking WebCrypto SHA-256 Micro-PoW solver (zero clicks for real users);
 * - Fresh challenge refresh on cached pages when needed;
 * - AJAX submission with per-field validation messages;
 * - Adaptive Yandex SmartCaptcha Step-Up mount when server requests require_captcha=true;
 * - Modal trigger support via [data-open-form="<slug>"].
 */
(function () {
  "use strict";
  if (window.__edwPublisherFormsReady) return;
  window.__edwPublisherFormsReady = true;

  function getCsrfCookie(cookieName) {
    var name = (cookieName || "csrftoken").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    var m = document.cookie.match(new RegExp("(?:^|;\\s*)" + name + "=([^;]+)"));
    return m ? decodeURIComponent(m[1]) : "";
  }

  function getCsrfToken(form) {
    var cookieName = (form && form.getAttribute && form.getAttribute("data-csrf-cookie")) || "csrftoken";
    var cookieTok = getCsrfCookie(cookieName);
    var inp = form && form.querySelector('input[name="csrfmiddlewaretoken"]');
    if (cookieTok) {
      if (inp && !form._csrfFetchedToken) inp.value = cookieTok;
      return (form && form._csrfFetchedToken) ? form._csrfFetchedToken : cookieTok;
    }
    if (inp && inp.value) return inp.value;
    return "";
  }

  function ensureCsrfCookieForForm(form) {
    if (!form) return Promise.resolve("");
    var existing = getCsrfCookie();
    if (existing) {
      var inp = form.querySelector('input[name="csrfmiddlewaretoken"]');
      if (inp && !form._csrfFetchedToken) inp.value = existing;
      return Promise.resolve(existing);
    }
    if (form._csrfPromise) return form._csrfPromise;
    var slug = form.getAttribute("data-publisher-form") || "contact_main";
    form._csrfPromise = fetch("/forms/" + encodeURIComponent(slug) + "/render/?csrf_only=1", {
      headers: { "Accept": "application/json" },
      credentials: "same-origin",
    })
      .then(function (resp) { return resp.ok ? resp.json() : null; })
      .then(function (data) {
        if (data && data.csrf_token) {
          form._csrfFetchedToken = data.csrf_token;
          var inp2 = form.querySelector('input[name="csrfmiddlewaretoken"]');
          if (inp2) inp2.value = data.csrf_token;
          return data.csrf_token;
        }
        return getCsrfCookie();
      })
      .catch(function () { return ""; })
      .finally(function () { form._csrfPromise = null; });
    return form._csrfPromise;
  }

  function countLeadingZeroBits(bytes) {
    var zeros = 0;
    for (var i = 0; i < bytes.length; i++) {
      var b = bytes[i];
      if (b === 0) {
        zeros += 8;
      } else {
        var z = 0;
        for (var mask = 128; mask > 0 && (b & mask) === 0; mask >>= 1) z++;
        zeros += z;
        break;
      }
    }
    return zeros;
  }

  async function solvePowAsync(token, bits) {
    var reqBits = parseInt(bits, 10) || 0;
    if (reqBits <= 0 || !token) return "0";
    if (!window.crypto || !window.crypto.subtle || !window.TextEncoder) return "";
    var enc = new TextEncoder();
    for (var idx = 0; idx < 1500000; idx++) {
      var nonce = idx.toString(16);
      var buf = await window.crypto.subtle.digest("SHA-256", enc.encode(token + ":" + nonce));
      if (countLeadingZeroBits(new Uint8Array(buf)) >= reqBits) {
        return nonce;
      }
      if ((idx & 511) === 511) {
        await new Promise(function (r) { setTimeout(r, 0); });
      }
    }
    return "";
  }

  function ensurePowForForm(form) {
    if (!form) return Promise.resolve("");
    var chInput = form.querySelector('input[name="_challenge"]');
    var powInput = form.querySelector('input[name="_pow"]');
    if (!chInput || !powInput) return Promise.resolve("");
    var token = chInput.value || "";
    var bits = parseInt(form.getAttribute("data-pow-bits") || "0", 10) || 0;
    if (powInput.value && form._powForToken === token) {
      return Promise.resolve(powInput.value);
    }
    if (form._powPromise && form._powSolvingToken === token) {
      return form._powPromise;
    }
    form._powSolvingToken = token;
    form._powPromise = solvePowAsync(token, bits).then(function (nonce) {
      if (chInput.value === token) {
        powInput.value = nonce;
        form._powForToken = token;
      }
      form._powPromise = null;
      return nonce;
    });
    return form._powPromise;
  }

  function mountSmartCaptcha(form, clientKey) {
    var slot = form.querySelector("[data-smartcaptcha-slot]");
    if (!slot || !clientKey) return;
    slot.hidden = false;
    if (slot.getAttribute("data-mounted") === "1") return;
    slot.setAttribute("data-mounted", "1");

    function renderWidget() {
      if (window.smartCaptcha && typeof window.smartCaptcha.render === "function") {
        window.smartCaptcha.render(slot, { sitekey: clientKey, hl: "ru" });
      }
    }

    if (window.smartCaptcha) {
      renderWidget();
      return;
    }
    var existing = document.getElementById("yandex-smartcaptcha-sdk");
    if (!existing) {
      var s = document.createElement("script");
      s.id = "yandex-smartcaptcha-sdk";
      s.src = "https://smartcaptcha.yandexcloud.net/captcha.js?render=onload";
      s.async = true;
      s.onload = renderWidget;
      document.head.appendChild(s);
    } else {
      existing.addEventListener("load", renderWidget);
    }
  }

  function clearFieldErrors(form) {
    form.querySelectorAll("[data-field-error]").forEach(function (el) {
      el.textContent = "";
      el.hidden = true;
    });
    form.querySelectorAll(".is-invalid").forEach(function (el) {
      el.classList.remove("is-invalid");
    });
  }

  function showFieldErrors(form, errors) {
    if (!errors || typeof errors !== "object") return;
    Object.keys(errors).forEach(function (name) {
      var errEl = form.querySelector('[data-field-error="' + name + '"]');
      if (errEl) {
        errEl.textContent = errors[name];
        errEl.hidden = false;
      }
      var fieldEl = form.querySelector('[name="' + name + '"]');
      if (fieldEl) fieldEl.classList.add("is-invalid");
    });
  }

  function bindPublisherForm(form) {
    if (!form || form._pubFormBound) return;
    form._pubFormBound = true;

    var pageInp = form.querySelector('input[name="_page"]');
    if (pageInp && !pageInp.value) {
      pageInp.value = window.location.pathname + window.location.search;
    }

    var markTouched = function () {
      var jt = form.querySelector('input[name="_js_touch"]');
      if (jt) jt.value = "1";
      ensureCsrfCookieForForm(form);
      ensurePowForForm(form);
    };

    form.addEventListener("focusin", markTouched);
    form.addEventListener("pointerdown", markTouched);
    form.addEventListener("keydown", markTouched);

    if ("IntersectionObserver" in window) {
      var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            ensurePowForForm(form);
            io.disconnect();
          }
        });
      });
      io.observe(form);
    } else {
      setTimeout(function () { ensurePowForForm(form); }, 150);
    }

    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      var status = form.querySelector(".feedback__status");
      var btn = form.querySelector('button[type="submit"]');
      var jt = form.querySelector('input[name="_js_touch"]');
      if (jt && e.isTrusted) jt.value = "1";

      clearFieldErrors(form);
      if (status) {
        status.className = "feedback__status";
        status.textContent = "Отправка…";
      }
      if (btn) btn.disabled = true;

      try {
        await ensureCsrfCookieForForm(form);
        await ensurePowForForm(form);
        var csrfToken = getCsrfToken(form);
        var fd = new FormData(form);
        var resp = await fetch(form.action, {
          method: "POST",
          headers: {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json",
            "X-CSRFToken": csrfToken,
          },
          body: fd,
          credentials: "same-origin",
        });
        var data = await resp.json();

        if (data.challenge && data.challenge.token) {
          var chInp = form.querySelector('input[name="_challenge"]');
          var powInp = form.querySelector('input[name="_pow"]');
          if (chInp) chInp.value = data.challenge.token;
          if (powInp) powInp.value = "";
          if (data.challenge.pow_bits != null) {
            form.setAttribute("data-pow-bits", String(data.challenge.pow_bits));
          }
          form._powForToken = null;
        }

        if (resp.ok && data.ok) {
          form.reset();
          if (pageInp) pageInp.value = window.location.pathname + window.location.search;
          if (status) {
            status.className = "feedback__status is-ok";
            status.textContent = data.message || "Заявка успешно отправлена.";
          }
          ensurePowForForm(form);
        } else {
          if (data.require_captcha && data.smartcaptcha_client_key) {
            mountSmartCaptcha(form, data.smartcaptcha_client_key);
          }
          showFieldErrors(form, data.errors);
          if (status) {
            status.className = "feedback__status is-err";
            status.textContent = data.message || "Проверьте правильность заполнения полей.";
          }
          ensurePowForForm(form);
        }
      } catch (_err) {
        if (status) {
          status.className = "feedback__status is-err";
          status.textContent = "Не удалось отправить форму. Повторите попытку позже.";
        }
      } finally {
        if (btn) btn.disabled = false;
      }
    });
  }

  function initAllForms(root) {
    (root || document).querySelectorAll("form[data-publisher-form]").forEach(bindPublisherForm);
  }

  function ensureFormModal() {
    var modal = document.getElementById("publisher-form-modal");
    if (modal) return modal;
    modal = document.createElement("div");
    modal.className = "il-modal";
    modal.id = "publisher-form-modal";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    modal.innerHTML =
      '<div class="il-modal__box">' +
        '<button type="button" class="il-modal__close" data-pub-modal-close aria-label="Закрыть">&times;</button>' +
        '<div data-pub-modal-body></div>' +
      '</div>';
    document.body.appendChild(modal);

    var closeModal = function () {
      modal.classList.remove("is-open");
      document.body.style.overflow = "";
    };
    modal.querySelector("[data-pub-modal-close]").addEventListener("click", closeModal);
    modal.addEventListener("click", function (ev) {
      if (ev.target === modal) closeModal();
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && modal.classList.contains("is-open")) closeModal();
    });
    return modal;
  }

  async function openDynamicFormModal(slug) {
    if (!slug) return;
    var modal = ensureFormModal();
    var body = modal.querySelector("[data-pub-modal-body]");
    body.innerHTML = '<p style="margin:12px 0;color:#64748b;">Загрузка формы…</p>';
    modal.classList.add("is-open");
    document.body.style.overflow = "hidden";
    try {
      var page = encodeURIComponent(window.location.pathname + window.location.search);
      var resp = await fetch("/forms/" + encodeURIComponent(slug) + "/render/?modal=1&page=" + page, {
        headers: { "Accept": "application/json" },
        credentials: "same-origin",
      });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      var payload = await resp.json();
      body.innerHTML = payload.html || "";
      initAllForms(body);
      var firstInput = body.querySelector("input:not([type=hidden]):not([tabindex='-1']), textarea, select");
      if (firstInput) setTimeout(function () { firstInput.focus(); }, 40);
    } catch (_err) {
      body.innerHTML = '<p style="margin:12px 0;color:#dc2626;">Не удалось загрузить форму.</p>';
    }
  }

  document.addEventListener("click", function (e) {
    var trigger = e.target && e.target.closest && e.target.closest("[data-open-form]");
    if (!trigger) return;
    var slug = trigger.getAttribute("data-open-form");
    if (!slug) return;
    e.preventDefault();
    openDynamicFormModal(slug);
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { initAllForms(document); });
  } else {
    initAllForms(document);
  }

  window.EdwPublisherForms = {
    initAll: initAllForms,
    openModal: openDynamicFormModal,
  };
})();
