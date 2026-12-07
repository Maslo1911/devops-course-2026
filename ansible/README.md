# Автоматизация учебной ВМ

Playbook запускается из каталога `ansible/` на управляющем узле Linux. Bootstrap использует временный доступ student к чистому клону, production — отдельный ключ пользователя devops и non-interactive sudo.

| Роль | Ответственность |
| --- | --- |
| base | Пакеты, официальный репозиторий Docker и адрес Host-only учебного клона |
| ssh | Пользователь, ключ, проверяемая конфигурация SSH и правила UFW |
| nginx | HTTP-прокси на loopback. Синтаксическая проверка перед reload |
| app | Загрузка образа по SHA, запуск контейнера и проверка его `/health` |

Базовый bootstrap выполняется командой `ansible-playbook -i inventory/bootstrap.ini site.yml --tags bootstrap --ask-pass --ask-become-pass`. В полном bootstrap уберите `--tags bootstrap` и укажите полный опубликованный SHA. Для обычного деплоя запустите `ansible-playbook site.yml -e "app_tag=$SHA"` с production inventory. Значение `app_tag` можно закрепить в group_vars/all.yml.

Проверка `ansible-playbook verify.yml -e "app_tag=$SHA"` читает состояние SSH, UFW и контейнера, сравнивает точный образ и проверяет `/health` напрямую и через Nginx. На управляющем узле внешний маршрут проверяется командой `curl -fsS http://192.168.153.20/health`.

Порт 5000 публикуется на 127.0.0.1. Клиенту доступны HTTP и SSH через Host-only. Закрытый ключ находится только в домашнем каталоге управляющего пользователя. Ключ хоста сверяется до запуска.
