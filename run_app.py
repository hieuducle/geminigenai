import uvicorn
import webbrowser
import threading
import time
from build_config import APP_MODE

port = 53246 if APP_MODE != "CLIENT" else 53247

def open_browser():
    time.sleep(1.5)
    webbrowser.open(f"http://127.0.0.1:{port}")

if __name__ == "__main__":
    from main import app
    threading.Thread(target=open_browser, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
