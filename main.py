import time
import schedule
import logging
import threading
import json
import os

import config
from utils import setup_logging, check_and_process_folders, start_telegram_bot, send_daily_report, get_auto_scan_status, load_json_file
from logging_system import advanced_logger

logger = logging.getLogger(__name__)


def main():
    setup_logging()
    
    logger.info("=" * 60)
    logger.info("Запуск приложения обработки PDF с Яндекс.Диска")
    logger.info("=" * 60)
    logger.info("📊 Продвинутая система логирования активирована")
    logger.info(f"📂 Логи сохраняются в: {config.LOGS_DIR}/")
    logger.info(f"📈 Статистика сохраняется в: {config.STATS_DIR}/")
    
    if not config.YANDEX_TOKEN_1:
        logger.error("КРИТИЧЕСКАЯ ОШИБКА: YANDEX_TOKEN_1 не задан!")
        logger.error("Установите переменную окружения YANDEX_TOKEN_1")
        return
    
    if not config.YANDEX_TOKEN_2:
        logger.error("КРИТИЧЕСКАЯ ОШИБКА: YANDEX_TOKEN_2 не задан!")
        logger.error("Установите переменную окружения YANDEX_TOKEN_2")
        return
    
    logger.info(f"Интервал проверки: {config.CHECK_INTERVAL_MINUTES} минут")
    logger.info(f"Исходная папка: {config.SOURCE_FOLDER_PATH}")
    
    if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
        logger.info("Telegram уведомления: включены")
    else:
        logger.warning("Telegram уведомления: отключены (токены не заданы)")
    
    # Запускаем Telegram бота в отдельном потоке
    bot_thread = None
    if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
        logger.info("Запуск Telegram бота...")
        bot_thread = threading.Thread(target=start_telegram_bot, daemon=True)
        bot_thread.start()
        time.sleep(2)  # Даём боту время на инициализацию
    
    logger.info("Выполняем первую проверку...")
    check_and_process_folders()
    
    # Функция для проверки статуса сканирования перед выполнением
    def check_with_auto_scan_status():
        if get_auto_scan_status():
            check_and_process_folders()
        else:
            logger.info("⏸️ Автоматическое сканирование отключено, пропускаем проверку")
    
    schedule.every(config.CHECK_INTERVAL_MINUTES).minutes.do(check_with_auto_scan_status)
    
    # Периодический дневной отчёт (каждый день в 20:00)
    schedule.every().day.at("20:00").do(send_daily_report)
    logger.info("Расписание: дневной отчёт каждый день в 20:00")
    
    logger.info("Планировщик запущен. Ожидание следующей проверки...")
    
    try:
        while True:
            schedule.run_pending()
            time.sleep(30)
    except KeyboardInterrupt:
        logger.info("\nПолучен сигнал остановки. Завершение работы...")
        advanced_logger._create_alert("⏹️ Приложение остановлено", severity="info")
    except Exception as e:
        logger.error(f"Критическая ошибка в главном цикле: {e}", exc_info=True)
        advanced_logger.log_error("critical_error", str(e), severity="critical")
    finally:
        logger.info("Приложение остановлено")
        
        # Экспортируем статистику за день
        stats = advanced_logger.get_statistics()
        logger.info(f"📊 Сегодняшняя статистика: {stats['total_scans']} сканирований, {stats['successful_folders']} успешных папок")


if __name__ == "__main__":
    main()
