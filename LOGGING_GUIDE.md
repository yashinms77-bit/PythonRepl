# 📊 Продвинутая система логирования - Руководство

## Быстрый старт

### Где находятся логи?

```
logs/
├── app.log                          # Текущий лог (все события)
├── app_2025-11-24.log              # Логи по дням (ротация)
├── stats/
│   └── events_2025-11-24.jsonl      # JSON события для анализа
└── alerts.json                      # Критические алерты
```

### Основные команды для анализа

```bash
# Просмотр всех ошибок за день
grep ERROR logs/app_2025-11-24.log

# Просмотр истории конкретной папки
grep "АМУРСКАЯ" logs/events_2025-11-24.jsonl

# Экспорт JSON для Excel анализа
cat logs/stats/events_2025-11-24.jsonl | jq '.' > daily_report.json
```

## Программный доступ

### Получить статистику

```python
from logging_system import advanced_logger

# Текущая статистика
stats = advanced_logger.get_statistics()
print(f"Всего сканирований: {stats['total_scans']}")
print(f"Успешных папок: {stats['successful_folders']}")
print(f"Ошибок за день: {stats['error_count']}")

# Последние 10 ошибок
for error in stats['recent_errors']:
    print(f"{error['timestamp']} - {error['type']}: {error['message']}")
```

### Получить алерты

```python
# Алерты за последние 24 часа
alerts = advanced_logger.get_alerts(hours=24)
for alert in alerts:
    print(f"[{alert['severity']}] {alert['message']}")

# Все критические алерты за неделю
critical_alerts = advanced_logger.get_alerts(hours=168)
critical_only = [a for a in critical_alerts if a['severity'] == 'critical']
```

### Отчет производительности

```python
# Какие папки медленные?
perf = advanced_logger.get_performance_report(hours=24)

print("🐢 Самые медленные папки:")
for folder, duration in perf['slowest_folders']:
    print(f"  - {folder}: {duration:.1f} сек")

print("⚡ Самые быстрые папки:")
for folder, duration in perf['fastest_folders']:
    print(f"  - {folder}: {duration:.1f} сек")

print(f"📊 Средняя скорость: {perf['average_duration']} сек")
```

### Экспорт статистики за день

```python
# Получить все события за день
daily_stats = advanced_logger.export_daily_stats('2025-11-24')

print(f"Дата: {daily_stats['date']}")
print(f"Всего событий: {daily_stats['total_events']}")
print(f"Сканирований: {daily_stats['scans']}")
print(f"Обработано папок: {daily_stats['processed_folders']}")
print(f"Ошибок: {daily_stats['errors']}")
print(f"Файлов обработано: {daily_stats['total_files_processed']}")

# Сохранить в JSON
import json
with open('daily_report.json', 'w') as f:
    json.dump(daily_stats, f, indent=2, ensure_ascii=False)
```

## Типы событий в логах

### `scan_started`
Начало сканирования папок
```json
{
  "event_type": "scan_started",
  "folders_count": 34,
  "mode": "OAUTH",
  "scan_number": 1
}
```

### `scan_completed`
Завершение сканирования
```json
{
  "event_type": "scan_completed",
  "processed_count": 34,
  "error_count": 0,
  "duration_sec": 4.45,
  "folders_with_changes": 2,
  "success_rate": 100.0
}
```

### `folder_processed`
Папка успешно обработана
```json
{
  "event_type": "folder_processed",
  "folder_name": "АМУРСКАЯ",
  "files_count": 12,
  "duration_sec": 1.5,
  "files_added": 2,
  "files_deleted": 0,
  "files_modified": 1,
  "archived": true
}
```

### `error`
Ошибка при обработке
```json
{
  "event_type": "error",
  "error_type": "download_failed",
  "message": "Could not download files from folder АМУРСКАЯ",
  "folder_name": "АМУРСКАЯ",
  "severity": "warning"
}
```

### `telegram_notification`
Отправка уведомления в Telegram
```json
{
  "event_type": "telegram_notification",
  "message_type": "update",
  "success": true,
  "error": null
}
```

## Примеры использования

### Пример 1: Найти медленные папки

```python
from logging_system import advanced_logger

perf = advanced_logger.get_performance_report(hours=24)
slow_folders = [f for f, d in perf['slowest_folders'] if d > 2.0]

print(f"⚠️ Папки медленнее 2 сек: {len(slow_folders)}")
for folder, duration in perf['slowest_folders']:
    if duration > 2.0:
        print(f"  {folder}: {duration:.1f} сек - нужна оптимизация!")
```

### Пример 2: Отслеживание ошибок

```python
from logging_system import advanced_logger
from datetime import datetime, timedelta

# Ошибки за последний час
stats = advanced_logger.get_statistics()
recent = [e for e in stats['recent_errors'][-50:]]

error_types = {}
for error in recent:
    error_type = error['type']
    error_types[error_type] = error_types.get(error_type, 0) + 1

print("📋 Типы ошибок за последний час:")
for error_type, count in sorted(error_types.items(), key=lambda x: x[1], reverse=True):
    print(f"  {error_type}: {count} раз")
```

### Пример 3: Дневной отчет

```python
from logging_system import advanced_logger
import json

# Экспортировать все данные за день
stats = advanced_logger.export_daily_stats()

# Создать HTML отчет
html = f"""
<h1>Отчет {stats['date']}</h1>
<p>Всего событий: {stats['total_events']}</p>
<p>Сканирований: {stats['scans']}</p>
<p>Обработано папок: {stats['processed_folders']}</p>
<p>Ошибок: {stats['errors']}</p>
<p>Файлов обработано: {stats['total_files_processed']}</p>
"""

with open('report.html', 'w') as f:
    f.write(html)
```

## Полезные советы

### 💡 Советы для анализа

1. **Используйте `jq` для фильтрации JSON:**
   ```bash
   cat logs/stats/events_2025-11-24.jsonl | jq 'select(.event_type == "error")'
   ```

2. **Конвертируйте JSONL в CSV для Excel:**
   ```bash
   cat logs/stats/events_2025-11-24.jsonl | jq -r '[.timestamp, .event_type, .folder_name, .duration_sec] | @csv'
   ```

3. **Отслеживайте производительность папок:**
   ```python
   stats = advanced_logger.get_statistics()
   for folder, runs in stats['performance'].items():
       avg = sum(r['duration_sec'] for r in runs) / len(runs)
       print(f"{folder}: {avg:.1f} сек (последних {len(runs)} запусков)")
   ```

4. **Создавайте алерты для критических папок:**
   ```python
   perf = advanced_logger.get_performance_report()
   for folder, duration in perf['slowest_folders']:
       if duration > 5.0:
           advanced_logger._create_alert(
               f"⚠️ Папка {folder} обработана за {duration:.1f} сек!",
               severity="warning"
           )
   ```

## Ротация логов

Логи автоматически ротируются каждый день:
- Новый лог создается каждый день с именем `app_YYYY-MM-DD.log`
- JSON события сохраняются в `events_YYYY-MM-DD.jsonl`
- Старые логи сохраняются для архива

## Хранение алертов

Алерты хранятся в `logs/alerts.json` (последние 100 алертов):
```json
[
  {
    "timestamp": "2025-11-24T23:56:44",
    "message": "⚠️ Высокий процент ошибок",
    "severity": "warning"
  }
]
```
