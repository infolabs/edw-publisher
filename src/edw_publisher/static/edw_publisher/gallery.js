/* edw-publisher Universal Editorial Media Gallery & Lightbox (BSD-3-Clause)
 * - Powers inline Showcase Stage + Filmstrip + Smart Grid mode switcher on [data-edw-gallery]
 * - Unifies single figures and page photo groups [data-edw-lightbox] into one modal Lightbox
 * - Keyboard accessible (ArrowLeft/Right, Home/End, Escape, Tab trap, 'z' zoom), touch swipe, 1x/2x document zoom
 */
(function () {
  "use strict";
  if (window.__edwPublisherGalleryReady) return;
  window.__edwPublisherGalleryReady = true;

  function isCalmOrReduced() {
    var root = document.documentElement;
    if (root.getAttribute("data-bb-calm") === "1") return true;
    return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function centerThumbInStrip(strip, thumb) {
    if (!strip || !thumb) return;
    var target = thumb.offsetLeft - strip.clientWidth / 2 + thumb.clientWidth / 2;
    try {
      strip.scrollTo({
        left: Math.max(0, target),
        behavior: isCalmOrReduced() ? "auto" : "smooth",
      });
    } catch (e) {
      strip.scrollLeft = Math.max(0, target);
    }
  }

  function bindSwipe(el, onPrev, onNext, shouldIgnore) {
    if (!el) return;
    var startX = 0;
    var startY = 0;
    var tracking = false;

    el.addEventListener("touchstart", function (e) {
      if (shouldIgnore && shouldIgnore()) return;
      if (!e.touches || e.touches.length !== 1) return;
      startX = e.touches[0].clientX;
      startY = e.touches[0].clientY;
      tracking = true;
    }, { passive: true });

    el.addEventListener("touchend", function (e) {
      if (!tracking) return;
      tracking = false;
      if (shouldIgnore && shouldIgnore()) return;
      if (!e.changedTouches || !e.changedTouches.length) return;
      var dx = e.changedTouches[0].clientX - startX;
      var dy = e.changedTouches[0].clientY - startY;
      if (Math.abs(dx) > 42 && Math.abs(dx) > Math.abs(dy) * 1.25) {
        if (dx < 0) onNext();
        else onPrev();
      }
    }, { passive: true });
  }

  /* ==========================================================================
     1. Universal Fullscreen Lightbox Singleton
     ========================================================================== */
  var lbEl = null;
  var lbState = {
    items: [],
    idx: 0,
    open: false,
    zoomed: false,
    lastTrigger: null,
  };

  function ensureLightbox() {
    if (lbEl) return lbEl;
    var div = document.createElement("div");
    div.id = "edw-lightbox";
    div.className = "edw-lightbox";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Просмотр изображений");
    div.innerHTML =
      '<div class="edw-lightbox__top">' +
        '<div class="edw-lightbox__counter" data-lb-counter aria-live="polite">1 / 1</div>' +
        '<div class="edw-lightbox__actions">' +
          '<button type="button" class="edw-lightbox__btn" data-lb-zoom aria-pressed="false" title="Масштаб (двойной клик или клавиша Z)">' +
            '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line><line x1="11" y1="8" x2="11" y2="14"></line><line x1="8" y1="11" x2="14" y2="11"></line></svg>' +
            '<span class="edw-lb-lbl" data-lb-zoom-lbl>Крупнее</span>' +
          '</button>' +
          '<a class="edw-lightbox__btn" data-lb-orig href="#" target="_blank" rel="noopener" title="Открыть оригинал в новой вкладке">' +
            '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path><polyline points="15 3 21 3 21 9"></polyline><line x1="10" y1="14" x2="21" y2="3"></line></svg>' +
            '<span class="edw-lb-lbl">Оригинал</span>' +
          '</a>' +
          '<button type="button" class="edw-lightbox__btn edw-lightbox__btn--close" data-lb-close aria-label="Закрыть просмотр (Esc)" title="Закрыть (Esc)">✕</button>' +
        '</div>' +
      '</div>' +
      '<div class="edw-lightbox__body" data-lb-body>' +
        '<button type="button" class="edw-lightbox__nav edw-lightbox__nav--prev" data-lb-prev aria-label="Предыдущее фото">' +
          '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 18 9 12 15 6"></polyline></svg>' +
        '</button>' +
        '<img class="edw-lightbox__img" data-lb-img src="" alt="">' +
        '<button type="button" class="edw-lightbox__nav edw-lightbox__nav--next" data-lb-next aria-label="Следующее фото">' +
          '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"></polyline></svg>' +
        '</button>' +
      '</div>' +
      '<div class="edw-lightbox__foot" data-lb-foot>' +
        '<div class="edw-lightbox__caption-wrap" data-lb-caption-wrap>' +
          '<span data-lb-caption></span>' +
          '<span class="edw-lightbox__author" data-lb-author></span>' +
        '</div>' +
        '<div class="edw-lightbox__strip" data-lb-strip role="tablist" aria-label="Все кадры"></div>' +
      '</div>';

    document.body.appendChild(div);
    lbEl = div;

    var closeBtn = div.querySelector("[data-lb-close]");
    var zoomBtn = div.querySelector("[data-lb-zoom]");
    var prevBtn = div.querySelector("[data-lb-prev]");
    var nextBtn = div.querySelector("[data-lb-next]");
    var bodyEl = div.querySelector("[data-lb-body]");
    var imgEl = div.querySelector("[data-lb-img]");

    closeBtn.addEventListener("click", closeLightbox);
    zoomBtn.addEventListener("click", function () { setLightboxZoom(!lbState.zoomed); });
    imgEl.addEventListener("click", function (e) {
      e.stopPropagation();
      setLightboxZoom(!lbState.zoomed);
    });
    prevBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      stepLightbox(-1);
    });
    nextBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      stepLightbox(1);
    });

    bodyEl.addEventListener("click", function (e) {
      if (e.target === bodyEl && !lbState.zoomed) {
        closeLightbox();
      }
    });

    bindSwipe(
      bodyEl,
      function () { stepLightbox(-1); },
      function () { stepLightbox(1); },
      function () { return lbState.zoomed || lbState.items.length <= 1; }
    );

    return div;
  }

  function setLightboxZoom(on) {
    if (!lbEl) return;
    lbState.zoomed = !!on;
    lbEl.classList.toggle("is-zoomed", lbState.zoomed);
    var zoomBtn = lbEl.querySelector("[data-lb-zoom]");
    var zoomLbl = lbEl.querySelector("[data-lb-zoom-lbl]");
    if (zoomBtn) {
      zoomBtn.classList.toggle("is-active", lbState.zoomed);
      zoomBtn.setAttribute("aria-pressed", lbState.zoomed ? "true" : "false");
    }
    if (zoomLbl) {
      zoomLbl.textContent = lbState.zoomed ? "Вписать" : "Крупнее";
    }
  }

  function preloadImage(url) {
    if (!url) return;
    var im = new Image();
    im.src = url;
  }

  function renderLightboxSlide() {
    if (!lbEl || !lbState.items.length) return;
    var total = lbState.items.length;
    var idx = ((lbState.idx % total) + total) % total;
    lbState.idx = idx;
    var item = lbState.items[idx];

    setLightboxZoom(false);

    var imgEl = lbEl.querySelector("[data-lb-img]");
    var counterEl = lbEl.querySelector("[data-lb-counter]");
    var origLink = lbEl.querySelector("[data-lb-orig]");
    var prevBtn = lbEl.querySelector("[data-lb-prev]");
    var nextBtn = lbEl.querySelector("[data-lb-next]");
    var capWrap = lbEl.querySelector("[data-lb-caption-wrap]");
    var capEl = lbEl.querySelector("[data-lb-caption]");
    var authEl = lbEl.querySelector("[data-lb-author]");
    var stripEl = lbEl.querySelector("[data-lb-strip]");
    var footEl = lbEl.querySelector("[data-lb-foot]");

    var fastSrc = item.stageSrc || item.fullSrc || "";
    var hiSrc = item.fullSrc || fastSrc;
    imgEl.src = fastSrc;
    imgEl.alt = item.alt || item.caption || "Изображение " + (idx + 1);
    origLink.href = hiSrc || "#";
    if (hiSrc && hiSrc !== fastSrc) {
      var hiImg = new Image();
      hiImg.onload = function () {
        if (lbState.open && lbState.idx === idx && lbEl) {
          imgEl.src = hiSrc;
        }
      };
      hiImg.src = hiSrc;
    }

    var multi = total > 1;
    counterEl.hidden = !multi;
    if (multi) counterEl.textContent = (idx + 1) + " / " + total;
    prevBtn.hidden = !multi;
    nextBtn.hidden = !multi;

    var hasCap = !!(item.caption || item.author);
    capWrap.hidden = !hasCap;
    capEl.textContent = item.caption || "";
    authEl.textContent = item.author ? "Фото: " + item.author : "";
    authEl.hidden = !item.author;

    stripEl.hidden = !multi;
    footEl.hidden = !hasCap && !multi;

    if (multi) {
      var thumbs = stripEl.querySelectorAll("[data-lb-thumb]");
      thumbs.forEach(function (t, tIdx) {
        var active = tIdx === idx;
        t.classList.toggle("is-active", active);
        t.setAttribute("aria-selected", active ? "true" : "false");
        if (active) centerThumbInStrip(stripEl, t);
      });
      preloadImage(lbState.items[(idx + 1) % total].fullSrc);
      preloadImage(lbState.items[(idx - 1 + total) % total].fullSrc);
    }

    if (typeof lbState.onSync === "function") {
      lbState.onSync(idx);
    }
  }

  function openLightbox(items, startIndex, triggerEl, onSync) {
    if (!items || !items.length) return;
    var modal = ensureLightbox();
    lbState.items = items;
    lbState.idx = startIndex || 0;
    lbState.open = true;
    lbState.lastTrigger = triggerEl || document.activeElement;
    lbState.onSync = onSync || null;

    var stripEl = modal.querySelector("[data-lb-strip]");
    stripEl.innerHTML = "";
    if (items.length > 1) {
      items.forEach(function (it, i) {
        var b = document.createElement("button");
        b.type = "button";
        b.className = "edw-lightbox__thumb" + (i === lbState.idx ? " is-active" : "");
        b.setAttribute("data-lb-thumb", String(i));
        b.setAttribute("role", "tab");
        b.setAttribute("aria-label", "Кадр " + (i + 1) + " из " + items.length);
        var im = document.createElement("img");
        im.src = it.thumbSrc || it.stageSrc || it.fullSrc;
        im.alt = "";
        im.loading = "lazy";
        b.appendChild(im);
        b.addEventListener("click", function (e) {
          e.stopPropagation();
          lbState.idx = i;
          renderLightboxSlide();
        });
        stripEl.appendChild(b);
      });
    }

    modal.classList.add("is-open");
    document.documentElement.style.overflow = "hidden";
    renderLightboxSlide();

    var closeBtn = modal.querySelector("[data-lb-close]");
    if (closeBtn) closeBtn.focus();
  }

  function closeLightbox() {
    if (!lbEl || !lbState.open) return;
    lbState.open = false;
    setLightboxZoom(false);
    lbEl.classList.remove("is-open");
    document.documentElement.style.overflow = "";
    var imgEl = lbEl.querySelector("[data-lb-img]");
    if (imgEl) imgEl.removeAttribute("src");
    if (lbState.lastTrigger && typeof lbState.lastTrigger.focus === "function") {
      try { lbState.lastTrigger.focus(); } catch (e) {}
    }
  }

  function stepLightbox(delta) {
    if (!lbState.open || lbState.items.length <= 1) return;
    lbState.idx = (lbState.idx + delta + lbState.items.length) % lbState.items.length;
    renderLightboxSlide();
  }

  document.addEventListener("keydown", function (e) {
    if (!lbState.open) return;
    if (e.key === "Escape") {
      e.preventDefault();
      if (lbState.zoomed) setLightboxZoom(false);
      else closeLightbox();
    } else if (e.key === "ArrowLeft" && !lbState.zoomed) {
      e.preventDefault();
      stepLightbox(-1);
    } else if (e.key === "ArrowRight" && !lbState.zoomed) {
      e.preventDefault();
      stepLightbox(1);
    } else if (e.key === "Home" && !lbState.zoomed) {
      e.preventDefault();
      lbState.idx = 0;
      renderLightboxSlide();
    } else if (e.key === "End" && !lbState.zoomed) {
      e.preventDefault();
      lbState.idx = lbState.items.length - 1;
      renderLightboxSlide();
    } else if (e.key === "z" || e.key === "Z" || e.key === "+") {
      e.preventDefault();
      setLightboxZoom(!lbState.zoomed);
    } else if (e.key === "Tab" && lbEl) {
      var focusables = Array.prototype.slice.call(
        lbEl.querySelectorAll('button:not([hidden]), a[href]:not([hidden])')
      ).filter(function (el) { return el.offsetParent !== null; });
      if (!focusables.length) return;
      var first = focusables[0];
      var last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
  });

  /* ==========================================================================
     2. Inline Gallery Controller ([data-edw-gallery])
     ========================================================================== */
  function initGallery(gal) {
    if (gal.__edwGalleryBound) return;
    gal.__edwGalleryBound = true;

    var itemLinks = Array.prototype.slice.call(gal.querySelectorAll("[data-edw-gallery-item]"));
    if (!itemLinks.length) return;

    var items = itemLinks.map(function (a) {
      return {
        fullSrc: a.getAttribute("data-full-src") || a.getAttribute("href") || "",
        stageSrc: a.getAttribute("data-stage-src") || a.getAttribute("href") || "",
        thumbSrc: a.getAttribute("data-thumb-src") || a.getAttribute("data-stage-src") || "",
        caption: a.getAttribute("data-caption") || "",
        author: a.getAttribute("data-author") || "",
        alt: a.getAttribute("data-alt") || "",
      };
    });

    var currentIdx = 0;
    var stageEl = gal.querySelector("[data-gallery-stage]");
    var stageImg = gal.querySelector("[data-gallery-stage-img]");
    var backdropEl = gal.querySelector("[data-gallery-backdrop]");
    var counterEl = gal.querySelector("[data-gallery-counter]");
    var capBar = gal.querySelector("[data-gallery-caption-bar]");
    var capText = gal.querySelector("[data-gallery-caption]");
    var authText = gal.querySelector("[data-gallery-author]");
    var filmstrip = gal.querySelector("[data-gallery-filmstrip]");
    var thumbBtns = Array.prototype.slice.call(gal.querySelectorAll("[data-gallery-thumb]"));
    var modeBtns = Array.prototype.slice.call(gal.querySelectorAll("[data-gallery-set-view]"));
    var openLbBtns = Array.prototype.slice.call(gal.querySelectorAll("[data-gallery-open-lightbox]"));
    var prevBtn = gal.querySelector("[data-gallery-prev]");
    var nextBtn = gal.querySelector("[data-gallery-next]");

    function selectSlide(idx, scrollStrip) {
      var total = items.length;
      currentIdx = ((idx % total) + total) % total;
      var it = items[currentIdx];

      if (stageImg) {
        stageImg.src = it.stageSrc;
        stageImg.alt = it.alt || it.caption || "Фото " + (currentIdx + 1);
      }
      if (backdropEl) {
        backdropEl.style.backgroundImage = "url('" + (it.thumbSrc || it.stageSrc).replace(/'/g, "\\'") + "')";
      }
      if (counterEl) {
        counterEl.textContent = (currentIdx + 1) + " / " + total;
      }
      if (capBar) {
        var hasMeta = !!(it.caption || it.author);
        capBar.hidden = !hasMeta;
        if (capText) capText.textContent = it.caption || "";
        if (authText) {
          authText.textContent = it.author ? "Фото: " + it.author : "";
          authText.hidden = !it.author;
        }
      }
      thumbBtns.forEach(function (t, i) {
        var active = i === currentIdx;
        t.classList.toggle("is-active", active);
        t.setAttribute("aria-selected", active ? "true" : "false");
        if (active && scrollStrip !== false) {
          centerThumbInStrip(filmstrip, t);
        }
      });

      if (total > 1) {
        preloadImage(items[(currentIdx + 1) % total].stageSrc);
      }
    }

    modeBtns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var mode = btn.getAttribute("data-gallery-set-view") || "showcase";
        gal.setAttribute("data-gallery-view", mode);
        modeBtns.forEach(function (b) {
          var on = b.getAttribute("data-gallery-set-view") === mode;
          b.classList.toggle("is-active", on);
          b.setAttribute("aria-pressed", on ? "true" : "false");
        });
      });
    });

    if (prevBtn) {
      prevBtn.addEventListener("click", function () { selectSlide(currentIdx - 1, true); });
    }
    if (nextBtn) {
      nextBtn.addEventListener("click", function () { selectSlide(currentIdx + 1, true); });
    }

    thumbBtns.forEach(function (t, idx) {
      t.addEventListener("click", function (e) {
        e.preventDefault();
        selectSlide(idx, true);
      });
    });

    openLbBtns.forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.preventDefault();
        openLightbox(items, currentIdx, btn, function (syncedIdx) {
          selectSlide(syncedIdx, true);
        });
      });
    });

    itemLinks.forEach(function (a, idx) {
      a.addEventListener("click", function (e) {
        e.preventDefault();
        selectSlide(idx, false);
        openLightbox(items, idx, a, function (syncedIdx) {
          selectSlide(syncedIdx, false);
        });
      });
    });

    if (stageEl && items.length > 1) {
      stageEl.addEventListener("keydown", function (e) {
        if (e.key === "ArrowLeft") {
          e.preventDefault();
          selectSlide(currentIdx - 1, true);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          selectSlide(currentIdx + 1, true);
        }
      });
      bindSwipe(
        stageEl,
        function () { selectSlide(currentIdx - 1, true); },
        function () { selectSlide(currentIdx + 1, true); }
      );
    }
  }

  /* ==========================================================================
     3. Standalone & Grouped Page Lightbox Triggers ([data-edw-lightbox])
     ========================================================================== */
  function bindStandaloneLightboxTriggers() {
    document.addEventListener("click", function (e) {
      var trigger = e.target && e.target.closest ? e.target.closest("[data-edw-lightbox]") : null;
      if (!trigger) return;
      e.preventDefault();

      var groupName = trigger.getAttribute("data-edw-lightbox") || "";
      var groupEls = groupName
        ? Array.prototype.slice.call(document.querySelectorAll('[data-edw-lightbox="' + groupName.replace(/"/g, '\\"') + '"]'))
        : [trigger];
      if (!groupEls.length) groupEls = [trigger];

      var startIdx = 0;
      var items = groupEls.map(function (el, idx) {
        if (el === trigger) startIdx = idx;
        var img = el.tagName === "IMG" ? el : el.querySelector("img");
        var full = el.getAttribute("data-full-src") || el.getAttribute("href") || (img ? img.currentSrc || img.src : "");
        return {
          fullSrc: full,
          stageSrc: full,
          thumbSrc: el.getAttribute("data-thumb-src") || (img ? img.src : full),
          caption: el.getAttribute("data-caption") || "",
          author: el.getAttribute("data-author") || "",
          alt: el.getAttribute("data-alt") || (img ? img.alt : "") || "",
        };
      });

      openLightbox(items, startIdx, trigger);
    });
  }

  function boot() {
    document.querySelectorAll("[data-edw-gallery]").forEach(initGallery);
    bindStandaloneLightboxTriggers();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
