# Проверка видимого рабочего сообщения

Модуль visible_inbox работает с уже открытым виджетом. Вызывающая сторона
проверяет владельца, работодателя, вакансию и допустимость открытия диалога.
Открытие может изменить счётчик непрочитанных. Модуль сам не открывает чаты.

Вызов collect принимает страницу Playwright, отдельное соединение SQLite,
псевдоним профиля, номер из видимой ссылки вакансии, независимо подтверждённую
дату, время в часовом поясе браузера и минимум два признака известного текста.
Совпадение должно быть единственным. Аватар сам по себе не доказывает авторство.
Скрытые атрибуты с идентификаторами не считываются.

Первое наблюдение для пары профиль и вакансия получает состояние baseline.
Следующие отличающиеся наблюдения получают pending. Функция counts возвращает
число записей каждого типа. База хранит отпечатки, состояние и время проверки.
Права на каталог и файл задаёт вызывающая сторона. Для базы следует использовать
приватный каталог и umask 077.

Отпечаток не является идентификатором сообщения. Одинаковые сообщения за одну
минуту в одной вакансии могут совпасть, в том числе по разным резюме.
Полнота истории не гарантируется. Отправки и подтверждения доставки нет.

Для проверки с установленным Chromium выполните
`python -m pytest tests/test_visible_inbox.py`. Страница теста работает офлайн.

## Обнаружение без открытия диалогов

Модуль work_discovery читает уже показанный список. Вызовите page.evaluate(WINDOW)
после проверки владельца и штатного открытия виджета. Повторно проверьте
стабильность окна перед записью. Передайте результат в ingest вместе с закрытым
для других пользователей соединением SQLite, локальным псевдонимом профиля
и временем наблюдения UTC. Часы браузера должны использовать UTC.

Сопоставляются максимум двадцать видимых карточек и двадцать строк виджета.
До чтения превью должны совпасть компания и название вакансии. Нужна одна
видимая ссылка на вакансию. Повторяющиеся ключи, пропуски и неоднозначные
совпадения учитываются в skipped. Общий охват всегда частичный.

Первое непустое наблюдение сохраняет отпечатки без текста. Затем для новых
отпечатков сохраняются профиль, время наблюдения, метка времени, компания,
вакансия, до 200 символов превью, источник и категория. Совпадающие отпечатки
не порождают новых записей. Смена формата времени на «вчера» учитывается.
Явно исходящий текст исключается. Метка отказа с подтверждением по карточке
или приглашение после предыдущей проверки получают pending. Остальные
изменения, включая свободный текст с неизвестным авторством и неясное время,
получают uncertain. Их нельзя автоматически считать ответами работодателей.
Пропажа строки из окна не означает нового события.

Список не гарантирует обнаружение всех сообщений. Промежуточные события между
опросами и одинаковые превью в одну минуту могут быть неразличимы. Чтение списка
не нажимает кнопки чатов. Состояние прочтения сайт может менять самостоятельно.
Сбор не содержит отправителя или механизма подтверждения доставки.

Дополнительные тесты запускаются командой
`python -m pytest tests/test_work_discovery.py`.

## Локальный запуск

Команды `python -m hhru_bot.inbox_cli status` и
`python -m hhru_bot.inbox_cli discover` принимают необязательный --root.
В приватном каталоге с режимом 0700 нужны accounts.json и существующее
авторизованное состояние каждого профиля под именем его псевдонима с расширением
.json. Файлы имеют режим 0600. Не помещайте их в репозиторий. Параметры accounts.json
задаются локально. Ключи — от одного до трёх разных псевдонимов. У каждого
значение owner состоит из двух слов в виде массива. Если контакт виден,
поле contact должно совпасть со всеми показанными цифрами. Маскированный
контакт может остановить переносимую версию. Новые сессии не создаются.

Чтение ограничено одним окном. После проверки профиля команда открывает
список, не нажимая кнопку отдельного диалога. Если счётчик не отображается,
отсутствие побочных эффектов нельзя доказать. Смена показанного счётчика
или появление открытого диалога прерывают сбор. Файловая блокировка и
пятиминутный слот исключают пересечения. После сбоя stop-файл блокирует
следующий проход до ручной проверки причины. Шаблоны deploy/hh-visible-inbox.*
выключены и требуют установленного пакета и настроенного окружения Chromium.
В рабочих установках нужен общий контроль пересечений с иными задачами.

На устройстве исходная выборка составила 31 сопоставленную строку в трёх
профилях. При повторном наблюдении новых подтверждённых событий не было.
Это наблюдение относится к локальному адаптеру. Переносимый CLI проверялся
на синтетической странице. Начальные 11 тестов дополнены проверками CLI
и транспорта.

## Доставка после отдельного согласования

Сборщик не вызывает отправку. Функция inbox_transport.dispatch по умолчанию
выполняет только dry-run. Вызов с approved=True допустим после независимой
проверки источника, адресатов, состава группы, профиля, содержимого и
остановки старого отправителя. Передаются локальные policy с полями chat,
topics, zone, reviewed и approved_fields, а также DirectClient с функциями получения секрета и проверки
назначения. Исходный текст с неопределённым направлением отправлять нельзя.
Формат объединяет вопросы и входящие сообщения, закрытую вакансию относит
к отказам. Нельзя смешивать профили или категории. Краткие поля перед показом
должны быть проверены на отсутствие персональных сведений и названий городов.

До обращения к транспорту резервируются отпечатки событий. Подтверждение
требует совпадения получателя и темы и положительного номера сообщения.
Неясная попытка остаётся ambiguous, другие события не блокируются навсегда.
Повтор разрешён только после явного ограничения частоты с retry_after.
После трёх таких попыток или определённого постоянного отказа запись остаётся
в dlq для ручной проверки. Живой транспорт не проверялся.

### Формат уведомлений

Время проверки берётся из локального часового пояса в policy. Для каждого
профиля выбирается одна разрешённая тема. Счётчик идёт перед значком категории.
Отказы и закрытые вакансии группируются вместе. Для входящих сообщений нужна
независимо проверенная сводка. Поля summary, deadline, action, reason и подтверждённое локальное time принимаются
только из подготовленной локальной записи reviewed по отпечатку. Полный текст
превью не вставляется в сообщение. Перед допуском к передаче нужно проверить
также названия работодателя и вакансии. В approved_fields включаются отпечатки
только проверенных записей без географии. Ограничение длины учитывает UTF-16.
Если блок слишком длинный, вызывающая сторона должна разделить его до отправки.

Совместимость с версионированным дизайном Telegram v1.1.0 проверяется на
18 независимых синтетических golden-fixtures (все семь категорий), взятых
из макета и нормализованных к одному источнику HH; дубли источников заранее
объединены в одно событие. Заголовки «Тестовое задание», «Предложение работы»,
«Статус отклика», числовые эмодзи перед типом, жирное поле «Что написали»
или «Что изменилось», обязательное «Что требуется» и нумерация отдельных
событий совпадают с контрактом. Подтверждённое время события в многособытийной
сводке преобразуется в локальный часовой пояс; при неизвестном времени
оно так и обозначено, без подстановки времени проверки. Лимит — 3500
видимых UTF-16 единиц, как в макете.

Тесты `python -m pytest tests/test_inbox_format.py tests/test_inbox_transport.py`
работают независимо от ветки макета. После ревью и слияния обеих веток
можно отдельным интеграционным PR вынести общий renderer вместо двух копий.

Рендерер не делает неподтверждённое входящее сообщение автоматически
допустимым к отправке. Свободный текст без подтверждённого направления или
проверенной сводки остаётся uncertain/review_required. Live-доставка нового
события не проверена; эти изменения проверены офлайн и не устанавливались
на работающий Orange Pi.

### Координация с ежедневным снимком

Дополнительные параметры discover для установок с другими задачами:

- --shared-lock задаёт существующий файл 0600, который также блокирует
  ежедневная задача. Захват неблокирующий, до конца прохода. При конфликте
  CLI возвращает skipped с причиной shared_lock и не открывает браузер.
- --daily-unit задаёт имя пользовательской службы. При её активности или
  недоступном состоянии выполняется безопасный пропуск.
- --daily-at задаёт время HH:MM в зоне --zone (по умолчанию UTC).
  Пропуск начинается за десять минут и заканчивается через десять минут.
  Например, при 19:50 интервал пропуска длится с 19:40 по 19:59 включительно.

Параметры передаются локально при установке. Настройки устройства не входят
в шаблон. Следующий запуск таймера выполняется по своему обычному расписанию.
Проверка с временной блокировкой и имитацией systemd не требует живых запросов.

### Совпадение минуты и границы сканирования

Таблица previous_visible хранит только последнее окно для каждого профиля.
В нём остаются отпечаток области вакансии, отпечаток превью, время проверки UTC
и при наличии отпечаток единственной явно видимой ссылки на рабочий диалог.
Ссылка не открывается и не записывается в базу. Значения служебных атрибутов
не используются как идентификаторы.

Для перекрывающейся минуты требуются однозначная ссылка в обоих соседних
окнах, совпадение её отпечатка и области, новое превью, явная категория,
одна дата UTC и интервал наблюдений не больше десяти минут. Если интерфейс
отображает только кнопку без ссылки, перекрывающаяся минута остаётся uncertain.
Более поздняя минута сама по себе не подтверждает новизну впервые видимой
или вернувшейся строки. Неоднозначные строки учитываются в skipped.
Повторный отпечаток не создаёт второе событие.

Обновление схемы только создаёт новую таблицу. Старые события не пересчитываются.
После обновления первое окно без предыдущей границы не повышает статус записей.

### Безопасная диагностика

Файл discovery-failure.json содержит только время UTC, код этапа, категорию
и решение. Пропущенный проход не перезаписывает причину остановки. Нет
сырых исключений, адресов, имён, текста страниц или идентификаторов.
При отказе, проблеме входа, конфликте владельца, нестабильном окне, таймауте
браузера или неясной причине остановка сохраняется. Таймаут не доказывает
локальную неисправность. Только SQLite BUSY или LOCKED на этапе записи
допускают одну отложенную попытку не ранее чем через десять минут.
Повторная занятость до успешного прохода останавливает сбор. Автоматического
переключения между профилями при отказе сайта нет.

### Manual recovery of an attributed unknown stop

Only a trusted operator adapter calls `inbox_recovery.recover`. Scheduled collection
never calls it. Hold the deployment discovery, daily and account locks throughout.
Bind the exact failed profile, failure time and original stop mtime to independently
checked incident evidence and ordinary list access. Never accept these from
unverified CLI fields. Require explicit operator consent. Supply an absolute
private root and a one-shot verifier bound to that profile's existing session.
Require normal owner UI, exact visible identity, no conflicting contact or
restriction. Recheck shared guards before returning. Do not retry on uncertainty.

Only an unknown stage and unknown reason with a halt are eligible. The helper
takes the portable collection lock and checks the queue read-only. Exclusive
incident records persist before verification. A failed or interrupted attempt
requires manual investigation. A verified decision alone does not release the
stop. The atomic move of the original marker into its private incident directory
commits recovery. Existing queue entries and delivery settings stay unchanged.

### Evidence and diagnostics

List previews cannot establish the sender of arbitrary text. Punctuation never
proves direction. The optional `classify_visible` helper works only for an
already visible, independently corroborated work conversation. Verify account,
day, clock and at least two independent terms first. It checks the vacancy link,
one bubble at that minute, full normalized preview equality and a visible avatar.
Own, system, receipt, ambiguous and truncated cases cannot establish incoming.
The scheduled list collector never opens a conversation or calls this helper.

New uncertain events have one or more codes in `discovery_reasons`, joined
by fingerprint. Missing link is a diagnostic observation, not necessarily
the sole cause. `absent_previous_window` includes the first post-migration
window. `discovery_windows` keeps the last 48 scan counts and boundaries per
profile. Neither table stores message text. No historical event is backfilled.

### Local receipt review

`inbox_reconciliation.preview` accepts a trusted local queue path, explicit
single-event or grouped receipts, independently checked chat and profile-to-topic policy
and optional independent direction proofs. Supply the complete receipt batch
including any known duplicates. Verify group size and exact original event minute
before entering a receipt. Publication time is not event time. No network access
or automatic receipt discovery is involved. An operator must verify the source
of each input, including direction evidence independent of the receipt.

The SQLite connection is read-only. Exact profile, employer, vacancy, dated
minute with offset and category must match. Unknown direction requires a separate
verified incoming proof bound to the full fingerprint, profile and minute.
Conflicting receipts, duplicate candidates, approximate times and
conflicts reject the whole preview. Ambiguous dates for the same identity also
fail closed. The result is a tuple of local candidate fingerprints in input
order. It has no delivery authority and creates no ledger entries. Reuse across
separate previews cannot be detected without a future approval ledger.

For a verified group pass one `GroupReceipt` with its exact visible count
(2–30) and an ordered tuple of `Position` records numbered 1 through that count.
Check the entire original receipt independently before setting confirmed.
Every position must identify the same profile, category and incoming direction.
Supply the full fingerprint, exact employer and vacancy, dated event minute
and literal event text for that position. The text must equal the stored excerpt
without normalization or paraphrase. Empty and potentially truncated excerpts
at the capture limit are rejected. The helper cannot authenticate a receipt
or establish that an upstream UI did not shorten text before capture.

Within the supplied batch the same chat and message bind one immutable group.
An identical replay contributes candidates once. Reordered or conflicting
groups, reused fingerprints and overlap with a single receipt fail closed.
Provide one independent proof per unknown incoming event. Re-submit all prior
bindings needed for comparison on each call. There is no persistent history,
automatic parsing of Telegram posts, delivery decision or queue update.

### Operator approval of one uncertain rejection

The optional local `inbox_operator.review_once` has no scheduler or CLI binding.
Supply trusted deployment directories for the queue and shared locks. The adapter
must authenticate the owner decision and independent corroboration separately,
bind both to the exact decision digest, and check their validity again on claim.
Use two distinct, read-only local verifiers. Their provenance cannot be inferred
from Python callable identity. Reference, expiry, full event fingerprint, exact
queue excerpt and identity, destination and approved HTML are bound together.
Never record raw approvals, drafts or credentials in logs or source control.

Only a known rejection from the visible list is eligible. The single-event
renderer derives the header minute from the offset-aware captured time in the
configured zone. An unknown time or a time override cannot be used. Regular
batch rendering retains its check time. Dry-run is the default. No client is
called during dry-run. Existing shared, market or discovery stops and busy locks
block the procedure. Existing receipts, duplicate approval references, changes
between checks and global backoff also prevent a new claim.

For a separately authorized single attempt the trusted adapter must provide the
existing destination-verifying transport client and explicit commit consent.
The approval ledger contains hashes, time and the transition. Pending and the
ambiguous reservation share an immediate transaction so a general sender never
observes a live pending row. Only a positive message number for the exact chat
and topic confirms the event. Errors, including rate limits, or interruption
after reservation require manual review. There is no automatic retry.
Tests use synthetic records and mock receipts only.

### Prospective v1.2 boundary

Delivery uses `notification`. The legacy v1.1 fixture renderer remains for
compatibility tests. Provenance is supplied by the trusted local adapter.
The permitted labels are HH for a direct observation, Почта for mail or
Pulse, RABGO for the external service and Telegram for a direct Telegram
event. Each position has one source. Unknown or composite labels fail. A single event uses its actual local
minute. Closures and unavailable or archived vacancies use one rejection
reason line. Application view and status events have no standalone post.
Feedback and review updates require an independently verified incoming
message and reviewed summary. Discovery still treats unproven previews
as unknown. Raw preview text is never a substitute for reviewed fields.

Any existing discovery, shared or legacy market stop blocks both collection
and delivery. A trusted host must supply the actual shared lock directory.
For new incidents only, a separate local clearance provider may attest
`market.coverage.v1` after independent verification of a new, terminal
market-only discrepancy. A string label alone cannot authorize anything.
Never derive this from a prior marker. Market completeness is a separate
decision. The provider must recheck the account, restrictions, exact event
set, group and topic, and absence of prior fallback delivery. Missing proof
blocks dispatch. Operator consent and exact source and draft checks still
apply. No provider, sender or scheduled integration is enabled here.

After an ambiguous attempt, `review_ambiguous` compares the original claim
against independently verified direct and fallback receipts by full event,
chat, topic and positive message number. A trusted local verifier must check
the exact channel and receipt. Absence of both receipts remains unresolved.
A fallback receipt excludes automatic redelivery. Two receipts require
duplicate review. All outcomes are advice only. No state transition or
automatic retry follows.

### v1.3 verified recruiter contact

A reviewed standalone contact uses `hr_contact` with ❗ Контакт HR or a
keycap count and ❗ Контакты HR. An invitation, test or meeting remains one
event in its original category. Supply reviewed `contact`, optional
`contact_name` and an ephemeral `ContactProof`. The trusted adapter must
verify a full incoming work message, its recruiter and professional channel,
then bind the exact address and optional name to profile, event, source,
category and actual visible time. Supported address syntax includes email,
international phone and Telegram handles. Syntax alone proves nothing.
No preview mining, personal or automated contact inference or queue backfill.

C01 retains the actual event minute. C02 requires a single independently
attributed source per position. Composite provenance fails until resolved.
The contract tests use synthetic addresses and a mock client. No automatic
contact producer or new delivery permission is enabled.
