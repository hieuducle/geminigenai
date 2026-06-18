import socket
import time
import threading
from playwright.sync_api import sync_playwright

def is_port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(('localhost', port)) == 0

def run_browser_server():
    if is_port_in_use(9223):
        print("CDP Server is already running on port 9223")
        return
        
    print("Starting Background CDP Server on port 9223...")
    with sync_playwright() as p:
        # Giữ một theard luôn mở Chromium
        browser = p.chromium.launch(
            headless=True,
            channel="chrome",
            args=[
                '--remote-debugging-port=9223',
                '--disable-blink-features=AutomationControlled', 
                '--disable-gpu',
                '--disable-dev-shm-usage',
                '--no-sandbox',
                '--window-size=1920,1080',
                '--start-maximized',
                '--disable-background-timer-throttling',
                '--disable-backgrounding-occluded-windows',
                '--disable-renderer-backgrounding',
                '--disable-extensions'
            ]
        )
        print("Background Chromium started successfully.")
        try:
            while True:
                time.sleep(1)
        except Exception as e:
            print("Background Chromium Error:", e)
        finally:
            try:
                browser.close()
            except:
                pass

def start_cdp_server():
    t = threading.Thread(target=run_browser_server, daemon=True)
    t.start()
    
if __name__ == "__main__":
    run_browser_server()
