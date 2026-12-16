# edw-publisher

Тиражируемый издательский пакет поверх `django-edw 0.2.0` (Django 5.2–6.1, Python 3.12+):

- **Типизированные контент-блоки** (`ContentBlock`, 16 типов включая `form_embed`, `poll_embed`, `official_comment`, с валидацией и `nh3`-санитизацией, пакетная загрузка без `N+1`, замена `django-fluent-contents` и `django-page-builder`);
- **Дизайнер форм и многослойный антиспам (`edw_publisher.forms_builder`, замена `django-form-designer-ai`)**: конструктор `FormDefinition` + `FormField` в админке, журнал заявок `FormSubmission` (`JSONField` вместо EAV, экспорт CSV с UTF-8 BOM, режимы отправки на e-mail/webhook и автоматического удаления после доставки `purge_after_delivery`), встраивание блоком `form_embed` и модалкой `data-open-form`, антиспам **Варианта Б** (подписанный одноразовый токен в Redis, honeypot, фоновый WebCrypto SHA-256 Micro-PoW, эвристика высокоэнтропийных строк и Gmail dot-trick, карантин спама + адаптивный Step-Up на Yandex SmartCaptcha);
- **Дерево страниц и публикаций с редакционным маршрутом FSM** (`draft` → `on_editing` → `on_approval` → `published`, ролевая матрица `journalist / editor / editor_in_chief`, журнал событий `EditorialEvent`, подписанный предпросмотр `/preview/<token>/`, маркировка рекламы `erid`);
- **System-One ИИ-предразметка и маршрутизация шаблонов**: единый протокол для **Laya** (`POST /v1/systemone`, INT8 ONNX sidecar с атомарным hot-reload или pull-воркер), **Uncertainty Routing** и **TypeSafe AI Jev** (`jev_enabled=False` по умолчанию в пакете), компиляция дерева терминов EDW (`XOR → choice`, `OR → noul`, `quality → score`), теневой режим дистилляции (`AIDecisionTrace`) и автоматический подбор шаблона через `semantic_similar(mode="routing")`;
- **Двусторонний кросспостинг (`Сайт ⇄ VK / MAX`)**: транзакционный Outbox с дедупликацией (`ExternalPublicationSync`) и анти-эхо защитой входящих вебхуков;
- **SEO + GEO (Generative Engine Optimization)**: единый граф Schema.org `@graph` JSON-LD, Вариант B для React-витрин EDW (SSR HTML-снимок `.dm-snapshot` + `ItemList` JSON-LD внутри `.ex-data-mart`), `/llms.txt`, `/llms-full.txt`, Markdown-зеркала (`*.md` и `Accept: text/markdown` с `Vary: Accept`), гибкий `robots.txt` и изоляция боевых счётчиков по `canonical_hosts`;
- **Мультиканальная синдикация** (`rss2_media`, `dzen_channel`, `yandex_news`, `google_news_sitemap`);
- **Лёгкая телеметрия нагрузки** (`TelemetryMiddleware` → Redis → почасовые агрегаты `TelemetryRollup`);
- **Расширение MCP** (`EDW_MCP_EXTENSIONS=edw_publisher`, 14 инструментов `publisher_*`).

## План дальнейшего развития (Roadmap)

1. **ИИ-антиспам и скоринг обращений на базе `Laya` (Вариант В для `edw_publisher.forms_builder`)**:
   - Подключение локального `Laya INT8 ONNX` (узел `neural` / локальный sidecar) в качестве семантического классификатора `spam / ham / токсичность / тематика заявки` для форм со свободным вводом текста («Предложить новость» на `belnovosti.ru`, общественные приёмные и порталы `belgorodstroy.ru`).
   - Контур активного дообучения (Active Learning): действия редактора в админке «Журналы форм» («Пометить как спам» / «Не спам») формируют контрастный обучающий датасет (`positive / hard-negative`) для периодического дообучения `Laya` без выгрузки ПДн во внешние облака.
2. **Расширенный контур 152-ФЗ для форм с персональными данными**:
   - Версионируемые реестры согласий на обработку ПДн, настраиваемый авто-TTL ретенции записей журнала (`N` суток) по расписанию и разграничение доступа к журналу форм по ролям.
