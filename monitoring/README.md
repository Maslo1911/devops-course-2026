# ПР №14. Мониторинг учебной ВМ

Node Exporter отдаёт метрики Linux, cAdvisor — метрики контейнеров. Prometheus собирает оба набора и собственные метрики каждые 15 секунд. Grafana выводит пять графиков с единицами измерения. Все четыре службы слушают на `127.0.0.1` внутри выделенной учебной ВМ.

## Развёртывание

1. Скопируйте этот каталог на ВМ ПР №11 как `~/monitoring`. Проверьте свободное место, память и наличие Docker Compose V2. Убедитесь, что порты `3000`, `9090`, `9100` и `18080` свободны.
2. На ВМ задайте уникальный пароль администратора Grafana до первого запуска. Сохраните локальный `.env` с правами `0600`.

   ```bash
   cd ~/monitoring
   umask 077
   test -e .env || printf 'GRAFANA_ADMIN_PASSWORD=%s\n' "$(openssl rand -hex 24)" > .env
   sudo docker compose config -q
   sudo docker compose pull
   sudo docker compose run --rm --no-deps --entrypoint /bin/promtool \
     prometheus check config /etc/prometheus/prometheus.yml
   sudo docker compose up -d
   sudo docker compose ps
   sudo ss -tlnp | grep -E ':(3000|9090|9100|18080)\b'
   ```

3. С управляющего узла откройте туннель. Значения IP и пути к ключу соответствуют рабочему клону проекта.

   ```bash
   ssh -i ~/.ssh/devops_lab -N -o ExitOnForwardFailure=yes \
     -L 127.0.0.1:19090:127.0.0.1:9090 \
     -L 127.0.0.1:13000:127.0.0.1:3000 devops@192.168.153.20
   ```

4. В Prometheus откройте [Targets](http://127.0.0.1:19090/targets), в Grafana выполните вход локальным паролем администратора и импортируйте `dashboard.json` через **Dashboards → New → Import**. В лабораторном комплекте `capture.py experiments` выполняет такой импорт через локальный API Grafana и сохраняет результат из базы Grafana.

## Эксперименты и восстановление

Сначала внесите в отчёт значения `up=1` для заданий `prometheus`, `node` и `cadvisor`, затем наблюдайте обычный режим не менее 60 секунд. Чтобы провести нагрузочный тест и записать текущие значения, на ВМ выполните `python3 capture.py experiments`. Скрипт запускает один процесс внутри `demo` на 120 секунд, снимает `docker stats`, ждёт завершения и собирает ту же выборку после нагрузки. Процесс записывает 64 МиБ в память. Лимиты контейнера составляют 0,5 логического ядра и 128 МиБ.

После теста скрипт останавливает только Node Exporter, сохраняет состояние DOWN и ошибку Targets, затем восстанавливает экспортёр и подтверждает возврат UP. Промежутки времени для графиков записываются в `evidence/phases.json` и `evidence/incident-window.json`. В Grafana можно выбрать абсолютный интервал, чтобы увидеть исходные значения, нагрузку и восстановление.

После сохранения скриншотов выполните `python3 capture.py persistence`. Скрипт пересоздаёт только контейнеры проекта мониторинга. Дашборд, авторизация прежним паролем и исторические ответы `up` повторно проверяются. Запишите итог в отчёт по `evidence/volume-persistence.json`. Том `devops-monitoring_prometheus-data` хранит ряды, а `devops-monitoring_grafana-data` — базу Grafana с пользователем и дашбордом.

В конце работы выполните `sudo docker compose down` и закройте туннель. Тома сохранены для защиты. В учебной ветке Git нужны `compose.yml`, `prometheus.yml`, `datasources.yml`, `dashboard.json` и этот файл. Пароль, база Grafana и история метрик хранятся на ВМ.

## Что показать на защите

1. `docker compose ps`, четыре loopback-сокета и три состояния UP на странице Targets.
2. Дашборд «DevOps VM — Маслов» с панелями VM CPU, VM RAM, Container CPU, Container RAM и Targets up. Для теста найдите `monitoring-demo` в легенде.
3. Разницу между CPU ВМ, усреднённым по ядрам, и CPU контейнера, выраженным в процентах от одного ядра. Объясните, почему минутное окно `rate` сглаживает смену фаз.
4. Ошибку опроса Node Exporter и график перехода `1 → 0 → 1`. При отказе экспортёра новые измерения ОС отсутствуют, ранее записанные точки доступны.

Привилегированный cAdvisor получает доступ к метрикам выделенной ВМ через Docker и cgroups. Пометка `:ro` у bind-монта сокета ограничивает операции с файлом сокета, Docker API при этом умеет изменять состояние хоста. [Prometheus storage](https://prometheus.io/docs/prometheus/latest/storage/), [Grafana HTTP API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/).
