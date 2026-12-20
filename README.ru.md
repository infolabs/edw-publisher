# EDW Publisher (`0.4.0`)

🌐 **[English (README.md)](README.md)** | **Русский**

**EDW Publisher** (`edw-publisher`) — это открытый издательский движок (**Semantic Publishing, Newsroom Workflow, GEO & Governed AI/MCP Editorial Engine**), построенный поверх семантического операционно-аналитического ядра **[`django-edw 0.2.0`](https://github.com/infolabs/django-edw)** (`Django>=5.2,<6.2`, Python 3.12+, PostgreSQL 15/16).

В отличие от классических CMS, где страницы и статьи хранятся как изолированные HTML-документы с плоскими тегами — а фасетные каталоги, аналитика, кросспостинг, защита форм от спама и выгрузка знаний для ИИ собираются из разрозненных внешних сервисов и ETL-скриптов, — `edw-publisher` работает непосредственно поверх **полиморфных сущностей `Entity`, булева дерева классификации `Term` (`OR` / `XOR` / `AND` / `NOT`) и декларативных витрин `DataMart`** ядра `django-edw` в режиме **Zero-ETL**:

1. **Типизированные контент-блоки без `N+1`, визуальный редактор 24 блоков в админке и песочница шаблонов** — 24 валидируемых JSON-блока `ContentBlock` (встроенный **визуальный конструктор всех 24 типов блоков** в Django Admin с WYSIWYG-панелью, интерактивным выбором и загрузкой медиа `django-filer`, селекторами витрин/форм/опросов и переключением в JSON без ручной правки сырых структур; `nh3`-санитизация HTML, пакетное разрешение внутренних ссылок `data-entity-ref` с автоматическим снятием ссылок на снятые с публикации материалы, адаптивные композитные секции `feature_cards` / `comparison_table` / `step_timeline` / `doc_links`, нативная видео-витрина `video` с форматами `9:16` / `16:9` и кликабельными главами, встраивание реактивных витрин `DataMart`, KPI-метрики, FAQ, цитаты, опросы, формы и структурированные блоки резюме/CV) в связке с файловыми или редактируемыми из БД шаблонами `LayoutTemplate` (с аудитом безопасности `template_sandbox.py` и живым предпросмотром).
2. **Редакционный FSM-конвейер, карточки экспертов/команды и приватный конструктор форм** — трёхзвенный маршрут выпуска (`draft → on_editing → on_approval → published` + `archived`, неизменяемый журнал `EditorialEvent`, поля маркировки рекламы `erid` / ОРД), сущности `Person` (авторы, спикеры, сервисные ИИ-агенты и печатные A4-страницы CV с автогенерацией квадратных WebP-портретов), анонимные HMAC-опросы и дизайнер форм `forms_builder` с многослойным антиспамом на базе **клиентского WebCrypto SHA-256 Micro-PoW** без сторонних трекеров по умолчанию.
3. **Штатный слой GEO (Generative Engine Optimization) и мультиканальная дистрибуция** — каждая опубликованная страница, статья и карточка персоны автоматически получает детерминированное Markdown-зеркало (`*.md` и контент-негоциация `Accept: text/markdown` с `Vary: Accept`), индексы `/llms.txt` и `/llms-full.txt`, единый граф `Schema.org @graph` JSON-LD, серверный HTML-снимок `.dm-snapshot` + `ItemList` внутри React-витрин `DataMart`, встроенный аудитор готовности к генеративному поиску (`0..100` баллов), фиды RSS / Яндекс Новости / Дзен / Google News и двусторонний транзакционный кросспостинг **`Сайт ⇄ VK / MAX`** с анти-эхо защитой вебхуков.
4. **Локальная System-One ИИ-предразметка (с открытыми весами на Hugging Face), опциональный гибридный RAG-поиск и управляемая студия ИИ-вебмастера (MCP App)** — автоматическая компиляция ветвей таксономии EDW в задачи классификации System-One (`XOR → выбор рубрики`, `OR → мультилейбл`, `quality → оценка веса`), открытые калиброванные веса **[`EagerBeager/laya-edw-s1`](https://huggingface.co/EagerBeager/laya-edw-s1)** (`Apache-2.0`, `Safetensors` + `CPU ONNX`), локальный инференс через ONNX/HTTP-сайдкар или исходящий pull-воркер (`edw-publisher-ai-worker --hf-repo EagerBeager/laya-edw-s1` без открытых входящих портов на GPU-узле), сбор трасс дистилляции «учитель → ученик» (`AIDecisionTrace`), семантический подбор шаблона вёрстки через `semantic_similar(mode="routing")`, **опциональный онтологический гибридный RAG-контур `edw_publisher.knowledge`** (`PostgreSQL 16 FTS + pg_trgm` + локальные эмбеддинги `Qwen3-Embedding-0.6B-ONNX` INT8 / `light` ONNX + слияние `RRF` для мгновенного поиска `⌘K` / `/search/` на сайте и агентного поиска), **автоматизированный цикл непрерывной дистилляции `S1` и реестр ONNX-моделей `AIModelArtifact` (`v0.4`)** (со шлюзом регрессии `RegressionGate` и бесшовным горячим переключением `Hot-Swap < 1 с` на воркере) и **37 MCP-инструментов `publisher_*`** (48 инструментов в связке с `django-edw` с ролевыми профилями `EDW_MCP_PROFILE=full|webmaster|journalist|analyst`), включая интерактивное приложение **`EDW Publisher Studio` (`ui://edw-publisher/studio.html`)**, мультимодальные WebP-скриншоты Desktop/Mobile (`publisher_visual_snapshot`), точечную хирургию блоков, теневые ревизии `ContentRevision` с one-tap приёмкой `/editorial/review/<token>/` из мессенджеров, семантическую перелинковку `publisher_semantic_gardener`, управление деревом навигации и детерминированный preflight-линтер с политикой `draft_only` / `allow_publish`.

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

    subgraph Pub["edw-publisher 0.2.1"]
        BLK["24 типа ContentBlock\nnh3-санитизация · Batch Entity-Ref"]
        FSM["Редакционный FSM и ревизии\nЖурналист · Редактор · Главред · Shadow Drafts"]
        FRM["Дизайнер форм и опросы\nWebCrypto SHA-256 Micro-PoW"]
        AI["System-One ИИ + Hybrid RAG\nLaya S1 · Qwen3-Embedding ONNX · RRF"]
    end

    subgraph Out["Читатели, Поисковики, Соцсети и ИИ-агенты"]
        WEB["SSR-портал + React 18 DataMarts\n+ Гибридный поиск ⌘K / /search/"]
        GEO["Штатный слой GEO и SEO\nllms.txt · *.md · Schema.org @graph · OG"]
        SYN["Синдикация и Кросспостинг\nRSS · Яндекс/Дзен · Google News · VK/MAX"]
        MCP["edw-mcp + MCP App Studio\n36 publisher_* + 11 edw_* тулов"]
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
| **Иерархия страниц MPTT и безопасные шаблоны `LayoutTemplate`** | Дерево разделов `PageMixin` (`url_path`, `in_main_menu`, `in_footer`, `is_index`) с маршрутизацией в файловые шаблоны или кастомные шаблоны в БД, проверяемые статическим анализатором `template_sandbox.py` (блокировка небезопасных тегов и обращений к приватным атрибутам, подписанный live-preview для типов `publication` / `page` / `person`, студийные карточки и миниатюры превью в Filer, аннотации «Когда применять», мультивыбор вариантов внутри `XOR`-ветвей профиля `allow_xor_working_terms=True` и 1-клик `S1`-авторазметка профиля маршрутизации). |
| **Редакционный маршрут FSM и соответствие требованиям РФ (`PublicationMixin`)** | Конечный автомат `django-fsm-2` (`draft → on_editing → on_approval → published`, архивация `archived`, возврат на доработку с обязательным комментарием), ролевая матрица `journalist / editor / editor_in_chief`, журнал `EditorialEvent`, криптографические ссылки предпросмотра `/preview/<token>/` и `/preview/<token>.md`, учёт источника `origin_source` и полный набор реквизитов маркировки интернет-рекламы (ОРД: `is_advertisement`, `erid`, `advertiser_name`, `advertiser_inn`, `ad_contract_ref`). |
| **Персоналии, авторы и печатные резюме (`PersonMixin`)** | Единая модель для авторов редакции, цитируемых экспертов, сервисных ИИ-агентов (`is_ai_agent`) и публичных карточек команды. Поддерживает расчёт стажа, фасеты компетенций в дереве `Term`, специализированные блоки CV, печатную вёрстку `@media print` формата A4 для сохранения в PDF и автоматическую нарезку квадратных WebP-портретов (`180 / 240 / 512 px`). |
| **Дизайнер форм, WebCrypto PoW и локальный `S1`-триаж (`forms_builder`, `ai.form_triage`)** | Конструктор `FormDefinition` + `FormField` в админке, журнал обращений `FormSubmission` на `JSONField` (без медленных EAV-таблиц), экспорт CSV с UTF-8 BOM, отправка на e-mail/webhook с повторной доставкой `resend_delivery` и опцией автоудаления после доставки `purge_after_delivery`, встраивание блоком `form_embed` и модалкой `data-open-form`. **Многослойный приватный антиспам + семантическая маршрутизация Stage C**: одноразовый подписанный токен в Redis, контроль минимального времени заполнения, honeypot, фоновый **WebCrypto SHA-256 Micro-PoW**, адаптивный Step-Up на Yandex SmartCaptcha, а затем **Zero-PII триаж локальной моделью System-One (`S1`)** — двухпороговый мягкий карантин (`spam_quarantine` при `P >= 0.80` без вызова SMTP, префикс `[ПРОВЕРИТЬ S1]` в серой зоне `0.50..0.80`), классификация намерения (`project_lead`, `news_tip`, `appeal_support`, `partnership_general`), автоподстановка рубрик/продуктов EDW в тему письма, маршрутизация по `routing_rules` (`slug/intent -> email`) и 1-click дообучение Active Learning из админки в `AIDecisionTrace`. |
| **Штатный контур GEO и SEO (`edw_publisher.seo`)** | Генератор единого графа `Schema.org @graph` (`Organization`, `WebSite`, `WebPage`, `Article` / `NewsArticle` / `TechArticle`, `FAQPage`, `ProfilePage` + `Person`, `SoftwareApplication`, `BreadcrumbList`), SSR HTML-снимок `.dm-snapshot` + `ItemList` JSON-LD внутри контейнеров React-витрин `DataMart`, `/llms.txt` и `/llms-full.txt`, Markdown-зеркала `*.md` и отдача по заголовку `Accept: text/markdown` (`Vary: Accept`), управляемый `robots.txt` (`allow_search_bots`, `allow_training_bots`), изоляция боевых счётчиков аналитики по `canonical_hosts`, брендированные Pillow OG-обложки `1200×630` и детерминированный аудитор GEO-готовности (`0..100`). |
| **Мультиканальная синдикация и кросспостинг `Сайт ⇄ VK / MAX`** | Настраиваемые ленты `SyndicationFeed` (`rss2_media`, `yandex_news`, `dzen_channel`, `google_news_sitemap`) поверх любой витрины `DataMart`. Транзакционный Outbox `ExternalPublicationSync` (`publish_crosspost_outbox`) и входящие вебхуки VK Callback API (`5.199`) и мессенджера MAX с дедупликацией по хешу и защитой от эхо-петель. |
| **System-One ИИ-предразметка, открытые веса `Laya-EDW-S1`, Pull-воркер и дистилляция (`edw_publisher.ai`)** | Компиляция ветвей дерева терминов EDW (`AI.tag_roots`, `AI.person_tag_roots` для однопроходной калиброванной `choice_multi`-авторазметки компетенций карточек `Person` и профильные оси `LayoutTemplate` по аннотации «Когда применять» и признакам DTL-кода — с кнопкой живой разметки `✨ Авторазметка ИИ (S1)` в тулбаре дерева терминов админки, индикатором прогресса, бейджами уверенности и откатом в 1 клик) и анкет форм в задачи быстрой локальной S1-модели; открытые калиброванные веса **[`EagerBeager/laya-edw-s1`](https://huggingface.co/EagerBeager/laya-edw-s1)** (`Apache-2.0`, `322M`, `choice_accuracy = 94,85 %`, `ECE = 0,0171`, антиспам форм `F1 = 1,000`); поддержка локальных HTTP/ONNX-сайдкар-сервисов и встроенного `InProcessOnnxRunner` внутри исходящего воркера `edw-publisher-ai-worker` с автозагрузкой чекпоинта с Hugging Face по `--hf-repo` и проверкой `SHA-256` (`0` входящих портов и `0 МБ` GPU VRAM на CPU ONNX), потоковый Zero-PII подготовщик обучающих выборок `edw_publisher.ai.alder_corpus`, сбор трасс дистилляции «учитель → ученик» и Active Learning форм (`AIDecisionTrace` по типам `publication`, `person`, `layout`, `form_triage`, `publisher_export_training_dataset`) и подбор шаблона через `semantic_similar(mode="routing")`. |
| **Опциональный гибридный RAG-поиск и база знаний (`edw_publisher.knowledge`)** | Опциональный онтологический гибридный поисковик поверх `PostgreSQL 16` (`tsvector` + `pg_trgm` со строгим учётом границ слов и верхнерегистровых аббревиатур вроде `ПО` + локальные плотные векторы `Qwen3-Embedding-0.6B-ONNX` INT8 / `light` ONNX через общий демон `edw-publisher-knowledge-serve` + слияние `Reciprocal Rank Fusion`, автоопределение `pgvector` HNSW с `float16` SIMD-фолбэком): инкрементальная нарезка блоков `ContentBlock` с транзакционной защитой `Zero-Draft-Leak & Zero-PII`, двухступенчатая адаптивная отсечка нерелевантного хвоста (`>= 55 %` от лидера RRF + многословный лексический якорь и адаптивный векторный порог), группировка выдачи по документам (`1 карточка = 1 сущность` с вложенными секциями), мгновенное переключение видов **«По релевантности» / «По разделам»**, паджинация по `10` карточек на `/search/` и `/search.md` (`top-6` в модальном окне `⌘K`), экстрактивная капсула фактов **GEO Capsule** и MCP-тул `publisher_knowledge_search`. |
| **Управляемая студия MCP (`edw_publisher.mcp_ext`)** | Подключается к `edw-mcp` через `EDW_MCP_EXTENSIONS=edw_publisher.mcp_ext`, добавляя **36 инструментов `publisher_*`** (включая гибридный RAG-поиск `publisher_knowledge_search`, пакетный `S1`-сопроцессор `publisher_s1_classify` и `dry-run` симулятор триажа форм), **4 ресурса MCP** (`ui://edw-publisher/studio.html`, `publisher://design-system/catalog`, `publisher://skills/edw-webmaster`, `publisher://prompts/catalog`), **5 нативных `MCP Prompts`**, автоматическую передачу серверного регламента **`initialize.instructions`** в системный промпт агентных харнесов (DeepSeek Harness, Claude Code, Antigravity), ролевые профили **`EDW_MCP_PROFILE`** (`full` / `webmaster` / `journalist` / `analyst`) и коробочный навык **`skills/edw-webmaster/SKILL.md`** к **11 аналитическим инструментам `edw_*`** (`47` инструментов и `5` ресурсов со встроенной телеметрией Graft): мультимодальные WebP-снимки Desktop/Mobile (`publisher_visual_snapshot`), умное кадрирование портретов по точке фокуса, автодиагностику анонимной доступности `public_reachability` (`Why-404`), one-tap карточки приёмки `/editorial/review/<token>/` в мессенджерах (`publisher_manage_approvals`), семантическую перелинковку `data-entity-ref` и детектор расхождения фактов (`publisher_semantic_gardener`), теневые ревизии `ContentRevision`, управление навигацией и сводный аудит здоровья сайта под контролем `SiteSettings.mcp_publish_policy` (`draft_only` / `allow_publish`). |
| **Лёгкая телеметрия трафика (`TelemetryMiddleware`)** | Неблокирующий буфер в Redis (с автоматическим прямым фолбэком в БД для контуров без Redis) и почасовой свёрткой в `TelemetryRollup`: раздельная статистика и 7-дневная гистограмма контуров на дашборде админки по живым читателям, поисковым роботам и ИИ-краулерам, а также доля медленных ответов (`slow_ms`). |

---

## Сравнение с Open-Source аналогами, «1С-Битрикс» и SWOT-анализ

`edw-publisher` **не** задумывался как визуальный пиксельный конструктор одноразовых промо-лендингов или монолитный комбайн «всё-в-одном», где корзину интернет-магазина жёстко зашивают внутрь новостного движка. В модульной (**Composable**) архитектуре `django-edw` он выступает **контентно-витринным, редакционным, GEO и агентным MCP-ядром** для **корпоративных и государственных порталов, сетей региональных СМИ, научно-аналитических платформ, а в связке с торговыми и учётными модулями экосистемы — для B2B-порталов оптовой дистрибьюции и мультибрендовых e-commerce платформ** на стеке Python/Django и PostgreSQL.

Развёрнутое сопоставление по 16 архитектурным критериям и дерево выбора решения приведены в **[docs/ru/swot-and-applicability.md](docs/ru/swot-and-applicability.md)** (English: **[docs/en/swot-and-applicability.md](docs/en/swot-and-applicability.md)**).

### 1. Сопоставление с ведущими открытыми и коммерческими CMS

| Платформа (Стек · Лицензия) | В чём выигрывает `edw-publisher` (+ `django-edw`) | Когда альтернатива подходит лучше |
|---|---|---|
| **Wagtail 7 / 8**<br>*(Python / Django · BSD-3-Clause)* | **Единая булева онтология и витрины Zero-ETL**: дерево фасетов `OR/XOR/AND/NOT`, серверные 1D/2D-срезы `/pivot/` и маршрутизация `semantic_similar` прямо в PostgreSQL без синхронизации с Elasticsearch. Из коробки доступны фиды Яндекс Новостей / Дзена / Google News, реквизиты `erid`, кросспостинг `VK / MAX`, антиспам WebCrypto PoW + S1-триаж форм, зеркала `llms.txt` / `*.md`, опциональный гибридный RAG-поиск в PostgreSQL 16 и 47 управляемых MCP-инструментов + MCP App Studio. | **Визуальный UX редактора StreamField**: полированный WYSIWYG-холст сборки лендингов, инлайн-комментарии к абзацам как в Google Docs, развитая мультиязычность дерева страниц и огромная экосистема готовых агентских тем на Django. |
| **Superdesk**<br>*(Python / Angular · **AGPLv3**)* | **Разрешительная лицензия BSD-3-Clause** (позволяет строить закрытые коммерческие, ведомственные и B2G-решения без вирусного сетевого копилефта AGPLv3), **компактность инфраструктуры** (PostgreSQL + Redis вместо тяжёлого кластера MongoDB + Elasticsearch + Celery) и **готовый публичный SSR-портал с React-витринами и GEO** (Superdesk — исключительно внутренний headless-бэкофис редакции без фронтенда сайта). | **Конвейер крупных информационных агентств**: приём телетайпных лент ANML / IPTC NewsML-G2 (ТАСС, Reuters, AP), сменное планирование сотен корреспондентов и вёрстка полос печатных выпусков. |
| **Ghost**<br>*(Node.js · MIT)* | **Полиморфная доменная модель и многомерные витрины**: произвольные типы сущностей (`Page`, `Publication`, `Person`, отраслевые реестры), булевы каталоги `DataMart`, трёхзвенный редакционный FSM (`журналист / редактор / главред`), маркировка рекламы `erid`, локальная S1 ИИ-предразметка и управляемый MCP-контур. | **Авторские блоги и платные рассылки**: коробочный пейволл на Stripe, встроенная email-рассылка по базе подписчиков, аналитика удержания платящих читателей и готовые минималистичные темы. |
| **Payload CMS 3 / Strapi 5**<br>*(TypeScript / Node.js · MIT / Open-Core)* | **Единый Python/Django-стек для данных и ИИ** (не нужно поддерживать два бэкенда на Node.js и Python), **бесплатный многошаговый FSM-маршрут согласования и аудит `EditorialEvent` под BSD-3** (в Strapi многоэтапные Review Workflows и Audit Logs вынесены в платные тарифы Enterprise/Growth), булевы витрины в PostgreSQL и готовый SSR + GEO + синдикация без разработки фронтенда с нуля. | **Headless-разработка на TypeScript**: бесшовное встраивание внутрь Next.js App Router (Payload 3), автогенерация GraphQL/OpenAPI для мобильных приложений и кастомизация админки на чистом React силами JS-команд. |
| **Drupal (Thunder) / WordPress (Newspack)**<br>*(PHP · GPLv2+)* | **Современная архитектура Python 3.12 / Django 6.1**, строгие JSON-блоки с `nh3`-санитизацией (без хаоса шорткодов и инъекций сырого HTML), предсказуемая скорость булевых фасетов на `10³–10⁶` записей (без деградации `JOIN` по EAV-таблице `wp_postmeta`), локальная дистилляция ИИ, гибридный RAG-поиск и 47 инструментов MCP. | **Огромный рынок готовых плагинов и тем без программирования**: десятки тысяч коробочных шаблонов, рекламных виджетов, интеграций с WooCommerce и запуск на бюджетном виртуальном PHP-хостинге. |
| **1С-Битрикс: Управление сайтом**<br>*(PHP / MySQL · **Проприетарная коммерческая**)* | **Нулевая лицензионная стоимость тиражирования (`BSD-3-Clause`, `$0` за десятки сайтов, магазинов и редакционный документооборот)** без ежегодных платежей и вендор-лока; **булево MDM-дерево `Term` + витрины `DataMart` и `/pivot/` в PostgreSQL** вместо EAV-таблиц свойств инфоблоков (`b_iblock_element_property`) и ручной переиндексации «Умного фильтра»; **двухконтурная интеграция с 1С нового поколения** (транзакционный `CommerceML 2/3/3.1` + управляемый агентный шлюз утверждённых каталожных запросов к живой 1С с ролевыми срезами аналитики и проверкой первички в портале/Telegram/MAX вместо плоских XML-выгрузок); единый стек Python 3.12 + локальный ONNX ИИ (`System-One` + Hybrid RAG), нативный GEO (`llms.txt`, `*.md`, `Schema.org @graph`) и 47 инструментов MCP. | **Быстрый запуск типовой розницы на готовом PHP-шаблоне**: одиночный розничный магазин «за выходные» на коробочном шаблоне из Маркетплейса Битрикс (Аспро и др.) силами рядового PHP-интегратора без Python-команды, когда не нужны сложная НСИ/MDM, мультиарендность сети магазинов, GEO-витрины и агентная ERP-аналитика. |

### 2. Матрица SWOT

| **Сильные стороны (Strengths)** | **Слабые стороны (Weaknesses)** |
|---|---|
| • **Сплав семантического MDM и издательской системы**: страницы, новости, персоналии и отраслевые объекты живут в едином дереве терминов `django-edw` (`OR/XOR/AND/NOT`) с витринами `DataMart`, темпоральным фасетом `v0.2`, аналитикой `/pivot/` и маршрутизацией `semantic_similar`.<br>• **Нативная готовность к эре GEO, гибридного RAG и ИИ-агентов**: детерминированные `*.md`-зеркала, `Accept: text/markdown`, `/llms.txt`, единый `Schema.org @graph`, SSR-снимки витрин, аудитор GEO `0..100`, опциональный гибридный RAG-поиск `edw_publisher.knowledge` (`FTS + Qwen3-Embedding ONNX + RRF`) и 36+11 MCP-тулов (`EDW_MCP_PROFILE`) + SEP-1865 MCP App Studio с переключателем `draft_only` / `allow_publish`.<br>• **Суверенный локальный ИИ-контур**: предразметка публикаций и карточек `Person`, S1-антиспам форм быстрыми локальными S1-моделями, пакетный сопроцессор `publisher_s1_classify`, pull-воркер для закрытых узлов (`0` входящих портов, `0 МБ` GPU VRAM в режиме CPU ONNX) и сбор трасс дистилляции без зависимости от зарубежных облачных API.<br>• **Готовность к реалиям СМИ и госсектора РФ**: редакционный FSM, маркировка рекламы `erid` (ОРД + автопроверка S1 в `preflight`), фиды Яндекс/Дзен/Google News, кросспостинг `VK / MAX` и антиспам WebCrypto PoW без сторонних cookie-трекеров.<br>• **Лицензия BSD-3-Clause (`$0` при тиражировании)** и чистый стек Python 3.12 / Django 6.1. | • **Структурный редактор блоков вместо пиксельного холста лендингов**: в Django Admin встроен визуальный редактор всех 24 типов `ContentBlock` (с пикером медиатеки `django-filer`, WYSIWYG и карточками секций без ручного JSON), однако он намеренно остаётся строго типизированным, а не свободным графическим холстом в духе Tilda/Webflow. **Стратегический ответ `edw-publisher`** — сочетание удобных визуальных карточек блоков в админке с моделью **«Conversational Page Studio»** (диалоговая сборка типизированных секций ИИ-вебмастером + интерактивная MCP App студия `ui://edw-publisher/studio.html`, мультимодальные WebP-скриншоты Desktop/Mobile и теневые ревизии с утверждением в один клик).<br>• **Архитектурная связка с `django-edw` и PostgreSQL**: пакет не предназначен для автономного запуска поверх SQLite/MySQL без материализации моделей `Term`, `DataMart` и `Entity`.<br>• **Компактный набор коробочных тем**: поставляются выверенные семантические компоненты и референсные макеты, а не сотни готовых скинов Маркетплейса.<br>• **Модульное разделение ядра и торгового контура (`Composable Commerce`)**: корзина, эквайринг и `CommerceML` подключаются отдельными модулями экосистемы `django-edw` (`edw-shop`), а подписной пейволл и массовый ESP — внешними сервисами. |
| **Возможности (Opportunities)** | **Угрозы и риски (Threats)** |
| • **Переход от классического SEO к GEO и агентному вебу**: бизнесу, научным центрам и СМИ необходимы порталы, которые одновременно отдают верифицированный Markdown/JSON-LD генеративным поисковикам и позволяют собственным ИИ-агентам безопасно готовить контент по MCP.<br>• **Модернизация сетей региональных СМИ и миграция с устаревших монолитов (`1С-Битрикс` и легаси-CMS)**: перевод исторических порталов на безлицензионное ядро Python/PostgreSQL (новое поколение **«Платформы сетевых СМИ»** Инфолабс) на едином таксономическом и ИИ-контуре.<br>• **Новое поколение B2B-дистрибьюции, мультибрендового D2C и агентной стыковки с ERP / 1С**: объединение MDM-витрин и `CommerceML 2/3/3.1` с управляемым шлюзом утверждённых каталожных запросов к живой 1С, `GEO`-каталогами `Product / Offer` для ИИ-закупщиков и ролевыми управленческими срезами в портале и мессенджерах.<br>• **Активное дообучение локальных S1-моделей**: превращение рутинных действий редакторов (правка рубрик, разметка спама в журнале форм) в компактные доменные ONNX-классификаторы внутри закрытого контура. | • **Быстрая коммодитизация базовых AI/MCP-обёрток**: мейнстримовые CMS (Wagtail, Payload, WordPress, облачный CoPilot в `1С-Битрикс`) активно добавляют базовых ИИ-помощников поверх классических деревьев документов.<br>• **Инерция рынка типовых PHP/Битрикс-интеграторов и готовых шаблонов**: компенсируется диалоговой сборкой в `Conversational Page Studio` и выпуском коробочных `Starter Kits` в `v1.0`.<br>• **Изменчивость внешних API площадок**: регулярные обновления протоколов VK API, MAX, требований агрегаторов и ОРД требуют постоянной поддержки адаптеров синдикации.<br>• **Риск монолитного раздувания базового пакета**: митигируется сохранением строгой модульности — `edw-publisher` остаётся чистым издательским/GEO/MCP-ядром, а `edw-shop` и ERP-коннекторы к 1С подключаются как независимые модули поверх `django-edw`. |

### 3. Рамка применимости: где `edw-publisher` даёт максимум, а где не нужен

- **Оптимальная зона применимости (`Sweet Spot`)**:
  1. **Сети онлайн-СМИ и корпоративные медиацентры** с разделением ролей `журналист → редактор → главред`, синдикацией в новостные агрегаторы, двусторонней синхронизацией с `VK / MAX`, маркировкой `erid` и потоковой ИИ-рубрикацией без лицензионных платежей за каждый районный или отраслевой узел.
  2. **Корпоративные, ведомственные (B2G), научно-медицинские и отраслевые порталы**, где текстовые разделы тесно переплетены с **фасетными витринами `DataMart`** (портфолио внедрений, реестры ПО и патентов, каталоги экспертов с печатными CV, витрины документов и аналитических когорт) объёмом **`10³ – 10⁶` сущностей**.
  3. **B2B-порталы оптовой дистрибьюции, промышленные каталоги со сложной НСИ и мультибрендовые D2C-сети** в связке с торговым контуром экосистемы `django-edw`: матрицы индивидуальных цен контрагентов, десятки брендовых витрин на одном инстансе (`$0` за лицензии), `CommerceML 2/3/3.1`, `GEO`-карточки `Product / Offer` и управляемый агентный мост каталожных запросов и ролевой аналитики поверх «1С:Предприятие».
  4. **GEO-first порталы с управляемым ИИ-вебмастером**, где контент развивается совместно людьми в админке и агентными сессиями через MCP под контролем политики `draft_only` / `allow_publish`.
- **Где НЕ следует выбирать `edw-publisher`**:
  1. **Одиночный розничный магазин «за выходные» на готовом PHP-шаблоне Маркетплейса без Python-команды и без задач MDM/GEO/ИИ** → выберите **1С-Битрикс** (или **WooCommerce / Shopify**).
  2. **Личный блог автора с платной подпиской и email-рассылкой** → выберите **Ghost**.
  3. **Промо-лендинги, которые маркетологи собирают мышкой без участия Python-разработчиков** → выберите **Wagtail** (с визуальными наборами блоков), **Tilda/Webflow** или **WordPress**.
  4. **Чистый TypeScript / Next.js проект без Python-экспертизы в команде** → выберите **Payload CMS 3**.
  5. **Международное телетайпное агентство с потоками IPTC NewsML-G2 и печатной вёрсткой газетных полос** → выберите **Superdesk** (если допустима лицензия AGPLv3).

---

## Референсное промышленное внедрение: [infolabs.ru](https://infolabs.ru/)

Движок `edw-publisher` работает в промышленной эксплуатации (ОПЭ) в качестве основы корпоративного и продуктового портала компании **«Инфолабс»** (**[https://infolabs.ru/](https://infolabs.ru/)**) на стеке **Django 6.1 + `django-edw 0.2.0` + PostgreSQL 16 + Redis**:

- **Единый граф сущностей и витрин**: продуктовые страницы, новости, портфолио проектов, публикации в СМИ, свидетельства и карточки сотрудников и ИИ ([https://infolabs.ru/komanda/](https://infolabs.ru/komanda/)) хранятся в единой модели `django-edw` с **6 интерактивными фасетными витринами `DataMart`** (клиентский React 18 + серверный `.dm-snapshot` и `ItemList` JSON-LD для мгновенной индексации без JS).
- **100% машиночитаемый контур GEO**:
  - Навигационные индексы для LLM: [https://infolabs.ru/llms.txt](https://infolabs.ru/llms.txt) и [https://infolabs.ru/llms-full.txt](https://infolabs.ru/llms-full.txt)
  - Чистые Markdown-зеркала для каждого URL (суффикс `.md` или заголовок `Accept: text/markdown`): например, [https://infolabs.ru/index.md](https://infolabs.ru/index.md), [https://infolabs.ru/komanda/ai.md](https://infolabs.ru/komanda/ai.md), [https://infolabs.ru/sozdaem/smi/index.md](https://infolabs.ru/sozdaem/smi/index.md)
  - Подтверждённый индекс **GEO Readiness `100/100`** на ключевых продуктовых страницах и цифровых CV (`@graph`: `Organization`, `SoftwareApplication`, `FAQPage`, `ProfilePage` + `Person`).
- **Гибридный семантический поиск и RAG-база знаний портала (`edw_publisher.knowledge`)**: полноэкранный поиск [https://infolabs.ru/search/](https://infolabs.ru/search/) (с Markdown-зеркалом `/search.md?q=...` и быстрым модальным окном `⌘K`) поверх `PostgreSQL 16 FTS` и локального ONNX-демона `Qwen3-Embedding-0.6B-ONNX` INT8 (`RRF`-слияние, двухступенчатая отсечка шумового хвоста `>= 55 %`, карточки документов с вложенными секциями, переключатель «По релевантности» / «По разделам» и паджинация по 10 карточек).
- **Управляемый агентный контур вебмастера**: **47 активных MCP-инструментов** (`11 edw_*` + `36 publisher_*`, с поддержкой ролевых профилей `EDW_MCP_PROFILE`), **5 ресурсов MCP**, **5 нативных `MCP Prompts`** и интерактивная студия **`EDW Publisher Studio` (`ui://edw-publisher/studio.html`)** обеспечивают штатную актуализацию материалов, гибридный RAG-поиск `publisher_knowledge_search`, точечную хирургию блоков, теневые ревизии `ContentRevision` с one-tap карточками приёмки `/editorial/review/<token>/`, семантическую перелинковку `<a data-entity-ref>` и обогащение фасетов витрин (`publisher_semantic_gardener`), пакетную классификацию и `dry-run` симуляцию форм через живой мост к локальному `S1` ONNX pull-воркеру (`publisher_s1_classify`, `0` входящих портов, `0 МБ` GPU VRAM), мультимодальные WebP-снимки Desktop/Mobile (`publisher_visual_snapshot`), фокус-кроп портретов (`publisher_attach_media`) и предпусковой/сводный Graft-аудит с контролем ОРД/`erid` (`publisher_preflight_check`, `publisher_site_health_audit`) под управлением `SiteSettings.mcp_publish_policy`.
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

### 3. Запуск исходящего System-One pull-воркера (автозагрузка открытых весов с Hugging Face, CPU ONNX)

```bash
# Автозагрузка и SHA-256 верификация открытого чекпоинта EagerBeager/laya-edw-s1 (0 МБ GPU VRAM, 0 входящих портов)
EDW_PUBLISHER_SITE_URL=https://portal.example.org \
AI_WORKER_TOKEN="$(cat /run/secrets/ai_worker_token)" \
edw-publisher-ai-worker \
  --hf-repo EagerBeager/laya-edw-s1 \
  --poll-seconds 0.7
```

---

## Навигация по документации

| Раздел | Документ |
|---|---|
| **Установка, материализация моделей и настройка `EDW_PUBLISHER`** | [INSTALL.md](INSTALL.md) |
| **Сравнение с Open-Source аналогами и «1С-Битрикс», матрица 16 критериев, SWOT и границы применимости** | [docs/ru/swot-and-applicability.md](docs/ru/swot-and-applicability.md) · [docs/en/swot-and-applicability.md](docs/en/swot-and-applicability.md) |
| **Справочник 24 JSON-блоков `ContentBlock` и 36 MCP-инструментов `publisher_*`** | [docs/mcp-and-blocks-reference.md](docs/mcp-and-blocks-reference.md) |
| **Открытые калиброванные веса модели `Laya-EDW-S1` (`Apache-2.0`, `Safetensors` + `ONNX`)** | [huggingface.co/EagerBeager/laya-edw-s1](https://huggingface.co/EagerBeager/laya-edw-s1) |
| **Базовое семантическое ядро и фасетные витрины (`django-edw 0.2.0`)** | [github.com/infolabs/django-edw](https://github.com/infolabs/django-edw) |

---

## Пройденные вехи и дорожная карта (Roadmap)

Стратегический принцип `edw-publisher` — **не копировать тяжёлые пиксельные конструкторы внутри админки, а сочетать строго типизированные визуальные карточки 24 блоков в Django Admin с моделью «Conversational Page Studio»** (диалоговая сборка страниц ИИ-вебмастером по MCP, живое мультимодальное превью и публикация в один клик с гарантированным `GEO 100/100`).

### 1. Реализовано в релизах `0.1.x` – `0.4.0` (в промышленной эксплуатации ✓)

| Веха | Статус | Ключевые результаты в ядре `edw-publisher` |
|---|---|---|
| **`v0.1` · Core, Editorial Dashboard, Visual 24-Block Editor & GEO `100/100`** | **Реализовано ✓** | Zero-ETL поверх `django-edw 0.2.0` (`Page`, `Publication`, `Person`, песочница `LayoutTemplate`), полноширинный дашборд редакции в Django 6.1 Admin (`configure_publisher_admin_dashboard` с KPI воронки, `S1`-антиспама и телеметрии GEO, брендированным SVG-логотипом и `favicon`), content-first визуальный конструктор всех 24 типов `ContentBlock` с пикером `django-filer` и живой `S1`-авторазметкой из DOM без перезагрузки страницы, трёхзвенный редакционный FSM + ОРД/`erid`, `/llms.txt` + `*.md`-зеркала + `Schema.org @graph` + `.dm-snapshot`, фиды Яндекс/Дзен/Google News и двусторонний кросспостинг `Сайт ⇄ VK / MAX`. |
| **`Stage 1–2` · Conversational Page Studio & `SEP-1865` MCP App** | **Реализовано ✓** | Атомарная хирургия блоков (`patch/insert/move/delete`), теневые ревизии `ContentRevision` для живых страниц в режиме `draft_only`, интерактивный холст `ui://edw-publisher/studio.html` (Desktop / Mobile / Blocks / `.md`), мультимодальные WebP-снимки `publisher_visual_snapshot`, фокус-кроп портретов, автодиагностика `public_reachability` (`Why-404`), `Preflight` и сводный Graft-аудит портала, 5 нативных `MCP Prompts` и навык `skills/edw-webmaster/SKILL.md`. |
| **`Stage 3` · Event-Driven Approvals & Semantic Graph Gardener** | **Реализовано ✓** | Подписанные one-tap карточки приёмки `/editorial/review/<token>/` с отправкой в HMAC Webhook / Telegram / MAX (`publisher_manage_approvals`), ролевые профили `EDW_MCP_PROFILE` (`full` / `webmaster` / `journalist` / `analyst`, `47` инструментов + `initialize.instructions`), исходящий мост `PullWorkerBackend` (`0` входящих портов) и семантическая перелинковка `<a data-entity-ref>` со сверкой числовых фактов (`publisher_semantic_gardener`). |
| **`Stage C` · Local `System-One` Triage & Agent Co-Processor** | **Реализовано ✓** | WebCrypto SHA-256 Micro-PoW + двухпороговый мягкий `S1`-карантин и open-world `noul` маршрутизация веб-форм, 1-click Active Learning из админки в `AIDecisionTrace`, потоковое Zero-PII обучение `Laya S1` на информации из открытых источников сетевых СМИ (`choice_accuracy = 94,7 %`, `ECE = 0,0128`, антиспам `F1 = 1,000` на CPU ONNX с `0 МБ` GPU VRAM), пакетный MCP-сопроцессор `publisher_s1_classify`, `dry-run` симулятор форм и `S1`-контроль маркировки `erid`. |
| **`v0.2` · Temporal Range Facet & Chronological DataMart Navigation** | **Реализовано ✓** | Нелинейный логарифмический двухползунковый селектор периодов с адаптивной гистограммой плотности (`month` / `quarter` / `year`), чипами быстрого перехода по годам, пресетами `7 дн. / 30 дн. / Год / Все`, двумя режимами размещения (`sidebar` в рубрикаторе и горизонтальный `toolbar` над лентой карточек, включая безсайдбарные витрины), настройкой `date_filter` / `date_label` в `datamart_embed` и синхронной серверной фильтрацией `.dm-snapshot` + `ItemList` по `?year=` / `?date_from=` / `?date_to=` для GEO. |
| **`v0.2.1` · Optional Hybrid RAG & Semantic Knowledge Search (`edw_publisher.knowledge`)** | **Реализовано ✓** | Опциональный онтологический гибридный RAG-контур поверх `PostgreSQL 16` (`Lexical-first` на `tsvector` + `pg_trgm` с учётом границ верхнерегистровых аббревиатур + локальные эмбеддинги `Qwen3-Embedding-0.6B-ONNX` INT8 / `light` ONNX в выделенном однопроцессном демоне `edw-publisher-knowledge-serve` + слияние `Reciprocal Rank Fusion`, автоопределение `pgvector` HNSW с `float16` SIMD-фолбэком): инкрементальный чанкинг типизированных блоков `ContentBlock` со строгой защитой `Zero-Draft-Leak & Zero-PII`, двухступенчатая адаптивная отсечка шумового хвоста (`>= 55 %` от лидера RRF + многословный лексический якорь), группировка карточек по документам с переключателем «По релевантности» / «По разделам», паджинация по `10` материалов на `/search/` и `/search.md` (`top-6` в модальном окне `⌘K`), экстрактивная GEO-капсула фактов, однопроходная `S1`-авторазметка компетенций для профилей `Person` и профилей маршрутизации `LayoutTemplate` (`~350 мс`) и MCP-инструмент `publisher_knowledge_search`. |
| **`v0.4` · Continuous `S1` Distillation Loop & ONNX Model Registry (`edw_publisher.ai.registry`)** | **Реализовано ✓** | Полностью автоматизированный замкнутый цикл дообучения локальной модели `System-One` (`Laya`) по накопленным эталонам `AIDecisionTrace` всех 4 контуров (`publication`, `person`, `layout`, `form_triage` со строгой фильтрацией `Zero-PII` и смешиванием `Experience Replay` против катастрофического забывания): автопостановка задачи `AIJob(kind="distill_train")` при достижении порога `SiteSettings.s1_auto_distill_threshold`, изолированный фоновый GPU-тренер `edw-publisher-distill-trainer` без входящих портов и без простоя живого CPU ONNX инференса, жёсткий контрольный шлюз **`RegressionGate`** (`choice_accuracy`, `ECE`, `noul_f1`, `spam_f1 >= 0,97`, `legit_fpr <= 1 %`, `portal_gold_agreement`, `max_logit_diff <= 1e-4`), автоматическое продвижение и двойная буферизация **`Double-Buffer Hot-Swap < 1 с`** в `pull_worker.py` с проверкой `SHA-256`, самоисцеляющийся автооткат (`Auto-Rollback`) при сбое загрузки, админ-панель реестра моделей и MCP-инструмент `publisher_manage_s1_models` (`48` MCP-инструментов в сумме). |

### 2. План дальнейшего развития (`v0.4.x` → `v1.0`)

1. **`v0.4.x` — Расширенный контур 152-ФЗ и Governance веб-форм**:
   - Версионируемый реестр текстов пользовательских согласий на обработку ПДн (привязка каждой записи `FormSubmission` к точной версии/хэшу согласия), настраиваемый авто-TTL удаления или обезличивания заявок (`N` суток по расписанию) и гранулярное ролевое разграничение доступа (RBAC) к журналу заявок по конкретным формам и подразделениям.
2. **`v0.5` — Региональный медиамониторинг и `S1`-радар инфоповодов («Newsroom Intake Radar»)**:
   - Подключаемый контур потокового сбора открытых региональных и отраслевых источников (RSS, публичные каналы, ведомственные пресс-релизы), кластеризации дублей, отсева информационного шума и скрытого коммерческого промо локальной моделью `System-One` и формирования ранжированной витрины кандидатов с генерацией черновика `Publication` в один клик под контролем редактора.
3. **`v0.5` — Мультипортальный контур медиахолдинга (`Multi-Site Network`)**:
   - Управление сетью региональных, районных или отраслевых изданий поверх единой БД и общей/наследуемой таксономии `Term`: межиздательский обмен материалами («предложить в головную ленту»), изолированные домены, `SiteSettings` и каналы синдикации при общем пуле `S1` ONNX pull-воркеров.
4. **`v0.6` — Composable B2B/D2C E-Commerce и управляемый агентный мост к ERP / «1С:Предприятие»**:
   - Бесшовная стыковка издательского и GEO-ядра `edw-publisher` (`Schema.org Product / Offer`, экспертные обзоры, техдокументация и `*.md`-витрины номенклатуры для ИИ-ассистентов закупок) с мультиарендным торговым контуром экосистемы `django-edw` (`edw-shop`, индивидуальные матрицы цен контрагентов, резерв остатков по TTL, ФЗ-54, `CommerceML 2/3/3.1`) и **защищённым агентным шлюзом к живой 1С** (реестр утверждённых каталожных запросов без произвольного `SELECT`, регламентные срезы с контролем `SHA-256`, детерминированная проверка первичных документов/реквизитов и ролевая доставка аналитики в кабинет портала, Telegram и MAX).
5. **`v1.0` — Публикация в PyPI, стартовые дизайн-системы (`Starter Kits`) и эталонные бенчмарки**:
   - Стабильные пакетные релизы в PyPI, коробочные наборы шаблонов (`Corporate / B2G Portal`, `Regional Media Newsroom`, `B2B & R&D Catalog Hub`) с готовыми пресетами блоков и фикстурами `DataMart`, а также воспроизводимый CI-стенд замеров скорости булевых витрин и полноты GEO.

---

## Лицензия

Распространяется на условиях лицензии [BSD-3-Clause](LICENSE.txt). Copyright (c) 2016–2026, ООО «Лаборатории Информационных Технологий» (InfoLabs).
