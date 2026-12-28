"""Small desktop launcher. Reading and reviewing stay in the user's vault."""

import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

import customtkinter as ctk
from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP, TkinterDnD

from .config import DEFAULT_CONFIG, Config, load_config, save_config
from .pipeline import run_pipeline
from .quota import read_weekly_quota
from .supabase_queue import poll_queue
from .zotero_api import list_collections
from .zotero_sync import BIBLIOGRAPHY_ONLY, sync_zotero

BG = ("#F5F6F8", "#191B1F")
PANEL = ("#FFFFFF", "#24272D")
INK = ("#182131", "#F0F3FA")
MUTED = ("#526078", "#ADB9CC")
LINE = ("#DCE1E9", "#3B424F")
BLUE = ("#315CCA", "#4773E0")
HOVER = ("#E7EDF9", "#303D5B")
FONT = "Microsoft YaHei UI" if sys.platform == "win32" else "sans-serif"
APP_ICON = Path(__file__).with_name("paper-worker.ico")


class Desktop(ctk.CTk, TkinterDnD.DnDWrapper):
    pass


def create_root() -> Desktop:
    # Relocated Windows Python installs can lose their Tcl library search path.
    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
        libraries = Path(sys.base_prefix) / "tcl"
        for variable, pattern, marker in (
            ("TCL_LIBRARY", "tcl8.*", "init.tcl"),
            ("TK_LIBRARY", "tk8.*", "tk.tcl"),
        ):
            if variable not in os.environ:
                for path in sorted(libraries.glob(pattern), reverse=True):
                    if (path / marker).is_file():
                        os.environ[variable] = str(path)
                        break
    root = Desktop(fg_color=BG)
    if sys.platform == "win32" and APP_ICON.is_file():
        root.iconbitmap(default=str(APP_ICON))
    try:
        root.TkdndVersion = TkinterDnD._require(root)
    except RuntimeError:
        root.TkdndVersion = None
    return root


def dialog_window(parent):
    window = ctk.CTkToplevel(parent, fg_color=BG)
    if sys.platform == "win32" and APP_ICON.is_file():
        # CustomTkinter installs its own toplevel icon after 200 ms.
        window.after(250, window.iconbitmap, str(APP_ICON))
    return window


def label(parent, text="", size=13, bold=False, color=INK, **kw):
    return ctk.CTkLabel(
        parent,
        text=text,
        font=(FONT, size, "bold" if bold else "normal"),
        text_color=color,
        height=22,
        anchor="w",
        **kw,
    )


def button(parent, text, action, width=85, primary=False, **kwargs):
    return ctk.CTkButton(
        parent,
        text=text,
        command=action,
        width=width,
        height=kwargs.pop("height", 36),
        font=(FONT, 13, "bold" if primary else "normal"),
        corner_radius=8,
        fg_color=BLUE if primary else "transparent",
        hover_color="#234CB8" if primary else HOVER,
        text_color="white" if primary else MUTED,
        **kwargs,
    )


def entry(parent, **kw):
    return ctk.CTkEntry(
        parent,
        font=(FONT, 13),
        height=38,
        fg_color=PANEL,
        border_width=1,
        border_color=LINE,
        text_color=INK,
        corner_radius=8,
        **kw,
    )


class PaperWorkerApp:
    def __init__(self, root: Desktop, config_path: Path):
        self.root = root
        self.config_path = config_path
        self.config = load_config(config_path)
        self.messages = queue.Queue()
        self.busy = False
        self.loading = False
        self.reading_quota = False
        self.collections = {}
        self.paper_input = tk.StringVar(root)
        self.obsidian = tk.BooleanVar(root, True)
        self.zotero = tk.BooleanVar(root, True)
        self.status = tk.StringVar(root, "就绪")
        self.collection = tk.StringVar(root, "选择 Zotero 分类")
        self.quota = tk.StringVar(root, "Codex 周额度")
        root.title("Paper Worker")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.resizable(True, False)
        root.minsize(586, 1)

        body = ctk.CTkFrame(root, fg_color="transparent", width=556)
        body.pack(fill="x", padx=24, pady=(20, 15))
        body.columnconfigure(0, weight=1, minsize=400)
        title = ctk.CTkFrame(body, fg_color="transparent")
        title.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        label(title, "论文入库", 20, True).pack(side="left")
        button(title, "设置", self.open_settings, 50, height=29).pack(side="right")
        self.quota_button = button(
            title, "周额度", self.refresh_quota, 115, height=29, textvariable=self.quota
        )
        self.quota_button.pack(side="right", padx=(0, 6))

        source = ctk.CTkFrame(body, fg_color="transparent")
        source.grid(row=1, column=0, sticky="ew")
        self.pdf_button = button(
            source, "选择 PDF", self.pick_pdf, 98, height=42, border_width=1, border_color=LINE
        )
        self.pdf_button.pack(side="right", padx=(9, 0))
        self.input = entry(source, textvariable=self.paper_input)
        self.input.configure(height=42)
        self.input.pack(side="left", fill="x", expand=True)
        self.input.bind("<Return>", lambda event: self.start(False))
        if root.TkdndVersion:
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", self.drop)
        self.hint = label(
            body,
            "粘贴 arXiv 链接、编号或 PDF 路径"
            + ("，也可拖入单个 PDF" if root.TkdndVersion else ""),
            12,
            color=MUTED,
        )
        self.hint.grid(row=2, column=0, sticky="w", pady=(5, 15))

        targets = ctk.CTkFrame(
            body, fg_color=PANEL, corner_radius=11, border_width=1, border_color=LINE
        )
        targets.grid(row=3, column=0, sticky="ew")
        targets.columnconfigure(0, weight=1)
        self.checks = []
        for i, (text, variable) in enumerate(
            [("写入 Obsidian", self.obsidian), ("同步 Zotero 书目与 PDF", self.zotero)]
        ):
            check = ctk.CTkCheckBox(
                targets,
                text=text,
                variable=variable,
                font=(FONT, 14),
                text_color=INK,
                fg_color=BLUE,
                border_width=2,
                checkbox_width=19,
                checkbox_height=19,
                corner_radius=5,
                command=self.refresh_buttons,
            )
            check.grid(row=i * 2, column=0, sticky="w", padx=16, pady=12)
            self.checks.append(check)
        self.vault_name = label(targets, self.config.obsidian_vault_dir.name, 12, color=MUTED)
        self.vault_name.grid(row=0, column=1, padx=16, sticky="e")
        ctk.CTkFrame(targets, height=1, fg_color=LINE).grid(
            row=1, column=0, columnspan=2, sticky="ew", padx=16
        )
        self.collection_button = button(
            targets,
            "选择分类",
            self.choose_collection,
            415,
            textvariable=self.collection,
            anchor="w",
            border_width=1,
            border_color=LINE,
        )
        self.collection_button.grid(row=3, column=0, sticky="ew", padx=(16, 5), pady=(0, 15))
        self.reload_button = button(targets, "刷新", self.refresh_collections, 58)
        self.reload_button.grid(row=3, column=1, sticky="e", padx=(0, 12), pady=(0, 15))
        self.collection_button.bind("<Configure>", self.wrap_path)
        root.bind("<Configure>", self.on_resize, add="+")
        actions = ctk.CTkFrame(body, fg_color="transparent")
        actions.grid(row=4, column=0, sticky="ew", pady=(17, 12))
        self.run_button = button(
            actions, "开始入库", lambda: self.start(False), 170, True, height=40
        )
        self.run_button.pack(side="right", padx=(6, 0))
        self.sync_button = button(
            actions, "仅同步 Zotero", lambda: self.start(False, sync_only=True), 120
        )
        self.sync_button.pack(side="right")
        self.poll_button = button(actions, "处理队列", lambda: self.start(True), 83)
        if self.config.supabase.enabled:
            self.poll_button.pack(side="left")
        footer = ctk.CTkFrame(body, fg_color="transparent")
        footer.grid(row=5, column=0, sticky="ew")
        button(footer, "日志", self.toggle_log, 50, height=28).pack(side="right")
        self.progress = ctk.CTkProgressBar(
            footer, width=54, height=5, mode="indeterminate", progress_color=BLUE
        )
        self.status_label = label(
            footer, textvariable=self.status, size=12, color=MUTED, justify="left", wraplength=370
        )
        self.status_label.pack(side="left", fill="x", expand=True)
        self.log_widget = ScrolledText(
            body,
            wrap="word",
            state="disabled",
            height=7,
            width=42,
            font=("Consolas", 10),
            relief="flat",
            padx=10,
            pady=8,
        )
        self._settings()
        self.refresh_buttons()
        self.after_id = root.after(100, self.drain_messages)
        root.update_idletasks()
        self.fit()

    def fit(self):
        self.root.update_idletasks()
        scale = self.root._get_window_scaling()
        w = max(586, round(self.root.winfo_width() / scale))
        self.root.geometry(f"{w}x{round(self.root.winfo_reqheight() / scale)}")

    def on_resize(self, event):
        if event.widget is self.root and getattr(self, "last_width", None) != event.width:
            self.last_width = event.width
            self.root.after_idle(self.fit)

    def wrap_path(self, event=None):
        # CTkButton has no public wraplength; keep full paths visible by using its label.
        text = self.collection_button._text_label
        if text is not None:
            text.configure(
                wraplength=max(220, self.collection_button.winfo_width() - 32), justify="left"
            )

    def pick_pdf(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="选择论文", filetypes=[("PDF", "*.pdf")]
        )
        if path:
            self.set_input(path)

    def set_input(self, value):
        self.paper_input.set(value)
        self.input.xview_moveto(1)
        self.input.focus_set()

    def drop(self, event):
        paths = self.root.tk.splitlist(event.data)
        if self.busy or len(paths) != 1 or not paths[0].lower().endswith(".pdf"):
            self.status.set("请一次拖入一个 PDF 文件")
            return REFUSE_DROP
        self.set_input(paths[0])
        return COPY

    def toggle_log(self):
        if self.log_widget.frame.winfo_manager():
            self.log_widget.grid_remove()
        else:
            self.log_widget.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        self.fit()

    def _background(self, kind, func):
        messages = self.messages

        def read():
            try:
                value = func()
            except Exception:
                value = None
            messages.put((kind, value))

        threading.Thread(target=read, daemon=True, name=kind).start()

    def refresh_quota(self):
        if self.reading_quota:
            return
        self.reading_quota = True
        command = self.config.codex_command
        self.quota.set("读取周额度…")
        self._background("quota", lambda: read_weekly_quota(command))

    def refresh_collections(self):
        if self.loading or self.busy:
            return
        self.loading = True
        self.preferred_key = self.collections.get(
            self.collection.get(), self.config.zotero.collection_key
        )
        self.collection.set("正在读取 Zotero 分类…")
        config = self.config.zotero.model_copy(deep=True)
        self._background("collections", lambda: list_collections(config))
        self.refresh_buttons()

    def choose_collection(self):
        if not self.collections:
            self.refresh_collections()
            return
        picker = dialog_window(self.root)
        picker.title("选择 Zotero 分类")
        picker.geometry("630x450")
        picker.transient(self.root)
        picker.grab_set()
        search = entry(picker, placeholder_text="搜索分类名称或父级路径")
        search.pack(fill="x", padx=16, pady=(16, 10))
        choices = ctk.CTkScrollableFrame(picker, fg_color=PANEL)
        choices.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        def select(name):
            self.collection.set(name)
            picker.destroy()
            self.refresh_buttons()
            self.fit()

        def populate(event=None):
            for widget in choices.winfo_children():
                widget.destroy()
            words = search.get().casefold().split()
            for name in self.collections:
                if all(word in name.casefold() for word in words):
                    option = button(choices, name, lambda n=name: select(n), anchor="w", height=33)
                    option.pack(fill="x", padx=4, pady=1)
                    option._text_label.configure(
                        wraplength=510 * picker._get_window_scaling(), justify="left"
                    )
            if not choices.winfo_children():
                label(choices, "未找到匹配的分类", color=MUTED).pack(pady=30)

        def confirm(event):
            items = choices.winfo_children()
            if items and isinstance(items[0], ctk.CTkButton):
                items[0].invoke()

        search.bind(
            "<KeyRelease>", lambda e: populate() if e.keysym not in {"Return", "Escape"} else None
        )
        search.bind("<Return>", confirm)
        picker.bind("<Escape>", lambda e: picker.destroy())
        populate()
        picker.after(120, search.focus_set)

    def _settings(self):
        self.settings = None
        self.save_button = None
        values = {
            "obsidian_vault_dir": str(self.config.obsidian_vault_dir),
            "codex_command": self.config.codex_command,
            "github_token": self.config.github_token.get_secret_value(),
            "mode": self.config.zotero.mode,
            "library_id": self.config.zotero.library_id,
            "library_type": self.config.zotero.library_type,
            "api_key": self.config.zotero.api_key.get_secret_value(),
            "supabase_url": self.config.supabase.url,
            "supabase_key": self.config.supabase.key.get_secret_value(),
        }

        self.fields = {name: tk.StringVar(self.root, value) for name, value in values.items()}

    def open_settings(self):
        if self.settings and self.settings.winfo_exists():
            self.settings.focus()
            return
        win = dialog_window(self.root)
        self.settings = win
        win.title("入库设置")
        win.transient(self.root)
        win.grab_set()
        win.geometry("560x545")
        win.columnconfigure(1, weight=1)
        labels = [
            "Obsidian 仓库",
            "Codex 命令",
            "GitHub Token",
            "Zotero 连接",
            "资料库 ID",
            "资料库类型",
            "Zotero API Key",
            "Supabase URL",
            "Supabase Key",
        ]
        for row, ((key, var), caption) in enumerate(zip(self.fields.items(), labels)):
            label(win, caption).grid(row=row, column=0, padx=(18, 12), pady=9, sticky="w")
            if key in {"library_type", "mode"}:
                widget = ctk.CTkOptionMenu(
                    win,
                    variable=var,
                    values=["user", "group"] if key == "library_type" else ["local", "web"],
                    fg_color=PANEL,
                    text_color=INK,
                    button_color=BLUE,
                    height=36,
                )
            else:
                widget = entry(
                    win,
                    textvariable=var,
                    show="*" if key in {"github_token", "api_key", "supabase_key"} else "",
                )
            widget.grid(
                row=row,
                column=1,
                columnspan=1 if row == 0 else 2,
                padx=(0, 16),
                pady=(9 if row == 0 else 4, 4),
                sticky="ew",
            )
        button(win, "浏览", self.browse, 55).grid(row=0, column=2, padx=(0, 10))
        label(
            win, "本地模式请打开 Zotero 并启用本地 API。个人资料库 ID 可留空。", 12, color=MUTED
        ).grid(row=9, column=0, columnspan=3, padx=18, pady=6, sticky="w")
        self.save_button = button(win, "保存设置", self.save, 120, True)
        self.save_button.grid(row=10, column=1, columnspan=2, sticky="e", padx=16, pady=10)
        self.refresh_buttons()

    def browse(self):
        selected = filedialog.askdirectory(parent=self.settings)
        if selected:
            self.fields["obsidian_vault_dir"].set(selected)

    def save(self):
        try:
            data = self.config.model_dump()
            for key in ("obsidian_vault_dir", "codex_command", "github_token"):
                data[key] = self.fields[key].get().strip()
            for key in ("mode", "library_id", "library_type", "api_key"):
                data["zotero"][key] = self.fields[key].get().strip()
            data["supabase"] = {
                "url": self.fields["supabase_url"].get().strip(),
                "key": self.fields["supabase_key"].get().strip(),
            }
            validated = Config.model_validate(data)
            if validated.zotero != self.config.zotero:
                validated.zotero.collection_key = ""
                self.collections = {}
            save_config(validated, self.config_path)
            self.config = load_config(self.config_path)
            self.refresh_buttons()
            self.status.set("设置已保存")
            self.vault_name.configure(text=self.config.obsidian_vault_dir.name)
            if self.settings and self.settings.winfo_exists():
                self.settings.destroy()
                self.refresh_collections()
                self.refresh_quota()
            if self.config.supabase.enabled:
                self.poll_button.pack(side="left")
            else:
                self.poll_button.pack_forget()
        except Exception:
            # Pydantic input repr can include secrets; do not display it.
            messagebox.showerror(
                "设置",
                "保存失败，请检查目录、命令和连接凭据。",
                parent=self.root,
            )

    def refresh_buttons(self):
        state = "disabled" if self.busy else "normal"
        active = self.zotero.get()
        for item in [self.input, self.pdf_button, *self.checks]:
            item.configure(state=state)
        self.run_button.configure(state=state, text="正在入库…" if self.busy else "开始入库")
        self.sync_button.configure(state=state)
        self.poll_button.configure(state=state if self.config.supabase.enabled else "disabled")
        self.collection_button.configure(state=state if not self.loading else "disabled")
        self.reload_button.configure(state=state if not self.loading else "disabled")
        if self.save_button and self.save_button.winfo_exists():
            self.save_button.configure(state="disabled" if self.loading else state)
        self.collection_button.configure(text_color=MUTED if active else ("#79859B", "#91A0B9"))

    def start(self, polling: bool, sync_only: bool = False):
        if self.busy:
            return
        value = self.paper_input.get().strip()
        if not polling and not value:
            self.status.set("请输入 arXiv 链接、编号或选择 PDF")
            self.input.focus_set()
            return
        options = {"obsidian": self.obsidian.get(), "zotero": self.zotero.get()}
        config = self.config.model_copy(deep=True)
        if sync_only or options["zotero"]:
            target = self.collections.get(self.collection.get())
            if not target or self.loading:
                self.status.set("请先选择 Zotero 目标分类")
                if self.collections and not self.loading:
                    self.choose_collection()
                return
            if config.zotero.collection_key != target:
                config.zotero.collection_key = target
                try:
                    save_config(config, self.config_path)
                except (ValueError, OSError):
                    self.status.set("无法保存目标分类，请检查本机配置")
                    return
                self.config.zotero.collection_key = target
        self.busy = True
        self.status.set("检查入库信息…")
        self.progress.pack(side="left", before=self.status_label, padx=(0, 10))
        self.progress.start()
        self.refresh_buttons()
        messages = self.messages

        def worker():
            def logger(text):
                messages.put(("log", str(text)))

            try:
                if sync_only:
                    registration = sync_zotero(value, config, log=logger)
                    done = (
                        "Zotero 书目与 PDF 已同步"
                        if registration.attachment_key
                        else BIBLIOGRAPHY_ONLY
                    )
                elif polling:
                    result = poll_queue(config, log=logger, **options)
                    done = f"队列完成 {result.done} 篇，失败 {result.failed} 篇"
                else:
                    result = run_pipeline(value, config, log=logger, sync_reused=True, **options)
                    state = getattr(result, "state", None)
                    if state == "needs_review":
                        logger(result.match.detail)
                        done = "请核对已有笔记，详情见日志"
                    elif state == "partial":
                        done = BIBLIOGRAPHY_ONLY
                    elif state == "reused":
                        done = "已复用笔记" + ("，Zotero 已同步" if options["zotero"] else "")
                    else:
                        done = "入库完成" if options["obsidian"] else "分析已保存到本地缓存"
                messages.put(("done", done))
            except Exception as exc:
                text = str(exc)
                for secret in (config.github_token, config.zotero.api_key, config.supabase.key):
                    if secret.get_secret_value():
                        text = text.replace(secret.get_secret_value(), "[REDACTED]")
                logger(f"Error: {text}")
                messages.put(("done", "入库失败，请查看日志"))

        threading.Thread(target=worker, name="paper-worker", daemon=False).start()

    def drain_messages(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "done":
                    self.progress.stop()
                    self.progress.pack_forget()
                    self.busy = False
                    self.status.set(value)
                    self.refresh_buttons()
                    self.refresh_quota()
                    self.fit()
                elif kind == "quota":
                    self.reading_quota = False
                    text = "周额度暂不可用"
                    if value is not None:
                        text = f"周额度已用 {value.used}%"
                        if value.reset:
                            text += value.reset.strftime("  ·  %m/%d %H:%M 重置")
                    self.quota.set(text)
                elif kind == "collections":
                    self.loading = False
                    self.collections = value or {}
                    fallback = (
                        "选择 Zotero 目标分类"
                        if value
                        else ("Zotero 中暂无分类" if value == {} else "未连接 Zotero，请打开后刷新")
                    )
                    self.collection.set(
                        next(
                            (
                                path
                                for path, key in self.collections.items()
                                if key == self.preferred_key
                            ),
                            fallback,
                        )
                    )
                    self.refresh_buttons()
                    self.wrap_path()
                    self.fit()
                else:
                    self.log_widget.configure(state="normal")
                    self.log_widget.insert("end", value + "\n")
                    self.log_widget.see("end")
                    self.log_widget.configure(state="disabled")
                    if self.busy:
                        if value.startswith("Codex analysis"):
                            self.status.set("Codex 正在生成论文笔记…")
                        elif value.startswith("Downloading"):
                            self.status.set("正在下载 PDF…")
                        elif value.startswith("Collecting"):
                            self.status.set("正在核对代码仓库…")
                        elif len(value) < 40:
                            self.status.set(value)
        except queue.Empty:
            pass
        self.after_id = self.root.after(100, self.drain_messages)

    def close(self):
        if self.busy:
            messagebox.showinfo(
                "任务进行中",
                "请等待当前任务完成后再关闭。",
                parent=self.root,
            )
            return
        self.root.after_cancel(self.after_id)
        self.root.destroy()


def launch_gui(config_path: Path, value: str = ""):
    root = create_root()
    try:
        app = PaperWorkerApp(root, config_path)
        if value:
            app.set_input(value)
        root.after(120, app.input.focus_set)
        app.refresh_collections()
        app.refresh_quota()
        root.mainloop()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass


def main() -> None:
    launch_gui(DEFAULT_CONFIG, sys.argv[1] if len(sys.argv) == 2 else "")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        if sys.platform != "win32":
            raise
        import ctypes
        import traceback

        details = traceback.format_exc()
        try:
            log_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "paper-worker"
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "startup-error.log"
            log_path.write_text(details, encoding="utf-8")
            details = f"Startup failed. Details saved to:\n{log_path}"
        except OSError:
            pass
        ctypes.windll.user32.MessageBoxW(None, details, "Paper Worker", 0x10)
        sys.exit(1)
