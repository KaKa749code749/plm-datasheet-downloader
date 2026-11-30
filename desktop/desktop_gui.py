# -*- coding: utf-8 -*-
"""华勤 PLM 规格书批量下载 - 桌面版（无后台服务）。

双击 exe 后直接弹出原生窗口；不启动 Flask、不监听端口、不开本地网页。
复用 server.py 中已验证过的登录、筛选、下载和浏览器兜底逻辑。
"""
import asyncio
import json
import os
import queue
import re
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from playwright.async_api import async_playwright

from server import (
    DEFAULT_SKIP_KEYWORDS,
    data_dir,
    launch_browser,
    run_task,
    setup_browser_path,
    setup_logging,
)

CONFIG_FILE = os.path.join(data_dir(), "desktop_config.json")

DEFAULT_CONFIG = {
    "codes": "",
    "username": "",
    "output_dir": r"E:\13 器件规格" if os.path.isdir(r"E:\13 器件规格") else "",
    "concurrency": "8",
    "folder_mode": "每个料号单独文件夹",
    "filter": True,
    "use_session": True,
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def parse_codes(text):
    """返回 (料号列表, 料号->文件夹名)。备注用 Tab/逗号/竖线/双空格分隔。"""
    items = []
    names = {}
    seen = set()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"\t|\s{2,}|\s*[|｜,，]\s*", line, maxsplit=1)
        code = (parts[0] or "").strip().upper()
        remark = (parts[1] if len(parts) > 1 else "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        items.append(code)
        if remark:
            folder = re.sub(r'[\\/*?:"<>|]', "_", code + "_" + remark).strip()[:120]
            names[code] = folder
    return items, names


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = load_config()
        self.q = queue.Queue()
        self.stop_evt = threading.Event()
        self.worker = None
        self.running = False
        self.total = 0
        self.done = 0

        root.title("华勤 PLM 规格书批量下载（桌面版·无后台）")
        root.geometry("1080x720")
        root.minsize(940, 640)

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(120, self.drain)

    def _build_ui(self):
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)

        paned = ttk.PanedWindow(main, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(paned, width=470)
        right = ttk.Frame(paned, width=560)
        paned.add(left, weight=1)
        paned.add(right, weight=1)

        # ---------------- 左侧：输入 ----------------
        lf = ttk.LabelFrame(left, text="1. 料号列表", padding=10)
        lf.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        ttk.Label(
            lf,
            text="每行一个料号；可用 Tab / 逗号 / 竖线加备注，备注会拼进文件夹名",
            foreground="#555",
        ).pack(anchor=tk.W, pady=(0, 6))

        self.codes = tk.Text(lf, height=9, wrap=tk.WORD, font=("Consolas", 10))
        self.codes.pack(fill=tk.BOTH, expand=True)
        self.codes.insert(tk.END, self.cfg.get("codes", ""))

        login = ttk.LabelFrame(left, text="2. 登录（可留空，改为手动登录）", padding=10)
        login.pack(fill=tk.X, pady=(0, 10))
        row = ttk.Frame(login)
        row.pack(fill=tk.X)
        ttk.Label(row, text="账号", width=6).pack(side=tk.LEFT)
        self.user_var = tk.StringVar(value=self.cfg.get("username", ""))
        ttk.Entry(row, textvariable=self.user_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))
        ttk.Label(row, text="密码", width=6).pack(side=tk.LEFT)
        self.pwd_var = tk.StringVar(value="")
        ttk.Entry(row, textvariable=self.pwd_var, show="*").pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.session_var = tk.BooleanVar(value=bool(self.cfg.get("use_session", True)))
        ttk.Checkbutton(
            login, text="复用登录会话（浏览器隐藏运行；会话失效时请填账号密码）", variable=self.session_var
        ).pack(anchor=tk.W, pady=(8, 0))

        out = ttk.LabelFrame(left, text="3. 输出设置", padding=10)
        out.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(out, text="输出文件夹").pack(anchor=tk.W)
        outrow = ttk.Frame(out)
        outrow.pack(fill=tk.X, pady=(4, 8))
        self.out_var = tk.StringVar(value=self.cfg.get("output_dir", ""))
        ttk.Entry(outrow, textvariable=self.out_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(outrow, text="浏览…", command=self.browse_dir, width=8).pack(side=tk.LEFT)

        opt = ttk.Frame(out)
        opt.pack(fill=tk.X)
        ttk.Label(opt, text="并发", width=6).pack(side=tk.LEFT)
        self.conc_var = tk.StringVar(value=str(self.cfg.get("concurrency", "8")))
        ttk.Combobox(
            opt, textvariable=self.conc_var, values=["2", "4", "8", "12", "16"],
            state="readonly", width=6,
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Label(opt, text="文件夹", width=8).pack(side=tk.LEFT)
        self.folder_var = tk.StringVar(value=self.cfg.get("folder_mode", "每个料号单独文件夹"))
        ttk.Combobox(
            opt, textvariable=self.folder_var,
            values=["每个料号单独文件夹", "全部放同一文件夹"],
            state="readonly", width=20,
        ).pack(side=tk.LEFT)

        self.filter_var = tk.BooleanVar(value=bool(self.cfg.get("filter", True)))
        ttk.Checkbutton(
            out, text="只下载规格书（跳过可靠性/测试报告/模板/BOM 等）",
            variable=self.filter_var,
        ).pack(anchor=tk.W, pady=(10, 6))

        btns = ttk.Frame(out)
        btns.pack(fill=tk.X)
        self.start_btn = ttk.Button(btns, text="开始下载", command=self.start)
        self.start_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.stop_btn = ttk.Button(btns, text="停止", command=self.stop, state=tk.DISABLED, width=10)
        self.stop_btn.pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(out, textvariable=self.status_var, foreground="#1a73e8").pack(anchor=tk.W, pady=(8, 0))

        # ---------------- 右侧：进度 ----------------
        rf = ttk.LabelFrame(right, text="下载进度", padding=10)
        rf.pack(fill=tk.BOTH, expand=True)

        stats = ttk.Frame(rf)
        stats.pack(fill=tk.X, pady=(0, 8))
        self.stat_vars = {}
        for i, (key, label) in enumerate([
            ("ok", "成功料号"), ("exist", "已存在"), ("skip", "跳过附件"),
            ("fail", "失败"), ("empty", "无数据"), ("done", "完成数"),
        ]):
            cell = ttk.Frame(stats, relief=tk.GROOVE, padding=6)
            cell.grid(row=0, column=i, sticky="ew", padx=2)
            stats.columnconfigure(i, weight=1)
            v = tk.StringVar(value="0")
            ttk.Label(cell, textvariable=v, font=("Segoe UI", 16, "bold")).pack()
            ttk.Label(cell, text=label, foreground="#666").pack()
            self.stat_vars[key] = v

        self.progress = ttk.Progressbar(rf, mode="determinate", value=0)
        self.progress.pack(fill=tk.X, pady=(0, 8))

        logbar = ttk.Frame(rf)
        logbar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(logbar, text="日志").pack(side=tk.LEFT)
        ttk.Button(logbar, text="清空", command=self.clear_log, width=7).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(logbar, text="导出", command=self.export_log, width=7).pack(side=tk.RIGHT)

        self.log = tk.Text(rf, wrap=tk.WORD, font=("Consolas", 9), background="#0b1220", foreground="#d1d5db")
        self.log.pack(fill=tk.BOTH, expand=True)
        self.append_log("就绪。填写料号并选择输出文件夹后点击“开始下载”。")
        self.append_log("提示：浏览器隐藏运行；会话失效时请在上方填写账号密码，不会弹出浏览器窗口。")

    # ---------------- UI 操作 ----------------
    def browse_dir(self):
        d = filedialog.askdirectory(initialdir=self.out_var.get() or None)
        if d:
            self.out_var.set(d)

    def clear_log(self):
        self.log.delete("1.0", tk.END)

    def export_log(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("文本文件", "*.txt")],
            initialfile="PLM下载日志.txt",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log.get("1.0", tk.END))
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    def append_log(self, text):
        self.log.insert(tk.END, str(text) + "\n")
        self.log.see(tk.END)
        try:
            if int(self.log.index("end-1l").split(".")[0]) > 3000:
                self.log.delete("1.0", "1000.0")
        except Exception:
            pass

    def current_config(self):
        return {
            "codes": self.codes.get("1.0", tk.END),
            "username": self.user_var.get().strip(),
            "output_dir": self.out_var.get().strip(),
            "concurrency": self.conc_var.get(),
            "folder_mode": self.folder_var.get(),
            "filter": bool(self.filter_var.get()),
            "use_session": bool(self.session_var.get()),
        }

    def start(self):
        if self.running:
            return
        cfg = self.current_config()
        codes, folder_names = parse_codes(cfg["codes"])
        if not codes:
            messagebox.showwarning("缺少料号", "请至少输入一个料号。")
            return
        out_dir = cfg["output_dir"]
        if not out_dir:
            messagebox.showwarning("缺少输出目录", "请选择输出文件夹。")
            return
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as e:
            messagebox.showerror("输出目录不可用", str(e))
            return

        session_file = os.path.join(data_dir(), "session.json")
        if not os.path.exists(session_file) and not (cfg["username"] and self.pwd_var.get()):
            messagebox.showwarning(
                "需要登录信息",
                "浏览器将隐藏运行。首次使用或会话失效时，请在窗口内填写账号和密码。",
            )
            return

        save_config(cfg)
        self.cfg = cfg
        self.total = len(codes)
        self.done = 0
        self.progress["maximum"] = self.total
        self.progress["value"] = 0
        for v in self.stat_vars.values():
            v.set("0")
        self.stop_evt.clear()
        self.running = True
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.status_var.set("正在启动…")

        params = {
            "codes": codes,
            "folder_names": folder_names,
            "username": cfg["username"],
            "password": self.pwd_var.get(),
            "output_dir": out_dir,
            "concurrency": min(max(int(cfg["concurrency"] or 8), 1), 16),
            "filter": bool(cfg["filter"]),
            "per_code_folder": cfg["folder_mode"].startswith("每个"),
            "skip_keywords": DEFAULT_SKIP_KEYWORDS,
            "use_session": bool(cfg["use_session"]),
            "headless": True,
        }

        def emit(type_, msg="", code="", extra=""):
            self.q.put((type_, msg, code, extra))

        def worker():
            try:
                asyncio.run(run_task("desktop", params, emit, self.stop_evt))
            except Exception as e:
                emit("error", "", "", str(e))
            finally:
                emit("__done__", "", "", "")

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()
        self.append_log("开始处理 %d 个料号，输出目录：%s" % (self.total, out_dir))

    def stop(self):
        if not self.running:
            return
        self.stop_evt.set()
        self.status_var.set("正在停止…")
        self.append_log("已请求停止，正在等待当前任务收尾…")
        self.stop_btn.config(state=tk.DISABLED)

    def on_close(self):
        if self.running:
            if not messagebox.askyesno("确认退出", "任务正在运行，确定要停止并退出吗？"):
                return
            self.stop_evt.set()
        try:
            save_config(self.current_config())
        except Exception:
            pass
        self.root.destroy()

    # ---------------- 队列 -> UI ----------------
    def drain(self):
        try:
            while True:
                typ, msg, code, extra = self.q.get_nowait()
                self.handle_event(typ, msg, code, extra)
        except queue.Empty:
            pass
        self.root.after(120, self.drain)

    def handle_event(self, typ, msg, code, extra):
        if typ == "__done__":
            self.running = False
            self.start_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            self.status_var.set("已停止" if self.stop_evt.is_set() else "完成")
            return

        if typ == "log":
            self.append_log(msg)
            return

        if typ == "manual_login":
            self.append_log(msg)
            self.stop_evt.set()
            messagebox.showwarning(
                "需要重新登录",
                "会话已失效。请在窗口内填写账号密码后重新点击“开始下载”；浏览器不会弹出。",
            )
            return

        if typ == "error":
            self.append_log("错误：" + (extra or msg))
            return

        if typ == "code":
            # run_task 的 emit("code", 料号, 状态, 描述) 参数顺序
            status_map = {"ok": "完成", "fail": "失败", "empty": "无数据", "exist": "已存在"}
            self.append_log("[%s] %s：%s" % (msg, status_map.get(code, code), extra))
            self.done += 1
            self.progress["value"] = min(self.done, self.total)
            return

        if typ == "summary":
            try:
                stats = json.loads(extra)
                for k, v in stats.items():
                    if k in self.stat_vars:
                        self.stat_vars[k].set(str(v))
            except Exception:
                pass


def selftest():
    ok = True
    lines = []
    try:
        import tkinter  # noqa: F401
        lines.append("[OK] Tkinter 可用")
    except Exception as e:
        ok = False
        lines.append("[FAIL] Tkinter 不可用: %s" % e)

    async def check_browser():
        async with async_playwright() as p:
            browser, engine = await launch_browser(p, headless=True)
            page = await browser.new_page()
            await page.set_content("<h1>ok</h1>")
            txt = await page.inner_text("h1")
            await browser.close()
            return txt, engine

    try:
        txt, engine = asyncio.run(check_browser())
        lines.append("[OK] 浏览器可用: %s (渲染结果: %s)" % (engine, txt))
    except Exception as e:
        ok = False
        lines.append("[FAIL] 浏览器不可用: %s" % e)

    lines.append("SELFTEST_RESULT=" + ("PASS" if ok else "FAIL"))
    text = "\n".join(lines)
    print(text)
    try:
        with open(os.path.join(data_dir(), "selftest_result.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    return 0 if ok else 1


def gui_selftest():
    """构建一次界面后立即销毁，用来捕获布局参数错误。"""
    root = tk.Tk()
    try:
        App(root)
        root.update_idletasks()
    finally:
        root.destroy()
    print("GUI_SELFTEST=PASS")
    return 0


if __name__ == "__main__":
    setup_browser_path()
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--gui-selftest" in sys.argv:
        sys.exit(gui_selftest())
    setup_logging()
    root = tk.Tk()
    App(root)
    root.mainloop()
