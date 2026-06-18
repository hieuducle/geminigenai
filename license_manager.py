import os
import json
import time
import base64
import rsa
from datetime import datetime
from machine_id import get_machine_id

# PUBLIC KEY để verify chữ ký (Chỉ khách hàng được xem cái này)
PUBLIC_KEY_PEM = b"""-----BEGIN RSA PUBLIC KEY-----
MIGJAoGBAI6Sq60Vjutfruu2wjAjrj/UFCJASIZMJE0wv1pn8X15U8tKAkEJzUgQ
dlFKvpBDQLz7FUx/ycWvx1epDEcUjqzIDkzSR+nvIKGP2VP5tVkPXXQ6FPWFBVOM
Q2a2s0bo/XxHV0/T7ufxOT9eaqmNqat/npfQQXambSsXJZhZgg6VAgMBAAE=
-----END RSA PUBLIC KEY-----"""

import sys

def get_runtime_path():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def _get_system_time_file():
    return os.path.join(get_runtime_path(), ".sys_time")

def check_anti_rollback():
    sys_file = _get_system_time_file()
    current_time = time.time()
    
    if os.path.exists(sys_file):
        try:
            with open(sys_file, "r") as f:
                last_time_str = f.read().strip()
                
            # Đảo ngược obfuscation (chỉ là decode đơn giản để giấu mắt người thường)
            last_time = float(base64.b64decode(last_time_str).decode('utf-8'))
            
            # Nếu thời gian hiện tại NHỎ HƠN thời gian chạy lần cuối => Khách đã lùi giờ Windows
            if current_time < last_time:
                return False, "Phát hiện gian lận thời gian hệ thống (Time Spoofing)."
        except Exception:
            pass # Nếu lỗi đọc file, cứ cho qua nhưng sẽ ghi đè file mới
            
    # Ghi lại thời gian hiện tại
    try:
        encoded_time = base64.b64encode(str(current_time).encode('utf-8')).decode('utf-8')
        with open(sys_file, "w") as f:
            f.write(encoded_time)
        # Ẩn file trên Windows
        if os.name == 'nt':
            os.system(f'attrib +h "{sys_file}" >nul 2>&1')
    except Exception:
        pass
        
    return True, "OK"

def check_license():
    base_dir = get_runtime_path()
    license_path = os.path.join(base_dir, "license.key")
    
    if not os.path.exists(license_path):
        return False, "Không tìm thấy file license.key", None
        
    try:
        with open(license_path, "r", encoding="utf-8") as f:
            lic_data = json.load(f)
            
        payload = lic_data.get("payload")
        signature_b64 = lic_data.get("signature")
        
        if not payload or not signature_b64:
            return False, "File bản quyền không hợp lệ hoặc bị hỏng.", None
            
        # 1. Verify Chữ ký số (Digital Signature)
        public_key = rsa.PublicKey.load_pkcs1(PUBLIC_KEY_PEM)
        signature = base64.b64decode(signature_b64)
        
        try:
            # Nếu rsa.verify lỗi (raise exception), nghĩa là khách đã cố tình sửa payload
            rsa.verify(payload.encode('utf-8'), signature, public_key)
        except rsa.VerificationError:
            return False, "File bản quyền bị chỉnh sửa trái phép (Fake Signature)!", None
            
        # 2. Parse Payload
        payload_data = json.loads(payload)
        customer_name = payload_data.get("customer_name")
        machine_id = payload_data.get("machine_id")
        expire_date_str = payload_data.get("expire_date")
        
        # 3. Check Machine ID
        current_machine_id = get_machine_id()
        if machine_id != "ANY" and current_machine_id != machine_id:
            return False, f"Bản quyền này dành cho máy khác. Mã máy hiện tại: {current_machine_id}", None
            
        # 4. Check Expire Date
        expire_date = datetime.strptime(expire_date_str, "%Y-%m-%d").date()
        today = datetime.now().date()
        
        if today > expire_date:
            return False, f"Bản quyền đã hết hạn vào ngày {expire_date_str}", None
            
        # 5. Check Anti-rollback Time
        time_ok, time_msg = check_anti_rollback()
        if not time_ok:
            return False, time_msg, None
            
        return True, "Bản quyền hợp lệ", payload_data
        
    except Exception as e:
        return False, f"Lỗi đọc bản quyền: {str(e)}", None

import winreg

def get_trial_quota() -> int:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\AIVideoStudio\Trial", 0, winreg.KEY_READ)
        value, _ = winreg.QueryValueEx(key, "VideosGenerated")
        winreg.CloseKey(key)
        return int(value)
    except Exception:
        return 0

def increment_trial_quota() -> int:
    try:
        current = get_trial_quota()
        new_val = current + 1
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\AIVideoStudio\Trial")
        winreg.SetValueEx(key, "VideosGenerated", 0, winreg.REG_DWORD, new_val)
        winreg.CloseKey(key)
        return new_val
    except Exception:
        return 0
