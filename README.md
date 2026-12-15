# edw-publisher

Тиражируемый издательский пакет поверх `django-edw 0.2.0` (Django 5.2–6.1, Python 3.12+):

- **Типизированные контент-блоки** (`ContentBlock`, 15 типов с валидацией и `nh3`-санитизацией, пакетная загрузка без `N+1`, замена `django-fluent-contents` и `django-page-builder`);
- **Дерево страниц и публикаций с редакционным маршрутом FSM** (`draft` → `on_editing` → `on_approval` → `published`, ролевая матрица `journalist / editor / editor_in_chief`, журнал событий `EditorialEvent`, подписанный предпросмотр `/preview/<token>/`, маркировка рекламы `erid`);
- **System-One ИИ-предразметка и маршрутизация шаблонов**: единый протокол для **Laya** (`POST /v1/systemone`, ONNX sidecar или pull-воркер) и **TypeSafe AI Jev** (`jev_enabled=False` по умолчанию в пакете), компиляция дерева терминов EDW (`XOR → choice`, `OR → noul`, `quality → score`), теневой режим дистилляции (`AIDecisionTrace`) и автоматический подбор шаблона через `semantic_similar(mode="routing")`;
- **SEO + GEO (Generative Engine Optimization)**: единый граф Schema.org `@graph` JSON-LD, Вариант B для React-витрин EDW (SSR HTML-снимок `.dm-snapshot` + `ItemList` JSON-LD внутри `.ex-data-mart`), `/llms.txt`, `/llms-full.txt`, Markdown-зеркала (`*.md` и `Accept: text/markdown` с `Vary: Accept`), гибкий `robots.txt` и изоляция боевых счётчиков по `canonical_hosts`;
- **Мультиканальная синдикация** (`rss2_media`, `dzen_channel`, `yandex_news`, `google_news_sitemap`);
- **Лёгкая телеметрия нагрузки** (`TelemetryMiddleware` → Redis → почасовые агрегаты `TelemetryRollup`);
- **Расширение MCP** (`EDW_MCP_EXTENSIONS=edw_publisher`, 10 инструментов `publisher_*`).
