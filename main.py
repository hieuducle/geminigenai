from fastapi import FastAPI, Request, Form, BackgroundTasks
import httpx
import asyncio
from build_config import IS_TRIAL, MAX_TRIAL_VIDEOS, APP_MODE, SERVER_URL
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
import os
import glob
import re
import threading
import subprocess
import uuid
from typing import List
from models import SessionLocal, Scene, Project
if APP_MODE != "CLIENT":
    from geminigen_worker import worker_loop, system_state
else:
    system_state = {"is_running": False, "active_cores": 0}
from license_manager import check_license
from machine_id import get_machine_id

import sys
try:
    from build_config import IS_TRIAL, MAX_TRIAL_VIDEOS
except ImportError:
    IS_TRIAL = False
    MAX_TRIAL_VIDEOS = 5

def get_base_path():
    if getattr(sys, 'frozen', False):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))

def get_runtime_path():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

base_path = get_base_path()
static_dir = os.path.join(base_path, "static")
templates_dir = os.path.join(base_path, "templates")

if not os.path.exists(static_dir):
    os.makedirs(static_dir)

app = FastAPI()

@app.on_event("startup")
def startup_event():
    if APP_MODE != "CLIENT":
        from browser_server import start_cdp_server
        start_cdp_server()

app.mount("/static", StaticFiles(directory=static_dir), name="static")
templates = Jinja2Templates(directory=templates_dir)

@app.get("/api/license_status")
async def get_license_status():
    valid, msg, payload = check_license()
    return {
        "valid": valid,
        "message": msg,
        "payload": payload,
        "machine_id": get_machine_id()
    }

@app.on_event("startup")
async def startup_event():
    session = SessionLocal()
    try:
        stuck_scenes = session.query(Scene).filter_by(status="Processing").all()
        for scene in stuck_scenes:
            scene.status = "Error"
            scene.error_msg = "Tiến trình bị ngắt đột ngột khi đang chạy (tắt app). Vui lòng thử lại."
        session.commit()
    except Exception as e:
        print(f"Lỗi khi dọn dẹp DB lúc khởi động: {e}")
    finally:
        session.close()

    # Suppress noisy ConnectionResetError logs in Windows asyncio
    import asyncio
    try:
        loop = asyncio.get_running_loop()
        default_handler = loop.get_exception_handler()
        def custom_exception_handler(loop, context):
            exc = context.get("exception")
            if isinstance(exc, ConnectionResetError) and getattr(exc, 'winerror', None) == 10054:
                return # Ignore WinError 10054
            if default_handler:
                default_handler(loop, context)
            else:
                loop.default_exception_handler(context)
        loop.set_exception_handler(custom_exception_handler)
    except Exception:
        pass

@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return templates.TemplateResponse(
        request=request, 
        name="index.html", 
        context={"request": request, "system_state": system_state, "is_trial": IS_TRIAL}
    )

@app.get("/api/projects")
async def get_projects():
    session = SessionLocal()
    projects = session.query(Project).all()
    result = []
    for p in projects:
        result.append({
            "id": p.id,
            "name": p.name,
            "project_type": p.project_type,
            "aspect_ratio": p.aspect_ratio,
            "resolution": p.resolution
        })
    session.close()
    return {"projects": result}

@app.post("/api/update_project_settings")
async def update_project_settings(project_id: int = Form(...), aspect_ratio: str = Form(...), resolution: str = Form(...)):
    session = SessionLocal()
    p = session.query(Project).filter_by(id=project_id).first()
    if p:
        p.aspect_ratio = aspect_ratio
        p.resolution = resolution
        session.commit()
    session.close()
    return {"success": True}

@app.post("/api/projects")
async def create_project(name: str = Form(...), project_type: str = Form("image")):
    session = SessionLocal()
    existing = session.query(Project).filter_by(name=name).first()
    if existing:
        session.close()
        return {"success": False, "error": "Tên dự án đã tồn tại."}
    
    project = Project(name=name, project_type=project_type)
    session.add(project)
    session.commit()
    project_id = project.id
    session.close()
    return {"success": True, "project_id": project_id}

@app.post("/api/delete_project")
async def delete_project(project_id: int = Form(...)):
    session = SessionLocal()
    project = session.query(Project).filter_by(id=project_id).first()
    if not project:
        session.close()
        return {"success": False, "error": "Không tìm thấy dự án."}
    
    safe_project_name = "".join(c for c in project.name if c.isalnum() or c in (' ', '_', '-')).strip()
    
    session.delete(project)
    session.commit()
    session.close()
    
    import shutil
    base_dir = get_runtime_path()
    output_dir = os.path.join(base_dir, "output", safe_project_name)
    if os.path.exists(output_dir):
        shutil.rmtree(output_dir, ignore_errors=True)
        
    return {"success": True}

@app.post("/api/scan")
async def scan_directory(folder_path: str = Form(...), project_id: int = Form(...)):
    if not os.path.isdir(folder_path):
        return JSONResponse({"success": False, "error": "Thư mục không tồn tại."})
    
    # Tìm các file ảnh (png, jpg, jpeg, webp)
    extensions = ('*.png', '*.jpg', '*.jpeg', '*.webp')
    files = []
    for ext in extensions:
        files.extend(glob.glob(os.path.join(folder_path, ext)))
        
    # Hàm Natural Sort (chia chuỗi thành các phần số và chữ để so sánh)
    def natural_sort_key(s):
        return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', s)]
    
    files.sort(key=natural_sort_key)
    
    session = SessionLocal()
    
    # Lấy order_index lớn nhất hiện tại của Project
    max_order = session.query(Scene).filter_by(project_id=project_id).order_by(Scene.order_index.desc()).first()
    current_order = (max_order.order_index + 1) if max_order else 0

    added = 0
    for file_path in files:
        # Kiểm tra xem đã có trong DB chưa
        existing = session.query(Scene).filter_by(image_path=file_path, project_id=project_id).first()
        if not existing:
            scene = Scene(image_path=file_path, project_id=project_id, order_index=current_order)
            session.add(scene)
            current_order += 1
            added += 1
    session.commit()
    session.close()
    
    return {"success": True, "added": added, "total_found": len(files)}

@app.post("/api/add_text_scenes")
async def add_text_scenes(project_id: int = Form(...), count: int = Form(...)):
    if count <= 0:
        return {"success": False, "error": "Số lượng cảnh phải lớn hơn 0"}
    
    session = SessionLocal()
    max_order = session.query(Scene).filter_by(project_id=project_id).order_by(Scene.order_index.desc()).first()
    current_order = (max_order.order_index + 1) if max_order else 0

    for _ in range(count):
        scene = Scene(image_path="TEXT_ONLY", project_id=project_id, order_index=current_order)
        session.add(scene)
        current_order += 1
        
    session.commit()
    session.close()
    
    return {"success": True, "added": count}

@app.post("/api/import_text_json")
async def import_text_json(project_id: int = Form(...), prompts_json: str = Form(...)):
    import json
    try:
        prompts = json.loads(prompts_json)
    except:
        return {"success": False, "error": "Định dạng JSON không hợp lệ."}
        
    session = SessionLocal()
    max_order = session.query(Scene).filter_by(project_id=project_id).order_by(Scene.order_index.desc()).first()
    current_order = (max_order.order_index + 1) if max_order else 0

    added = 0
    for prompt_text in prompts:
        scene = Scene(image_path="TEXT_ONLY", project_id=project_id, order_index=current_order, prompt=prompt_text)
        session.add(scene)
        current_order += 1
        added += 1
        
    session.commit()
    session.close()
    return {"success": True, "added": added}
@app.post("/api/update_prompt")
async def update_prompt(scene_id: int = Form(...), prompt: str = Form(...)):
    session = SessionLocal()
    scene = session.query(Scene).filter_by(id=scene_id).first()
    if scene:
        scene.prompt = prompt
        session.commit()
        success = True
    else:
        success = False
    session.close()
    return {"success": success}

@app.post("/api/retry")
async def retry_scene(scene_id: int = Form(...)):
    session = SessionLocal()
    scene = session.query(Scene).filter_by(id=scene_id).first()
    if scene:
        scene.status = "Pending"
        scene.error_msg = None
        session.commit()
        success = True
    else:
        success = False
    session.close()
    return {"success": success}

@app.post("/api/start")
async def start_workers(background_tasks: BackgroundTasks, cores: int = Form(1), project_id: int = Form(...)):
    if APP_MODE == "CLIENT":
        session = SessionLocal()
        pending_scenes = session.query(Scene).filter_by(status="Pending", project_id=project_id).all()
        error_scenes = session.query(Scene).filter_by(status="Error", project_id=project_id).all()
        scenes_to_run = pending_scenes + error_scenes
        
        for scene in scenes_to_run:
            scene.status = "Pending"
            scene.error_msg = None
            background_tasks.add_task(proxy_worker_loop, scene.id, project_id)
        session.commit()
        session.close()
        return {"success": True, "message": f"Đã gửi {len(scenes_to_run)} yêu cầu lên Server."}

    if not IS_TRIAL:
        valid, msg, _ = check_license()
        if not valid:
            return {"success": False, "error": f"Lỗi bản quyền: {msg}"}

    if system_state["is_running"]:
        return {"success": False, "error": "Hệ thống đang chạy."}
        
    user_data_dir = os.path.join(get_runtime_path(), "user_data")
    if not os.path.exists(user_data_dir):
        # Cố gắng bung file từ thư mục _internal (đã nén sẵn bởi PyInstaller)
        internal_data = os.path.join(get_base_path(), "user_data")
        if os.path.exists(internal_data) and IS_TRIAL:
            try:
                import shutil
                shutil.copytree(internal_data, user_data_dir)
            except:
                pass
                
    if not os.path.exists(user_data_dir):
        if IS_TRIAL:
            return {"success": False, "error": "Bản dùng thử đã hết hạn hoặc lỗi dữ liệu hệ thống!"}
        else:
            return {"success": False, "error": "Vui lòng 'Kết Nối Server' và thao tác ít nhất một lần trước khi Bắt Đầu!"}
    
    session = SessionLocal()
    
    if IS_TRIAL:
        # Kiểm tra quota từ Registry để chống xóa DB
        try:
            from license_manager import get_trial_quota
            completed_scenes = get_trial_quota()
        except ImportError:
            completed_scenes = 0
            
        if completed_scenes >= MAX_TRIAL_VIDEOS:
            try:
                import shutil
                user_data_dir = os.path.join(get_runtime_path(), "user_data")
                if os.path.exists(user_data_dir):
                    shutil.rmtree(user_data_dir, ignore_errors=True)
            except:
                pass
            session.close()
            return {"success": False, "error": f"Bản dùng thử đã hoàn thành {MAX_TRIAL_VIDEOS} video. Vui lòng liên hệ Admin để mua bản quyền!"}
            
    # Kiểm tra xem có cảnh nào cần chạy không (Pending hoặc Error)
    pending_count = session.query(Scene).filter(Scene.status.in_(["Pending", "Error"]), Scene.project_id == project_id).count()
    
    if pending_count == 0:
        session.close()
        return {"success": False, "error": "Tất cả các cảnh đã hoàn thành, không có việc gì để chạy!"}
        
    # Tự động biến tất cả các cảnh Error thành Pending để chạy lại
    error_scenes = session.query(Scene).filter_by(status="Error", project_id=project_id).all()
    for scene in error_scenes:
        scene.status = "Pending"
        scene.error_msg = None
    session.commit()
    session.close()
    
    system_state["is_running"] = True
    system_state["active_cores"] = cores
    
    for i in range(cores):
        t = threading.Thread(target=worker_loop, args=(i+1, project_id), daemon=True)
        t.start()
        
    return {"success": True, "message": f"Đã khởi động {cores} luồng cho dự án."}

@app.post("/api/stop")
async def stop_workers():
    system_state["is_running"] = False
    return {"success": True, "message": "Đã gửi lệnh dừng. Các luồng sẽ dừng sau khi hoàn thành công việc hiện tại."}

@app.post("/api/login_server")
async def api_login_server():
    def _run_login():
        from playwright.sync_api import sync_playwright
        base_dir = get_runtime_path()
        user_data_dir = os.path.join(base_dir, "user_data")
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch_persistent_context(
                    user_data_dir=user_data_dir,
                    headless=False,
                    channel="chrome",
                    args=['--disable-blink-features=AutomationControlled', '--start-maximized'],
                    no_viewport=True
                )
                page = browser.pages[0] if browser.pages else browser.new_page()
                page.goto("https://www.meta.ai/")
                try:
                    page.wait_for_event("close", timeout=0)
                except:
                    pass
                try:
                    browser.close()
                except:
                    pass
        except Exception as e:
            print("Login error:", e)

    t = threading.Thread(target=_run_login, daemon=True)
    t.start()
    return {"success": True, "message": "Đã mở cổng kết nối máy chủ. Vui lòng thao tác trên cửa sổ vừa bật lên, sau đó ĐÓNG CỬA SỔ ĐÓ LẠI để hoàn tất quá trình lưu trữ."}


from fastapi import UploadFile, File

@app.post("/api/remote/submit_task")
async def remote_submit_task(
    prompt: str = Form(""), 
    project_type: str = Form("image"),
    file: UploadFile = File(None)
):
    if APP_MODE != "SERVER":
        return {"success": False, "error": "Not a server"}
    session = SessionLocal()
    project = session.query(Project).filter_by(name="Remote Client Jobs").first()
    if not project:
        project = Project(name="Remote Client Jobs", project_type="image")
        session.add(project)
        session.commit()
    
    image_path = "placeholder"
    if file and file.filename:
        upload_dir = os.path.join(get_runtime_path(), "uploads", "remote")
        os.makedirs(upload_dir, exist_ok=True)
        image_path = os.path.join(upload_dir, f"{uuid.uuid4().hex[:8]}_{file.filename}")
        with open(image_path, "wb") as f:
            f.write(await file.read())
            
    scene = Scene(project_id=project.id, image_path=image_path, prompt=prompt, status="Pending")
    session.add(scene)
    session.commit()
    scene_id = scene.id
    project_id = project.id
    session.close()
    
    from geminigen_worker import worker_loop
    t = threading.Thread(target=worker_loop, args=(999000 + scene_id, project_id, scene_id), daemon=True)
    t.start()
    return {"success": True, "task_id": scene_id}

@app.get("/api/remote/status")
async def remote_status(task_id: int):
    session = SessionLocal()
    scene = session.query(Scene).filter_by(id=task_id).first()
    if not scene:
        session.close()
        return {"success": False, "error": "Not found"}
    status = scene.status
    error_msg = scene.error_msg
    video_url = scene.video_url
    session.close()
    return {"success": True, "status": status, "error_msg": error_msg, "video_url": video_url}

@app.get("/api/remote/download")
async def remote_download(task_id: int):
    session = SessionLocal()
    scene = session.query(Scene).filter_by(id=task_id).first()
    video_path = scene.video_path if scene else None
    session.close()
    if video_path and os.path.exists(video_path):
        from fastapi.responses import FileResponse
        return FileResponse(video_path, filename=os.path.basename(video_path))
    return {"success": False, "error": "File not ready"}

async def proxy_worker_loop(scene_id: int, project_id: int):
    session = SessionLocal()
    scene = session.query(Scene).filter_by(id=scene_id).first()
    if not scene:
        session.close()
        return
    scene.status = "Processing"
    session.commit()
    image_path = scene.image_path
    prompt = scene.prompt or ""
    project = scene.project
    project_type = project.project_type
    
    try:
        async with httpx.AsyncClient(timeout=60.0, headers={"ngrok-skip-browser-warning": "true"}) as client:
            files = None
            if os.path.exists(image_path) and project_type == "image":
                files = {'file': (os.path.basename(image_path), open(image_path, 'rb'), 'image/jpeg')}
            
            data = {'prompt': prompt, 'project_type': project_type}
            resp = await client.post(f"{SERVER_URL.rstrip('/')}/api/remote/submit_task", data=data, files=files)
            res_json = resp.json()
            if not res_json.get("success"):
                raise Exception(res_json.get("error", "Lỗi gửi yêu cầu lên Server"))
                
            remote_task_id = res_json["task_id"]
            scene.remote_task_id = str(remote_task_id)
            session.commit()
            
            while True:
                await asyncio.sleep(5)
                poll_resp = await client.get(f"{SERVER_URL.rstrip('/')}/api/remote/status?task_id={remote_task_id}")
                poll_data = poll_resp.json()
                status = poll_data.get("status")
                
                if status == "Error":
                    scene.status = "Error"
                    scene.error_msg = poll_data.get("error_msg", "Lỗi từ Server")
                    session.commit()
                    break
                elif status == "Completed":
                    video_url = poll_data.get("video_url")
                    if video_url and video_url.startswith("http"):
                        output_dir = os.path.join(get_runtime_path(), "output", f"project_{project_id}")
                        os.makedirs(output_dir, exist_ok=True)
                        vid_path = os.path.join(output_dir, f"remote_{remote_task_id}.mp4")
                        
                        down_resp = await client.get(video_url, timeout=300.0)
                        if down_resp.status_code == 200:
                            with open(vid_path, "wb") as f:
                                f.write(down_resp.content)
                            scene.status = "Completed"
                            scene.video_path = vid_path
                            session.commit()
                        else:
                            scene.status = "Error"
                            scene.error_msg = "Lỗi khi tải video từ Facebook"
                            session.commit()
                    else:
                        scene.status = "Error"
                        scene.error_msg = "Không nhận được link tải video"
                        session.commit()
                    break
                    
    except Exception as e:
        scene.status = "Error"
        scene.error_msg = str(e)
        session.commit()
    finally:
        session.close()

@app.get("/api/status")

async def get_status(project_id: int = 0):
    session = SessionLocal()
    if project_id > 0:
        scenes = session.query(Scene).filter_by(project_id=project_id).order_by(Scene.order_index.asc(), Scene.id.asc()).all()
    else:
        scenes = []
    data = []
    for s in scenes:
        data.append({
            "id": s.id,
            "image_path": s.image_path,
            "prompt": s.prompt,
            "status": s.status,
            "video_path": s.video_path,
            "error_msg": s.error_msg
        })
    session.close()
    return {"scenes": data, "is_running": system_state["is_running"], "active_cores": system_state["active_cores"]}

@app.post("/api/delete_scene")
async def delete_scene(scene_id: int = Form(...)):
    session = SessionLocal()
    scene = session.query(Scene).filter_by(id=scene_id).first()
    if scene:
        # Xóa file video tải về nếu có (tuỳ chọn)
        if scene.video_path and os.path.exists(scene.video_path):
            try:
                os.remove(scene.video_path)
            except:
                pass
        session.delete(scene)
        session.commit()
        success = True
    else:
        success = False
    session.close()
    return {"success": success}

@app.post("/api/reorder")
async def reorder_scenes(scene_ids: str = Form(...)):
    # scene_ids is a comma separated string: "1,4,2,3"
    ids = [int(x) for x in scene_ids.split(",") if x.strip()]
    session = SessionLocal()
    for index, sid in enumerate(ids):
        scene = session.query(Scene).filter_by(id=sid).first()
        if scene:
            scene.order_index = index
    session.commit()
    session.close()
    return {"success": True}

@app.post("/api/start_single")
async def start_single(background_tasks: BackgroundTasks, scene_id: int = Form(...)):
    if APP_MODE == "CLIENT":
        session = SessionLocal()
        scene = session.query(Scene).filter_by(id=scene_id).first()
        if not scene:
            session.close()
            return {"success": False, "error": "Không tìm thấy cảnh."}
        scene.status = "Pending"
        scene.error_msg = None
        project_id = scene.project_id
        session.commit()
        session.close()
        background_tasks.add_task(proxy_worker_loop, scene_id, project_id)
        return {"success": True, "message": "Đã gửi yêu cầu tạo video lên Server."}

    if not IS_TRIAL:
        valid, msg, _ = check_license()
        if not valid:
            return {"success": False, "error": f"Lỗi bản quyền: {msg}"}
            
    if IS_TRIAL:
        from license_manager import get_trial_quota
        count = get_trial_quota()
        if count >= MAX_TRIAL_VIDEOS:
            try:
                import shutil
                user_data_dir = os.path.join(get_runtime_path(), "user_data")
                if os.path.exists(user_data_dir):
                    shutil.rmtree(user_data_dir, ignore_errors=True)
            except:
                pass
            return {"success": False, "error": "Bản dùng thử đã hết hạn hoặc lỗi dữ liệu hệ thống!"}
            
    # Kiểm tra user_data cho phép chạy
    user_data_dir = os.path.join(get_runtime_path(), "user_data")
    if not os.path.exists(user_data_dir):
        # Cố gắng bung file từ thư mục _internal (đã nén sẵn bởi PyInstaller)
        internal_data = os.path.join(get_base_path(), "user_data")
        if os.path.exists(internal_data) and IS_TRIAL:
            try:
                import shutil
                shutil.copytree(internal_data, user_data_dir)
            except:
                pass
                
    if not os.path.exists(user_data_dir):
        if IS_TRIAL:
            return {"success": False, "error": "Bản dùng thử đã hết hạn hoặc lỗi dữ liệu hệ thống!"}
        else:
            return {"success": False, "error": "Vui lòng 'Kết Nối Server' và đăng nhập Facebook ít nhất một lần trước khi Bắt Đầu!"}

    session = SessionLocal()
    scene = session.query(Scene).filter_by(id=scene_id).first()
    if not scene:
        session.close()
        return {"success": False, "error": "Không tìm thấy cảnh."}
    
    scene.status = "Pending"
    scene.error_msg = None
    project_id = scene.project_id
    session.commit()
    session.close()
    
    # Khởi động 1 luồng duy nhất cho cảnh này (gán core_id = 999000 + scene_id để đảm bảo không trùng profile Playwright)
    unique_core_id = 999000 + scene_id
    t = threading.Thread(target=worker_loop, args=(unique_core_id, project_id, scene_id), daemon=True)
    t.start()
    return {"success": True, "message": "Đã bắt đầu tạo video cho cảnh này."}

def get_video_duration(file_path):
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", file_path]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        return float(res.stdout.strip())
    except Exception:
        return 0.0

@app.post("/api/merge")
async def merge_videos(project_id: int = Form(...), transition: str = Form("none")):
    session = SessionLocal()
    project = session.query(Project).filter_by(id=project_id).first()
    safe_project_name = "".join(c for c in project.name if c.isalnum() or c in (' ', '_', '-')).strip() if project else f"project_{project_id}"
    scenes = session.query(Scene).filter_by(project_id=project_id, status="Completed").order_by(Scene.order_index.asc()).all()
    session.close()
    
    valid_scenes = [s for s in scenes if s.video_path and os.path.exists(s.video_path)]
    if len(valid_scenes) < 2:
        return {"success": False, "error": "Cần ít nhất 2 video đã hoàn thành để gộp."}
        
    base_dir = get_runtime_path()
    output_dir = os.path.join(base_dir, "output", safe_project_name)
    os.makedirs(output_dir, exist_ok=True)
    
    list_path = os.path.join(output_dir, f"list_{project_id}_{uuid.uuid4().hex[:6]}.txt")
    final_output = os.path.join(output_dir, f"Full_Movie_{safe_project_name}_{uuid.uuid4().hex[:6]}.mp4")
    
    cmd = []
    
    if transition == "none":
        with open(list_path, 'w', encoding='utf-8') as f:
            for s in valid_scenes:
                safe_path = s.video_path.replace('\\', '/')
                f.write(f"file '{safe_path}'\n")
                    
        cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", 
            "-i", list_path, "-c", "copy", final_output
        ]
    else:
        # Xử lý hiệu ứng xfade (ví dụ fadewhite)
        inputs = []
        filter_complex = ""
        offset = 0.0
        duration = 0.3 # Thời lượng hiệu ứng flash
        
        durations = []
        for s in valid_scenes:
            inputs.extend(["-i", s.video_path])
            durations.append(get_video_duration(s.video_path))
            
        last_out = "0:v"
        for i in range(1, len(valid_scenes)):
            offset += durations[i-1] - duration
            out_name = f"v{i}"
            in_name = f"{i}:v"
            filter_complex += f"[{last_out}][{in_name}]xfade=transition={transition}:duration={duration}:offset={offset:.2f}[{out_name}];"
            last_out = out_name
            
        filter_complex = filter_complex.rstrip(";")
        cmd = ["ffmpeg", "-y"] + inputs + ["-filter_complex", filter_complex, "-map", f"[{last_out}]", "-c:v", "libx264", "-crf", "17", "-preset", "slow", "-pix_fmt", "yuv420p", "-an", final_output]
    
    try:
        process = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if process.returncode != 0:
            return {"success": False, "error": f"Lỗi FFmpeg: {process.stderr}"}
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        if os.path.exists(list_path):
            os.remove(list_path)
            
    return {"success": True, "merged_video": final_output}

@app.get("/api/check_merged")
async def check_merged(project_id: int):
    session = SessionLocal()
    project = session.query(Project).filter_by(id=project_id).first()
    if not project:
        session.close()
        return {"exists": False}
    
    safe_project_name = "".join(c for c in project.name if c.isalnum() or c in (' ', '_', '-')).strip()
    session.close()
    
    base_dir = get_runtime_path()
    output_dir = os.path.join(base_dir, "output", safe_project_name)
    
    if not os.path.exists(output_dir):
        return {"exists": False}
        
    merged_files = glob.glob(os.path.join(output_dir, "Full_Movie_*.mp4"))
    if not merged_files:
        return {"exists": False}
        
    # Lấy file mới nhất
    latest_file = max(merged_files, key=os.path.getmtime)
    return {"exists": True, "path": latest_file}

# Cung cấp endpoint để frontend load ảnh/video
from fastapi.responses import FileResponse
@app.get("/api/image")
async def get_image(path: str):
    if os.path.exists(path):
        return FileResponse(path)
    return HTMLResponse("Image not found", status_code=404)

@app.get("/api/video")
async def get_video(path: str):
    video_files = glob.glob(path) if path else []
    if video_files:
        return FileResponse(video_files[0], media_type="video/mp4")
    return JSONResponse(status_code=404, content={"error": "File not found"})

if __name__ == "__main__":
    import uvicorn
    import multiprocessing
    # Cần thiết cho PyInstaller khi dùng thư viện đa luồng
    multiprocessing.freeze_support()
    # Chạy ở port 8002 để không trùng với các dự án khác
    uvicorn.run(app, host="127.0.0.1", port=8005)
