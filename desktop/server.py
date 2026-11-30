# -*- coding: utf-8 -*-
"""
华勤 PLM 规格书批量下载 Web 工具 - 后端
支持两种运行方式：
  1) 源码运行：python server.py
  2) 打包运行：PyInstaller 生成的 exe（资源在 sys._MEIPASS，可写数据在 exe 同目录）
"""
import asyncio, os, re, base64, json, threading, queue, uuid, sys, time, socket, webbrowser
from urllib.parse import urljoin
from playwright.async_api import async_playwright

from flask import Flask, request, jsonify, Response, send_from_directory

# ---------------------------------------------------------------- 路径适配
FROZEN = getattr(sys, "frozen", False)   # 是否运行在 PyInstaller 打包环境中


def resource_path(name):
    """只读资源目录（打包后资源解压到 sys._MEIPASS）"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def data_dir():
    """可写数据目录（打包后为 exe 所在目录，保证 session.json 长期有效）"""
    if FROZEN:
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


APP_DIR = data_dir()
STATIC_DIR = resource_path("static")
SESSION_FILE = os.path.join(APP_DIR, "session.json")
LOG_FILE = os.path.join(APP_DIR, "运行日志.log")
BASE_URL = "http://plm.huaqin.com"


class _Tee:
    """无控制台窗口时把 print 输出同时写入日志文件"""

    def __init__(self, stream, path):
        self.stream = stream
        self.file = open(path, "a", encoding="utf-8", buffering=1)

    def write(self, s):
        try:
            self.stream.write(s)
        except Exception:
            pass
        try:
            self.file.write(s)
        except Exception:
            pass

    def flush(self):
        for f in (self.stream, self.file):
            try:
                f.flush()
            except Exception:
                pass


def setup_logging():
    """打包运行且无控制台时，将输出重定向到日志文件"""
    if not FROZEN:
        return
    try:
        if sys.stdout is None or not hasattr(sys.stdout, "write"):
            sys.stdout = _Tee(open(os.devnull, "w"), LOG_FILE)
        elif sys.stdout is not sys.__stdout__:
            pass
        else:
            sys.stdout = _Tee(sys.stdout, LOG_FILE)
        if sys.stderr is None or not hasattr(sys.stderr, "write"):
            sys.stderr = sys.stdout
        else:
            sys.stderr = _Tee(sys.stderr, LOG_FILE)
    except Exception:
        pass


def setup_browser_path():
    """让打包后的 exe 能找到 Chromium。

    PyInstaller 打包后 playwright 会去解压目录里的 .local-browsers 找浏览器（必然找不到），
    因此显式指定浏览器目录，优先级：
      1) 环境变量已指定 → 尊重
      2) exe 同级的 browsers 文件夹（便携用法，可整包拷贝）
      3) 本机用户缓存 %LOCALAPPDATA%\\ms-playwright（playwright install 的默认位置）
    """
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return
    candidates = [os.path.join(APP_DIR, "browsers")]
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    candidates.append(os.path.join(local, "ms-playwright"))
    for path in candidates:
        if os.path.isdir(path):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = path
            return


def port_in_use(port, host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def open_browser_when_ready(url, port):
    """后台线程：等端口就绪后打开浏览器"""
    for _ in range(80):          # 最多等 40 秒
        time.sleep(0.5)
        if port_in_use(port):
            try:
                webbrowser.open(url)
            except Exception:
                pass
            return

app = Flask(__name__)

# 任务存储
TASKS = {}          # task_id -> {"queue": Queue, "stop": threading.Event}
STOP_EVENTS = {}    # task_id -> threading.Event

DEFAULT_SKIP_KEYWORDS = (
    "可靠性,reliability,测试报告,测试数据,测试验证,验证报告,test report,test_report,verification,"
    "熔断,fuse,申请原因,模板,template,调试报告,验料数据,物料信息,谐波数据,开关数据,"
    "单体测试,单体验证,三温数据,datasheet info,封装图纸,BOM"
)


# ---------------------------------------------------------------- 工具函数
def is_login_url(url):
    low = url.lower()
    if "downLoadCISFiles" in low:
        return False
    return any(k in low for k in ("sso", "login", "auth", "password", "signon"))


def sanitize_filename(name):
    safe = re.sub(r'[\\/*?:"<>|]', "_", name).strip()
    if not re.search(r"\.(pdf|doc|docx|xls|xlsx|ppt|pptx)$", safe, re.I):
        safe += ".pdf"
    return safe[:220]


def verify_pdf(filepath):
    try:
        sz = os.path.getsize(filepath)
        if sz < 500:
            return False, "文件太小"
        with open(filepath, "rb") as f:
            if f.read(5) != b"%PDF-":
                return False, "非PDF文件头"
            f.seek(max(0, sz - 2048))
            if b"%%EOF" not in f.read():
                return False, "缺少%%EOF(下载不完整)"
        return True, "有效"
    except Exception as e:
        return False, str(e)


# ---------------------------------------------------------------- 登录
async def find_login_fields(page):
    """跨 frame 查找【可见、可编辑】的账号框和密码框。

    很多 SSO 页面会放置多套输入框（隐藏的镜像框、不可见占位框等），
    只按 type 找第一个会选到隐藏框导致 fill 超时，因此必须校验可见性。
    返回 (frame, username_loc, password_loc)，找不到返回 (None, None, None)。
    """
    for fr in page.frames:
        try:
            inputs = await fr.locator("input").all()
        except Exception:
            continue
        if not inputs:
            continue
        user_el = None
        pwd_el = None
        for inp in inputs:
            try:
                itype = (await inp.get_attribute("type") or "").lower()
                if itype not in ("text", "email", "tel", "password"):
                    continue
                if not await inp.is_visible():
                    continue
                if not await inp.is_editable():
                    continue
                if itype == "password":
                    if pwd_el is None:
                        pwd_el = inp
                elif user_el is None:
                    user_el = inp
            except Exception:
                continue
        if user_el is not None and pwd_el is not None:
            return fr, user_el, pwd_el
    return None, None, None


async def click_login(page, pwd_el):
    """触发登录提交：优先点精确文本"登录"的可见元素，再试常见选择器，最后回车。"""
    # 1) 精确文本"登录/登 录"（引号表示整段文本完全等于，避免误中外层容器）
    for txt in ("登录", "登 录", "Login", "登 录"):
        try:
            el = page.locator(f'text="{txt}"').first
            if await el.count() > 0 and await el.is_visible():
                await el.click()
                return True
        except Exception:
            continue
    # 2) 常见表单/按钮结构
    for sel in ("#loginForm .login-btn", "#loginForm button[type=submit]",
                ".login-btn", "button[type=submit]", "input[type=submit]",
                "#loginBtn", "#btnLogin", "#login-button", ".btn-login"):
        try:
            el = page.locator(sel).first
            if await el.count() > 0 and await el.is_visible():
                await el.click()
                return True
        except Exception:
            continue
    # 3) 兜底：回车
    try:
        await pwd_el.press("Enter")
        return True
    except Exception:
        return False


async def try_auto_login(page, username, password, emit):
    """在登录页自动填入账号密码并提交（只操作可见输入框）"""
    fr, user_el, pwd_el = await find_login_fields(page)
    if user_el is None or pwd_el is None:
        emit("log", "未找到可见的账号/密码输入框，自动登录失败，请手动登录")
        return False

    try:
        await user_el.fill(username)
        await pwd_el.fill(password)
        emit("log", "已填入账号密码，尝试登录...")
    except Exception as e:
        emit("log", f"填写账号失败: {e}")
        return False

    clicked = await click_login(page, pwd_el)
    if not clicked:
        emit("log", "未找到登录按钮，自动登录失败，请手动登录")
        return False
    return True


async def ensure_login(browser, context, username, password, emit, stop_event=None):
    """确保会话有效，必要时自动/手动登录。返回 True 表示已就绪。"""
    page = await context.new_page()
    probe_url = f"{BASE_URL}/Windchill/netmarkets/jsp/ext/huaqin/downLoadCISFiles.jsp?number=PROBE"
    try:
        await page.goto(probe_url, wait_until="networkidle", timeout=30000)
    except Exception:
        pass
    await page.wait_for_timeout(500)

    if not is_login_url(page.url):
        await context.storage_state(path=SESSION_FILE)
        emit("log", "会话有效，无需登录")
        await page.close()
        return True

    # 需要登录
    emit("log", f"检测到登录页: {page.url[:100]}")
    auto_ok = False
    if username and password:
        auto_ok = await try_auto_login(page, username, password, emit)
        if auto_ok:
            try:
                await page.wait_for_url(lambda u: not is_login_url(u), timeout=40000)
                auto_ok = True
                emit("log", "自动登录成功")
            except Exception:
                auto_ok = False

    if not auto_ok:
        emit("manual_login", "会话已失效且无法自动登录。请在主窗口填写账号密码后重新运行；浏览器保持隐藏。")

    # 轮询等待登录完成
    deadline = asyncio.get_event_loop().time() + 240
    while asyncio.get_event_loop().time() < deadline:
        if stop_event is not None and stop_event.is_set():
            emit("log", "已停止等待登录")
            await page.close()
            return False
        try:
            if not is_login_url(page.url):
                emit("log", "登录成功，会话已保存")
                await context.storage_state(path=SESSION_FILE)
                await page.close()
                return True
        except Exception:
            pass
        await asyncio.sleep(1)

    emit("log", "等待登录超时（4分钟）")
    await page.close()
    return False


# ---------------------------------------------------------------- 下载
async def download_one(context, href, dest, code, emit):
    """三路兜底下载"""
    page = await context.new_page()
    try:
        # 方式1: expect_download
        try:
            async with page.expect_download(timeout=15000) as info:
                await page.goto(href, wait_until="commit", timeout=30000)
            d = await info.value
            await d.save_as(dest)
            return os.path.exists(dest) and os.path.getsize(dest) > 500
        except Exception:
            pass

        # 方式2: route 拦截
        body = None
        async def route_fn(route):
            nonlocal body
            rurl = route.request.url
            if not rurl.startswith(("http://", "https://")):
                await route.continue_()
                return
            if rurl == href or ("servlet" in rurl and "Download" in rurl):
                resp = await route.fetch()
                body = await resp.body()
                await route.fulfill(response=resp)
            else:
                await route.continue_()

        await page.route("**/*", route_fn)
        try:
            await page.goto(href, wait_until="load", timeout=30000)
            await page.wait_for_timeout(2000)
        except Exception:
            pass
        await page.unroute("**/*", route_fn)

        if body and len(body) > 500 and (body[:5] == b"%PDF-" or body[:2] == b"PK"):
            with open(dest, "wb") as f:
                f.write(body)
            return True

        # 方式3: fetch 兜底
        try:
            result = await page.evaluate("""async (url) => {
                const r = await fetch(url);
                const buf = await r.arrayBuffer();
                const arr = new Uint8Array(buf);
                let s = '';
                for (let i = 0; i < arr.length; i++) s += String.fromCharCode(arr[i]);
                return btoa(s);
            }""", page.url)
            b = base64.b64decode(result)
            if len(b) > 500:
                with open(dest, "wb") as f:
                    f.write(b)
                return True
        except Exception:
            pass
        return False
    finally:
        await page.close()


async def launch_browser(p, headless=False):
    """按可用性依次尝试启动浏览器，保证在没装 Playwright 浏览器的电脑上也能用。

    顺序：
      1) Playwright 自带 Chromium（本机已 playwright install，或 exe 同级有 browsers 文件夹）
      2) 系统内置 Microsoft Edge（Win10/11 默认自带，换机无需任何安装）
      3) 系统已装的 Google Chrome
    返回 (browser, 引擎名)
    """
    problems = []
    try:
        return await p.chromium.launch(headless=headless), "Chromium"
    except Exception as e:
        problems.append(f"Chromium: {str(e).splitlines()[0]}")
    for channel, label in (("msedge", "Microsoft Edge（系统自带）"), ("chrome", "Google Chrome")):
        try:
            return await p.chromium.launch(channel=channel, headless=headless), label
        except Exception as e:
            problems.append(f"{channel}: {str(e).splitlines()[0]}")
    raise RuntimeError(
        "未找到可用浏览器。请确认本机装有 Edge/Chrome，"
        "或在 exe 同级放置 browsers 文件夹（从已安装的电脑复制 ms-playwright）。"
        " 详细原因: " + " | ".join(problems)
    )


async def run_task(task_id, params, emit, stop_event):
    """异步执行整个下载任务"""
    codes = params["codes"]
    username = params["username"]
    password = params["password"]
    output_dir = params["output_dir"]
    concurrency = params.get("concurrency", 8)
    filter_on = params.get("filter", True)
    per_code_folder = params.get("per_code_folder", True)
    skip_keywords = params.get("skip_keywords", DEFAULT_SKIP_KEYWORDS)
    use_session = params.get("use_session", True)
    folder_names = params.get("folder_names") or {}
    headless = params.get("headless", False)

    skip_list = [k.strip() for k in skip_keywords.split(",") if k.strip()]

    def is_spec(name):
        if not filter_on:
            return True
        low = name.lower()
        for kw in skip_list:
            if kw.lower() in low:
                return False
        return True

    async with async_playwright() as p:
        browser, engine = await launch_browser(p, headless=headless)
        emit("log", f"浏览器引擎: {engine}")
        context = await browser.new_context(
            storage_state=SESSION_FILE if (use_session and os.path.exists(SESSION_FILE)) else None,
            accept_downloads=True
        )

        # 登录
        ok = await ensure_login(browser, context, username, password, emit, stop_event)
        if not ok:
            await browser.close()
            emit("log", "登录失败，任务终止")
            return

        sem = asyncio.Semaphore(concurrency)
        lock = asyncio.Lock()
        stats = {"ok": 0, "exist": 0, "skip": 0, "fail": 0, "empty": 0, "done": 0}

        async def process_one(code):
            async with sem:
                if stop_event.is_set():
                    return
                page = await context.new_page()
                try:
                    url = f"{BASE_URL}/Windchill/netmarkets/jsp/ext/huaqin/downLoadCISFiles.jsp?number={code}"
                    try:
                        await page.goto(url, wait_until="networkidle", timeout=30000)
                    except Exception:
                        pass
                    await page.wait_for_timeout(800)

                    # 会话中途失效处理
                    if is_login_url(page.url):
                        emit("log", f"[{code}] 会话失效，尝试重新登录...")
                        try:
                            await page.wait_for_url(lambda u: not is_login_url(u), timeout=120000)
                        except Exception:
                            async with lock:
                                stats["fail"] += 1
                                stats["done"] += 1
                            emit("code", code, "fail", "重新登录超时")
                            return
                        try:
                            await page.goto(url, wait_until="networkidle", timeout=30000)
                        except Exception:
                            pass

                    await context.storage_state(path=SESSION_FILE)

                    content = await page.content()
                    if "没有查询到" in content or "没有查询" in content:
                        async with lock:
                            stats["empty"] += 1
                            stats["done"] += 1
                        emit("code", code, "empty", "PLM 无数据")
                        return

                    # 收集链接
                    links = []
                    for l in await page.locator("a").all():
                        h = await l.get_attribute("href")
                        t = (await l.inner_text()).strip()
                        if h and t and ("servlet" in h.lower() or "Download" in h.lower()):
                            if not h.startswith("http"):
                                h = urljoin(BASE_URL, h)
                            links.append((t, h))
                    if not links:
                        for l in await page.locator("a").all():
                            h = await l.get_attribute("href")
                            t = (await l.inner_text()).strip()
                            if h and t and h != "#" and len(t) > 3 and "javascript" not in h:
                                if not h.startswith("http"):
                                    h = urljoin(BASE_URL, h)
                                links.append((t, h))
                    if not links:
                        async with lock:
                            stats["empty"] += 1
                            stats["done"] += 1
                        emit("code", code, "empty", "无下载链接")
                        return

                    # 过滤
                    spec_links = [(t, h) for t, h in links if is_spec(t)]
                    skipped = len(links) - len(spec_links)
                    if skipped:
                        async with lock:
                            stats["skip"] += skipped
                        emit("log", f"[{code}] 跳过 {skipped} 个非规格书")

                    if not spec_links:
                        async with lock:
                            stats["empty"] += 1
                            stats["done"] += 1
                        emit("code", code, "empty", "均为非规格书")
                        return

                    # 目标文件夹
                    folder_name = folder_names.get(code, code)
                    sub_dir = os.path.join(output_dir, folder_name) if per_code_folder else output_dir
                    os.makedirs(sub_dir, exist_ok=True)

                    saved = 0
                    for txt, href in spec_links:
                        if stop_event.is_set():
                            break
                        safe = sanitize_filename(txt)
                        dest = os.path.join(sub_dir, f"{code}_{safe}")

                        if os.path.exists(dest) and os.path.getsize(dest) > 500:
                            async with lock:
                                stats["exist"] += 1
                                saved += 1
                            continue

                        ok_dl = await download_one(context, href, dest, code, emit)
                        if ok_dl:
                            valid, _ = verify_pdf(dest)
                            if valid:
                                async with lock:
                                    stats["ok"] += 1
                                    saved += 1
                                sz = os.path.getsize(dest) // 1024
                                emit("log", f"[{code}] 下载成功 ({sz}KB): {os.path.basename(dest)[:70]}")
                            else:
                                async with lock:
                                    stats["fail"] += 1
                                emit("log", f"[{code}] PDF校验失败，已删除: {os.path.basename(dest)[:70]}")
                                try:
                                    os.remove(dest)
                                except Exception:
                                    pass
                        else:
                            async with lock:
                                stats["fail"] += 1
                            emit("log", f"[{code}] 下载失败: {os.path.basename(dest)[:70]}")
                            try:
                                if os.path.exists(dest):
                                    os.remove(dest)
                            except Exception:
                                pass

                    async with lock:
                        stats["done"] += 1
                    emit("code", code, "ok", f"完成 ({saved} 文件)")
                finally:
                    await page.close()

        tasks = [process_one(c) for c in codes]
        await asyncio.gather(*tasks)
        await browser.close()

        emit("summary", "", "", json.dumps(stats, ensure_ascii=False))


# ---------------------------------------------------------------- HTTP API
@app.route("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.route("/static/<path:filename>")
def static_files(filename):
    return send_from_directory(STATIC_DIR, filename)


@app.route("/api/drives")
def api_drives():
    """列出 Windows 盘符"""
    import string
    drives = []
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        if os.path.exists(root):
            drives.append(root)
    return jsonify(drives)


@app.route("/api/browse")
def api_browse():
    """浏览服务器目录"""
    path = request.args.get("path", "") or ""
    result = {"path": "", "parent": None, "dirs": []}
    if not path:
        return jsonify(result)
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        path = os.path.dirname(path)
    result["path"] = path
    parent = os.path.dirname(path)
    if parent and parent != path:
        result["parent"] = parent
    try:
        items = sorted(os.listdir(path))
        result["dirs"] = [i for i in items if os.path.isdir(os.path.join(path, i))]
    except Exception:
        pass
    return jsonify(result)


@app.route("/api/start", methods=["POST"])
def api_start():
    data = request.get_json(force=True)
    codes = data.get("codes", "")
    codes = [c.strip().upper() for c in codes.splitlines() if c.strip()]
    # 去重保序
    seen = set()
    codes = [c for c in codes if not (c in seen or seen.add(c))]

    if not codes:
        return jsonify({"error": "请输入至少一个华勤料号"}), 400
    if not data.get("output_dir"):
        return jsonify({"error": "请选择输出文件夹"}), 400

    task_id = uuid.uuid4().hex[:12]
    q = queue.Queue()
    stop_evt = threading.Event()
    TASKS[task_id] = q
    STOP_EVENTS[task_id] = stop_evt

    params = {
        "codes": codes,
        "username": data.get("username", "").strip(),
        "password": data.get("password", ""),
        "output_dir": data.get("output_dir", "").strip(),
        "concurrency": min(max(int(data.get("concurrency", 8)), 1), 16),
        "filter": bool(data.get("filter", True)),
        "per_code_folder": bool(data.get("per_code_folder", True)),
        "skip_keywords": data.get("skip_keywords", DEFAULT_SKIP_KEYWORDS),
        "use_session": bool(data.get("use_session", True)),
    }

    def emit(type_, msg="", code="", extra=""):
        q.put(json.dumps({"type": type_, "msg": msg, "code": code, "extra": extra},
                          ensure_ascii=False))

    def worker():
        try:
            asyncio.run(run_task(task_id, params, emit, stop_evt))
        except Exception as e:
            emit("error", "", "", str(e))
        finally:
            q.put(None)  # 结束标记

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    return jsonify({"task_id": task_id, "total": len(codes)})


@app.route("/api/stop", methods=["POST"])
def api_stop():
    data = request.get_json(force=True) or {}
    tid = data.get("task_id", "")
    if tid in STOP_EVENTS:
        STOP_EVENTS[tid].set()
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "任务不存在"})


@app.route("/api/events/<task_id>")
def api_events(task_id):
    if task_id not in TASKS:
        return jsonify({"error": "任务不存在"}), 404
    q = TASKS[task_id]

    def gen():
        while True:
            try:
                item = q.get(timeout=15)
            except queue.Empty:
                yield ": keep-alive\n\n"
                continue
            if item is None:
                yield "event: end\ndata: {}\n\n"
                TASKS.pop(task_id, None)
                STOP_EVENTS.pop(task_id, None)
                return
            yield f"data: {item}\n\n"

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _selftest():
    """打包自检：验证 Flask 与 Playwright(Chromium) 在打包环境中均可用"""
    ok = True
    try:
        from importlib.metadata import version as _ver
        print(f"[OK] Flask {_ver('flask')}")
    except Exception as e:
        ok = False
        print(f"[FAIL] Flask 不可用: {e}")
    try:
        print(f"[OK] 静态资源: {os.path.isfile(os.path.join(STATIC_DIR, 'index.html'))}")
    except Exception as e:
        ok = False
        print(f"[FAIL] 静态资源缺失: {e}")

    async def _check():
        async with async_playwright() as p:
            browser, engine = await launch_browser(p, headless=True)
            page = await browser.new_page()
            await page.set_content("<h1>ok</h1>")
            txt = await page.inner_text("h1")
            await browser.close()
            return txt, engine

    try:
        txt, engine = asyncio.run(_check())
        print(f"[OK] 浏览器可用: {engine} (渲染结果: {txt})")
    except Exception as e:
        ok = False
        print(f"[FAIL] Playwright 不可用: {e}")

    print("SELFTEST_RESULT=" + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    setup_browser_path()
    setup_logging()

    if "--selftest" in sys.argv:
        sys.exit(_selftest())

    port = int(os.environ.get("PORT", "8787"))
    url = f"http://127.0.0.1:{port}"

    # 已在运行（例如重复双击 exe）→ 直接打开页面即可
    if port_in_use(port):
        print(f"检测到服务已在运行，直接打开 {url}")
        webbrowser.open(url)
        sys.exit(0)

    print(f"华勤PLM规格书下载工具已启动: {url}")
    print(f"日志文件: {LOG_FILE}")

    if os.environ.get("PLM_NO_BROWSER") != "1":
        threading.Thread(target=open_browser_when_ready, args=(url, port), daemon=True).start()

    app.run(host="127.0.0.1", port=port, threaded=True, debug=False)
