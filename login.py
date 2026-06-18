import os
from playwright.sync_api import sync_playwright

def login_geminigen():
    base_dir = os.path.dirname(__file__)
    user_data_dir = os.path.join(base_dir, "user_data")
    
    print("Khởi động trình duyệt để đăng nhập...")
    with sync_playwright() as p:
        browser = p.chromium.launch_persistent_context(
            user_data_dir=user_data_dir,
            headless=False,
            channel="chrome",
            args=['--disable-blink-features=AutomationControlled', '--start-maximized'],
            no_viewport=True
        )
        
        page = browser.pages[0] if browser.pages else browser.new_page()
        page.goto("https://geminigen.ai/")
        
        print("="*50)
        print("Vui lòng đăng nhập vào GeminiGen.ai trên cửa sổ Chrome vừa mở.")
        print("Sau khi bạn thấy đã đăng nhập thành công, hãy quay lại đây và nhấn phím ENTER.")
        print("="*50)
        
        input("Nhấn ENTER để lưu phiên đăng nhập và đóng trình duyệt...")
        
        print("Đang lưu Session...")
        page.context.storage_state(path=os.path.join(base_dir, "cookies_main.json"))
        browser.close()
        print("Thành công! Bạn đã có thể chạy Tool đa luồng.")

if __name__ == "__main__":
    login_geminigen()
