import os
import time
import requests
import shutil
import sys
import uuid
import re
from playwright.sync_api import sync_playwright
from models import SessionLocal, Scene

def get_runtime_path():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

system_state = {
    "is_running": False,
    "active_cores": 0,
    "last_message": ""
}

def get_storage_state_path(core_id):
    base_dir = get_runtime_path()
    cookies_main = os.path.join(base_dir, "cookies_main.json")
    cookies_core = os.path.join(base_dir, f"cookies_core_{core_id}.json")
    
    if os.path.exists(cookies_core):
        return cookies_core
        
    if os.path.exists(cookies_main):
        try:
            shutil.copy2(cookies_main, cookies_core)
        except:
            pass
        return cookies_core
        
    # MIGRATION: Tu dong chuyen user_data cu sang cookies JSON neu chua co
    user_data_main = os.path.join(base_dir, "user_data")
    if os.path.exists(user_data_main) and not os.path.exists(cookies_main):
        print(f"[Core {core_id}] Dang chuyen doi tai khoan tu ban cu sang chuan CDP moi...")
        try:
            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=user_data_main,
                    headless=True,
                    channel="chrome"
                )
                context.storage_state(path=cookies_main)
                context.close()
            shutil.copy2(cookies_main, cookies_core)
            print(f"[Core {core_id}] Chuyen doi thanh cong!")
            return cookies_core
        except Exception as e:
            print(f"[Core {core_id}] Loi chuyen doi: {e}")
            
    return cookies_main

def check_stop(core_id):

    if not system_state.get("is_running", True) and core_id < 999000:
        raise Exception("Tiến trình bị ngắt bởi người dùng.")

def smart_sleep(seconds, core_id):
    for _ in range(int(seconds * 2)): # Check every 0.5s
        check_stop(core_id)
        time.sleep(0.5)

def download_video(url, output_path, core_id):
    print(f"Đang tải video từ: {url}")
    response = requests.get(url, stream=True)
    response.raise_for_status()
    with open(output_path, 'wb') as f:
        for chunk in response.iter_content(chunk_size=8192):
            check_stop(core_id)
            if chunk:
                f.write(chunk)
    print(f"Đã tải xong: {output_path}")

def process_scene(scene_id, core_id):

    
    session = SessionLocal()
    scene = session.query(Scene).filter_by(id=scene_id).first()
    if not scene:
        session.close()
        return

    try:
        storage_path = get_storage_state_path(core_id)
        
        with sync_playwright() as p:
            # Ket noi toi Background Server bang CDP
            browser = None
            for _ in range(10):
                try:
                    browser = p.chromium.connect_over_cdp("http://localhost:9223")
                    break
                except Exception:
                    time.sleep(1)
            
            if not browser:
                raise Exception("Không thể kết nối tới Background Chromium Server (Cổng 9223).")
                
            context = browser.new_context(
                storage_state=storage_path if os.path.exists(storage_path) else None,
                no_viewport=True
            )
            
            try:
                page = context.pages[0] if context.pages else context.new_page()
            
                print(f"[Core {core_id}] Mở kết nối đến Server AI...")
                page.goto("https://geminigen.ai/app/video-gen/veo")
                
                prompt_input = page.locator("textarea[placeholder*='Describe the video']").first
                
                # Polling để ngắt được ngay lập tức
                found_ui = False
                for _ in range(60): # 30s
                    check_stop(core_id)
                    if prompt_input.is_visible():
                        found_ui = True
                        break
                    time.sleep(0.5)
                    
                if not found_ui:
                    raise Exception("Không tải được giao diện! Vui lòng kiểm tra lại đăng nhập và mạng.")
                
                def close_any_popup():
                    try:
                        dialog = page.locator("div[role='dialog']").first
                        if dialog.is_visible():
                            print(f"[Core {core_id}] Phát hiện popup che màn hình, đang đóng...")
                            page.keyboard.press("Escape")
                            time.sleep(0.5)
                            if dialog.is_visible():
                                close_btn = dialog.locator("button:has(.i-lucide\\:x)").first
                                if close_btn.is_visible():
                                    close_btn.click()
                                    time.sleep(0.5)
                    except:
                        pass
                
                # Đóng popup sau khi trang đã load xong
                time.sleep(1)
                close_any_popup()
                
                try:
                    print(f"[Core {core_id}] Kiểm tra Model...")
                    model_btn = page.locator("button[aria-haspopup='listbox']").filter(has_text=re.compile(r"Veo|Omni")).first
                    if model_btn.is_visible():
                        current_model = model_btn.inner_text()
                        if "Veo 3.1 Lite" not in current_model:
                            print(f"[Core {core_id}] Model hiện tại là {current_model.strip()}, đang chuyển sang Veo 3.1 Lite...")
                            model_btn.click()
                            time.sleep(1)
                            page.locator("div[role='option']").filter(has_text="Veo 3.1 Lite").first.click()
                            time.sleep(1)
                except Exception as e:
                    print(f"[Core {core_id}] Lỗi khi kiểm tra model: {e}")

                if scene.image_path != "TEXT_ONLY":
                    print(f"[Core {core_id}] Mở Dialog chọn ảnh...")
                    close_any_popup()
                    try:
                        # Click vào phần Ingredient Images radio nếu có
                        ingredient_radio = page.locator("text=Ingredient Images").first
                        if ingredient_radio.is_visible():
                            ingredient_radio.click(force=True)
                            smart_sleep(1, core_id)
                            
                        # Click nút Select (max 3)
                        select_btn = page.locator("button:has-text('Select')").first
                        if select_btn.is_visible():
                            select_btn.click()
                            smart_sleep(1, core_id)
                    except Exception as e:
                        print(f"[Core {core_id}] Cảnh báo khi mở dialog ảnh: {e}")
                        
                    print(f"[Core {core_id}] Nhập ảnh...")
                    file_input = page.locator("input[type='file']").first
                    file_input.set_input_files(scene.image_path)
                    smart_sleep(2, core_id)
                else:
                    print(f"[Core {core_id}] Cảnh Text-Only: Bỏ qua bước nhập ảnh.")
                
                print(f"[Core {core_id}] Nhập prompt...")
                default_prompt = "Tạo một video cinematic ngẫu nhiên đẹp mắt" if scene.image_path == "TEXT_ONLY" else "Tạo video từ ảnh này"
                prompt_input.fill(scene.prompt or default_prompt)
                smart_sleep(1, core_id)
                
                print(f"[Core {core_id}] Chọn tỷ lệ và độ phân giải...")
                try:
                    aspect = scene.project.aspect_ratio if scene.project.aspect_ratio else "9:16"
                    res = scene.project.resolution if scene.project.resolution else "1080p"
                    page.locator(f"label:has-text('{aspect}')").first.click()
                    page.locator(f"label:has-text('{res}')").first.click()
                except Exception as e:
                    print(f"[Core {core_id}] Lỗi chọn option: {e}")
                smart_sleep(1, core_id)
                
                # Lưu lại src của video đầu tiên hiện tại (nếu có)
                initial_first_video_src = None
                if page.locator("video").count() > 0:
                    initial_first_video_src = page.locator("video").first.get_attribute("src")
                
                print(f"[Core {core_id}] Bấm nút Generate Video...")
                gen_btn = page.locator("button:has-text('Generate Video')").first
                
                if gen_btn.is_disabled():
                    raise Exception("Nút Generate Video bị khóa. Vui lòng kiểm tra lại Credit trên tài khoản!")
                
                gen_btn.click()
                
                print(f"[Core {core_id}] Đang chờ AI xử lý (Queued -> Generating)...")
                wait_time = 0
                video_url = None
                
                while wait_time < 600: # Tối đa 10 phút
                    check_stop(core_id)
                    
                    # Kiểm tra Rate Limit Modal
                    try:
                        rate_limit_heading = page.locator("h3:has-text('Rate Limit')").first
                        if rate_limit_heading.is_visible():
                            print(f"[Core {core_id}] Bị dính Rate Limit! Tự động nhấn 'Got it' và chờ 2 phút...")
                            got_it_btn = page.locator("button:has-text('Got it')").first
                            if got_it_btn.is_visible():
                                got_it_btn.click()
                            else:
                                page.keyboard.press("Escape")
                            
                            # Đợi 120s
                            for _ in range(120):
                                check_stop(core_id)
                                time.sleep(1)
                                
                            print(f"[Core {core_id}] Đã hết 2 phút, ấn lại nút Generate Video...")
                            # Đảm bảo tắt mọi popup trước khi click lại
                            close_any_popup()
                            gen_btn.click()
                            time.sleep(2)
                            continue
                    except:
                        pass
                        
                    if page.locator("video").count() > 0:
                        current_first_video_src = page.locator("video").first.get_attribute("src")
                        # Nếu src khác với ban đầu (hoặc ban đầu ko có video nào), có nghĩa là video mới đã render xong
                        if current_first_video_src and current_first_video_src != initial_first_video_src:
                            video_url = current_first_video_src
                            print(f"[Core {core_id}] Đã sinh xong video mới!")
                            break
                            
                    time.sleep(2)
                    wait_time += 2
                    
                if not video_url:
                    raise Exception("Quá thời gian 10 phút chưa tạo xong video hoặc lỗi lấy URL video.")
                    
                print(f"[Core {core_id}] Đã lấy được URL video: {video_url}")
                
                # Tạo thư mục output nếu chưa có
                base_dir = get_runtime_path()
                safe_project_name = "".join(c for c in scene.project.name if c.isalnum() or c in (' ', '_', '-')).strip()
                output_dir = os.path.join(base_dir, "output", safe_project_name)
                os.makedirs(output_dir, exist_ok=True)
                
                if scene.image_path == "TEXT_ONLY":
                    import uuid
                    filename = f"text_scene_{scene.id}_{uuid.uuid4().hex[:6]}.mp4"
                else:
                    filename = os.path.basename(scene.image_path).rsplit('.', 1)[0] + ".mp4"
                    
                output_path = os.path.join(output_dir, filename)
                
                # Kiem tra co phai la task remote khong
                is_remote = False
                if scene.project and scene.project.name == "Remote Client Jobs":
                    is_remote = True
                    
                # Tai video hoac chi luu URL
                if not is_remote:
                    download_video(video_url, output_path, core_id)
                    scene.video_path = output_path
                else:
                    print(f"[Core {core_id}] Bỏ qua tải local, gửi URL cho Client tải: {video_url}")
                    scene.video_path = ""
                
                # Cap nhat DB
                scene.status = "Completed"
                scene.video_url = video_url
                scene.error_msg = None
                session.commit()
                
                try:
                    from build_config import IS_TRIAL
                    if IS_TRIAL:
                        try:
                            from license_manager import increment_trial_quota
                            increment_trial_quota()
                        except ImportError:
                            pass
                except ImportError:
                    pass
                
                
                # Nghỉ một chút trước khi sang cảnh tiếp theo
                smart_sleep(3, core_id)
                
            finally:
                try:
                    if 'context' in locals() and context:
                        context.storage_state(path=storage_path)
                        context.close()
                    if browser:
                        browser.close()
                except:
                    pass
            
    except Exception as e:
        print(f"[Core {core_id}] Lỗi: {e}")
        scene.status = "Error"
        scene.error_msg = str(e)
        session.commit()
    finally:
        session.close()


def worker_loop(core_id: int, project_id: int, target_scene_id: int = None):
    # Import system_state từ main bị lỗi circular import, nên ta tự kiểm tra biến môi trường hoặc query DB
    # Vì system_state ở main.py không dễ share cho module khác nếu không dùng thư viện xịn
    # Ta sẽ import nó tại runtime hoặc liên tục fetch DB

    
    # Nhân bản profile (user_data) cho từng core để tránh bị Chrome báo lỗi "Browser already running / locked profile"
    import shutil
    base_dir = os.path.dirname(__file__)
    master_dir = os.path.join(base_dir, "user_data")
    core_dir = os.path.join(base_dir, f"user_data_core_{core_id}")
    
    if os.path.exists(master_dir):
        # Dùng ignore_errors để tránh lỗi file đang bị lock
        try:
            if os.path.exists(core_dir):
                shutil.rmtree(core_dir, ignore_errors=True)
            shutil.copytree(master_dir, core_dir, dirs_exist_ok=True)
        except Exception as e:
            print(f"[Core {core_id}] Lỗi clone profile: {e}. Vẫn tiếp tục chạy...")

    # Nếu có target_scene_id, luồng này chỉ chạy 1 lần duy nhất cho cảnh đó rồi tắt
    if target_scene_id is not None:
        print(f"[Core {core_id}] Bắt đầu chạy độc lập cho Scene ID: {target_scene_id}")
        session = SessionLocal()
        scene = session.query(Scene).filter_by(id=target_scene_id).first()
        if scene and scene.status == "Pending":
            scene.status = "Processing"
            session.commit()
            session.close()
            process_scene(target_scene_id, core_id)
        else:
            session.close()
        return

    print(f"[Core {core_id}] Đã khởi động cho Project ID: {project_id}!")
    try:
        from build_config import IS_TRIAL
    except ImportError:
        IS_TRIAL = False
        
    try:
        from license_manager import check_license
        # Khóa toàn cục để chống race condition khi nhiều luồng cùng tranh 1 Cảnh
        import threading
        if not hasattr(worker_loop, "db_lock"):
            worker_loop.db_lock = threading.Lock()
            
        while system_state.get("is_running", True):
            session = SessionLocal()
            
            if IS_TRIAL:
                from build_config import MAX_TRIAL_VIDEOS
                try:
                    from license_manager import get_trial_quota
                    completed_count = get_trial_quota()
                except ImportError:
                    completed_count = 0
                if completed_count >= MAX_TRIAL_VIDEOS:
                    print(f"[Core {core_id}] Bản Trial đã đạt giới hạn {MAX_TRIAL_VIDEOS} video. Dừng luồng.")
                    try:
                        import shutil
                        user_data_dir = os.path.join(get_runtime_path(), "user_data")
                        if os.path.exists(user_data_dir):
                            shutil.rmtree(user_data_dir, ignore_errors=True)
                            print(f"[Core {core_id}] Đã tự động xóa dữ liệu đăng nhập do hết Trial!")
                    except:
                        pass
                    session.close()
                    break
                    
            if not IS_TRIAL:
                valid, msg, _ = check_license()
                if not valid:
                    session.close()
                    raise Exception(f"Bản quyền không hợp lệ: {msg}")
            scene_id = None
            
            with worker_loop.db_lock:
                # Lấy 1 scene Pending và lock nó bằng cách đổi sang Processing
                scene = session.query(Scene).filter_by(status="Pending", project_id=project_id).order_by(Scene.order_index.asc(), Scene.id.asc()).first()
                if scene:
                    scene.status = "Processing"
                    scene_id = scene.id
                    session.commit()
            
            session.close()
            
            if scene_id is not None:
                print(f"[Core {core_id}] Đang xử lý Scene ID: {scene_id}")
                process_scene(scene_id, core_id)
            else:
                # Hết việc, thoát khỏi vòng lặp thay vì chờ
                print(f"[Core {core_id}] Đã hết cảnh Pending, tự động tắt luồng.")
                break
    except Exception as e:
        print(f"[Core {core_id}] Vòng lặp ngắt do lỗi: {e}")
    finally:
        system_state["active_cores"] -= 1
        if system_state["active_cores"] <= 0:
            system_state["active_cores"] = 0
            system_state["is_running"] = False
        print(f"[Core {core_id}] Đã dừng!")