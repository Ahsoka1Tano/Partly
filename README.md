<p align="center"><img src="docs/brand/partly-logo.svg" alt="Partly" width="220"></p>

# Partly

Учебная BNPL-платформа команды «6 Колец» для зимнего хакатона УрФУ, кейс №2 Сбера. Partly объединяет демонстрационный маркетплейс, виртуальный кошелёк и оплату частями. Все расчёты и операции проводятся в виртуальной среде.

## Запуск

Понадобятся Python 3.11+, Node.js 22.12+ и pnpm 11. Команды для PowerShell из корня проекта:

```powershell
python -m venv .venv
Copy-Item .env.example .env
./.venv/Scripts/python -m pip install -r requirements.txt
./.venv/Scripts/python -m uvicorn partly.main:app
```

Во втором терминале:

```powershell
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend dev
```

Интерфейс доступен на [localhost:5173](http://127.0.0.1:5173), документация API — на [localhost:8000/docs](http://127.0.0.1:8000/docs). На Linux и macOS замените `Copy-Item` на `cp`, а `./.venv/Scripts/python` на `./.venv/bin/python`. SQLite и каталог создаются при первом запуске. Для демонстрации откройте профиль и выберите «Войти в демо».

## Демонстрация

1. Войдите в демо, выберите Sonic Studio и нажмите «Купить».
2. Рассчитайте оплату частями, проверьте объяснение и подтвердите покупку. В «Рассрочках» сразу виден оплаченный первый взнос и три следующих.
3. Задайте `PARTLY_ADMIN_PASSWORD` длиной от 12 символов в `.env` и перезапустите API. В отдельном профиле браузера войдите как `admin@partly.test`, затем откройте «Панель управления» в настройках.
4. Выберите демонстрационный профиль, обнулите его баланс и переведите часы на следующую неделю. Обновите клиентскую вкладку. Появятся просрочка и напоминание, лимит станет нулевым.
5. Пополните кошелёк и оплатите просроченный взнос. В аналитике отображается новый лимит. При достаточном балансе переход недели автоматически списывает платежи в срок.

## Интеграции

- **GigaChat.** Укажите `GIGACHAT_CREDENTIALS` (Authorization key из личного кабинета) и `GIGACHAT_SCOPE`. Для корневого сертификата Минцифры укажите путь в `GIGACHAT_CA_BUNDLE_FILE`. Модель получает готовое предложение с фактами и только перефразирует его; ответ с изменёнными числами, несколькими предложениями или терминами отклоняется, и виден «Шаблонный режим». Подробнее — в [архитектуре](docs/ARCHITECTURE.md).
- **Telegram.** Впишите `TELEGRAM_BOT_TOKEN` и `TELEGRAM_BOT_USERNAME` без `@`, перезапустите API и запустите в отдельном терминале `./.venv/Scripts/python -m partly.telegram`. В настройках профиля нажмите «Подключить Telegram», откройте бота и нажмите Start. Ссылка действует десять минут. Доставка в Telegram выполняется один раз на уведомление. При ошибке копия остаётся доступной в Partly.
- Используйте отдельную учебную базу для демонстрации. Отключите гостевые профили через `PARTLY_DEMO_ENABLED=false`, если они не нужны. При доступе через HTTPS задайте `PARTLY_COOKIE_SECURE=true`.

## Развёртывание

Рабочая версия: https://partly.mooo.com. На сервере код лежит в `/opt/partly`, секреты — в `/opt/partly/.env`, API работает службой `partly.service`, бот — `partly-telegram.service`. Для обновления соберите frontend локально (`pnpm --dir frontend build`), загрузите `frontend/dist` в `/opt/partly/frontend/dist`, затем на сервере выполните `git pull` в `/opt/partly` и `systemctl restart partly`.

## Проверки

```powershell
./.venv/Scripts/python -m pytest -q
pnpm --dir frontend build
```

В [финансовой спецификации](docs/FINANCE.md) описаны правила модели и денежные инварианты. [Архитектура](docs/ARCHITECTURE.md), [требования и трассировка](docs/REQUIREMENTS.md), [команда](docs/TEAM.md) и [план эксплуатации и тестирования с пользователями](docs/OPERATIONS.md) лежат в `docs/`. [Прогресс и бэклог](docs/PROGRESS.md) содержат статус проверок и дальнейшие задачи.
