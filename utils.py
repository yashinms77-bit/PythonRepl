import os
import json
import hashlib
import logging
import time
import re
import threading
import zipfile
import shutil
import asyncio
from datetime import datetime
from typing import Dict, List, Tuple, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import aiohttp
from PyPDF2 import PdfMerger
from telegram import Bot, ReplyKeyboardMarkup, KeyboardButton, Update
from telegram.ext import Updater, CommandHandler, MessageHandler, Filters
from telegram.error import TelegramError

import config

logger = logging.getLogger(__name__)


def setup_logging():
    os.makedirs(config.LOGS_DIR, exist_ok=True)
    logging.basicConfig(
        level=logging.DEBUG,  # DEBUG уровень для детальной информации о API
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(os.path.join(config.LOGS_DIR, 'app.log')),
            logging.StreamHandler()
        ]
    )


def load_json_file(filename: str) -> dict:
    if os.path.exists(filename):
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                return json.load(f)
        except json.JSONDecodeError:
            logger.warning(f"Не удалось прочитать {filename}, создаём новый файл")
            return {}
    return {}


def save_json_file(filename: str, data: dict):
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def make_api_request(url: str, headers: dict, method: str = 'GET', 
                     params: dict = None, data: dict = None, 
                     max_retries: int = config.MAX_RETRIES) -> Optional[requests.Response]:
    """Синхронная версия для обратной совместимости"""
    for attempt in range(max_retries):
        try:
            if method == 'GET':
                response = requests.get(url, headers=headers, params=params, timeout=30)
            elif method == 'POST':
                response = requests.post(url, headers=headers, params=params, json=data, timeout=30)
            elif method == 'PUT':
                response = requests.put(url, headers=headers, params=params, data=data, timeout=30)
            else:
                raise ValueError(f"Неподдерживаемый метод: {method}")
            
            # Логируем статус ответа
            logger.debug(f"API ответ (статус {response.status_code}): {response.text[:500]}")
            
            # Проверяем статус, но не вызываем исключение сразу
            if response.status_code >= 400:
                logger.warning(f"API ошибка (статус {response.status_code}): {response.text[:200]}")
                if attempt < max_retries - 1:
                    time.sleep(config.RETRY_DELAY)
                    continue
                else:
                    return None
            
            return response
        except requests.exceptions.RequestException as e:
            logger.warning(f"Попытка {attempt + 1}/{max_retries} не удалась: {e}")
            if attempt < max_retries - 1:
                time.sleep(config.RETRY_DELAY)
            else:
                logger.error(f"Все попытки запроса исчерпаны: {e}")
                return None


async def make_api_request_async(url: str, headers: dict, method: str = 'GET', 
                                 params: dict = None, data: dict = None, 
                                 max_retries: int = config.MAX_RETRIES):
    """Асинхронная версия для быстрых запросов"""
    async with aiohttp.ClientSession() as session:
        for attempt in range(max_retries):
            try:
                async with session.request(method, url, headers=headers, params=params, 
                                          json=data, timeout=aiohttp.ClientTimeout(total=30)) as response:
                    response.raise_for_status()
                    return response
            except aiohttp.ClientError as e:
                logger.warning(f"Попытка {attempt + 1}/{max_retries} не удалась: {e}")
                if attempt < max_retries - 1:
                    await asyncio.sleep(config.RETRY_DELAY)
                else:
                    logger.error(f"Все попытки запроса исчерпаны: {e}")
                    return None


async def get_folder_contents_async(token: str, folder_path: str) -> Optional[List[dict]]:
    """Асинхронная версия получения содержимого папки"""
    headers = {'Authorization': f'OAuth {token}'}
    url = f"{config.YANDEX_API_BASE}/resources"
    params = {'path': folder_path, 'limit': 1000}
    
    async with aiohttp.ClientSession() as session:
        for attempt in range(config.MAX_RETRIES):
            try:
                async with session.get(url, headers=headers, params=params, 
                                      timeout=aiohttp.ClientTimeout(total=30)) as response:
                    response.raise_for_status()
                    data = await response.json()
                    return data.get('_embedded', {}).get('items', [])
            except aiohttp.ClientError as e:
                logger.warning(f"Попытка {attempt + 1}/{config.MAX_RETRIES} не удалась: {e}")
                if attempt < config.MAX_RETRIES - 1:
                    await asyncio.sleep(config.RETRY_DELAY)
                else:
                    logger.error(f"Ошибка получения содержимого папки: {e}")
                    return None
            except json.JSONDecodeError as e:
                logger.error(f"Ошибка разбора ответа API: {e}")
                return None


def get_folder_contents(token: str, folder_path: str) -> Optional[List[dict]]:
    """Синхронная обёртка над асинхронной функцией"""
    try:
        return asyncio.run(get_folder_contents_async(token, folder_path))
    except RuntimeError:
        # Если уже есть loop, используем синхронную версию
        headers = {'Authorization': f'OAuth {token}'}
        url = f"{config.YANDEX_API_BASE}/resources"
        params = {'path': folder_path, 'limit': 1000}
        
        response = make_api_request(url, headers, params=params)
        if response is None:
            return None
        
        try:
            data = response.json()
            return data.get('_embedded', {}).get('items', [])
        except (json.JSONDecodeError, KeyError) as e:
            logger.error(f"Ошибка разбора ответа API: {e}")
            return None


def list_all_project_folders(token: str, root_path: str) -> List[dict]:
    folders = []
    items = get_folder_contents(token, root_path)
    
    if items is None:
        return []
    
    for item in items:
        if item.get('type') == 'dir':
            folders.append({
                'name': item.get('name'),
                'path': item.get('path')
            })
    
    return folders


def get_public_folder_id_from_url(url: str) -> Optional[str]:
    """Извлечение ID публичной папки из ссылки Яндекс.Диска"""
    match = re.search(r'd/([^/?]+)', url)
    if match:
        return match.group(1)
    return None


def get_public_folder_contents(public_url: str, folder_path: str = '') -> Optional[List[dict]]:
    """Получение содержимого публичной папки (без OAuth)"""
    try:
        folder_id = get_public_folder_id_from_url(public_url)
        if not folder_id:
            logger.error(f"Не удалось извлечь ID из ссылки: {public_url}")
            return None
        
        logger.info(f"Получение содержимого публичной папки. ID: {folder_id}, путь: {folder_path}")
        
        url = f"https://cloud-api.yandex.net/v1/disk/public/resources"
        params = {
            'public_key': folder_id,
            'path': folder_path,
            'limit': 1000
        }
        
        response = make_api_request(url, {}, params=params)
        if response is None:
            logger.error(f"Нет ответа от API при запросе содержимого папки")
            return None
        
        logger.debug(f"API ответ статус: {response.status_code}")
        logger.debug(f"API ответ текст: {response.text[:500]}")
        
        if response.status_code != 200:
            logger.warning(f"Ошибка доступа к публичной папке (статус {response.status_code}): {response.text[:200]}")
            return None
        
        # Проверяем что ответ не пустой
        if not response.text:
            logger.error(f"Пустой ответ от API для пути: {folder_path}")
            return None
        
        try:
            data = response.json()
            items = data.get('_embedded', {}).get('items', [])
            logger.info(f"Получено {len(items)} элементов из папки: {folder_path}")
            return items
        except Exception as json_err:
            logger.error(f"Ошибка при парсинге JSON ответа API: {json_err}")
            logger.error(f"Текст ответа: {response.text[:500]}")
            return None
    except Exception as e:
        logger.error(f"Ошибка при получении содержимого публичной папки: {e}", exc_info=True)
        return None


def list_public_project_folders(public_url: str) -> List[dict]:
    """Получение списка папок из публичной папки"""
    if not public_url:
        logger.error("PUBLIC_FOLDER_URL не установлена. Установите переменную окружения PUBLIC_FOLDER_URL с ссылкой на публичную папку")
        return []
    
    folders = []
    items = get_public_folder_contents(public_url, '/')
    
    if items is None:
        return []
    
    for item in items:
        if item.get('type') == 'dir':
            folders.append({
                'name': item.get('name'),
                'path': item.get('path')
            })
    
    return folders


def get_public_pdf_files_in_folder(public_url: str, folder_path: str) -> List[dict]:
    """Получение списка PDF файлов из публичной папки"""
    items = get_public_folder_contents(public_url, folder_path)
    
    if items is None:
        return []
    
    pdf_files = []
    for item in items:
        if item.get('type') == 'file' and item.get('name', '').lower().endswith('.pdf'):
            pdf_files.append({
                'name': item.get('name'),
                'path': item.get('path'),
                'size': item.get('size', 0),
                'modified': item.get('modified', ''),
                'md5': item.get('md5', '')
            })
    
    return pdf_files


def download_public_file(public_url: str, file_path: str, local_path: str) -> bool:
    """Скачивание файла из публичной папки (без OAuth)"""
    try:
        folder_id = get_public_folder_id_from_url(public_url)
        if not folder_id:
            logger.error(f"Не удалось извлечь ID из ссылки: {public_url}")
            return False
        
        url = "https://cloud-api.yandex.net/v1/disk/public/resources/download"
        params = {
            'public_key': folder_id,
            'path': file_path
        }
        
        response = make_api_request(url, {}, params=params)
        if response is None or response.status_code != 200:
            logger.error(f"Не удалось получить ссылку скачивания для {file_path}")
            return False
        
        download_url = response.json().get('href')
        if not download_url:
            logger.error(f"Не получена ссылка скачивания для {file_path}")
            return False
        
        file_response = requests.get(download_url, timeout=60)
        file_response.raise_for_status()
        
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, 'wb') as f:
            f.write(file_response.content)
        
        logger.info(f"Файл скачан из публичной папки: {file_path}")
        return True
    except Exception as e:
        logger.error(f"Ошибка при скачивании файла {file_path} из публичной папки: {e}")
        return False


def get_pdf_files_in_folder(token: str, folder_path: str) -> List[dict]:
    items = get_folder_contents(token, folder_path)
    
    if items is None:
        return []
    
    pdf_files = []
    for item in items:
        if item.get('type') == 'file' and item.get('name', '').lower().endswith('.pdf'):
            pdf_files.append({
                'name': item.get('name'),
                'path': item.get('path'),
                'size': item.get('size', 0),
                'modified': item.get('modified', ''),
                'md5': item.get('md5', '')
            })
    
    return pdf_files


def calculate_folder_hash(pdf_files: List[dict]) -> str:
    hash_data = []
    for file in sorted(pdf_files, key=lambda x: x['name']):
        hash_data.append(f"{file['name']}|{file['size']}|{file['modified']}")
    
    hash_string = '||'.join(hash_data)
    return hashlib.md5(hash_string.encode('utf-8')).hexdigest()


def detect_changes(old_files: List[dict], new_files: List[dict]) -> Dict[str, List[str]]:
    old_names = {f['name']: f for f in old_files}
    new_names = {f['name']: f for f in new_files}
    
    added = [name for name in new_names if name not in old_names]
    deleted = [name for name in old_names if name not in new_names]
    
    modified = []
    for name in new_names:
        if name in old_names:
            if (new_names[name]['size'] != old_names[name]['size'] or 
                new_names[name]['modified'] != old_names[name]['modified']):
                modified.append(name)
    
    return {
        'added': added,
        'deleted': deleted,
        'modified': modified
    }


def extract_sheet_number(filename: str) -> int:
    match = re.search(r'(\d+)', filename)
    if match:
        return int(match.group(1))
    return 999999


def download_file(token: str, file_path: str, local_path: str) -> bool:
    headers = {'Authorization': f'OAuth {token}'}
    url = f"{config.YANDEX_API_BASE}/resources/download"
    params = {'path': file_path}
    
    response = make_api_request(url, headers, params=params)
    if response is None:
        return False
    
    try:
        download_url = response.json().get('href')
        if not download_url:
            logger.error(f"Не получен URL для скачивания файла: {file_path}")
            return False
        
        file_response = requests.get(download_url, timeout=60)
        file_response.raise_for_status()
        
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, 'wb') as f:
            f.write(file_response.content)
        
        logger.info(f"Файл скачан: {file_path}")
        return True
    except Exception as e:
        logger.error(f"Ошибка при скачивании файла {file_path}: {e}")
        return False


def merge_pdfs(pdf_paths: List[str], output_path: str) -> bool:
    try:
        merger = PdfMerger()
        
        for pdf_path in pdf_paths:
            try:
                merger.append(pdf_path)
            except Exception as e:
                logger.warning(f"Не удалось добавить PDF {pdf_path}: {e}")
        
        merger.write(output_path)
        merger.close()
        
        logger.info(f"PDF файлы объединены в: {output_path}")
        return True
    except Exception as e:
        logger.error(f"Ошибка при объединении PDF: {e}")
        return False


def create_yandex_directory(token: str, dir_path: str) -> bool:
    headers = {'Authorization': f'OAuth {token}'}
    url = f"{config.YANDEX_API_BASE}/resources"
    params = {'path': dir_path}
    
    response = make_api_request(url, headers, params=params, method='PUT')
    if response is None:
        return False
    
    logger.info(f"Создана директория на Яндекс.Диске: {dir_path}")
    return True


def ensure_yandex_directory_exists(token: str, dir_path: str) -> bool:
    if not dir_path or dir_path == '/':
        return True
    
    headers = {'Authorization': f'OAuth {token}'}
    url = f"{config.YANDEX_API_BASE}/resources"
    params = {'path': dir_path}
    
    response = make_api_request(url, headers, params=params)
    
    if response and response.status_code == 200:
        return True
    
    parent_dir = os.path.dirname(dir_path)
    if parent_dir and parent_dir != dir_path:
        ensure_yandex_directory_exists(token, parent_dir)
    
    return create_yandex_directory(token, dir_path)


def upload_file_to_yandex(token: str, local_path: str, remote_path: str) -> bool:
    remote_dir = os.path.dirname(remote_path)
    if remote_dir and remote_dir != '/':
        if not ensure_yandex_directory_exists(token, remote_dir):
            logger.warning(f"Не удалось создать директорию {remote_dir}, но продолжаем попытку загрузки")
    
    headers = {'Authorization': f'OAuth {token}'}
    url = f"{config.YANDEX_API_BASE}/resources/upload"
    params = {'path': remote_path, 'overwrite': 'true'}
    
    response = make_api_request(url, headers, params=params)
    if response is None:
        return False
    
    try:
        upload_url = response.json().get('href')
        if not upload_url:
            logger.error(f"Не получен URL для загрузки файла: {remote_path}")
            return False
        
        with open(local_path, 'rb') as f:
            upload_response = requests.put(upload_url, data=f, timeout=120)
            upload_response.raise_for_status()
        
        logger.info(f"Файл загружен на Яндекс.Диск: {remote_path}")
        return True
    except Exception as e:
        logger.error(f"Ошибка при загрузке файла {remote_path}: {e}")
        return False


def get_public_file_link(token: str, file_path: str) -> Optional[str]:
    """Получить публичную ссылку на файл из Яндекс.Диска"""
    headers = {'Authorization': f'OAuth {token}'}
    url = f"{config.YANDEX_API_BASE}/resources"
    params = {'path': file_path}
    
    response = make_api_request(url, headers, params=params)
    if response is None:
        return None
    
    try:
        data = response.json()
        public_url = data.get('public_url')
        if public_url:
            logger.info(f"Получена публичная ссылка: {public_url}")
            return public_url
        
        # Если файл ещё не опубликован, опубликуем его
        url_publish = f"{config.YANDEX_API_BASE}/resources/publish"
        params_publish = {'path': file_path}
        response_publish = make_api_request(url_publish, headers, params=params_publish, method='PUT')
        
        if response_publish is not None:
            data_publish = response_publish.json()
            public_url = data_publish.get('public_url')
            if public_url:
                logger.info(f"Файл опубликован, ссылка: {public_url}")
                return public_url
        
        return None
    except Exception as e:
        logger.error(f"Ошибка при получении ссылки на файл {file_path}: {e}")
        return None


def extract_archives_in_folder(token: str, folder_path: str, temp_dir: str) -> List[str]:
    """Распакует ZIP/RAR архивы и вернёт пути к извлечённым PDF файлам"""
    items = get_folder_contents(token, folder_path)
    extracted_pdfs = []
    
    if items is None:
        return extracted_pdfs
    
    for item in items:
        if item.get('type') == 'file':
            filename = item.get('name', '').lower()
            if filename.endswith('.zip') or filename.endswith('.rar'):
                try:
                    # Скачиваем архив
                    archive_local_path = os.path.join(temp_dir, item['name'])
                    if not download_file(token, item['path'], archive_local_path):
                        logger.warning(f"Не удалось скачать архив: {item['name']}")
                        continue
                    
                    # Распаковываем архив
                    extract_dir = os.path.join(temp_dir, f"extracted_{int(time.time())}")
                    os.makedirs(extract_dir, exist_ok=True)
                    
                    if filename.endswith('.zip'):
                        with zipfile.ZipFile(archive_local_path, 'r') as zip_ref:
                            zip_ref.extractall(extract_dir)
                    else:
                        # Для RAR используем встроенные средства
                        import subprocess
                        try:
                            subprocess.run(['unar', archive_local_path, '-o', extract_dir], 
                                         check=True, timeout=30)
                        except:
                            logger.warning(f"Не удалось распаковать RAR архив: {item['name']}")
                            continue
                    
                    # Ищем PDF файлы в распакованных файлах
                    for root, dirs, files in os.walk(extract_dir):
                        for file in files:
                            if file.lower().endswith('.pdf'):
                                pdf_path = os.path.join(root, file)
                                extracted_pdfs.append(pdf_path)
                                logger.info(f"Извлечён PDF из архива: {file}")
                    
                    # Удаляем скачанный архив
                    try:
                        os.remove(archive_local_path)
                    except:
                        pass
                    
                except Exception as e:
                    logger.error(f"Ошибка при обработке архива {item['name']}: {e}")
    
    return extracted_pdfs


def send_telegram_message(message: str, document_path: Optional[str] = None, 
                         file_link: Optional[str] = None) -> bool:
    """Отправить сообщение в Telegram с опциональной ссылкой на файл"""
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        logger.warning("Telegram настройки не заданы, пропускаем отправку сообщения")
        return False
    
    try:
        bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
        
        # Добавляем ссылку к сообщению если есть
        if file_link:
            message = f"{message}\n\n🔗 <a href='{file_link}'>Открыть файл</a>"
        
        if document_path and os.path.exists(document_path):
            with open(document_path, 'rb') as doc:
                bot.send_document(
                    chat_id=config.TELEGRAM_CHAT_ID,
                    document=doc,
                    caption=message,
                    parse_mode='HTML'
                )
        else:
            bot.send_message(
                chat_id=config.TELEGRAM_CHAT_ID,
                text=message,
                parse_mode='HTML'
            )
        
        logger.info("Сообщение отправлено в Telegram")
        return True
    except TelegramError as e:
        logger.error(f"Ошибка отправки в Telegram: {e}")
        return False
    except Exception as e:
        logger.error(f"Ошибка отправки в Telegram: {e}")
        return False


# Глобальная статистика для периодических отчётов
stats_data = {
    'processed_folders': 0,
    'uploaded_files': 0,
    'errors': 0,
    'last_report_time': None
}


def update_stats(processed: int = 0, uploaded: int = 0, errors: int = 0):
    """Обновить статистику"""
    global stats_data
    stats_data['processed_folders'] += processed
    stats_data['uploaded_files'] += uploaded
    stats_data['errors'] += errors


def generate_daily_report() -> str:
    """Сгенерировать дневной отчёт"""
    global stats_data
    report = (
        f"📊 Дневной отчёт\n\n"
        f"✅ Обработано папок: {stats_data['processed_folders']}\n"
        f"📤 Загружено файлов: {stats_data['uploaded_files']}\n"
        f"❌ Ошибок: {stats_data['errors']}\n"
        f"🕐 Время: {datetime.now().strftime('%H:%M:%S')}"
    )
    
    # Сбрасываем счётчики
    stats_data['processed_folders'] = 0
    stats_data['uploaded_files'] = 0
    stats_data['errors'] = 0
    stats_data['last_report_time'] = datetime.now()
    
    return report


def send_daily_report():
    """Отправить дневной отчёт в Telegram"""
    report = generate_daily_report()
    send_telegram_message(report)


def archive_previous_version(token: str, folder_path: str, folder_name: str, 
                            merged_pdf_path: str) -> Optional[str]:
    """Сохранить предыдущую версию PDF с датой и временем"""
    try:
        # Путь к существующему объединённому PDF
        current_remote_pdf = f"{folder_path}/{folder_name}.pdf"
        
        # Проверяем наличие текущей версии
        headers = {'Authorization': f'OAuth {token}'}
        url = f"{config.YANDEX_API_BASE}/resources"
        params = {'path': current_remote_pdf}
        
        response = make_api_request(url, headers, params=params)
        if response is None or response.status_code != 200:
            # Файла нет - это первая версия
            logger.info(f"Первая версия {folder_name}.pdf - архивировать нечего")
            return None
        
        # Скачиваем текущую версию перед тем как загрузить новую
        archive_name = datetime.now().strftime(f"{folder_name}_%Y-%m-%d_%H-%M-%S.pdf")
        temp_archive_path = os.path.join(config.TEMP_PDF_DIR, archive_name)
        
        # Скачиваем текущий файл
        download_url_params = {'path': current_remote_pdf}
        download_response = make_api_request(url.replace('/resources', '/resources/download'), 
                                            headers, params=download_url_params)
        
        if download_response is None:
            logger.warning(f"Не удалось скачать текущую версию для архивирования: {folder_name}")
            return None
        
        try:
            file_download_url = download_response.json().get('href')
            if not file_download_url:
                logger.warning(f"Не получена ссылка для скачивания текущей версии: {folder_name}")
                return None
            
            file_response = requests.get(file_download_url, timeout=60)
            file_response.raise_for_status()
            
            # Сохраняем архив локально
            os.makedirs(os.path.dirname(temp_archive_path), exist_ok=True)
            with open(temp_archive_path, 'wb') as f:
                f.write(file_response.content)
            
            logger.info(f"Текущая версия скачана для архивирования: {archive_name}")
            
            # Загружаем архив на диск в папку archives
            archives_dir = f"{folder_path}/archives"
            ensure_yandex_directory_exists(token, archives_dir)
            
            remote_archive_path = f"{archives_dir}/{archive_name}"
            
            if upload_file_to_yandex(token, temp_archive_path, remote_archive_path):
                logger.info(f"Архивная версия загружена: {remote_archive_path}")
                
                # Удаляем локальный архив
                try:
                    os.remove(temp_archive_path)
                except:
                    pass
                
                return remote_archive_path
            else:
                logger.warning(f"Не удалось загрузить архивную версию: {folder_name}")
                return None
                
        except Exception as e:
            logger.error(f"Ошибка при архивировании версии {folder_name}: {e}")
            return None
            
    except Exception as e:
        logger.error(f"Ошибка при подготовке архивирования для {folder_name}: {e}")
        return None


def process_public_folder(folder_name: str, folder_path: str, public_url: str) -> bool:
    """Обработка папки в режиме публичного доступа (без OAuth)"""
    logger.info(f"Обработка публичной папки: {folder_name}")
    
    all_pdf_files = get_public_pdf_files_in_folder(public_url, folder_path)
    if not all_pdf_files:
        logger.info(f"В папке {folder_name} нет PDF файлов")
        return False
    
    # Исключаем сам объединённый PDF файл
    merged_pdf_name = f"{folder_name}.pdf"
    pdf_files = [f for f in all_pdf_files if f['name'].lower() != merged_pdf_name.lower()]
    
    if not pdf_files:
        logger.info(f"В папке {folder_name} нет исходных PDF файлов (только объединённый)")
        return False
    
    current_hash = calculate_folder_hash(pdf_files)
    
    folder_hashes = load_json_file(config.FOLDER_HASHES_FILE)
    file_snapshots = load_json_file(config.FILE_SNAPSHOTS_FILE)
    
    old_hash = folder_hashes.get(folder_path)
    old_files = file_snapshots.get(folder_path, [])
    
    if old_hash == current_hash:
        logger.info(f"Папка {folder_name} не изменилась")
        return False
    
    is_new_folder = old_hash is None
    changes = detect_changes(old_files, pdf_files) if not is_new_folder else None
    
    temp_dir = os.path.join(config.TEMP_PDF_DIR, folder_name)
    os.makedirs(temp_dir, exist_ok=True)
    
    downloaded_files = []
    for pdf_file in pdf_files:
        local_path = os.path.join(temp_dir, pdf_file['name'])
        if download_public_file(public_url, pdf_file['path'], local_path):
            downloaded_files.append((local_path, pdf_file['name']))
    
    if not downloaded_files:
        logger.error(f"Не удалось скачать файлы из папки {folder_name}")
        update_stats(errors=1)
        return False
    
    downloaded_files.sort(key=lambda x: extract_sheet_number(x[1]))
    sorted_pdf_paths = [path for path, _ in downloaded_files]
    
    merged_pdf_path = os.path.join(temp_dir, f"{folder_name}.pdf")
    if not merge_pdfs(sorted_pdf_paths, merged_pdf_path):
        logger.error(f"Не удалось объединить PDF для папки {folder_name}")
        update_stats(errors=1)
        return False
    
    if is_new_folder:
        message = f"🆕 Новая папка собрана: {folder_name}\n\nКоличество файлов: {len(downloaded_files)}"
    else:
        change_text = []
        if changes['added']:
            change_text.append(f"➕ Добавлено: {', '.join(changes['added'])}")
        if changes['deleted']:
            change_text.append(f"➖ Удалено: {', '.join(changes['deleted'])}")
        if changes['modified']:
            change_text.append(f"✏️ Изменено: {', '.join(changes['modified'])}")
        
        message = f"🔄 Папка обновлена: {folder_name}\n\n" + '\n'.join(change_text)
    
    # В режиме публичного доступа отправляем только сообщение (без загрузки на второй диск)
    send_telegram_message(message, merged_pdf_path, None)
    
    folder_hashes[folder_path] = current_hash
    file_snapshots[folder_path] = pdf_files
    
    save_json_file(config.FOLDER_HASHES_FILE, folder_hashes)
    save_json_file(config.FILE_SNAPSHOTS_FILE, file_snapshots)
    
    update_stats(processed=1)
    
    try:
        for file_path, _ in downloaded_files:
            if os.path.exists(file_path):
                os.remove(file_path)
        if os.path.exists(merged_pdf_path):
            os.remove(merged_pdf_path)
        if os.path.exists(temp_dir):
            os.rmdir(temp_dir)
    except Exception as e:
        logger.warning(f"Не удалось удалить временные файлы: {e}")
    
    logger.info(f"Публичная папка {folder_name} успешно обработана")
    return True


def process_folder(folder_name: str, folder_path: str) -> bool:
    """Обработка папки"""
    logger.info(f"Обработка папки: {folder_name}")
    
    all_pdf_files = get_pdf_files_in_folder(config.YANDEX_TOKEN_1, folder_path)
    if not all_pdf_files:
        logger.info(f"В папке {folder_name} нет PDF файлов")
        return False
    
    # Исключаем сам объединённый PDF файл (результат работы программы)
    # из расчёта изменений, чтобы избежать бесконечного цикла обработки
    merged_pdf_name = f"{folder_name}.pdf"
    pdf_files = [f for f in all_pdf_files if f['name'].lower() != merged_pdf_name.lower()]
    
    if not pdf_files:
        logger.info(f"В папке {folder_name} нет исходных PDF файлов (только объединённый)")
        return False
    
    current_hash = calculate_folder_hash(pdf_files)
    
    folder_hashes = load_json_file(config.FOLDER_HASHES_FILE)
    file_snapshots = load_json_file(config.FILE_SNAPSHOTS_FILE)
    
    old_hash = folder_hashes.get(folder_path)
    old_files = file_snapshots.get(folder_path, [])
    
    if old_hash == current_hash:
        logger.info(f"Папка {folder_name} не изменилась")
        return False
    
    is_new_folder = old_hash is None
    changes = detect_changes(old_files, pdf_files) if not is_new_folder else None
    
    temp_dir = os.path.join(config.TEMP_PDF_DIR, folder_name)
    os.makedirs(temp_dir, exist_ok=True)
    
    downloaded_files = []
    for pdf_file in pdf_files:
        local_path = os.path.join(temp_dir, pdf_file['name'])
        if download_file(config.YANDEX_TOKEN_1, pdf_file['path'], local_path):
            downloaded_files.append((local_path, pdf_file['name']))
    
    # Обработка архивов ZIP/RAR
    extracted_archives = extract_archives_in_folder(config.YANDEX_TOKEN_1, folder_path, temp_dir)
    for archive_pdf in extracted_archives:
        filename = os.path.basename(archive_pdf)
        downloaded_files.append((archive_pdf, filename))
    
    if not downloaded_files:
        logger.error(f"Не удалось скачать файлы из папки {folder_name}")
        update_stats(errors=1)
        return False
    
    downloaded_files.sort(key=lambda x: extract_sheet_number(x[1]))
    sorted_pdf_paths = [path for path, _ in downloaded_files]
    
    merged_pdf_path = os.path.join(temp_dir, f"{folder_name}.pdf")
    if not merge_pdfs(sorted_pdf_paths, merged_pdf_path):
        logger.error(f"Не удалось объединить PDF для папки {folder_name}")
        update_stats(errors=1)
        return False
    
    remote_pdf_path = f"{folder_path}/{folder_name}.pdf"
    
    # Сохраняем предыдущую версию перед загрузкой новой (только для обновлений, не для новых папок)
    archived_version = None
    if not is_new_folder:
        archived_version = archive_previous_version(config.YANDEX_TOKEN_2, folder_path, folder_name, merged_pdf_path)
        if archived_version:
            logger.info(f"✅ Предыдущая версия архивирована: {archived_version}")
    
    if not upload_file_to_yandex(config.YANDEX_TOKEN_2, merged_pdf_path, remote_pdf_path):
        logger.error(f"Не удалось загрузить PDF на Яндекс.Диск №2 для папки {folder_name}")
        update_stats(errors=1)
        return False
    
    # Получаем публичную ссылку на файл
    file_link = get_public_file_link(config.YANDEX_TOKEN_2, remote_pdf_path)
    
    if is_new_folder:
        message = f"🆕 Новая папка собрана: {folder_name}\n\nКоличество файлов: {len(downloaded_files)}"
    else:
        change_text = []
        if changes['added']:
            change_text.append(f"➕ Добавлено: {', '.join(changes['added'])}")
        if changes['deleted']:
            change_text.append(f"➖ Удалено: {', '.join(changes['deleted'])}")
        if changes['modified']:
            change_text.append(f"✏️ Изменено: {', '.join(changes['modified'])}")
        
        message = f"🔄 Папка обновлена: {folder_name}\n\n" + '\n'.join(change_text)
    
    send_telegram_message(message, merged_pdf_path, file_link)
    
    folder_hashes[folder_path] = current_hash
    file_snapshots[folder_path] = pdf_files
    
    save_json_file(config.FOLDER_HASHES_FILE, folder_hashes)
    save_json_file(config.FILE_SNAPSHOTS_FILE, file_snapshots)
    
    # Обновляем статистику
    update_stats(processed=1, uploaded=1)
    
    try:
        for file_path, _ in downloaded_files:
            if os.path.exists(file_path):
                os.remove(file_path)
        if os.path.exists(merged_pdf_path):
            os.remove(merged_pdf_path)
        if os.path.exists(temp_dir):
            os.rmdir(temp_dir)
        # Очищаем распакованные файлы
        for item in os.listdir(temp_dir):
            if item.startswith('extracted_'):
                shutil.rmtree(os.path.join(temp_dir, item), ignore_errors=True)
    except Exception as e:
        logger.warning(f"Не удалось удалить временные файлы: {e}")
    
    logger.info(f"Папка {folder_name} успешно обработана")
    return True


def check_and_process_folders():
    logger.info("Начало проверки папок")
    
    # Выбор режима работы
    if config.USE_PUBLIC_FOLDER:
        logger.info("🔓 Режим работы: ПУБЛИЧНАЯ ПАПКА")
        if not config.PUBLIC_FOLDER_URL:
            logger.error("USE_PUBLIC_FOLDER включен, но PUBLIC_FOLDER_URL не задан")
            return
        
        folders = list_public_project_folders(config.PUBLIC_FOLDER_URL)
    else:
        logger.info("🔐 Режим работы: OAUTH ТОКЕН")
        if not config.YANDEX_TOKEN_1:
            logger.error("YANDEX_TOKEN_1 не задан")
            return
        
        if not config.YANDEX_TOKEN_2:
            logger.error("YANDEX_TOKEN_2 не задан")
            return
        
        folders = list_all_project_folders(config.YANDEX_TOKEN_1, config.SOURCE_FOLDER_PATH)
    
    if not folders:
        logger.info("Папки не найдены или ошибка доступа к Яндекс.Диску")
        return
    
    logger.info(f"Найдено папок: {len(folders)}")
    
    # Параллельная обработка папок (15 потоков для максимальной параллелизации)
    with ThreadPoolExecutor(max_workers=15) as executor:
        futures = []
        
        for folder in folders:
            try:
                if config.USE_PUBLIC_FOLDER:
                    future = executor.submit(process_public_folder, folder['name'], 
                                           folder['path'], config.PUBLIC_FOLDER_URL)
                else:
                    future = executor.submit(process_folder, folder['name'], folder['path'])
                futures.append(future)
            except Exception as e:
                logger.error(f"Ошибка при добавлении задачи для папки {folder['name']}: {e}", exc_info=True)
        
        # Ждем завершения всех задач
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as e:
                logger.error(f"Ошибка при обработке папки: {e}", exc_info=True)
    
    logger.info("Проверка папок завершена")


def check_and_process_folders_with_report() -> str:
    """Проверка папок и возврат отчета об изменениях"""
    logger.info("Начало проверки папок (по запросу Telegram)")
    
    # Выбор режима работы
    if config.USE_PUBLIC_FOLDER:
        logger.info("🔓 Режим работы: ПУБЛИЧНАЯ ПАПКА")
        if not config.PUBLIC_FOLDER_URL:
            logger.error("USE_PUBLIC_FOLDER включен, но PUBLIC_FOLDER_URL не задан")
            return "❌ Ошибка: PUBLIC_FOLDER_URL не задан"
        
        folders = list_public_project_folders(config.PUBLIC_FOLDER_URL)
    else:
        logger.info("🔐 Режим работы: OAUTH ТОКЕН")
        if not config.YANDEX_TOKEN_1:
            logger.error("YANDEX_TOKEN_1 не задан")
            return "❌ Ошибка: YANDEX_TOKEN_1 не задан"
        
        if not config.YANDEX_TOKEN_2:
            logger.error("YANDEX_TOKEN_2 не задан")
            return "❌ Ошибка: YANDEX_TOKEN_2 не задан"
        
        folders = list_all_project_folders(config.YANDEX_TOKEN_1, config.SOURCE_FOLDER_PATH)
    
    if not folders:
        logger.info("Папки не найдены или ошибка доступа к Яндекс.Диску")
        return "⚠️ Папки не найдены или ошибка доступа к Яндекс.Диску"
    
    logger.info(f"Найдено папок: {len(folders)}")
    processed_count = 0
    
    # Параллельная обработка папок (15 потоков для максимальной параллелизации)
    with ThreadPoolExecutor(max_workers=15) as executor:
        futures = {}
        
        for folder in folders:
            try:
                if config.USE_PUBLIC_FOLDER:
                    future = executor.submit(process_public_folder, folder['name'], 
                                           folder['path'], config.PUBLIC_FOLDER_URL)
                else:
                    future = executor.submit(process_folder, folder['name'], folder['path'])
                futures[future] = folder['name']
            except Exception as e:
                logger.error(f"Ошибка при добавлении задачи для папки {folder['name']}: {e}", exc_info=True)
        
        # Ждем завершения всех задач и подсчитываем обработанные
        for future in as_completed(futures):
            try:
                result = future.result()
                if result:
                    processed_count += 1
            except Exception as e:
                logger.error(f"Ошибка при обработке папки {futures[future]}: {e}", exc_info=True)
    
    logger.info(f"Проверка папок завершена. Обработано: {processed_count}")
    
    if processed_count == 0:
        return "ℹ️ Ничего нового"
    else:
        return f"✅ Вижу что то новенькое, запускаю сборку!\n\n🎯 Обработано папок: {processed_count}"


def get_current_mode() -> str:
    """Получить текущий режим работы"""
    mode_config = load_json_file(config.MODE_CONFIG_FILE)
    return mode_config.get('use_public_folder', config.USE_PUBLIC_FOLDER)


def set_mode(use_public: bool):
    """Установить режим работы"""
    mode_config = load_json_file(config.MODE_CONFIG_FILE)
    mode_config['use_public_folder'] = use_public
    save_json_file(config.MODE_CONFIG_FILE, mode_config)
    # Обновляем глобальный конфиг
    config.USE_PUBLIC_FOLDER = use_public


def get_scan_config() -> dict:
    """Получить конфиг сканирования"""
    return load_json_file(config.SCAN_CONFIG_FILE)


def get_auto_scan_status() -> bool:
    """Получить статус автоматического сканирования"""
    scan_config = get_scan_config()
    return scan_config.get('auto_scan_enabled', True)


def set_auto_scan_status(enabled: bool):
    """Установить статус автоматического сканирования"""
    scan_config = get_scan_config()
    scan_config['auto_scan_enabled'] = enabled
    save_json_file(config.SCAN_CONFIG_FILE, scan_config)


def handle_start(update: Update, context):
    """Обработчик команды /start"""
    try:
        auto_scan_status = get_auto_scan_status()
        
        keyboard = ReplyKeyboardMarkup(
            [[KeyboardButton("🔍 Отследить изменения"), KeyboardButton("📊 Отчёт")],
             [KeyboardButton("⚙️ Режим"), KeyboardButton("⏸️/▶️ Откл./Вкл. сканирование")]],
            resize_keyboard=True
        )
        
        status_text = "🟢 Автосканирование: ВКЛ (каждые 5 минут)" if auto_scan_status else "🔴 Автосканирование: ВЫКЛ (только по кнопке)"
        
        update.message.reply_text(
            "👋 Привет! Я монитор PDF файлов с Яндекс.Диска.\n\n"
            "🔍 Отследить изменения - запустить проверку обновлений\n"
            "📊 Отчёт - получить статистику обработки\n"
            "⚙️ Режим - переключить между OAuth и публичной папкой\n"
            "⏸️/▶️ Откл./Вкл. сканирование - управление автоматическими проверками\n\n"
            f"{status_text}",
            reply_markup=keyboard
        )
        logger.info("Отправлена приветственная кнопка")
    except Exception as e:
        logger.error(f"Ошибка в handle_start: {e}")


def handle_track_changes(update: Update, context):
    """Обработчик кнопки 'Отследить изменения'"""
    try:
        update.message.reply_text("⏳ Проверяю обновления...")
        logger.info("Пользователь запросил проверку изменений")
        
        # Выполняем проверку и получаем отчет
        report = check_and_process_folders_with_report()
        
        # Отправляем отчет
        update.message.reply_text(report)
        logger.info(f"Отправлен отчет: {report}")
    except Exception as e:
        logger.error(f"Ошибка в handle_track_changes: {e}")
        update.message.reply_text(f"❌ Ошибка при проверке: {str(e)}")


def handle_report(update: Update, context):
    """Обработчик кнопки 'Отчёт' для ручного генерирования отчёта"""
    try:
        update.message.reply_text("⏳ Генерирую отчёт...")
        logger.info("Пользователь запросил отчёт")
        
        # Генерируем и отправляем отчет
        report = generate_daily_report()
        
        # Отправляем отчет
        update.message.reply_text(report)
        logger.info(f"Отправлен вручную запрошенный отчёт")
    except Exception as e:
        logger.error(f"Ошибка в handle_report: {e}")
        update.message.reply_text(f"❌ Ошибка при генерировании отчёта: {str(e)}")


def handle_mode(update: Update, context):
    """Обработчик кнопки 'Режим' для переключения режима работы"""
    try:
        current_use_public = config.USE_PUBLIC_FOLDER
        new_use_public = not current_use_public
        
        # Переключаем режим
        set_mode(new_use_public)
        
        if new_use_public:
            message = (
                "🔄 Режим переключен на: 🔓 ПУБЛИЧНАЯ ПАПКА\n\n"
                "Теперь приложение будет работать с публичной ссылкой на Яндекс.Диск\n"
                "Убедитесь что установлены:\n"
                "• PUBLIC_FOLDER_URL - ссылка на публичную папку"
            )
        else:
            message = (
                "🔄 Режим переключен на: 🔐 OAUTH ТОКЕН\n\n"
                "Теперь приложение будет работать с OAuth токенами\n"
                "Убедитесь что установлены:\n"
                "• YANDEX_TOKEN_1 - токен исходного диска\n"
                "• YANDEX_TOKEN_2 - токен целевого диска"
            )
        
        update.message.reply_text(message)
        logger.info(f"Режим переключен на: {'ПУБЛИЧНАЯ ПАПКА' if new_use_public else 'OAUTH ТОКЕН'}")
    except Exception as e:
        logger.error(f"Ошибка в handle_mode: {e}")
        update.message.reply_text(f"❌ Ошибка при переключении режима: {str(e)}")


def handle_scan_toggle(update: Update, context):
    """Обработчик кнопки управления автоматическим сканированием"""
    try:
        current_status = get_auto_scan_status()
        new_status = not current_status
        
        # Переключаем статус
        set_auto_scan_status(new_status)
        
        if new_status:
            message = (
                "🟢 Автоматическое сканирование: ВКЛЮЧЕНО\n\n"
                "Приложение будет проверять папки каждые 5 минут\n"
                "Вы также можете проверять вручную кнопкой '🔍 Отследить изменения'"
            )
        else:
            message = (
                "🔴 Автоматическое сканирование: ОТКЛЮЧЕНО\n\n"
                "Приложение работает только по инициативе пользователя\n"
                "Используйте кнопку '🔍 Отследить изменения' для запуска проверки вручную"
            )
        
        update.message.reply_text(message)
        logger.info(f"Автоматическое сканирование: {'ВКЛЮЧЕНО' if new_status else 'ОТКЛЮЧЕНО'}")
    except Exception as e:
        logger.error(f"Ошибка в handle_scan_toggle: {e}")
        update.message.reply_text(f"❌ Ошибка при переключении сканирования: {str(e)}")


def handle_button_press(update: Update, context):
    """Обработчик нажатия кнопок"""
    try:
        message_text = update.message.text
        logger.info(f"Нажата кнопка: '{message_text}'")
        
        # Проверяем какая кнопка нажата
        if "Отследить" in message_text or "отследить" in message_text.lower():
            handle_track_changes(update, context)
        elif "Отчёт" in message_text or "отчет" in message_text.lower():
            handle_report(update, context)
        elif "Режим" in message_text or "режим" in message_text.lower():
            handle_mode(update, context)
        elif "Откл" in message_text or "Вкл" in message_text or "сканирование" in message_text.lower():
            handle_scan_toggle(update, context)
        else:
            logger.info(f"Неизвестная кнопка: {message_text}")
    except Exception as e:
        logger.error(f"Ошибка в handle_button_press: {e}", exc_info=True)


def start_telegram_bot():
    """Запуск Telegram бота в отдельном потоке"""
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        logger.warning("Telegram настройки не заданы, бот не запущен")
        return None
    
    try:
        updater = Updater(token=config.TELEGRAM_BOT_TOKEN, use_context=True)
        dispatcher = updater.dispatcher
        
        # Регистрируем обработчики
        dispatcher.add_handler(CommandHandler('start', handle_start))
        dispatcher.add_handler(MessageHandler(Filters.text & ~Filters.command, handle_button_press))
        
        # Запускаем бота
        updater.start_polling(timeout=10, drop_pending_updates=True)
        logger.info("Telegram бот запущен")
        
        return updater
    except Exception as e:
        logger.error(f"Ошибка при запуске Telegram бота: {e}", exc_info=True)
        return None
