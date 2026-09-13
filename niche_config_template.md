# Niche / Page Config — заполнить перед отправкой

Это заготовка объекта `NicheConfig`, который Claude Code должен заложить в схему
`block_a.schema.py` с первого прохода (см. ТЗ, раздел 5 — контракт агента).
Заполните конкретными значениями для вашей текущей страницы/ниши.

```yaml
entity_frame:
  main_entity: ""              # напр. "промокод Fonbet" / ваш продукт
  entity_type: ""              # продукт / услуга / бренд / категория
  trigger: ""                  # что запускает интент пользователя
  context: ""                  # 1-2 предложения контекста ниши

niche:
  vertical: ""                 # беттинг / МФО / страхование / медицина / e-com / ...
  is_ymyl: true/false
  is_geo_page: true/false
  optimize_for_aio: true/false # включать overlay Части 9 (FSPE)

target:
  target_query: ""             # главный запрос страницы
  url_slug: ""                 # /example/page/
  language: "ru"
  search_engines: ["google", "yandex"]   # какие оптимизируем

inputs_available:
  gsc_export: true/false
  serp_highlights: true/false
  competitors_list: true/false
  wordstat_export: true/false
```

Если каких-то полей пока нет данных — оставьте пустыми, но не удаляйте ключ:
Claude Code должен видеть полный список ожидаемых полей схемы, даже незаполненных.
