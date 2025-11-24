"""
Продвинутая система логирования с ротацией, JSON экспортом и алертами
"""
import os
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
import threading

import config


class AdvancedLogger:
    """Система продвинутого логирования с анализом и алертами"""
    
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.stats_lock = threading.Lock()
        self.stats = {
            'total_scans': 0,
            'successful_folders': 0,
            'errors': [],
            'alerts': [],
            'performance': {}
        }
        self.daily_log_file = None
        self.stats_dir = os.path.join(config.LOGS_DIR, 'stats')
        self.alerts_file = os.path.join(config.LOGS_DIR, 'alerts.json')
        
        os.makedirs(self.stats_dir, exist_ok=True)
        self._rotate_daily_logs()
    
    def _get_daily_log_path(self) -> str:
        """Получить путь логи для текущего дня"""
        today = datetime.now().strftime('%Y-%m-%d')
        return os.path.join(config.LOGS_DIR, f'app_{today}.log')
    
    def _rotate_daily_logs(self):
        """Ротация логов по дням"""
        self.daily_log_file = self._get_daily_log_path()
        
        # Если это новый день, информируем в логе
        if not os.path.exists(self.daily_log_file):
            self.logger.info(f"📅 Новый день: {datetime.now().strftime('%Y-%m-%d')}")
    
    def log_event(self, event_type: str, data: Dict[str, Any]):
        """
        Логирование события в JSON формате
        
        Args:
            event_type: тип события (folder_processed, error, api_call, etc)
            data: словарь с данными события
        """
        self._rotate_daily_logs()
        
        # Проверяем нужна ли ротация
        current_path = self._get_daily_log_path()
        if self.daily_log_file != current_path:
            self.daily_log_file = current_path
            self.logger.info(f"📅 Ротация логов: переход на новый день")
        
        event = {
            'timestamp': datetime.now().isoformat(),
            'event_type': event_type,
            **data
        }
        
        # Текстовое логирование
        self.logger.info(f"📝 {event_type}: {json.dumps(data, ensure_ascii=False)}")
        
        # JSON логирование (добавляем в конец файла)
        json_log_file = os.path.join(self.stats_dir, f'events_{datetime.now().strftime("%Y-%m-%d")}.jsonl')
        with open(json_log_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(event, ensure_ascii=False) + '\n')
    
    def log_folder_processed(self, folder_name: str, files_count: int, duration_sec: float,
                           files_added: int = 0, files_deleted: int = 0, files_modified: int = 0,
                           archived: bool = False, error: Optional[str] = None):
        """Логирование обработки папки"""
        with self.stats_lock:
            if not error:
                self.stats['successful_folders'] += 1
        
        data = {
            'folder_name': folder_name,
            'files_count': files_count,
            'duration_sec': duration_sec,
            'files_added': files_added,
            'files_deleted': files_deleted,
            'files_modified': files_modified,
            'archived': archived,
            'error': error
        }
        
        self.log_event('folder_processed', data)
        
        # Отслеживание производительности
        if folder_name not in self.stats['performance']:
            self.stats['performance'][folder_name] = []
        
        self.stats['performance'][folder_name].append({
            'timestamp': datetime.now().isoformat(),
            'duration_sec': duration_sec,
            'files_count': files_count
        })
    
    def log_error(self, error_type: str, error_message: str, folder_name: Optional[str] = None,
                 severity: str = 'error'):
        """
        Логирование ошибки
        
        Args:
            error_type: тип ошибки (api_error, file_error, etc)
            error_message: текст ошибки
            folder_name: опционально - имя папки где ошибка
            severity: уровень серьезности (error, warning, critical)
        """
        with self.stats_lock:
            self.stats['errors'].append({
                'timestamp': datetime.now().isoformat(),
                'type': error_type,
                'message': error_message,
                'folder': folder_name,
                'severity': severity
            })
        
        data = {
            'error_type': error_type,
            'message': error_message,
            'folder_name': folder_name,
            'severity': severity
        }
        
        self.log_event('error', data)
        
        # Создаём алерт для критических ошибок
        if severity == 'critical':
            self._create_alert(f"🔴 КРИТИЧЕСКОЕ: {error_type} - {error_message}")
    
    def log_api_call(self, endpoint: str, method: str, status_code: int, duration_ms: float):
        """Логирование API запроса"""
        data = {
            'endpoint': endpoint,
            'method': method,
            'status_code': status_code,
            'duration_ms': duration_ms
        }
        
        if status_code >= 400:
            self.log_event('api_error', data)
        else:
            self.log_event('api_call', data)
    
    def log_scan_started(self, folders_count: int, mode: str = 'OAUTH'):
        """Логирование начала сканирования"""
        with self.stats_lock:
            self.stats['total_scans'] += 1
        
        data = {
            'folders_count': folders_count,
            'mode': mode,
            'scan_number': self.stats['total_scans']
        }
        
        self.log_event('scan_started', data)
    
    def log_scan_completed(self, processed_count: int, error_count: int, duration_sec: float,
                         folders_with_changes: int = 0):
        """Логирование завершения сканирования"""
        data = {
            'processed_count': processed_count,
            'error_count': error_count,
            'duration_sec': duration_sec,
            'folders_with_changes': folders_with_changes,
            'success_rate': round(100 * (processed_count - error_count) / processed_count, 1) if processed_count > 0 else 0
        }
        
        self.log_event('scan_completed', data)
        
        # Проверяем на алерты
        if error_count > processed_count * 0.1:  # Более 10% ошибок
            self._create_alert(f"⚠️ Высокий процент ошибок: {error_count}/{processed_count}")
    
    def log_telegram_sent(self, message_type: str, success: bool, error: Optional[str] = None):
        """Логирование отправки Telegram уведомления"""
        data = {
            'message_type': message_type,
            'success': success,
            'error': error
        }
        
        self.log_event('telegram_notification', data)
    
    def _create_alert(self, message: str, severity: str = 'warning'):
        """Создание алерта"""
        alert = {
            'timestamp': datetime.now().isoformat(),
            'message': message,
            'severity': severity
        }
        
        with self.stats_lock:
            self.stats['alerts'].append(alert)
        
        # Сохраняем алерт в файл
        alerts = []
        if os.path.exists(self.alerts_file):
            with open(self.alerts_file, 'r', encoding='utf-8') as f:
                alerts = json.load(f)
        
        alerts.append(alert)
        
        # Храним только последние 100 алертов
        alerts = alerts[-100:]
        
        with open(self.alerts_file, 'w', encoding='utf-8') as f:
            json.dump(alerts, f, ensure_ascii=False, indent=2)
        
        self.logger.warning(f"🚨 АЛЕРТ: {message}")
    
    def get_statistics(self) -> Dict[str, Any]:
        """Получить текущую статистику"""
        with self.stats_lock:
            return {
                'total_scans': self.stats['total_scans'],
                'successful_folders': self.stats['successful_folders'],
                'error_count': len(self.stats['errors']),
                'alert_count': len(self.stats['alerts']),
                'recent_errors': self.stats['errors'][-10:],  # Последние 10 ошибок
                'recent_alerts': self.stats['alerts'][-10:],  # Последние 10 алертов
                'performance_summary': {
                    folder: {
                        'total_runs': len(runs),
                        'avg_duration_sec': round(sum(r['duration_sec'] for r in runs) / len(runs), 2),
                        'total_files': sum(r['files_count'] for r in runs)
                    }
                    for folder, runs in list(self.stats['performance'].items())[-20:]
                }
            }
    
    def export_daily_stats(self, date: Optional[str] = None) -> Dict[str, Any]:
        """
        Экспортировать статистику за день в JSON
        
        Args:
            date: дата в формате YYYY-MM-DD, если None - текущий день
        """
        if date is None:
            date = datetime.now().strftime('%Y-%m-%d')
        
        json_log_file = os.path.join(self.stats_dir, f'events_{date}.jsonl')
        
        if not os.path.exists(json_log_file):
            return {'date': date, 'events': []}
        
        events = []
        with open(json_log_file, 'r', encoding='utf-8') as f:
            for line in f:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        
        # Анализируем события
        stats = {
            'date': date,
            'total_events': len(events),
            'scans': sum(1 for e in events if e['event_type'] == 'scan_started'),
            'processed_folders': sum(1 for e in events if e['event_type'] == 'folder_processed' and not e.get('error')),
            'errors': sum(1 for e in events if e['event_type'] == 'error'),
            'total_files_processed': sum(e.get('files_count', 0) for e in events if e['event_type'] == 'folder_processed'),
            'events': events
        }
        
        return stats
    
    def get_alerts(self, hours: int = 24) -> List[Dict[str, Any]]:
        """Получить алерты за последние N часов"""
        if not os.path.exists(self.alerts_file):
            return []
        
        with open(self.alerts_file, 'r', encoding='utf-8') as f:
            alerts = json.load(f)
        
        cutoff_time = datetime.now() - timedelta(hours=hours)
        
        recent_alerts = []
        for alert in alerts:
            try:
                alert_time = datetime.fromisoformat(alert['timestamp'])
                if alert_time > cutoff_time:
                    recent_alerts.append(alert)
            except (ValueError, KeyError):
                continue
        
        return recent_alerts
    
    def get_performance_report(self, hours: int = 24) -> Dict[str, Any]:
        """Получить отчет производительности за N часов"""
        cutoff_time = datetime.now() - timedelta(hours=hours)
        
        performance_data = {
            'period_hours': hours,
            'slowest_folders': [],
            'fastest_folders': [],
            'average_duration': 0
        }
        
        durations = []
        
        with self.stats_lock:
            for folder, runs in self.stats['performance'].items():
                recent_runs = [
                    r for r in runs
                    if datetime.fromisoformat(r['timestamp']) > cutoff_time
                ]
                
                if recent_runs:
                    avg_duration = sum(r['duration_sec'] for r in recent_runs) / len(recent_runs)
                    durations.append((folder, avg_duration))
            
            if durations:
                durations.sort(key=lambda x: x[1])
                performance_data['fastest_folders'] = [(f, d) for f, d in durations[:5]]
                performance_data['slowest_folders'] = [(f, d) for f, d in durations[-5:]]
                performance_data['average_duration'] = round(sum(d for _, d in durations) / len(durations), 2)
        
        return performance_data


# Глобальный экземпляр логгера
advanced_logger = AdvancedLogger()
