# openneodb

Конвертер баз камер CityGuide, iGo, iGoExt, speedcamonline.ru и OpenSpeedcam
(формат «Стрелка») в бинарную базу для видеорегистратора Neoline X-COP 9000c.
Готовую базу совместимого формата тоже можно перенести на 9000c.

## Структура

Пакет `openneodb`:

- `openneodb.model` — домен: `CameraRecord`, типы и пределы, проверка записи,
  `ReadResult`, порт `Reader` и базовая ошибка `SourceFormatError`; не зависит
  от остальных модулей;
- [`openneodb.cityguide`](openneodb/cityguide/README.md) — чтение CityGuide
  Speedcam v2 (`.bkm`);
- [`openneodb.cityguide51`](openneodb/cityguide51/README.md) — чтение списка
  камер CityGuide 5.1 (`.txt`) с подробными типами объектов; в списке нет
  курса и скорости, поэтому он используется только `openneodb.speedcamonline`
  и отдельной команды `neodb` не имеет;
- [`openneodb.igo`](openneodb/igo/README.md) — чтение iGo и iGoExt
  (`.txt`);
- [`openneodb.speedcamonline`](openneodb/speedcamonline/README.md) — склейка
  экспортов speedcamonline.ru iGoExt, CityGuide 5.1 и CityGuide BKM из ZIP;
- [`openneodb.strelka`](openneodb/strelka/README.md) — чтение выгрузки
  OpenSpeedcam в формате «Стрелка» (`.txt`);
- [`openneodb.db`](openneodb/db/README.md) — чтение и формирование базы Neoline
  (`*_Baza_GPS.db`);
- `openneodb.rows` — общий разбор файлов и значений строк для readers;
- `openneodb.cli` — командная строка `neodb`, связывающая reader выбранного
  формата с writer Neoline.

## Установка
### pypi
```bash
pip install openneodb
```

### клонирование репозитория
```bash
git clone git@github.com:korableg/openneodb.git
```

## Использование

```bash
# генерация из igo и igoext
neodb igo [-i INPUT] [-o OUTPUT] [--date DDMMYY]
neodb igoext [-i INPUT] [-o OUTPUT] [--date DDMMYY]
# генерация из cityguide
neodb cityguide [-i INPUT] [-o OUTPUT] [--date DDMMYY]
# генерация из ZIP с экспортами speedcamonline.ru
neodb speedcamonline [-i INPUT] [-o OUTPUT] [--date DDMMYY]
# генерация из выгрузки OpenSpeedcam в формате «Стрелка»
neodb strelka [-i INPUT] [-o OUTPUT] [--date DDMMYY]
# перенос готовой базы с сохранением даты
neodb neoline [-i INPUT] [-o OUTPUT] [--min-records N]
# справка и версия
neodb --help
neodb --version
```

ZIP принимает только `speedcamonline`; остальные команды читают один файл
своего формата. Архив собирается из трёх экспортов одной карты, имена файлов
внутри фиксированы:

```bash
curl -o igoext.txt https://speedcamonline.ru/igoext/Rus/
curl -o cityguide51.txt https://speedcamonline.ru/cityguide/Rus/
curl -o cityguide.bkm https://speedcamonline.ru/cg77/Rus
zip speedcamonline.zip igoext.txt cityguide51.txt cityguide.bkm
neodb speedcamonline -i speedcamonline.zip -o X-COP_9000c_Baza_GPS.db
# или через pipe
cat speedcamonline.zip | neodb speedcamonline -o X-COP_9000c_Baza_GPS.db
```

Выгрузку OpenSpeedcam делают на [openspeedcam.net](https://openspeedcam.net)
в разделе «Экспорт» после бесплатной регистрации: формат «Стрелка», нужная
страна, типы камер. Дорожные опасности без камер `neodb strelka` пропускает
сам:

```bash
neodb strelka -i Strelka.txt -o X-COP_9000c_Baza_GPS.db
```

Команда `neodb neoline` проверяет исходную базу и пересобирает её для X-COP 9000c,
сохраняя записи и дату.

```bash
neodb neoline -i input.db -o X-COP_9000c_Baza_GPS.db
```

## Ежедневная база России

База собирается командой `neodb strelka` из выгрузки камер России
[OpenSpeedcam](https://openspeedcam.net) в формате «Стрелка» и публикуется
ежедневно в релизах `russia-YYYY-MM-DD`; дата берётся по UTC. Релизы до
`russia-2026-11-01` включительно собраны из speedcamonline.ru. Сборка не
публикует базу меньше 60 000 камер.
Повторный запуск в тот же день обновляет архив этого релиза. После публикации
удаляются ежедневные релизы и их теги, опубликованные больше 30 дней назад.
Git-тег `russia_latest` указывает на ту же ревизию, что и тег последнего
опубликованного ежедневного релиза.
Ручной запуск workflow с флажком `dry_run` собирает базу и выкладывает её
артефактом запуска, не трогая релизы и теги.

## Ежедневная база России и СНГ для X-COP 9000c

[Скачать свежую базу России и СНГ](https://github.com/korableg/openneodb/releases/latest).

Workflow `9000c GPS database` ежедневно в 03:30 UTC скачивает исходную базу,
конвертирует её для X-COP 9000c и публикует ZIP с файлом
`X-COP_9000c_Baza_GPS.db`. Релиз `Russia+CIS GPS database YYYY-MM-DD`
получает отметку GitHub Latest. Дата базы используется в заголовке и теге
`neoline-YYYY-MM-DD`. Повторная сборка базы с той же датой обновляет архив.
Исходный файл остаётся на runner.

Ручной запуск доступен в `Actions` → `9000c GPS database` → `Run workflow`.

Адрес источника и имя файла задаются секретом GitHub Actions
`GPS_DATABASE_SOURCE`, например `{"base_url":"https://example.com","filename":"database.db"}`.
Логин и пароль задаются отдельными секретами.

## Проверка базы X-COP 9000c

Workflow [`9000c database check`](.github/workflows/neoline-check.yml)
скачивает исходную базу, конвертирует её для X-COP 9000c и проверяет результат.
В сводке запуска указаны число записей, дата и размер базы.

Обе базы остаются на runner во время проверки.

Ручной запуск доступен в `Actions` → `9000c database check` → `Run workflow`.
Проверка также запускается в pull request из веток репозитория при изменениях
workflow, скрипта скачивания или `openneodb/db/`.

Проверка завершается ошибкой, если скачивание не удалось, база старше 7 дней,
не проходит проверку формата или содержит меньше 80 000 записей.

## Использование как библиотеки

Все публичные классы доступны из корня пакета:

```python
from openneodb import IGoExtReader, NeolineDBWriter

with open("speedcam_igoext.txt", "rb") as source:
    result = IGoExtReader().read(source)

for message in result.stats.warning_messages:
    print(message)

data = NeolineDBWriter(date="270926").build(result.records)
with open("X-COP_9000c_Baza_GPS.db", "wb") as target:
    target.write(data)
```

- `IGoReader`, `IGoExtReader`, `CityGuideReader`, `CityGuide51Reader`,
  `SpeedCamOnlineReader`, `StrelkaReader` и `NeolineDBReader` через
  `.read(source)` принимают бинарный поток (у `SpeedCamOnlineReader` — ZIP)
  и возвращают `ReadResult`: кортеж `records`, статистику `stats` (`read`,
  `skipped`, `fallback`, `warning_messages`) и `date` — дату исходной базы
  `DDMMYY` у `NeolineDBReader`, у остальных `None`. Библиотека ничего не
  печатает и не пишет в лог.
- `NeolineDBWriter(date).build(records)` принимает любые `CameraRecord`
  и возвращает готовую базу как `bytes`; дата — строка `DDMMYY`.
- Ошибки: `IGoFormatError`, `CityGuideFormatError`, `CityGuide51FormatError`,
  `SpeedCamOnlineFormatError`, `StrelkaFormatError`
  (весь входной файл или архив некорректен;
  общий базовый класс — `SourceFormatError`) и `NeolineDBError` (неверная дата, нет записей,
  запись вне диапазона, превышен размер базы, некорректная исходная база
  Neoline). Все наследуют `ValueError`.
- Пакет содержит аннотации типов (`py.typed`), версия — `openneodb.__version__`.

### `CameraRecord`

Записи можно собирать самостоятельно. Поля — целые числа в единицах формата
Neoline, например координаты в градусах × 10000 с округлением вниз
(`55.75583` → `557558`). Значение каждого поля описано в
[структуре записи](https://github.com/korableg/openneodb/blob/main/openneodb/db/README.md#структура-записи).

```python
from openneodb import CameraRecord, NeolineDBWriter

camera = CameraRecord(
    camera_type=0x06,
    latitude=557558,
    longitude=376173,
    direction=90,
    direction_type=1,
    speed=60,
)
data = NeolineDBWriter(date="270926").build([camera])
```

## Проверка

Тесты используют только стандартную библиотеку Python:

```bash
python3 -m unittest discover -s tests
```
