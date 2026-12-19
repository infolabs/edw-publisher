# EDW Publisher (`0.1.0`)

🌐 **[English (README.md)](README.md)** | **Русский**

**EDW Publisher** (`edw-publisher`) — это открытый издательский движок (**Semantic Publishing, Newsroom Workflow, GEO & Governed AI/MCP Editorial Engine**), построенный поверх семантического операционно-аналитического ядра **[`django-edw 0.2.0`](https://github.com/infolabs/django-edw)** (`Django>=5.2,<6.2`, Python 3.12+, PostgreSQL 15/16).

В отличие от классических CMS, где страницы и статьи хранятся как изолированные HTML-документы с плоскими тегами — а фасетные каталоги, аналитика, кросспостинг, защита форм от спама и выгрузка знаний для ИИ собираются из разрозненных внешних сервисов и ETL-скриптов, — `edw-publisher` работает непосредственно поверх **полиморфных сущностей `Entity`, булева дерева классификации `Term` (`OR` / `XOR` / `AND` / `NOT`) и декларативных витрин `DataMart`** ядра `django-edw` в режиме **Zero-ETL**:

1. **Типизированные контент-блоки без `N+1`, визуальный редактор 24 блоков в админке и песочница шаблонов** — 24 валидируемых JSON-блока `ContentBlock` (встроенный **визуальный конструктор всех 24 типов блоков** в Django Admin с WYSIWYG-панелью, интерактивным выбором и загрузкой медиа `django-filer`, селекторами витрин/форм/опросов и переключением в JSON без ручной правки сырых структур; `nh3`-санитизация HTML, пакетное разрешение внутренних ссылок `data-entity-ref` с автоматическим снятием ссылок на снятые с публикации материалы, адаптивные композитные секции `feature_cards` / `comparison_table` / `step_timeline` / `doc_links`, нативная видео-витрина `video` с форматами `9:16` / `16:9` и кликабельными главами, встраивание реактивных витрин `DataMart`, KPI-метрики, FAQ, цитаты, опросы, формы и структурированные блоки резюме/CV) в связке с файловыми или редактируемыми из БД шаблонами `LayoutTemplate` (с аудитом безопасности `template_sandbox.py` и живым предпросмотром).
2. **Редакционный FSM-конвейер, карточки экспертов/команды и приватный конструктор форм** — трёхзвенный маршрут выпуска (`draft → on_editing → on_approval → published` + `archived`, неизменяемый журнал `EditorialEvent`, поля маркировки рекламы `erid` / ОРД), сущности `Person` (авторы, спикеры, сервисные ИИ-агенты и печатные A4-страницы CV с автогенерацией квадратных WebP-портретов), анонимные HMAC-опросы и дизайнер форм `forms_builder` с многослойным антиспамом на базе **клиентского WebCrypto SHA-256 Micro-PoW** без сторонних трекеров по умолчанию.
3. **Штатный слой GEO (Generative Engine Optimization) и мультиканальная дистрибуция** — каждая опубликованная страница, статья и карточка персоны автоматически получает детерминированное Markdown-зеркало (`*.md` и контент-негоциация `Accept: text/markdown` с `Vary: Accept`), индексы `/llms.txt` и `/llms-full.txt`, единый граф `Schema.org @graph` JSON-LD, серверный HTML-снимок `.dm-snapshot` + `ItemList` внутри React-витрин `DataMart`, встроенный аудитор готовности к генеративному поиску (`0..100` баллов), фиды RSS / Яндекс Новости / Дзен / Google News и двусторонний транзакционный кросспостинг **`Сайт ⇄ VK / MAX`** с анти-эхо защитой вебхуков.
4. **Локальная System-One ИИ-предразметка и управляемая студия ИИ-вебмастера (MCP App)** — автоматическая компиляция ветвей таксономии EDW в задачи классификации System-One (`XOR → выбор рубрики`, `OR → мультилейбл`, `quality → оценка веса`), локальный инференс через ONNX/HTTP-сайдкар или исходящий pull-воркер (`edw-publisher-ai-worker` без открытых входящих портов на GPU-узле), сбор трасс дистилляции «учитель → ученик» (`AIDecisionTrace`), семантический подбор шаблона вёрстки через `semantic_similar(mode="routing")` и **35 MCP-инструментов `publisher_*`** (46 инструментов в связке с `django-edw` с ролевыми профилями `EDW_MCP_PROFILE=full|webmaster|journalist|analyst`), включая интерактивное приложение **`EDW Publisher Studio` (`ui://edw-publisher/studio.html`)**, мультимодальные WebP-скриншоты Desktop/Mobile (`publisher_visual_snapshot`), точечную хирургию блоков, теневые ревизии `ContentRevision` с one-tap приёмкой `/editorial/review/<token>/` из мессенджеров, семантическую перелинковку `publisher_semantic_gardener`, управление деревом навигации и детерминированный preflight-линтер с политикой `draft_only` / `allow_publish`.

---

## Живая демонстрация: выпуск страницы голосом через ИИ-агента (`02:10`)

[![Живая демонстрация редакционного ИИ-контура edw-publisher](docs/assets/ai-agent-demo-showcase.webp)](https://infolabs.ru/sozdaem/smi/#live-ai-demo)

> **▶ [Смотреть в интерактивном плеере с главами на infolabs.ru (HTML5 без трекеров и без VPN)](https://infolabs.ru/sozdaem/smi/#live-ai-demo)**
> <!-- Внешние зеркала после загрузки: · **[YouTube](https://youtu.be/...)** · **[VK Видео](https://vkvideo.ru/...)** -->

Реальный рабочий сценарий: постановка задачи **голосом со смартфона** в мессенджере, после чего ИИ-агент через MCP-контур `edw-publisher` находит внутреннее резюме, собирает типизированные блоки профиля, согласует портрет, диагностирует причину `404` / политики публикации и выпускает готовую карточку сотрудника на боевой портал:

| Таймкод | Эпизод | Работа контура `edw-publisher` + MCP |
|---|---|---|
| **`00:00`** | **01 · Задача голосом** | Постановка редакционной задачи со смартфона естественной речью |
| **`00:14`** | **02 · Поиск резюме и подготовка файлов** | Сборка трёх артефактов: `MD`-резюме, печатной `PDF`-карточки и полей `Person` |
| **`00:36`** | **03 · Вёрстка и согласование фото** | Заполнение блоков `cv_experience`, фасетов компетенций `Term` и WebP-портрета |
| **`01:10`** | **04 · Проверка публикации и ошибка `404`** | Контроль состояния витрины `/komanda/` и шлюза публикации |
| **`01:34`** | **05 · Карточка на сайте и причина ошибки** | Диагностика статуса сущности и проверка живой карточки на портале |
| **`01:49`** | **06 · Задача на иллюстрацию** | Постановка дочерней задачи на доработку визуального оформления |
| **`02:04`** | **07 · Итоги** | Готовая карточка в витрине EDW + страница CV + `100/100` GEO и `Schema.org` |

---

## Архитектурная схема

```mermaid
flowchart LR
    subgraph Core["PostgreSQL 16 + django-edw 0.2.0 (Единое ядро Zero-ETL)"]
        ENT["Полиморфные сущности Entity\nPage · Publication · Person · Layout"]
        TAX["Булево дерево Term (MPTT)\nOR · XOR · AND · NOT"]
        DM["Витрины данных DataMart\nКаталоги · Ленты · Команда"]
        ENT <--> TAX
        TAX --> DM
    end

    subgraph Pub["edw-publisher 0.1.0"]
        BLK["24 типа ContentBlock\nnh3-санитизация · Batch Entity-Ref"]
        FSM["Редакционный FSM и ревизии\nЖурналист · Редактор · Главред · Shadow Drafts"]
        FRM["Дизайнер форм и опросы\nWebCrypto SHA-256 Micro-PoW"]
        AI["System-One ИИ и Pull-воркер\nПредразметка · Маршрутизация · Трассы"]
    end

    subgraph Out["Читатели, Поисковики, Соцсети и ИИ-агенты"]
        WEB["SSR-портал + React 18 DataMarts\n+ Песочница шаблонов в БД"]
        GEO["Штатный слой GEO и SEO\nllms.txt · *.md · Schema.org @graph · OG"]
        SYN["Синдикация и Кросспостинг\nRSS · Яндекс/Дзен · Google News · VK/MAX"]
        MCP["edw-mcp + MCP App Studio\n35 publisher_* + 11 edw_* тулов"]
    end

    ENT --> BLK & FSM & FRM & AI
    DM --> WEB & GEO & MCP
    BLK & FSM --> WEB & GEO & SYN
    AI <--> MCP
    FSM <--> MCP
```

---

## Ключевые возможности

| Подсистема | Реализованные механизмы |
|---|---|
| **24 типизированных блока `ContentBlock` (`edw_publisher.blocks`)** | `rich_text` (`nh3`-санитизация по белому списку + фильтрация доверенных видео/картографических `iframe` для `rutube`, `vk_video`, `youtube`, `yandex_maps` + пакетная подстановка `data-entity-ref` без `N+1`), `markdown`, `figure`, `gallery`, `file_attachments`, `embed`, `video` (нативный HTML5 `<video>` с двухколоночной витриной `9:16` и форматом `16:9`, кликабельным оглавлением глав и `Schema.org VideoObject` + `Clip`), `metrics_kpi`, `callout`, `datamart_embed` (`data_mart`, `data_mart_no_tree`, `related`, `ssr_list`), `faq`, `lead_form`, `related_incut`, `official_comment`, `expert_quote`, `poll_embed`, `form_embed`, `cv_experience`, `cv_credentials`, `cv_education`, а также адаптивные секционные блоки `feature_cards`, `comparison_table`, `step_timeline` и `doc_links`. Включён ETL-конвертер `import_legacy_alder` для миграции исторических порталов с `django-fluent-contents` и `django-page-builder`. |
| **Иерархия страниц MPTT и безопасные шаблоны `LayoutTemplate`** | Дерево разделов `PageMixin` (`url_path`, `in_main_menu`, `in_footer`, `is_index`) с маршрутизацией в файловые шаблоны или кастомные шаблоны в БД, проверяемые статическим анализатором `template_sandbox.py` (блокировка небезопасных тегов и обращений к приватным атрибутам + подписанный live-preview). |
| **Редакционный маршрут FSM и соответствие требованиям РФ (`PublicationMixin`)** | Конечный автомат `django-fsm-2` (`draft → on_editing → on_approval → published`, архивация `archived`, возврат на доработку с обязательным комментарием), ролевая матрица `journalist / editor / editor_in_chief`, журнал `EditorialEvent`, криптографические ссылки предпросмотра `/preview/<token>/` и `/preview/<token>.md`, учёт источника `origin_source` и полный набор реквизитов маркировки интернет-рекламы (ОРД: `is_advertisement`, `erid`, `advertiser_name`, `advertiser_inn`, `ad_contract_ref`). |
| **Персоналии, авторы и печатные резюме (`PersonMixin`)** | Единая модель для авторов редакции, цитируемых экспертов, сервисных ИИ-агентов (`is_ai_agent`) и публичных карточек команды. Поддерживает расчёт стажа, фасеты компетенций в дереве `Term`, специализированные блоки CV, печатную вёрстку `@media print` формата A4 для сохранения в PDF и автоматическую нарезку квадратных WebP-портретов (`180 / 240 / 512 px`). |
| **Дизайнер форм, WebCrypto PoW и локальный `S1`-триаж (`forms_builder`, `ai.form_triage`)** | Конструктор `FormDefinition` + `FormField` в админке, журнал обращений `FormSubmission` на `JSONField` (без медленных EAV-таблиц), экспорт CSV с UTF-8 BOM, отправка на e-mail/webhook с повторной доставкой `resend_delivery` и опцией автоудаления после доставки `purge_after_delivery`, встраивание блоком `form_embed` и модалкой `data-open-form`. **Многослойный приватный антиспам + семантическая маршрутизация Stage C**: одноразовый подписанный токен в Redis, контроль минимального времени заполнения, honeypot, фоновый **WebCrypto SHA-256 Micro-PoW**, адаптивный Step-Up на Yandex SmartCaptcha, а затем **Zero-PII триаж локальной моделью System-One (`S1`)** — двухпороговый мягкий карантин (`spam_quarantine` при `P >= 0.80` без вызова SMTP, префикс `[ПРОВЕРИТЬ S1]` в серой зоне `0.50..0.80`), классификация намерения (`project_lead`, `news_tip`, `appeal_support`, `partnership_general`), автоподстановка рубрик/продуктов EDW в тему письма, маршрутизация по `routing_rules` (`slug/intent -> email`) и 1-click дообучение Active Learning из админки в `AIDecisionTrace`. |
| **Штатный контур GEO и SEO (`edw_publisher.seo`)** | Генератор единого графа `Schema.org @graph` (`Organization`, `WebSite`, `WebPage`, `Article` / `NewsArticle` / `TechArticle`, `FAQPage`, `ProfilePage` + `Person`, `SoftwareApplication`, `BreadcrumbList`), SSR HTML-снимок `.dm-snapshot` + `ItemList` JSON-LD внутри контейнеров React-витрин `DataMart`, `/llms.txt` и `/llms-full.txt`, Markdown-зеркала `*.md` и отдача по заголовку `Accept: text/markdown` (`Vary: Accept`), управляемый `robots.txt` (`allow_search_bots`, `allow_training_bots`), изоляция боевых счётчиков аналитики по `canonical_hosts`, брендированные Pillow OG-обложки `1200×630` и детерминированный аудитор GEO-готовности (`0..100`). |
| **Мультиканальная синдикация и кросспостинг `Сайт ⇄ VK / MAX`** | Настраиваемые ленты `SyndicationFeed` (`rss2_media`, `yandex_news`, `dzen_channel`, `google_news_sitemap`) поверх любой витрины `DataMart`. Транзакционный Outbox `ExternalPublicationSync` (`publish_crosspost_outbox`) и входящие вебхуки VK Callback API (`5.199`) и мессенджера MAX с дедупликацией по хешу и защитой от эхо-петель. |
| **System-One ИИ-предразметка, Pull-воркер и дистилляция (`edw_publisher.ai`)** | Компиляция ветвей дерева терминов EDW (`AI.tag_roots`) и анкет форм в задачи быстрой локальной S1-модели; поддержка локальных HTTP/ONNX-сайдкар-сервисов и встроенного `InProcessOnnxRunner` внутри исходящего воркера `edw-publisher-ai-worker` (закрытый узел сам забирает задачи по HTTPS с `0` входящих портов и `0 МБ` GPU VRAM на CPU ONNX), потоковый Zero-PII подготовщик обучающих выборок `edw_publisher.ai.alder_corpus` (дообучение проверено на массиве информации из открытых источников сетевых СМИ: точность выбора рубрики/региона `94,7 %`, `ECE = 0,0128`, антиспам форм `F1 = 1,000`), сбор трасс дистилляции «учитель → ученик» и Active Learning форм (`AIDecisionTrace`, `publisher_export_training_dataset`) и подбор шаблона через `semantic_similar(mode="routing")`. |
| **Управляемая студия MCP (`edw_publisher.mcp_ext`)** | Подключается к `edw-mcp` через `EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext`, добавляя **35 инструментов `publisher_*`** (включая пакетный `S1`-сопроцессор `publisher_s1_classify` и `dry-run` симулятор триажа форм), **4 ресурса MCP** (`ui://edw-publisher/studio.html`, `publisher://design-system/catalog`, `publisher://skills/edw-webmaster`, `publisher://prompts/catalog`), **5 нативных `MCP Prompts`**, автоматическую передачу серверного регламента **`initialize.instructions`** в системный промпт агентных харнесов (DeepSeek Harness, Claude Code, Antigravity), ролевые профили **`EDW_MCP_PROFILE`** (`full` / `webmaster` / `journalist` / `analyst`) и коробочный навык **`skills/edw-webmaster/SKILL.md`** к **11 аналитическим инструментам `edw_*`** (`46` инструментов и `5` ресурсов со встроенной телеметрией Graft): мультимодальные WebP-снимки Desktop/Mobile (`publisher_visual_snapshot`), умное кадрирование портретов по точке фокуса, автодиагностику анонимной доступности `public_reachability` (`Why-404`), one-tap карточки приёмки `/editorial/review/<token>/` в мессенджерах (`publisher_manage_approvals`), семантическую перелинковку `data-entity-ref` и детектор расхождения фактов (`publisher_semantic_gardener`), теневые ревизии `ContentRevision`, управление навигацией и сводный аудит здоровья сайта под контролем `SiteSettings.mcp_publish_policy` (`draft_only` / `allow_publish`). |
| **Лёгкая телеметрия трафика (`TelemetryMiddleware`)** | Неблокирующий буфер в Redis с почасовой свёрткой в `TelemetryRollup`: раздельная статистика по живым читателям, поисковым роботам и ИИ-краулерам, а также доля медленных ответов (`slow_ms`). |

---

## Сравнение с Open-Source аналогами и SWOT-анализ

`edw-publisher` **не** задумывался как визуальный конструктор одностраничных лендингов для маркетологов или CMS для интернет-магазинов. Его целевая ниша — **семантические корпоративные и государственные порталы, холдинги сетевых региональных СМИ, научно-аналитические витрины и GEO/AI-ориентированные платформы знаний** на стеке Python/Django и PostgreSQL.

Развёрнутое сопоставление по 16 архитектурным критериям и дерево выбора решения приведены в **[docs/ru/swot-and-applicability.md](docs/ru/swot-and-applicability.md)** (English: **[docs/en/swot-and-applicability.md](docs/en/swot-and-applicability.md)**).

### 1. Сопоставление с ведущими открытыми CMS и издательскими платформами

| Платформа (Стек · Лицензия) | В чём выигрывает `edw-publisher` (+ `django-edw`) | Когда альтернатива подходит лучше |
|---|---|---|
| **Wagtail 7 / 8**<br>*(Python / Django · BSD-3-Clause)* | **Единая булева онтология и витрины Zero-ETL**: дерево фасетов `OR/XOR/AND/NOT`, серверные 1D/2D-срезы `/pivot/` и маршрутизация `semantic_similar` прямо в PostgreSQL без синхронизации с Elasticsearch. Из коробки доступны фиды Яндекс Новостей / Дзена / Google News, реквизиты `erid`, кросспостинг `VK / MAX`, антиспам WebCrypto PoW + S1-триаж форм, зеркала `llms.txt` / `*.md` и 46 управляемых MCP-инструментов + MCP App Studio. | **Визуальный UX редактора StreamField**: полированный WYSIWYG-холст сборки лендингов, инлайн-комментарии к абзацам как в Google Docs, развитая мультиязычность дерева страниц и огромная экосистема готовых агентских тем на Django. |
| **Superdesk**<br>*(Python / Angular · **AGPLv3**)* | **Разрешительная лицензия BSD-3-Clause** (позволяет строить закрытые коммерческие, ведомственные и B2G-решения без вирусного сетевого копилефта AGPLv3), **компактность инфраструктуры** (PostgreSQL + Redis вместо тяжёлого кластера MongoDB + Elasticsearch + Celery) и **готовый публичный SSR-портал с React-витринами и GEO** (Superdesk — исключительно внутренний headless-бэкофис редакции без фронтенда сайта). | **Конвейер крупных информационных агентств**: приём телетайпных лент ANML / IPTC NewsML-G2 (ТАСС, Reuters, AP), сменное планирование сотен корреспондентов и вёрстка полос печатных выпусков. |
| **Ghost**<br>*(Node.js · MIT)* | **Полиморфная доменная модель и многомерные витрины**: произвольные типы сущностей (`Page`, `Publication`, `Person`, отраслевые реестры), булевы каталоги `DataMart`, трёхзвенный редакционный FSM (`журналист / редактор / главред`), маркировка рекламы `erid`, локальная S1 ИИ-предразметка и управляемый MCP-контур. | **Авторские блоги и платные рассылки**: коробочный пейволл на Stripe, встроенная email-рассылка по базе подписчиков, аналитика удержания платящих читателей и готовые минималистичные темы. |
| **Payload CMS 3 / Strapi 5**<br>*(TypeScript / Node.js · MIT / Open-Core)* | **Единый Python/Django-стек для данных и ИИ** (не нужно поддерживать два бэкенда на Node.js и Python), **бесплатный многошаговый FSM-маршрут согласования и аудит `EditorialEvent` под BSD-3** (в Strapi многоэтапные Review Workflows и Audit Logs вынесены в платные тарифы Enterprise/Growth), булевы витрины в PostgreSQL и готовый SSR + GEO + синдикация без разработки фронтенда с нуля. | **Headless-разработка на TypeScript**: бесшовное встраивание внутрь Next.js App Router (Payload 3), автогенерация GraphQL/OpenAPI для мобильных приложений и кастомизация админки на чистом React силами JS-команд. |
| **Drupal (Thunder) / WordPress (Newspack)**<br>*(PHP · GPLv2+)* | **Современная архитектура Python 3.12 / Django 6.1**, строгие JSON-блоки с `nh3`-санитизацией (без хаоса шорткодов и инъекций сырого HTML), предсказуемая скорость булевых фасетов на `10³–10⁶` записей (без деградации `JOIN` по EAV-таблице `wp_postmeta`), локальная дистилляция ИИ и 46 инструментов MCP. | **Огромный рынок готовых плагинов и тем без программирования**: десятки тысяч коробочных шаблонов, рекламных виджетов, интеграций с WooCommerce и запуск на бюджетном виртуальном PHP-хостинге. |

### 2. Матрица SWOT

| **Сильные стороны (Strengths)** | **Слабые стороны (Weaknesses)** |
|---|---|
| • **Сплав семантического MDM и издательской системы**: страницы, новости, персоналии и отраслевые объекты живут в едином дереве терминов `django-edw` (`OR/XOR/AND/NOT`) с витринами `DataMart`, аналитикой `/pivot/` и маршрутизацией `semantic_similar`.<br>• **Нативная готовность к эре GEO и ИИ-агентов**: детерминированные `*.md`-зеркала, `Accept: text/markdown`, `/llms.txt`, единый `Schema.org @graph`, SSR-снимки витрин, аудитор GEO `0..100` и 35+11 MCP-тулов (`EDW_MCP_PROFILE`) + SEP-1865 MCP App Studio с переключателем `draft_only` / `allow_publish`.<br>• **Суверенный локальный ИИ-контур**: предразметка и S1-антиспам форм быстрыми локальными S1-моделями, пакетный сопроцессор `publisher_s1_classify`, pull-воркер для закрытых узлов (`0` входящих портов, `0 МБ` GPU VRAM в режиме CPU ONNX) и сбор трасс дистилляции без зависимости от зарубежных облачных API.<br>• **Готовность к реалиям СМИ и госсектора РФ**: редакционный FSM, маркировка рекламы `erid` (ОРД + автопроверка S1 в `preflight`), фиды Яндекс/Дзен/Google News, кросспостинг `VK / MAX` и антиспам WebCrypto PoW без сторонних cookie-трекеров.<br>• **Лицензия BSD-3-Clause** и чистый стек Python 3.12 / Django 6.1. | • **Структурный редактор блоков вместо пиксельного холста лендингов**: в Django Admin встроен визуальный редактор всех 24 типов `ContentBlock` (с пикером медиатеки `django-filer`, WYSIWYG и карточками секций без ручного JSON), однако он намеренно остаётся строго типизированным, а не свободным графическим холстом в духе Tilda/Webflow. **Стратегический ответ `edw-publisher`** — сочетание удобных визуальных карточек блоков в админке с моделью **«Conversational Page Studio»** (диалоговая сборка типизированных секций ИИ-вебмастером + интерактивная MCP App студия `ui://edw-publisher/studio.html`, мультимодальные WebP-скриншоты Desktop/Mobile и теневые ревизии с утверждением в один клик).<br>• **Архитектурная связка с `django-edw` и PostgreSQL**: пакет не предназначен для автономного запуска поверх SQLite/MySQL без материализации моделей `Term`, `DataMart` и `Entity`.<br>• **Компактный набор коробочных тем**: поставляются выверенные семантические компоненты и референсные макеты, а не сотни готовых дизайнерских скинов.<br>• **Отсутствие встроенного биллинга подписок и ESP-рассыльщика**: для платного пейволла или массовых маркетинговых email-кампаний требуется внешняя интеграция. |
| **Возможности (Opportunities)** | **Угрозы и риски (Threats)** |
| • **Переход от классического SEO к GEO и агентному вебу**: бизнесу, научным центрам и СМИ необходимы порталы, которые одновременно отдают верифицированный Markdown/JSON-LD генеративным поисковикам и позволяют собственным ИИ-агентам безопасно готовить контент по MCP.<br>• **Тиражирование сетей региональных СМИ и госпорталов**: модернизация мультипортальных медиахолдингов (новое поколение **«Платформы сетевых СМИ»** Инфолабс) на едином таксономическом и ИИ-контуре.<br>• **Активное дообучение локальных S1-моделей**: превращение рутинных действий редакторов (правка рубрик, разметка спама в журнале форм) в компактные доменные ONNX-классификаторы внутри закрытого контура. | • **Быстрая коммодитизация базовых AI/MCP-обёрток**: мейнстримовые CMS (Wagtail, Payload, экосистема WordPress) активно выпускают MCP-плагины поверх классических деревьев документов.<br>• **Изменчивость внешних API площадок**: регулярные обновления протоколов VK API, MAX, требований агрегаторов и ОРД требуют постоянной поддержки адаптеров синдикации.<br>• **Риск размытия фокуса**: попытка конкурировать с no-code конструкторами маркетинговых лендингов или e-commerce комбайнами может ослабить главное преимущество — работу со сложными семантическими данными и витринами. |

### 3. Рамка применимости: где `edw-publisher` даёт максимум, а где не нужен

- **Оптимальная зона применимости (`Sweet Spot`)**:
  1. **Сети онлайн-СМИ и корпоративные медиацентры** с разделением ролей `журналист → редактор → главред`, синдикацией в новостные агрегаторы, двусторонней синхронизацией с `VK / MAX`, маркировкой `erid` и потоковой ИИ-рубрикацией.
  2. **Корпоративные, ведомственные (B2G), научно-медицинские и отраслевые порталы**, где текстовые разделы тесно переплетены с **фасетными витринами `DataMart`** (портфолио внедрений, реестры ПО и патентов, каталоги экспертов с печатными CV, витрины документов и аналитических когорт) объёмом **`10³ – 10⁶` сущностей**.
  3. **GEO-first порталы с управляемым ИИ-вебмастером**, где контент развивается совместно людьми в админке и агентными сессиями через MCP под контролем политики `draft_only` / `allow_publish`.
- **Где НЕ следует выбирать `edw-publisher`**:
  1. **Личный блог автора с платной подпиской и email-рассылкой** → выберите **Ghost**.
  2. **Промо-лендинги, которые маркетологи собирают мышкой без участия Python-разработчиков** → выберите **Wagtail** (с визуальными наборами блоков), **Tilda/Webflow** или **WordPress**.
  3. **Чистый TypeScript / Next.js проект без Python-экспертизы в команде** → выберите **Payload CMS 3**.
  4. **Международное телетайпное агентство с потоками IPTC NewsML-G2 и печатной вёрсткой газетных полос** → выберите **Superdesk** (если допустима лицензия AGPLv3).

---

## Референсное промышленное внедрение: [infolabs.ru](https://infolabs.ru/)

Движок `edw-publisher` работает в промышленной эксплуатации (ОПЭ) в качестве основы корпоративного и продуктового портала компании **«Инфолабс»** (**[https://infolabs.ru/](https://infolabs.ru/)**) на стеке **Django 6.1 + `django-edw 0.2.0` + PostgreSQL 16 + Redis**:

- **Единый граф сущностей и витрин**: продуктовые страницы, новости, портфолио проектов, публикации в СМИ, свидетельства и карточки сотрудников и ИИ ([https://infolabs.ru/komanda/](https://infolabs.ru/komanda/)) хранятся в единой модели `django-edw` с **6 интерактивными фасетными витринами `DataMart`** (клиентский React 18 + серверный `.dm-snapshot` и `ItemList` JSON-LD для мгновенной индексации без JS).
- **100% машиночитаемый контур GEO**:
  - Навигационные индексы для LLM: [https://infolabs.ru/llms.txt](https://infolabs.ru/llms.txt) и [https://infolabs.ru/llms-full.txt](https://infolabs.ru/llms-full.txt)
  - Чистые Markdown-зеркала для каждого URL (суффикс `.md` или заголовок `Accept: text/markdown`): например, [https://infolabs.ru/index.md](https://infolabs.ru/index.md), [https://infolabs.ru/komanda/ai.md](https://infolabs.ru/komanda/ai.md), [https://infolabs.ru/sozdaem/smi/index.md](https://infolabs.ru/sozdaem/smi/index.md)
  - Подтверждённый индекс **GEO Readiness `100/100`** на ключевых продуктовых страницах и цифровых CV (`@graph`: `Organization`, `SoftwareApplication`, `FAQPage`, `ProfilePage` + `Person`).
- **Управляемый агентный контур вебмастера**: **46 активных MCP-инструментов** (`11 edw_*` + `35 publisher_*`, с поддержкой ролевых профилей `EDW_MCP_PROFILE`), **5 ресурсов MCP**, **5 нативных `MCP Prompts`** и интерактивная студия **`EDW Publisher Studio` (`ui://edw-publisher/studio.html`)** обеспечивают штатную актуализацию материалов, точечную хирургию блоков, теневые ревизии `ContentRevision` с one-tap карточками приёмки `/editorial/review/<token>/`, семантическую перелинковку `<a data-entity-ref>` и обогащение фасетов витрин (`publisher_semantic_gardener`), пакетную классификацию и `dry-run` симуляцию форм через живой мост к локальному `S1` ONNX pull-воркеру (`publisher_s1_classify`, `0` входящих портов, `0 МБ` GPU VRAM), мультимодальные WebP-снимки Desktop/Mobile (`publisher_visual_snapshot`), фокус-кроп портретов (`publisher_attach_media`) и предпусковой/сводный Graft-аудит с контролем ОРД/`erid` (`publisher_preflight_check`, `publisher_site_health_audit`) под управлением `SiteSettings.mcp_publish_policy`.
- **Технологическое ядро нового поколения «Платформы сетевых СМИ»**: архитектура `edw-publisher` + `django-edw` заложена в основу актуального поколения флагманского медиапродукта Инфолабс ([https://infolabs.ru/sozdaem/smi/](https://infolabs.ru/sozdaem/smi/), Реестр отечественного ПО Минцифры РФ № 4919).

---

## Краткие примеры использования

### 1. Чтение Markdown-зеркал и GEO-индекса (`Accept: text/markdown`)

```bash
# Сводная карта портала для LLM-агентов и генеративных поисковиков
curl -s https://infolabs.ru/llms.txt

# Прямое получение Markdown-зеркала страницы или карточки CV
curl -s https://infolabs.ru/komanda/ai.md
curl -s -H "Accept: text/markdown" https://infolabs.ru/sozdaem/smi/
```

### 2. Запуск объединённого MCP-сервера (`edw-mcp` + `edw-publisher`)

```bash
EDW_BASE_URL=https://portal.example.org \
EDW_USER=mcp_editor \
EDW_PASSWORD_FILE=/run/secrets/mcp_editor_password \
EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext \
python -m edw_mcp.server
```

### 3. Запуск исходящего System-One pull-воркера (встроенный CPU ONNX или HTTP-сайдкар)

```bash
# Режим InProcessOnnxRunner (0 МБ GPU VRAM, 0 входящих портов)
EDW_PUBLISHER_SITE_URL=https://portal.example.org \
AI_WORKER_TOKEN="$(cat /run/secrets/ai_worker_token)" \
edw-publisher-ai-worker \
  --onnx-ckpt /var/lib/laya/ckpt-stage-c-s1 \
  --onnx-path /var/lib/laya/stage-c-s1-onnx/laya_stage_c_fp32.onnx \
  --poll-seconds 0.7
```

---

## Навигация по документации

| Раздел | Документ |
|---|---|
| **Установка, материализация моделей и настройка `EDW_PUBLISHER`** | [INSTALL.md](INSTALL.md) |
| **Сравнение с Open-Source аналогами, матрица 16 критериев, SWOT и границы применимости** | [docs/ru/swot-and-applicability.md](docs/ru/swot-and-applicability.md) · [docs/en/swot-and-applicability.md](docs/en/swot-and-applicability.md) |
| **Справочник 24 JSON-блоков `ContentBlock` и 35 MCP-инструментов `publisher_*`** | [docs/mcp-and-blocks-reference.md](docs/mcp-and-blocks-reference.md) |
| **Базовое семантическое ядро и фасетные витрины (`django-edw 0.2.0`)** | [github.com/infolabs/django-edw](https://github.com/infolabs/django-edw) |

---

## План дальнейшего развития (Roadmap)

1. **AI-Native Conversational Page Studio (диалоговая сборка + живое визуальное превью вместо drag-and-drop конструктора в админке)**:
   - *Стратегический принцип*: не догонять Wagtail или Tilda, переписывая громоздкий drag-and-drop конструктор внутри Django Admin, а перевернуть сам сценарий работы нетехнического редактора — перейти от ручного перетаскивания блоков мышкой к модели **«Conversational Page Studio»** (диалоговая сборка типизированных секций ИИ-вебмастером + живое визуальное превью и утверждение в один клик).
   - **Stage 1 (Реализовано ✓) — Точечная хирургия блоков, теневые ревизии (`ContentRevision`), каталог дизайн-системы и Preflight-линтер**:
     - гранулярные MCP-операции над отдельными блоками (`publisher_patch_block`, `publisher_insert_block`, `publisher_move_block`, `publisher_delete_block`) без повторной пересылки всей страницы;
     - таблица версий `ContentRevision` с поддержкой «теневых черновиков» (`staged`) для уже опубликованных `Page` / `Person` / `Publication` в режиме `draft_only`, подписанным предпросмотром ревизии `/preview/<rev_token>/`, публикацией в один клик в Django Admin и мгновенным откатом (`publisher_list_revisions`, `publisher_rollback_revision`);
     - самоописываемый каталог дизайн-системы (`publisher_get_design_system`, MCP-ресурс `publisher://design-system/catalog`) и высокоуровневые адаптивные секционные блоки (`feature_cards`, `comparison_table`, `step_timeline`, `doc_links`) вместо сырого HTML в `rich_text`;
     - детерминированный предпусковой контроль вёрстки и ресурсов (`publisher_preflight_check`: проверка веса и доступности изображений/миниатюр, целостности внутренних ссылок, непустоты витрин `DataMart`, мобильной гигиены стилей, иерархии заголовков и `GEO 100/100`);
     - операционные инструменты вебмастера: поиск по медиатеке `django-filer` (`publisher_search_media`) и управление формами со сводной Zero-PII статистикой (`publisher_manage_form`).
   - **Stage 2 (Реализовано ✓) — Интерактивный визуальный холст MCP Apps (`SEP-1865`), мультимодальный осмотр и `Skill Pack`**:
     - встраиваемое приложение боковой панели `ui://edw-publisher/studio.html` (`text/html;profile=mcp-app`) с live-переключением режимов Desktop (`1440px`) / Mobile (`430px`) / Markdown (`.md`), визуальной перестановкой блоков и кнопкой утверждения ревизии;
     - мультимодальные скриншоты предпросмотра (`publisher_visual_snapshot` → `ImageContent`), умный фокус кадрирования портретов (`focal_point`), нативный блок `video` (`9:16` Split Showcase и `16:9` Stacked с интерактивными главами), управление навигационным деревом (`publisher_manage_navigation`), сквозной аудит здоровья портала (`publisher_site_health_audit`), автодиагностика `public_reachability` (`Why-404`), 5 нативных `MCP Prompts` и коробочный навык `skills/edw-webmaster/SKILL.md`.
   - **Stage 3 (Реализовано ✓) — Событийная one-tap приёмка в мессенджерах, ролевые профили MCP, живой мост `S1` pull-worker и семантический «садовник графа»**:
     - подписанные one-tap карточки приёмки `/editorial/review/<token>/` (устойчивые к `GET` link-preview ботам) с отправкой уведомлений в HMAC-SHA256 Webhook, Telegram Bot API и MAX Bot API (`publisher_manage_approvals`);
     - ролевые профили инструментов (`EDW_MCP_PROFILE=full|webmaster|journalist|analyst` и `EDW_MCP_TOOLS_ALLOWLIST`) + автоматическая передача серверного регламента `initialize.instructions` в системный промпт агентных харнесов;
     - живой мост `PullWorkerBackend` к исходящему `S1` ONNX-воркеру (`0` входящих портов) для `publisher_analyze_draft` и `publisher_semantic_gardener` для безопасной автоперелинковки `<a data-entity-ref="ID">` и сверки числовых фактов между страницами.
2. **Локальный S1 ИИ-антиспам, семантическая маршрутизация форм, дистилляция архивов и S1-сопроцессор для MCP (Этап В / Stage C — Реализовано ✓)**:
   - **Двухпороговый мягкий S1-карантин и маршрутизация форм** (`edw_publisher.ai.form_triage`, `forms_builder`): обезличивание полей в памяти (`[EMAIL]`, `[PHONE]`, `[URL:domain]`), open-world `noul` маршрутизация по направлениям EDW без искажений `XOR`, тихий карантин спама и тестового флуда (`spam_quarantine` при `P >= 0.80` без отправки SMTP/Webhook), префикс `[ПРОВЕРИТЬ S1]` в серой зоне `0.50..0.80`, умные теги темы письма и правила `routing_rules` (`slug/intent -> email`).
   - **Замкнутый цикл Active Learning и дообучение на открытых источниках сетевых СМИ** (`edw_publisher.ai.alder_corpus`): 1-click действия редактора в журнале `FormSubmission` записывают обезличенные эталоны `AIDecisionTrace(trace_kind="form_triage")`; дистилляция `Laya S1` проверена на информации из открытых источников сетевых СМИ (`choice_accuracy = 94,7 %`, `ECE = 0,0128`, антиспам форм `F1 = 1,000`).
   - **Когнитивный `S1`-сопроцессор для MCP-агентов** (`edw_publisher.ai.s1_coprocessor`): пакетный инструмент `publisher_s1_classify` (до 25 объектов `Page` / `Person` / `Publication` или сырых текстов + произвольные `custom_questions`), `dry-run` симулятор триажа форм `publisher_manage_form(action="simulate")`, предпусковой `S1`-контроль маркировки рекламы `erid` (ОРД) и фактологии в `publisher_preflight_check`, а также поиск/обогащение пропущенных фасетов витрин в `publisher_semantic_gardener` (`include_s1_facets` / `apply_facets`) и встроенный визуальный редактор всех 24 типов блоков `ContentBlock` с пикером `django-filer` в Django Admin.
3. **Расширенный контур 152-ФЗ для форм с персональными данными**:
   - Версионируемые реестры согласий на обработку ПДн, настраиваемый авто-TTL хранения записей журнала (`N` суток) по расписанию и ролевое разграничение доступа к журналу заявок по конкретным формам.
4. **Универсальный фасетный виджет выбора временны́х границ**:
   - Выделение интерактивного селектора временны́х интервалов (апробированного в аналитических MDM-витринах) в переиспользуемый компонент `edw-publisher` / `django-edw` для архивов новостей и реестров событий.

---

## Лицензия

Распространяется на условиях лицензии [BSD-3-Clause](LICENSE.txt). Copyright (c) 2016–2026, ООО «Лаборатории Информационных Технологий» (InfoLabs).
