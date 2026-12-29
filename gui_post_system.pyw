"""更新網站：新增、修改、預覽、上傳都在這個視窗。用法寫在 README_PRIVATE.md。"""
import ctypes
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
import webbrowser
from datetime import date
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

# ==================== 常改的地方 ====================

SITE = "https://mono486123.github.io/personal-website/"

# 生活頁的分類。這裡只是下拉選單的預設值，也可以直接在視窗裡打新的分類
CATEGORIES = ["生活", "學習筆記", "突發奇想", "興趣", "有感而發"]

# 技術頁的分組：畫面顯示的名字 → 存進 systems.json 的代號（要跟 systems.html 的 GROUPS 一致）
GROUPS = {"主要作品": "main", "課程與研究": "research", "學習歷程": "learning"}

# 每個分區的欄位：(存檔用的名字, 畫面顯示的名字, 種類)
#   line 一行字　text 多行字　lines 一行一個重點　tags 用逗號或空白分開　choice 下拉選單　links 連結與附件
SECTIONS = {
    "01 技術實作": {
        "file": "systems.json", "page": "systems.html", "need": ["title", "badge", "description"],
        "fields": [("title", "名稱", "line"), ("group", "分組", "choice"), ("badge", "類型", "choice"),
                   ("period", "時間", "line"), ("summary", "首頁一句話", "line"),
                   ("description", "說明", "text"), ("points", "重點（一行一個）", "lines"),
                   ("status", "目前狀態", "line"), ("tags", "技術標籤", "tags"),
                   ("links", "連結與附件", "links")]},
    "02 末日小說": {
        "file": "novels.json", "page": "novel.html", "need": ["title", "intro1"],
        "fields": [("title", "書名或篇名", "line"), ("badge", "狀態", "line"),
                   ("intro1", "簡介第一段", "text"), ("intro2", "簡介第二段", "text"),
                   ("style", "風格調性", "line"), ("characters", "登場角色", "line"),
                   ("url", "閱讀網址", "line"), ("links", "連結與附件", "links")]},
    "03 生活與節奏": {
        "file": "micro_logs.json", "page": "micro-logs.html", "need": ["date", "category", "title", "desc"],
        "fields": [("title", "標題", "line"), ("date", "日期", "line"), ("category", "分類", "choice"),
                   ("desc", "內容", "text"), ("links", "連結與附件", "links")]},
}

# 上傳紀錄用的名字。信箱用 GitHub 的隱藏信箱，不會公開真正的信箱
AUTHOR = ["-c", "user.name=mono486123",
          "-c", "user.email=115555813+mono486123@users.noreply.github.com"]

MAX_MB = 50          # 附件超過這個大小就不收
IMAGE_SIZE = 1600    # 照片長邊縮到這個大小

# ==================== 檔案與上傳（沒有畫面的部分） ====================

BASE = Path(__file__).resolve().parent
LOG = BASE / "README_PRIVATE.md"
REMOVED = BASE.parent / "已移除的附件"
IMAGES = {".jpg", ".jpeg", ".png", ".webp"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def git(*args, check=True):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    r = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=BASE, env=env,
                       capture_output=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if check and r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip())
    return r.stdout


def fix_ids(items):
    """每一篇都要有不重複的 id，首頁才連得到對的作品。"""
    used = {i["id"] for i in items if isinstance(i.get("id"), int)}
    seen, top = set(), max(used, default=0)
    for item in items:
        if not isinstance(item.get("id"), int) or item["id"] in seen:
            top += 1
            item["id"] = top
        seen.add(item["id"])
    return items


def load(file):
    return fix_ids(json.loads((BASE / file).read_text("utf-8")))


def save(file, items):
    # 先寫到暫存檔再換過去，寫到一半當掉也不會弄壞原本的資料
    temp = BASE / (file + ".tmp")
    temp.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", "utf-8")
    os.replace(temp, BASE / file)


def online_items(file):
    """上次上傳時的內容，用來比較這次改了什麼。"""
    try:
        return fix_ids(json.loads(git("show", f"HEAD:{file}")))
    except (RuntimeError, ValueError):
        return []


def attachments(items):
    return {l["url"] for i in items for l in i.get("links") or [] if l.get("url", "").startswith("assets/")}


def all_attachments():
    return set().union(*(attachments(load(s["file"])) for s in SECTIONS.values()))


def what_changed():
    """回傳 [(分區, 說明), ...]，例如 ("03 生活與節奏", "新增〈標題〉")。"""
    out = []
    for name, sec in SECTIONS.items():
        old = {i["id"]: i for i in online_items(sec["file"])}
        new = {i["id"]: i for i in load(sec["file"])}
        out += [(name, f"新增〈{i['title']}〉") for k, i in new.items() if k not in old]
        out += [(name, f"修改〈{i['title']}〉") for k, i in new.items() if k in old and old[k] != i]
        out += [(name, f"刪除〈{i['title']}〉") for k, i in old.items() if k not in new]
        if [k for k in old if k in new] != [k for k in new if k in old]:
            out.append((name, "調整順序"))
    return out


def changed_files():
    """把還沒上傳的檔案分成三類：文章內容、網頁與程式、沒有用到的附件。"""
    used = all_attachments()
    data = {s["file"] for s in SECTIONS.values()}
    pages = "".join(p.read_text("utf-8") for p in [*BASE.glob("*.html"), *BASE.glob("assets/css/*.css")])
    content, other, unused = [], [], []
    rows = git("status", "--porcelain", "-z", "--untracked-files=all", "--no-renames").split("\0")
    for state, path in ((r[:2], r[3:]) for r in rows if r):
        in_assets = path.startswith(("assets/docs/", "assets/img/"))
        if path in data or path in used or (in_assets and "D" in state):
            content.append(path)
        elif in_assets and path not in pages:
            unused.append(path)
        else:
            other.append(path)
    return content, other, unused


def waiting_uploads():
    """存進紀錄但沒有成功送出去的修改（例如上傳時斷網）。"""
    titles = git("log", "--reverse", "--format=%s", "origin/main..HEAD").splitlines()
    return [part for t in titles for part in t.removeprefix("更新網站：").split("；")]


def upload(files, message):
    if files:
        git("add", "-A", "--", *files)
        git(*AUTHOR, "commit", "-q", "-m", message, "--", *files)
    try:
        git("push", "origin", "HEAD:main")
    except RuntimeError as e:
        if "rejected" not in str(e):
            raise
        # 線上比電腦新（例如在別台電腦上傳過），先把線上的接進來再上傳一次
        try:
            git(*AUTHOR, "pull", "--rebase", "--autostash", "origin", "main")
        except RuntimeError:
            git("rebase", "--abort", check=False)
            raise RuntimeError("線上和電腦裡改到同一個地方，程式不敢自己決定要留哪一份。") from None
        git("push", "origin", "HEAD:main")


def write_log(lines, today):
    """把這次上傳的內容記到 README_PRIVATE.md 的「更新紀錄」。"""
    text = LOG.read_text("utf-8") if LOG.exists() else "# 更新紀錄\n\n"
    head, body = f"## {today}\n", "".join(f"- {x}\n" for x in lines)
    if head in text:
        at = text.index(head) + len(head)
        text = text[:at] + "\n" + body + text[at:].lstrip("\n")
    else:
        first = re.search(r"^## \d{4}-\d{2}-\d{2}\n", text, re.M)
        at = first.start() if first else len(text)
        text = text[:at] + head + "\n" + body + "\n" + text[at:]
    LOG.write_text(text, "utf-8")


def attachment_name(src, taken):
    """決定附件在網站裡的檔名：日期_原檔名，拿掉網址不能用的符號。"""
    folder = "assets/img" if src.suffix.lower() in IMAGES else "assets/docs"
    ext = ".jpg" if folder == "assets/img" else src.suffix.lower()
    stem = f"{date.today():%Y-%m-%d}_" + (re.sub(r"[^\w-]+", "-", src.stem).strip("-_") or "file")
    url, n = f"{folder}/{stem}{ext}", 2
    while url in taken or (BASE / url).exists():
        url, n = f"{folder}/{stem}-{n}{ext}", n + 1
    return url


def copy_attachment(src, url):
    target = BASE / url
    target.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() not in IMAGES:
        shutil.copyfile(src, target)
        return
    # 照片重新存一份：縮小，而且不帶拍攝地點等隱藏資料
    from PIL import Image, ImageOps
    with Image.open(src) as photo:
        photo = ImageOps.exif_transpose(photo).convert("RGBA")
        photo.thumbnail((IMAGE_SIZE, IMAGE_SIZE))
        clean = Image.new("RGB", photo.size, "white")
        clean.paste(photo, mask=photo.getchannel("A"))
        clean.save(target, quality=84)


def put_away(urls):
    """不再使用的附件移出網站，電腦裡留一份在「已移除的附件」。"""
    moved = []
    for url in urls - all_attachments():
        src = BASE / url
        if src.exists():
            REMOVED.mkdir(exist_ok=True)
            target, n = REMOVED / src.name, 2
            while target.exists():
                target, n = REMOVED / f"{src.stem}-{n}{src.suffix}", n + 1
            shutil.move(src, target)
            moved.append(src.name)
    return moved


def linkedin_text(name, item):
    link = SITE + SECTIONS[name]["page"]
    if name.startswith("01"):
        tags = " ".join("#" + t.replace(" ", "") for t in item.get("tags", []))
        return (f"🚀 【{item.get('badge', '')}】{item['title']}\n\n{item.get('description', '')}\n\n"
                f"🔗 完整專案與展覽紀錄：\n{link}\n\n{tags}")
    if name.startswith("02"):
        return (f"📖 【{item.get('badge') or '連載中'}】{item['title']}\n\n{item.get('intro1', '')}\n\n"
                f"風格調性：{item.get('style', '')}\n登場角色：{item.get('characters', '')}\n\n🔗 創作數位花園：\n{link}")
    cat = item.get("category", "")
    return (f"🌿 【生活與節奏｜#{cat}】{item['title']} ({item.get('date', '')})\n\n{item.get('desc', '')}\n\n"
            f"🔗 個人數位花園：\n{link}\n\n#{cat} #DigitalGarden #LifeLog")


class Preview(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript",
                      ".css": "text/css", ".json": "application/json", ".pdf": "application/pdf"}

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


# ==================== 視窗 ====================

FONT = ("Microsoft JhengHei UI", 10)
BOLD = ("Microsoft JhengHei UI", 10, "bold")


class App:
    def __init__(self, root):
        self.root, self.jobs, self.server = root, queue.Queue(), None
        self.items, self.index, self.pending, self.inputs = [], None, {}, {}
        root.title("更新網站")
        scale = root.winfo_fpixels("1i") / 96
        height = min(int(800 * scale), root.winfo_screenheight() - int(90 * scale))
        root.geometry(f"{int(980 * scale)}x{height}+{int(40 * scale)}+{int(10 * scale)}")
        root.minsize(int(820 * scale), int(560 * scale))
        root.option_add("*Font", FONT)
        style = ttk.Style()
        style.configure(".", font=FONT)
        style.configure("TButton", padding=(10, 3))
        style.configure("Main.TButton", font=BOLD)
        style.configure("Tab.Toolbutton", font=BOLD, padding=(16, 8))
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)

        top = ttk.Frame(root, padding=(12, 10, 12, 4))
        top.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.section = tk.StringVar(value="03 生活與節奏")
        self.shown = self.section.get()
        for name in SECTIONS:
            ttk.Radiobutton(top, text=name, value=name, variable=self.section, style="Tab.Toolbutton",
                            command=self.change_section).pack(side="left", padx=(0, 6))
        ttk.Button(top, text="打開線上網站", command=lambda: webbrowser.open(SITE)).pack(side="right")
        ttk.Button(top, text="看更新紀錄與說明", command=self.open_log).pack(side="right", padx=6)

        left = ttk.Frame(root, padding=(12, 6, 6, 6))
        left.grid(row=1, column=0, sticky="ns")
        left.rowconfigure(1, weight=1)
        ttk.Button(left, text="＋ 寫新的一篇", style="Main.TButton", command=self.new).grid(
            row=0, column=0, columnspan=2, sticky="ew", ipady=4)
        self.list = tk.Listbox(left, width=30, activestyle="none", exportselection=False,
                               relief="flat", highlightthickness=1, highlightbackground="#b8b8b8")
        self.list.grid(row=1, column=0, columnspan=2, sticky="ns", pady=8)
        self.list.bind("<<ListboxSelect>>", self.pick)
        ttk.Button(left, text="往上移", command=lambda: self.move(-1)).grid(row=2, column=0, sticky="ew")
        ttk.Button(left, text="往下移", command=lambda: self.move(1)).grid(row=2, column=1, sticky="ew")

        self.form = ttk.Frame(root, padding=(8, 6, 12, 6))
        self.form.grid(row=1, column=1, sticky="nsew")
        self.form.columnconfigure(1, weight=1)

        bottom = ttk.Frame(root, padding=(12, 4, 12, 4))
        bottom.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.upload_button = ttk.Button(bottom, text="上傳到網站", style="Main.TButton", command=self.upload)
        self.upload_button.pack(side="right", ipady=4)
        ttk.Button(bottom, text="預覽", command=self.preview).pack(side="right", padx=6, ipady=4)
        ttk.Button(bottom, text="儲存", command=self.save).pack(side="right", ipady=4)
        ttk.Button(bottom, text="刪除這篇", command=self.delete).pack(side="left", ipady=4)
        ttk.Button(bottom, text="複製成 LinkedIn 貼文", command=self.linkedin).pack(side="left", padx=6, ipady=4)

        self.status = ttk.Label(root, padding=(12, 2, 12, 10), foreground="#555555")
        self.status.grid(row=3, column=0, columnspan=2, sticky="ew")

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.show_section()
        self.show_waiting()
        self.poll()

    # ---------- 清單 ----------
    @property
    def sec(self):
        return SECTIONS[self.shown]

    def change_section(self):
        wanted = self.section.get()
        if wanted == self.shown:
            return
        if not self.leave():
            self.section.set(self.shown)
            return
        self.shown = wanted
        self.show_section()

    def show_section(self):
        try:
            self.items = load(self.sec["file"])
        except (OSError, ValueError) as e:
            self.items = None
            messagebox.showerror("資料檔打不開", f"{self.sec['file']} 的格式壞了，先不要儲存。\n\n{e}")
        self.show_list()
        self.show_form(None)

    def show_list(self):
        self.list.delete(0, "end")
        for item in self.items or []:
            self.list.insert("end", " " + item.get("title", "沒有標題"))

    def pick(self, _event=None):
        if self.list.curselection() and self.list.curselection()[0] != self.index:
            wanted = self.list.curselection()[0]
            self.show_form(wanted if self.leave() else self.index)

    def new(self):
        if self.leave():
            self.show_form(None)

    def move(self, step):
        if self.index is None or not 0 <= self.index + step < len(self.items) or not self.leave():
            return
        a, b = self.index, self.index + step
        self.items[a], self.items[b] = self.items[b], self.items[a]
        save(self.sec["file"], self.items)
        self.show_list()
        self.show_form(b)
        self.show_waiting()

    # ---------- 表單 ----------
    def show_form(self, index):
        self.index, self.pending, self.inputs = index, {}, {}
        item = {} if index is None else self.items[index]
        self.list.selection_clear(0, "end")
        if index is not None:
            self.list.selection_set(index)
            self.list.see(index)
        for w in self.form.winfo_children():
            w.destroy()
        for r in range(20):
            self.form.rowconfigure(r, weight=0)
        ttk.Label(self.form, text="寫新的一篇" if index is None else "修改這一篇", font=BOLD).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(4, 8))
        for row, (key, label, kind) in enumerate(self.sec["fields"], 1):
            ttk.Label(self.form, text=label).grid(row=row, column=0, sticky="nw", padx=(0, 10), pady=6)
            value = self.to_text(key, kind, item)
            if kind in ("text", "lines", "links"):
                box = tk.Text(self.form, height=3, width=20, wrap="word", undo=True, relief="flat",
                              highlightthickness=1, highlightbackground="#b8b8b8", padx=6, pady=4)
                box.insert("1.0", value)
                box.edit_reset()
                self.form.rowconfigure(row, weight=3 if kind == "text" else 1)
                box.bind("<Tab>", lambda e: (e.widget.tk_focusNext().focus(), "break")[1])
            elif kind == "choice":
                box = ttk.Combobox(self.form, values=self.choices(key),
                                   state="readonly" if key == "group" else "normal")
                box.set(value)
            else:
                box = ttk.Entry(self.form)
                box.insert(0, value)
            box.grid(row=row, column=1, sticky="nsew" if isinstance(box, tk.Text) else "ew", pady=4)
            self.inputs[key] = box
        tools = ttk.Frame(self.form)
        tools.grid(row=len(self.sec["fields"]) + 1, column=1, sticky="ew")
        ttk.Button(tools, text="加 PDF 或圖片", command=self.attach).pack(side="left")
        ttk.Label(tools, text="連結一行一個，寫成：名稱 | 網址", foreground="#555555").pack(side="left", padx=10)
        self.before = self.raw()
        self.inputs["title"].focus()

    def choices(self, key):
        if key == "group":
            return list(GROUPS)
        old = [i[key] for i in self.items or [] if i.get(key)]
        return list(dict.fromkeys([*(CATEGORIES if key == "category" else []), *old]))

    def to_text(self, key, kind, item):
        value = item.get(key)
        if key == "group":
            return next((k for k, v in GROUPS.items() if v == value), "主要作品")
        if not item and key == "date":
            return f"{date.today():%Y/%m/%d}"
        if not item and key == "period":
            return f"{date.today():%Y/%m}"
        if kind == "choice" and not item:
            return self.choices(key)[0] if self.choices(key) else ""
        if kind == "links":
            return "\n".join(f"{l.get('name', '')} | {l.get('url', '')}" for l in value or [])
        if kind in ("tags", "lines"):
            return ("、" if kind == "tags" else "\n").join(value or [])
        return value or ""

    def raw(self):
        return {k: (b.get("1.0", "end") if isinstance(b, tk.Text) else b.get()).strip()
                for k, b in self.inputs.items()}

    def read_form(self):
        """把表單變成要存的資料；填錯會丟出 ValueError。"""
        raw, out = self.raw(), {}
        labels = {k: l for k, l, _ in self.sec["fields"]}
        for key in self.sec["need"]:
            if not raw[key]:
                raise ValueError(f"「{labels[key]}」還沒填。")
        for key, _label, kind in self.sec["fields"]:
            text = raw[key]
            if key == "group":
                out[key] = GROUPS[text]
            elif key == "date" and not re.fullmatch(r"\d{4}/\d{2}(/\d{2})?", text):
                raise ValueError("日期請寫成 2026/12/30 或 2026/12。")
            elif key == "url" and text and not re.match(r"https?://", text):
                raise ValueError("閱讀網址要從 https:// 開始。")
            elif kind == "tags":
                # 有逗號或頓號就用它分，這樣「ONNX Runtime」中間的空白不會被切開
                marks = r"[,，、。；;\n]+" if re.search(r"[,，、。；;]", text) else r"\s+"
                out[key] = [t.strip() for t in re.split(marks, text) if t.strip()]
            elif kind == "lines":
                out[key] = [t.strip() for t in text.splitlines() if t.strip()]
            elif kind == "links":
                out[key] = [self.read_link(t.strip()) for t in text.splitlines() if t.strip()]
            else:
                out[key] = text
        return out

    def read_link(self, line):
        name, _, url = line.rpartition("|")
        name, url = name.strip() or "連結", url.strip()
        if re.match(r"https?://\S+$", url):
            return {"name": name, "url": url}
        if url in self.pending or (url.startswith("assets/") and ".." not in url and (BASE / url).is_file()):
            return {"name": name, "url": url}
        raise ValueError(f"這一行連結看不懂：\n{line}\n\n網址要從 https:// 開始；電腦裡的檔案請按「加 PDF 或圖片」。")

    def attach(self):
        files = filedialog.askopenfilenames(title="選 PDF 或圖片", parent=self.root, filetypes=[
            ("PDF 或圖片", "*.pdf *.jpg *.jpeg *.png *.webp"), ("PDF", "*.pdf"), ("圖片", "*.jpg *.jpeg *.png *.webp")])
        for src in map(Path, files):
            if src.suffix.lower() not in IMAGES | {".pdf"}:
                messagebox.showwarning("不能放這種檔案", f"{src.name}\n\n只能放 PDF、JPG、PNG、WEBP。")
            elif src.stat().st_size > MAX_MB * 1024 * 1024:
                messagebox.showwarning("檔案太大", f"{src.name} 超過 {MAX_MB} MB，請先壓縮。")
            else:
                url = attachment_name(src, self.pending)
                self.pending[url] = src
                box = self.inputs["links"]
                gap = "\n" if box.get("1.0", "end").strip() else ""
                box.insert("end-1c", f"{gap}{src.stem.replace('|', ' ')} | {url}")
                box.see("end")

    # ---------- 儲存、刪除 ----------
    def dirty(self):
        return self.raw() != self.before

    def leave(self):
        """離開目前這篇之前，問要不要存。回傳 False 代表留下來。"""
        if not self.dirty():
            return True
        answer = messagebox.askyesnocancel("還沒儲存", "這篇有改過，要先儲存嗎？", parent=self.root)
        return self.save() if answer else answer is False

    def save(self):
        if self.items is None:
            return False
        if self.index is not None and not self.dirty():
            return True
        try:
            new = self.read_form()
            for url in attachments([new]):
                if url in self.pending:
                    copy_attachment(self.pending[url], url)
        except ValueError as e:
            messagebox.showwarning("還不能儲存", str(e), parent=self.root)
            return False
        except (OSError, ImportError) as e:
            messagebox.showerror("附件放不進去", str(e), parent=self.root)
            return False
        old = {} if self.index is None else self.items[self.index]
        item = {**old, **{k: v for k, v in new.items() if v or k in old}}
        if self.index is None:
            known = [i["id"] for i in [*self.items, *online_items(self.sec["file"])]]
            self.items.insert(0, {"id": max(known, default=0) + 1, **item})
        else:
            self.items[self.index] = item
        save(self.sec["file"], self.items)
        put_away(attachments([old]))
        index = self.index or 0
        self.show_list()
        self.show_form(index)
        self.show_waiting("已儲存在電腦裡。")
        return True

    def delete(self):
        if self.index is None:
            messagebox.showinfo("刪除", "先從左邊點一篇。", parent=self.root)
            return
        item = self.items[self.index]
        extra = "\n附件會一起拿掉，電腦裡留一份在「已移除的附件」。" if attachments([item]) else ""
        if not messagebox.askyesno("刪除", f"要刪除〈{item['title']}〉嗎？{extra}\n\n按「上傳到網站」之後，線上才會消失。",
                                   parent=self.root, default="no"):
            return
        self.items.pop(self.index)
        save(self.sec["file"], self.items)
        put_away(attachments([item]))
        self.show_list()
        self.show_form(None)
        self.show_waiting("已從電腦裡刪除。")

    # ---------- 預覽、紀錄、LinkedIn ----------
    def preview(self):
        if self.dirty() and not self.save():
            return
        if not self.server:
            self.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Preview, directory=str(BASE)))
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        webbrowser.open(f"http://127.0.0.1:{self.server.server_port}/{self.sec['page']}")
        self.show_waiting("預覽開在瀏覽器裡，只有這台電腦看得到。")

    def open_log(self):
        subprocess.Popen(["notepad.exe", str(LOG)])

    def linkedin(self):
        if self.index is None:
            messagebox.showinfo("LinkedIn", "先從左邊點一篇。", parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(linkedin_text(self.shown, self.items[self.index]))
        webbrowser.open("https://www.linkedin.com/sharing/compose")
        self.show_waiting("貼文已複製，到 LinkedIn 按 Ctrl+V 貼上。")

    # ---------- 上傳 ----------
    def show_waiting(self, first=""):
        try:
            n = len(what_changed())
            tail = f"有 {n} 項修改還沒上傳。" if n else "文章都已經上傳。"
            if not n and waiting_uploads():
                tail = "上次沒有上傳成功，按「上傳到網站」再試一次。"
        except (RuntimeError, OSError, ValueError):
            tail = ""
        self.status["text"] = f"{first}{tail}"

    def upload(self):
        if self.dirty() and not self.save():
            return
        try:
            changes = what_changed()
            content, other, unused = changed_files()
            waiting = waiting_uploads()
        except (RuntimeError, OSError, ValueError) as e:
            messagebox.showerror("還不能上傳", str(e), parent=self.root)
            return
        if not (content or other or waiting):
            messagebox.showinfo("上傳", "沒有新的修改，網站已經是最新的。", parent=self.root)
            return
        with_other = self.confirm(waiting + [f"{name[3:]}：{text}" for name, text in changes], content, other, unused)
        if with_other is None:
            return
        files = content + (other if with_other else [])
        lines = [f"{name[3:]}：{text}" for name, text in changes]
        if with_other:
            lines.append("網頁與程式：更新 " + "、".join(other))
        if not files and not waiting:
            return
        message = "更新網站：" + ("；".join(lines) or "檔案更新")
        self.upload_button.state(["disabled"])
        self.status["text"] = "正在上傳…"
        checks = [s["file"] for s in SECTIONS.values()] if waiting else [f for f in content if f.endswith(".json")]
        threading.Thread(target=self.upload_job, args=(files, message, waiting + lines, checks), daemon=True).start()

    def confirm(self, changes, content, other, unused):
        """列出會公開的東西。回傳 None 取消、False 只傳文章、True 連網頁與程式一起傳。"""
        win = tk.Toplevel(self.root)
        win.title("確認上傳")
        win.transient(self.root)
        win.resizable(False, False)
        box = ttk.Frame(win, padding=20)
        box.pack()
        width = int(460 * self.root.winfo_fpixels("1i") / 96)

        def say(text, **kw):
            ttk.Label(box, text=text, wraplength=width, justify="left", **kw).pack(anchor="w", pady=(0, 8))

        say("上傳後，任何人都看得到這些：", font=BOLD)
        files = [f.rsplit("/", 1)[-1] for f in content if f.startswith("assets/") and (BASE / f).exists()]
        rows = changes + [f"附件：{f}" for f in files]
        say("\n".join("・" + r for r in rows) or "・（文章沒有修改）")
        if files:
            say("附件裡有沒有電話、學號、地址或別人的名字？確認過再上傳。", foreground="#a33b00")
        both = tk.BooleanVar(value=False)
        if other:
            ttk.Checkbutton(box, variable=both, text="網頁或程式也有改，一起上傳").pack(anchor="w")
            say("、".join(other), foreground="#555555")
        if unused:
            say("這些附件沒有文章用到，不會上傳：" + "、".join(u.rsplit("/", 1)[-1] for u in unused), foreground="#555555")
        answer = [None]

        def done(ok):
            answer[0] = both.get() if ok else None
            win.destroy()

        row = ttk.Frame(box)
        row.pack(anchor="e", pady=(8, 0))
        ttk.Button(row, text="先不要", command=lambda: done(False)).pack(side="left", padx=6)
        ttk.Button(row, text="上傳", style="Main.TButton", command=lambda: done(True)).pack(side="left")
        win.bind("<Escape>", lambda _e: done(False))
        win.geometry(f"+{self.root.winfo_rootx() + 160}+{self.root.winfo_rooty() + 80}")
        win.grab_set()
        self.dialog = win, done, both
        self.root.wait_window(win)
        return answer[0]

    def upload_job(self, files, message, lines, checks):
        """在背景執行，畫面才不會卡住。這裡不能直接動視窗，結果丟進 self.jobs。"""
        try:
            upload(files, message)
        except (RuntimeError, OSError) as e:
            self.jobs.put(("fail", str(e)))
            return
        if lines:
            write_log(lines, f"{date.today():%Y-%m-%d}")
        self.jobs.put(("sent", ""))
        for _ in range(30):
            try:
                if all(self.live(f) == json.loads((BASE / f).read_text("utf-8")) for f in checks):
                    break
            except (OSError, ValueError):
                pass
            time.sleep(10)
        else:
            self.jobs.put(("slow", ""))
            return
        self.jobs.put(("live", ""))

    @staticmethod
    def live(file):
        with urllib.request.urlopen(f"{SITE}{file}?v={time.time()}", timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    def poll(self):
        while not self.jobs.empty():
            kind, text = self.jobs.get()
            if kind == "fail":
                self.upload_button.state(["!disabled"])
                self.show_waiting()
                messagebox.showerror("沒有上傳成功", "內容都還在電腦裡，沒有不見。\n先確認網路，再按一次「上傳到網站」。\n\n"
                                     f"電腦的原始訊息：\n{text[-600:]}", parent=self.root)
            elif kind == "sent":
                self.upload_button.state(["!disabled"])
                self.status["text"] = "已上傳，等網站更新中，通常一兩分鐘。可以繼續寫，也可以關掉。"
            elif kind == "live":
                self.status["text"] = "網站更新好了，別人已經看得到。"
            elif kind == "slow":
                self.status["text"] = "已上傳，但網站還沒換成新的。過幾分鐘再按「打開線上網站」看看。"
        self.root.after(300, self.poll)

    def close(self):
        if self.leave():
            if self.server:
                self.server.shutdown()
            self.root.destroy()


if __name__ == "__main__":
    if sys.platform == "win32":
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    window = tk.Tk()
    App(window)
    window.mainloop()
