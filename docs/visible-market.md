# Видимые показатели рынка

Функция visible_market.recommendations принимает проверенную домашнюю страницу
и функцию read для перехода по ссылке в том же контексте. Вызов read получает
адрес и парсер, которому передаются page, safe и stop. Вызывающая сторона
контролирует авторизацию, сеть и прекращает чтение при отказе. По умолчанию
доступны три страницы. При неполном охвате complete остаётся ложным.

Зарплаты группируются по валюте, единице времени и налоговой базе.
Границы считаются отдельно. Отсутствие суммы отличается от ошибки разбора.
Навыки считаются только по переданным меткам уникальных вакансий.
Парсер списка сам не переходит к описаниям.

visible_searches.favorites различает пустую вкладку и неподтверждённое состояние.
visible_views.validate проверяет явно указанный итог одного собственного резюме
и отдельно число новых просмотров. Модуль не открывает историю просмотров
и не изменяет состояние уведомлений.

## Охват пагинации и диагностика

Число на домашней странице — снимок, а не предел количества запросов и не
доказательство полного охвата. Если уникальных карточек уже не меньше числа
на домашней странице, но интерфейс показывает **однозначную и проверенную**
ссылку на следующую страницу, обход продолжается только по этой ссылке в
пределах прежнего лимита (по умолчанию три, максимум 20 в этом переносимом
модуле). Это не повтор запроса, не подбор URL и не обход защит.

В этом случае результат содержит только проверенную выборку:
`complete=False`, `coverage.status=partial`. Полнота подтверждается только
при однозначном конце списка, равенстве уникального числа исходному счётчику
и отсутствии дублей или зафиксированных изменений счётчика; лимит, расхождение
счётчиков или неподтверждённый конец оставляют выборку неполной.

Повтор уже прочитанной страницы, противоречивые карточки или неясный маршрут
останавливают обход с `MarketCoverageError` (наследник `ValueError`), в
`coverage.status=unknown` и **без возвращаемой сводки**. Ошибки защитного
`read` по-прежнему распространяются вызывающей стороне, без повторных
попыток и ложного нуля. Отсутствие подтверждённого списка не означает
отсутствие рекомендаций.

`recommendations(..., diagnostic=callback)` передаёт вызывающей стороне
машиночитаемую запись также для неполных и остановленных обходов; успешная
или неполная сводка содержит ту же запись в поле `coverage`. Журнал
`market_coverage` содержит только числовые агрегаты, флаги, фиксированные
коды, UTC-время и длительность:

- `expected_initial` и `expected_final` (последний непосредственно
  наблюдённый счётчик на последней странице, если адаптер уже передал его
  как `nav.expected_count`; сам переносимый парсер такой метки не знает,
  поэтому оставляет `null`, не выполняя дополнительных чтений);
- `raw_count`, `unique_count`, `duplicate_count`, `page_sizes`;
- `next_present_by_page`, `validated_next_by_page` и
  `next_control_by_page` (наличие элемента/кандидата отдельно от
  подтверждения маршрута; при неясной структуре значение неизвестно);
- `status`, `reason`, `anomalies`, `page_observed_utc`, `elapsed_ms`.

Не сохраняются ссылки, резюме/вакансии, данные профиля, текст карточек, суммы
зарплат или исключения с потенциально приватными данными. Для обычного
`partial` вызывающий код может показать только фактически подтверждённую
выборку с явной пометкой неполного охвата; `unknown` нельзя превращать в
частичный отчёт или ноль. Сводка сохраняет прежние поля `complete`,
`page_sizes`, `homepage_count` и агрегаты зарплат; добавляется `coverage`.

Этот патч исправляет самостоятельную функцию `scan_pages` /
`recommendations` в данной ветке, а не планировщик или фактический runtime
другого устройства. Интегрировать в установленный адаптер только после
сверки сигнатур, существующей границы обхода и охранных условий. Лимит
установленного runtime не изменять. Проверки ниже — синтетические офлайн,
без запросов к HH:

```bash
PYTHONPATH=src python -m unittest discover -s tests -p test_visible_market.py
```

### Native deployment and manual incident review

The native adapter calls `native_collect(ctx, url, probe, home, read)` with
the existing verified homepage scope and guarded one-page reader. It retains
the saved-search step, the native page budget of min(initial count, 100)
and existing output fields. The public bounded scanner still accepts at most
20 pages. Conflicting next and numbered destinations stop before navigation.
No new total is inferred when no final counter was observed. Failed reads
retain their stop or exception. Aggregate coverage accompanies valid samples.

Manual recovery is an unregistered operator function. It never runs from
the scanner or timer. A trusted local operator must tie the original private
claim, marker mtime and failure timestamp to the audited internal counter
condition in the failed version. No other error, secondary stop, completed
receipt, conflicting state or unknown result is eligible. Require explicit
consent and a verified idle check before and after the single owner check.
Hold deployment discovery, global and account locks. The trusted owner
adapter must use the existing session and guarded ordinary owner page once,
positively verify the absence of restrictions and supply exact visible name
and contact checks. Missing evidence is a refusal. Never retry a failed or
interrupted attempt. The exclusive incident directory preserves operator
time, reason, decision and, on success, the original marker by atomic rename.
The original diagnostic and claim are retained. No report rerun is requested.

### Prospective scope decision

Only a newly completed, independently checked scan with a verified owner,
no shared stop or restriction and an unambiguous terminal page can produce
`market.coverage.v1` for a pure counter discrepancy. It explicitly prevents
acceptance as full analytics. Duplicates, caps, malformed evidence and unknown
or protective failures remain shared. The independent verifier must bind the
whole sample to the current run. A label alone is never authorization.
This optional assessment does not change the renderer, original stop markers,
daily scheduling or recovery. It grants no notification or sending capability.
Never classify historical markers through this interface.

### Recommendation count and optional sample

Use `recommendation_evidence.observe(home, profile, verify=verify, save_total=save)`
on an already visible, verified first-party applicant homepage. Without a reader
this evaluates the selected recommendations tab and the unique results button
once. It does not open results, saved searches, views or individual vacancies.
The total is the displayed account counter at the recorded UTC time. It does
not measure daily activity or the number of unique vacancies analyzed.

The trusted host must enforce existing shared stops, verify exact owner and
contact consistency, and provide immutable owner evidence from this context
and run. Keep the opaque run key local. Use UTC timestamps at second precision
as returned by `utc_now`. The identity observation may precede the counter by
at most five minutes. Save the frozen total independently before any sample
read. Missing, ambiguous, unowned or refused counters produce no checkpoint.
A verified zero requires an explicit visible zero and skips sampling.

For analysis only, pass an explicit guarded reader accepting the owner, visible
destination and parser. It must return a fresh `SamplePage` from the same
verified context, run and profile. Never persist page rows or URLs.
The optional sample must finish within twenty minutes. Its `analyzed_unique`
is separate from `total.count`. A changed counter before the first link can
leave sampling unknown. Duplicates, count drift or an outstanding next page
at the limit prevent full coverage. Protected reads propagate errors and never
authorize retry or publication of a failed scan. Retain the earlier independent
counter as a timestamped observation only. Salary, skills and roles require
separate visible evidence. No role inference, report integration, live storage
adapter, scheduler or marker migration is included.

### Native count checkpoint

The native host calls `native_counter.checkpoint` inside the existing guarded
homepage probe after a verified owner check, before any optional market work.
Pass the original context, UTC identity timestamp and the existing protection
callback. The native daily and account locks remain held. An exclusive private
file records the aggregate and provenance only. No extra navigation occurs.
Unknown counts are not checkpointed. A later sample failure cannot replace
this observation. The native market page budget and report templates stay
unchanged. Scope assessment remains advisory until an independent verifier
exists. Never use a checkpoint to clear a stop or grant delivery permission.
