#!/usr/bin/env python3
"""
Одноразовый QR-код - Python бэкенд
Без сторонних библиотек!
"""

import http.server
import socketserver
import urllib.parse
import json
import secrets
import html
import threading
import time
import os
import logging
from datetime import datetime

# === Логирование ===
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s │ %(levelname)-7s │ %(message)s',
    datefmt='%H:%M:%S'
)
log = logging.getLogger('qr-server')

# === Конфигурация ===
PORT = 8080
TEMPLATE_DIR = os.path.dirname(os.path.abspath(__file__))

# === Данные ===
data = {
    "current_code": None,
    "scan_count": 0,
    "history": [],
    "base_url": None
}

# === SSE (Server-Sent Events) ===
sse_clients = []
sse_lock = threading.Lock()


def generate_code():
    """Генерирует случайный 8-символьный код"""
    return secrets.token_hex(4).upper()


def get_base_url():
    """Возвращает базовый URL"""
    return data.get("base_url") or f"http://localhost:{PORT}"


def get_qr_url(code):
    """Генерирует URL для QR-кода через API"""
    scan_url = f"{get_base_url()}/scan?code={code}"
    encoded = urllib.parse.quote(scan_url, safe='')
    return f"https://api.qrserver.com/v1/create-qr-code/?size=250x250&data={encoded}&color=1a1a2e&bgcolor=ffffff"


def notify_clients():
    """Отправляет обновление всем SSE клиентам"""
    message = json.dumps({
        'code': data['current_code'],
        'count': data['scan_count'],
        'history': data['history'],
        'base_url': get_base_url()
    }, ensure_ascii=False)
    
    with sse_lock:
        dead = []
        for client in sse_clients:
            try:
                client.wfile.write(f"data: {message}\n\n".encode())
                client.wfile.flush()
            except:
                dead.append(client)
        for c in dead:
            sse_clients.remove(c)


def load_template(name):
    """Загружает HTML шаблон"""
    path = os.path.join(TEMPLATE_DIR, name)
    with open(path, 'r', encoding='utf-8') as f:
        return f.read()


def render_main_page():
    """Рендерит главную страницу"""
    template = load_template('template.html')
    
    # История
    if data["history"]:
        history_html = '\n'.join(
            f'<div class="history-item"><strong>{html.escape(h["code"])}</strong>'
            f'<span class="time"> — {html.escape(h["time"])}</span></div>'
            for h in data["history"]
        )
    else:
        history_html = '<div class="history-item empty">Пока нет сканирований</div>'
    
    # Подставляем значения
    return template.replace(
        '{{qr_url}}', get_qr_url(data["current_code"])
    ).replace(
        '{{current_code}}', data["current_code"]
    ).replace(
        '{{scan_count}}', str(data["scan_count"])
    ).replace(
        '{{history_count}}', str(len(data["history"]))
    ).replace(
        '{{history_html}}', history_html
    ).replace(
        '{{base_url}}', get_base_url()
    )


def render_scanned_page(success, code):
    """Рендерит страницу после сканирования"""
    template = load_template('scanned.html')
    
    if success:
        return template.replace(
            '{{icon}}', '✅'
        ).replace(
            '{{status_class}}', 'success'
        ).replace(
            '{{message}}', 'QR-код использован!'
        ).replace(
            '{{description}}', 'Код был одноразовым и уже заменён на новый.'
        ).replace(
            '{{code}}', html.escape(code)
        )
    else:
        return template.replace(
            '{{icon}}', '❌'
        ).replace(
            '{{status_class}}', 'error'
        ).replace(
            '{{message}}', 'Код недействителен'
        ).replace(
            '{{description}}', 'Этот QR-код уже был использован или не существует.'
        ).replace(
            '{{code}}', html.escape(code)
        )


class QRHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    
    def handle(self):
        """Обрабатываем разрывы соединения"""
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError):
            with sse_lock:
                count = len(sse_clients)
            log.debug(f"Клиент отключился (осталось: {count})")
    
    def send_html(self, content, status=200):
        """Отправляет HTML ответ"""
        encoded = content.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", len(encoded))
        self.end_headers()
        self.wfile.write(encoded)
    
    def redirect(self, location):
        """Редирект"""
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", 0)
        self.end_headers()
    
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        
        # Автоопределение ngrok URL
        host = self.headers.get('Host', '')
        if 'ngrok' in host and not data.get("base_url"):
            data["base_url"] = f"https://{host}"
            log.info(f"🌐 Ngrok URL: {data['base_url']}")
        
        # === Роутинг ===
        
        if path == "/":
            self.send_html(render_main_page())
        
        elif path == "/events":
            # SSE endpoint
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            
            with sse_lock:
                sse_clients.append(self)
                log.info(f"↪ SSE клиент подключился (всего: {len(sse_clients)})")
            
            # Начальные данные
            initial = json.dumps({
                'code': data['current_code'],
                'count': data['scan_count'],
                'history': data['history'],
                'base_url': get_base_url()
            }, ensure_ascii=False)
            self.wfile.write(f"data: {initial}\n\n".encode())
            self.wfile.flush()
            
            # Держим соединение
            try:
                while True:
                    time.sleep(30)
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
            except:
                pass
            finally:
                with sse_lock:
                    if self in sse_clients:
                        sse_clients.remove(self)
        
        elif path == "/scan":
            code = query.get("code", [""])[0]
            
            if code == data["current_code"]:
                # Успех! Обновляем данные
                data["scan_count"] += 1
                data["history"].insert(0, {
                    "code": code,
                    "time": datetime.now().strftime("%d.%m.%Y %H:%M:%S")
                })
                if len(data["history"]) > 10:
                    data["history"].pop()
                
                data["current_code"] = generate_code()
                
                # Уведомляем клиентов
                threading.Thread(target=notify_clients, daemon=True).start()
                
                self.send_html(render_scanned_page(True, code))
            else:
                self.send_html(render_scanned_page(False, code))
        
        elif path == "/new":
            data["current_code"] = generate_code()
            threading.Thread(target=notify_clients, daemon=True).start()
            self.redirect("/")
        
        elif path == "/reset":
            data["current_code"] = generate_code()
            data["scan_count"] = 0
            data["history"] = []
            threading.Thread(target=notify_clients, daemon=True).start()
            self.redirect("/")
        
        elif path == "/api/status":
            content = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", len(content))
            self.end_headers()
            self.wfile.write(content)
        
        else:
            self.send_html("<h1>404 - Not Found</h1>", 404)
    
    def log_message(self, format, *args):
        log.info(args[0])


def main():
    data["current_code"] = generate_code()
    
    class ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        allow_reuse_address = True
        daemon_threads = True
    
    print(f"""
╔═══════════════════════════════════════════════════╗
║       🔄 Одноразовый QR-код v2.0                  ║
╠═══════════════════════════════════════════════════╣
║  🏠 http://localhost:{PORT}                         ║
║  📱 Для телефона: ngrok http {PORT}                 ║
╚═══════════════════════════════════════════════════╝
    """)
    
    with ThreadedServer(("", PORT), QRHandler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n👋 Пока!")


if __name__ == "__main__":
    main()
