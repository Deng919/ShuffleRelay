"""Shuffle the files in a folder and let the QQ Music desktop app play them."""

from argparse import ArgumentParser
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
import tempfile
from threading import Thread
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.messagebox import askyesno, showerror
from uuid import uuid4

import pywintypes
import win32event

from qq_native import PlaybackError, QQMusic, current_title, find_player, player_command_batches
from shuffle_order import (
    LEVELS, NORMAL, OPENING_SIZE, PRIORITY_WINDOW, arrange_songs, artist_key, artist_names,
    priority_weight, song_title,
)


DEFAULT_LIBRARY = Path.home() / "Music"
APP_DIR = Path(__file__).parent
DATA_DIR = (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ShuffleRelay"
    if getattr(sys, "frozen", False) else APP_DIR
)
SETTINGS_FILE = DATA_DIR / "settings.json"
RECENT_FILE = DATA_DIR / "recent.json"
ROUND_FILE = DATA_DIR / "round.json"
AUDIO_EXTENSIONS = frozenset("""
    .mp3 .flac .wav .m4a .aac .ogg .opus .wma .ape .aif .aiff .mpc
    .mflac .mgg .mmp4 .qmc0 .qmc2 .qmc3 .qmc4 .qmc6 .qmc8 .qmcflac .qsc3 .tkm
""".split())


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@dataclass
class ShuffleSettings:
    weights: dict[str, int] = field(default_factory=dict)
    separate_artists: bool = True
    avoid_recent: bool = True
    priority_goal: int = 0

    @classmethod
    def load(cls):
        raw = read_json(SETTINGS_FILE, {})
        if not isinstance(raw, dict):
            return cls()
        weights = raw.get("weights")
        goal = raw.get("priority_goal")
        return cls(
            weights={name: weight for name, weight in weights.items()
                     if artist_key(name) and type(weight) is int and weight in LEVELS.values() and weight != NORMAL}
            if isinstance(weights, dict) else {},
            separate_artists=raw.get("separate_artists") is not False,
            avoid_recent=raw.get("avoid_recent") is not False,
            priority_goal=max(0, min(PRIORITY_WINDOW, goal)) if type(goal) is int else 0,
        )


@dataclass
class SavedRound:
    id: str
    songs: list[Path]
    position: int

    @classmethod
    def load(cls):
        raw = read_json(ROUND_FILE, {})
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            return None
        songs, position = raw.get("songs"), raw.get("position")
        if (not isinstance(songs, list) or not all(isinstance(song, str) and Path(song).is_absolute() for song in songs)
                or type(position) is not int or not 0 <= position < len(songs)):
            return None
        return cls(raw["id"], list(map(Path, songs)), position)

    def save(self) -> None:
        save_json(ROUND_FILE, {"id": self.id, "songs": list(map(str, self.songs)), "position": self.position})


@dataclass
class PlaybackResult:
    round: SavedRound
    submitted: int
    received: int | None
    missing: int
    saved: bool


def scan_music(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise PlaybackError("请选择一个能打开的音乐文件夹。")

    def fail(error: OSError) -> None:
        raise error

    files = []
    for root, directories, names in os.walk(folder, onerror=fail):
        parent = Path(root)
        directories[:] = [name for name in directories if not (parent / name).is_junction()]
        for name in names:
            path = parent / name
            if path.suffix.lower() in AUDIO_EXTENSIONS and not path.is_symlink():
                files.append(path)
    return files


def preview_round(folder: Path, settings: ShuffleSettings) -> list[Path]:
    songs = scan_music(folder.resolve())
    if not songs:
        raise PlaybackError("这个文件夹及其子文件夹里没有支持的音频。")
    recent = []
    if settings.avoid_recent:
        saved = read_json(RECENT_FILE, [])
        if isinstance(saved, list):
            recent = [path for path in saved[:OPENING_SIZE] if isinstance(path, str)]
    return arrange_songs(songs, settings.weights, settings.separate_artists, recent, priority_goal=settings.priority_goal)


@contextmanager
def playback_lock():
    lock = win32event.CreateMutex(None, False, r"Local\QQMusicLocalShuffle")
    acquired = False
    try:
        acquired = win32event.WaitForSingleObject(lock, 0) in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED)
        yield acquired
    finally:
        if acquired:
            win32event.ReleaseMutex(lock)
        lock.Close()


def find_position(songs: list[Path], title: str) -> int | None:
    name = artist_key(title)
    if not name:
        return None
    matches = []
    for index, song in enumerate(songs):
        artists = artist_names(song)
        caption = f"{song_title(song)} - {' / '.join(artists)}" if artists else song.stem
        if name in (artist_key(song.stem), artist_key(caption), artist_key(song_title(song))):
            matches.append(index)
    return matches[0] if len(matches) == 1 else None


def play_round(songs: list[Path], start: int, report) -> PlaybackResult:
    with playback_lock() as acquired:
        if not acquired:
            raise PlaybackError("另一个 ShuffleRelay 窗口正在提交队列。")
        remaining = [(index, song) for index, song in enumerate(songs[start:], start) if song.is_file()]
        if not remaining:
            raise PlaybackError("从这个位置起没有可播放的本地文件。")
        player = QQMusic(find_player())
        commands = list(player_command_batches(player.executable, [song for _, song in remaining]))
        report(f"正在准备 QQ 音乐，本次计划提交 {len(remaining)} 首。")
        player.open()
        player.set_ordered()
        player.reset_audition()
        player.reset_queue()
        report(f"正在提交 {len(remaining)} 首到 QQ 音乐……")
        player.play(commands)
        report("正在读取 QQ 音乐的实际队列数量……")
        try:
            received = player.queue_count(len(remaining))
        except (RuntimeError, OSError, pywintypes.error, ImportError, ValueError):
            received = None
        state = SavedRound(uuid4().hex, songs, remaining[0][0])
        saved = True
        try:
            state.save()
            if start == 0:
                save_json(RECENT_FILE, [str(song) for _, song in remaining[:OPENING_SIZE]])
        except OSError:
            saved = False
        return PlaybackResult(state, len(remaining), received, len(songs) - start - len(remaining), saved)


def update_position(state: SavedRound) -> SavedRound:
    with playback_lock() as acquired:
        if not acquired:
            return state
        active = SavedRound.load()
        if active is None or active.id != state.id:
            return active or state
        try:
            matched = find_position(state.songs, current_title())
            if matched is not None and matched > active.position:
                active.position = matched
                active.save()
        except (OSError, PlaybackError, pywintypes.error):
            pass
        return active


def edit_weights(parent, folder: Path, settings: ShuffleSettings) -> ShuffleSettings | None:
    names = {artist_key(name): name for name in settings.weights}
    weights = {artist_key(name): weight for name, weight in settings.weights.items()}
    if folder.is_dir():
        try:
            songs = scan_music(folder)
        except OSError as error:
            showerror("歌手优先度", str(error), parent=parent)
            return None
        for song in songs:
            for name in artist_names(song):
                names.setdefault(artist_key(name), name)

    dialog = tk.Toplevel(parent)
    dialog.title("歌手优先度")
    dialog.transient(parent)
    dialog.minsize(440, 390)
    body = ttk.Frame(dialog, padding=16)
    body.pack(fill="both", expand=True)
    body.columnconfigure(0, weight=1)
    body.rowconfigure(2, weight=1)
    search = tk.StringVar()
    separate = tk.BooleanVar(value=settings.separate_artists)
    avoid = tk.BooleanVar(value=settings.avoid_recent)
    priority_goal = tk.StringVar(value=str(settings.priority_goal))
    ttk.Label(body, text="搜索歌手，选中一行或多行后设置优先度。").grid(row=0, column=0, sticky="w")
    query = ttk.Entry(body, textvariable=search)
    query.grid(row=1, column=0, sticky="ew", pady=(5, 8))
    list_panel = ttk.Frame(body)
    list_panel.grid(row=2, column=0, sticky="nsew")
    listing = ttk.Treeview(list_panel, columns=("level",), selectmode="extended", height=9)
    listing.heading("#0", text="歌手")
    listing.column("#0", width=245, stretch=True)
    listing.heading("level", text="优先度")
    listing.column("level", width=85, stretch=False)
    scroll = ttk.Scrollbar(list_panel, orient="vertical", command=listing.yview)
    listing.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    listing.pack(side="left", fill="both", expand=True)
    levels = {weight: label for label, weight in LEVELS.items()}

    def refresh(*_):
        listing.delete(*listing.get_children())
        term = artist_key(search.get())
        for key in sorted(names):
            if term in key:
                listing.insert("", "end", iid=key, text=names[key], values=(levels[weights.get(key, NORMAL)],))

    def set_level(weight):
        for key in listing.selection():
            if weight == NORMAL:
                weights.pop(key, None)
            else:
                weights[key] = weight
            listing.set(key, "level", levels[weight])

    buttons = ttk.Frame(body)
    buttons.grid(row=3, column=0, sticky="w", pady=(8, 5))
    for label, weight in LEVELS.items():
        ttk.Button(buttons, text=label, command=lambda value=weight: set_level(value)).pack(side="left", padx=(0, 6))
    ttk.Checkbutton(body, text="尽量错开同歌手", variable=separate).grid(row=4, column=0, sticky="w")
    ttk.Checkbutton(body, text=f"开头尽量避开上一轮前 {OPENING_SIZE} 首", variable=avoid).grid(row=5, column=0, sticky="w")
    goal_row = ttk.Frame(body)
    goal_row.grid(row=6, column=0, sticky="w", pady=(6, 0))
    ttk.Label(goal_row, text=f"前 {PRIORITY_WINDOW} 首至少安排").pack(side="left")
    ttk.Spinbox(goal_row, from_=0, to=PRIORITY_WINDOW, textvariable=priority_goal, width=4).pack(side="left", padx=5)
    ttk.Label(goal_row, text="首优先歌手歌曲（0 为关闭）").pack(side="left")
    result = None

    def save():
        nonlocal result
        try:
            goal = int(priority_goal.get())
        except ValueError:
            goal = -1
        if not 0 <= goal <= PRIORITY_WINDOW:
            showerror("歌手优先度", f"请输入 0 到 {PRIORITY_WINDOW} 的整数。", parent=dialog)
            return
        updated = ShuffleSettings({names[key]: weight for key, weight in weights.items()}, separate.get(), avoid.get(), goal)
        try:
            save_json(SETTINGS_FILE, asdict(updated))
        except OSError as error:
            showerror("未能保存歌手优先度", str(error), parent=dialog)
            return
        result = updated
        dialog.destroy()

    actions = ttk.Frame(body)
    actions.grid(row=7, column=0, sticky="e", pady=(10, 0))
    ttk.Button(actions, text="取消", command=dialog.destroy).pack(side="left", padx=(0, 6))
    ttk.Button(actions, text="保存", command=save).pack(side="left")
    search.trace_add("write", refresh)
    refresh()
    query.focus_set()
    dialog.wait_visibility()
    dialog.grab_set()
    parent.wait_window(dialog)
    return result


def main(initial_folder: Path = DEFAULT_LIBRARY) -> None:
    packaged = getattr(sys, "frozen", False)
    if packaged:
        from updater import VERSION, check_update, download_update, restart_with_update

    app = tk.Tk()
    app.title("ShuffleRelay · QQ 音乐")
    app.iconbitmap(str(APP_DIR / "shuffle.ico"))
    app.geometry("1080x660")
    app.minsize(940, 550)
    app.configure(background="#E9EEF4")
    font = ("Microsoft YaHei UI", 10)
    app.option_add("*Font", font)
    style = ttk.Style(app)
    style.theme_use("clam")
    style.configure(".", font=font, foreground="#1D2A3A")
    style.configure("TButton", padding=(11, 8), background="#EDF2F7", bordercolor="#CFD9E5", relief="flat")
    style.map("TButton", background=[("active", "#DFE9F5")])
    style.configure("Primary.TButton", foreground="#FFFFFF", background="#174FBC", bordercolor="#174FBC")
    style.map("Primary.TButton", background=[("disabled", "#DCE4EF"), ("active", "#103E97")],
              foreground=[("disabled", "#56708F")])
    style.configure("TEntry", padding=6, fieldbackground="#FFFFFF")
    style.configure("Treeview", rowheight=31, background="#FFFFFF", fieldbackground="#FFFFFF", borderwidth=0)
    style.configure("Treeview.Heading", padding=8, background="#E8EFF7", relief="flat")
    style.map("Treeview", background=[("selected", "#D2E3FB")], foreground=[("selected", "#122C4C")])

    header = tk.Frame(app, background="#182C47", padx=24, pady=16)
    header.pack(fill="x")
    tk.Label(header, text="ShuffleRelay", font=("Segoe UI", 25, "bold"), background="#182C47", foreground="#FFFFFF").pack(side="left")
    tk.Label(header, text="本地随机播放  /  QQ 音乐", font=font, background="#182C47", foreground="#D0DDF0").pack(side="left", padx=(18, 0))

    body = tk.Frame(app, background="#E9EEF4", padx=18, pady=16)
    body.pack(fill="both", expand=True)
    sidebar = tk.Frame(body, background="#F7F9FC", padx=15, pady=15)
    sidebar.pack(side="left", fill="y", padx=(0, 13))
    panel = tk.Frame(body, background="#FFFFFF", padx=17, pady=14)
    panel.pack(side="left", fill="both", expand=True)

    folder = tk.StringVar(value=str(initial_folder.expanduser()))
    status = tk.StringVar(value="预览后再开始播放，也可以继续已保存的一轮。")
    settings = ShuffleSettings.load()
    saved_round = SavedRound.load()
    preview = None
    busy = False
    work = SimpleQueue()
    update_checks = SimpleQueue()
    checking_update = False

    def label(parent, text="", *, variable=None, size=10, bold=False, muted=False, wrap=0):
        return tk.Label(
            parent, text=text, textvariable=variable, anchor="w", justify="left", wraplength=wrap,
            font=("Microsoft YaHei UI", size, "bold" if bold else "normal"),
            background=parent.cget("background"), foreground="#435772" if muted else "#172B47",
        )

    def choose_folder() -> None:
        initial = folder_path()
        selected = filedialog.askdirectory(parent=app, initialdir=initial if initial.is_dir() else Path.home())
        if selected:
            folder.set(selected)

    def run(kind, operation) -> None:
        try:
            result = operation()
        except Exception as error:
            work.put(("error", str(error)))
        else:
            work.put((kind, result))

    def poll() -> None:
        nonlocal busy, preview, saved_round
        try:
            kind, payload = work.get_nowait()
        except Empty:
            app.after(120, poll)
            return
        if kind == "progress":
            status.set(payload)
            app.after(15, poll)
            return
        busy = False
        if kind == "error":
            status.set(payload)
        elif kind == "update":
            try:
                restart_with_update(payload, sys.argv[1:])
            except OSError:
                payload.candidate.unlink(missing_ok=True)
                status.set("无法启动更新程序，请重试或从产品页下载新版。")
            else:
                app.destroy()
                return
        elif kind == "preview":
            preview = payload
            status.set("可以调整本轮顺序，准备好后点「播放本轮」。")
        else:
            saved_round = payload.round
            preview = None
            actual = payload.received
            verification = "实际数量未能读取" if actual is None else f"实际入队 {actual} 首"
            message = f"计划提交 {payload.submitted} 首，{verification}。"
            if actual is not None and actual != payload.submitted:
                message += " 队列数量不一致。"
            if payload.missing:
                message += f" 已跳过找不到的 {payload.missing} 个文件。"
            if not payload.saved:
                message += " 保存进度或开头记录失败。"
            status.set(message)
        refresh()

    def begin(kind, message, operation) -> None:
        nonlocal busy
        busy = True
        status.set(message)
        update_buttons()
        Thread(target=run, args=(kind, operation), daemon=True).start()
        app.after(100, poll)

    def check_for_updates(manual=False) -> None:
        nonlocal checking_update
        if busy or checking_update:
            if not manual:
                app.after(4000, check_for_updates)
            return
        checking_update = True
        update_button.state(["disabled"])
        if manual:
            status.set("正在检查更新……")

        def check():
            try:
                release = check_update()
            except Exception:
                update_checks.put((None, True))
            else:
                update_checks.put((release, False))

        Thread(target=check, daemon=True).start()

        def finish_check():
            nonlocal checking_update
            if busy or update_checks.empty():
                app.after(350, finish_check)
                return
            release, failed = update_checks.get_nowait()
            checking_update = False
            update_buttons()
            if release is None:
                if manual:
                    status.set("无法核实更新，请稍后重试。" if failed else f"当前已是最新版 {VERSION}。")
                return
            if askyesno(
                "ShuffleRelay 更新",
                f"发现版本 {release.version}（约 {release.size / 1024**2:.0f} MB）。\n下载完成后会重启 ShuffleRelay。现在更新吗？",
                parent=app,
            ):
                begin("update", "正在准备下载更新……",
                      lambda: download_update(release, lambda message: work.put(("progress", message))))
            elif manual:
                status.set(f"版本 {release.version} 可在下次检查时安装。")

        app.after(350, finish_check)

    def folder_path() -> Path:
        return Path(folder.get().strip().strip('"')).expanduser()

    def create_preview() -> None:
        path = folder_path()
        if not path.is_absolute():
            status.set("请选择音乐文件夹的完整路径。")
            return
        begin("preview", "正在扫描文件并排顺序……", lambda: preview_round(path, settings))

    def configure():
        nonlocal settings
        chosen = edit_weights(app, folder_path(), settings)
        if chosen is not None:
            settings = chosen
            status.set("设置已保存。重新生成预览时会应用新的排歌规则。")

    def select_index() -> int | None:
        selection = listing.selection()
        return int(selection[0]) if selection else None

    def revise(move_to_end: bool) -> None:
        index = select_index()
        if preview is not None and index is not None:
            song = preview.pop(index)
            if move_to_end:
                preview.append(song)
            refresh()
            if preview:
                row = str(min(index, len(preview) - 1))
                listing.selection_set(row)
                listing.see(row)

    def start_preview() -> None:
        if preview:
            submit(preview.copy(), 0)

    def resume(manual: bool = False) -> None:
        nonlocal saved_round
        if saved_round is None:
            return
        if manual:
            index = select_index()
        else:
            saved_round = update_position(saved_round)
            index = saved_round.position
        if index is not None:
            submit(saved_round.songs, index)

    def submit(songs: list[Path], start: int) -> None:
        def report(message):
            work.put(("progress", message))
        begin("played", "正在准备 QQ 音乐……", lambda: play_round(songs, start, report))

    def show_saved() -> None:
        nonlocal preview
        preview = None
        refresh()

    label(sidebar, "音乐文件夹", bold=True).pack(fill="x")
    path_entry = ttk.Entry(sidebar, textvariable=folder, width=23)
    path_entry.pack(fill="x", pady=(7, 6))
    browse = ttk.Button(sidebar, text="选择文件夹", command=choose_folder)
    browse.pack(fill="x")
    priorities = ttk.Button(sidebar, text="歌手优先度与排歌规则", command=configure)
    priorities.pack(fill="x", pady=(7, 0))
    if packaged:
        update_button = ttk.Button(sidebar, text=f"检查更新  ·  {VERSION}", command=lambda: check_for_updates(True))
        update_button.pack(fill="x", pady=(7, 0))
    ttk.Separator(sidebar).pack(fill="x", pady=16)
    resume_button = ttk.Button(sidebar, text="继续上次", style="Primary.TButton", command=resume)
    resume_button.pack(fill="x")
    generate_button = ttk.Button(sidebar, text="预览新一轮", command=create_preview)
    generate_button.pack(fill="x", pady=(7, 0))
    pointer = tk.StringVar()
    label(sidebar, variable=pointer, wrap=180, muted=True).pack(fill="x", pady=(12, 0))
    label(sidebar, "开始或续播会替换 QQ 音乐的当前队列和试听列表。",
          wrap=180, muted=True).pack(side="bottom", fill="x", pady=(12, 0))

    heading = tk.StringVar()
    details = tk.StringVar()
    label(panel, variable=heading, size=16, bold=True).pack(fill="x")
    label(panel, variable=details, muted=True).pack(fill="x", pady=(3, 10))
    label(panel, variable=status, muted=True, wrap=565).pack(side="bottom", fill="x", pady=(8, 0))
    actions = tk.Frame(panel, background="#FFFFFF")
    actions.pack(side="bottom", fill="x", pady=(10, 0))
    table = tk.Frame(panel, background="#FFFFFF")
    table.pack(fill="both", expand=True)
    listing = ttk.Treeview(table, columns=("number", "song", "artist"), show="headings", selectmode="browse")
    listing.heading("number", text="顺序")
    listing.heading("song", text="歌曲")
    listing.heading("artist", text="歌手")
    listing.column("number", width=65, stretch=False, anchor="center")
    listing.column("song", width=345, minwidth=170)
    listing.column("artist", width=180, minwidth=100)
    listing.tag_configure("alternate", background="#F3F7FC")
    listing.tag_configure("position", background="#DFEBFC", foreground="#124697")
    scrollbar = ttk.Scrollbar(table, orient="vertical", command=listing.yview)
    listing.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    listing.pack(side="left", fill="both", expand=True)
    play_button = ttk.Button(actions, text="播放本轮", style="Primary.TButton", command=start_preview)
    delay_button = ttk.Button(actions, text="移到队尾", command=lambda: revise(True))
    skip_button = ttk.Button(actions, text="本轮跳过", command=lambda: revise(False))
    saved_button = ttk.Button(actions, text="返回上次队列", command=show_saved)
    from_here = ttk.Button(actions, text="从选中歌曲继续", command=lambda: resume(True))

    def update_buttons() -> None:
        selected = select_index() is not None
        for widget, enabled in (
            (path_entry, True), (browse, True), (priorities, True), (generate_button, True),
            (resume_button, saved_round is not None), (play_button, bool(preview)),
            (delay_button, selected and bool(preview)), (skip_button, selected and bool(preview)),
            (saved_button, saved_round is not None), (from_here, selected and saved_round is not None),
        ):
            widget.state(["!disabled"] if not busy and enabled else ["disabled"])
        if packaged:
            update_button.state(["disabled"] if busy or checking_update else ["!disabled"])

    def refresh() -> None:
        listing.delete(*listing.get_children())
        for button in (play_button, delay_button, skip_button, saved_button, from_here):
            button.pack_forget()
        position = None
        if saved_round:
            pointer.set(f"上次位置  {saved_round.position + 1}/{len(saved_round.songs)}\n{song_title(saved_round.songs[saved_round.position])}")
        else:
            pointer.set("开始播放后会保存本轮顺序。")
        if preview is not None:
            tracks = preview
            heading.set("新一轮预览")
            weights = {artist_key(name): value for name, value in settings.weights.items()}
            opening = tracks[:PRIORITY_WINDOW]
            qualified = sum(priority_weight(song, weights) > NORMAL for song in opening)
            goal = f" / 目标 {settings.priority_goal} 首" if settings.priority_goal else ""
            details.set(f"共 {len(tracks)} 首  ·  前 {len(opening)} 首有 {qualified} 首来自优先歌手{goal}")
            for button in (play_button, delay_button, skip_button, saved_button):
                button.pack(side="left", padx=(0, 7))
        elif saved_round:
            tracks = saved_round.songs
            position = saved_round.position
            heading.set("上次播放队列")
            details.set(f"共 {len(tracks)} 首  ·  从第 {position + 1} 首接着播放")
            from_here.pack(side="left")
        else:
            tracks = []
            heading.set("播放队列")
            details.set("点「预览新一轮」查看排好的歌曲。")
        for index, song in enumerate(tracks):
            tag = "position" if index == position else "alternate" if index % 2 else ""
            listing.insert("", "end", iid=str(index),
                           values=(str(index + 1), song_title(song), " / ".join(artist_names(song))), tags=(tag,))
        if position is not None:
            listing.see(str(position))
        update_buttons()

    def track_progress() -> None:
        nonlocal saved_round
        if not busy and saved_round is not None:
            active = update_position(saved_round)
            if (active.id, active.position) != (saved_round.id, saved_round.position):
                previous = saved_round
                saved_round = active
                if preview is None and (active.id != previous.id or not listing.selection()):
                    refresh()
                else:
                    pointer.set(f"上次位置  {active.position + 1}/{len(active.songs)}\n{song_title(active.songs[active.position])}")
                    if preview is None:
                        listing.item(str(previous.position), tags=("alternate",) if previous.position % 2 else ())
                        listing.item(str(active.position), tags=("position",))
                        details.set(f"共 {len(active.songs)} 首  ·  从第 {active.position + 1} 首接着播放")
        app.after(6000, track_progress)

    listing.bind("<<TreeviewSelect>>", lambda _: update_buttons())
    app.protocol("WM_DELETE_WINDOW", lambda: status.set("正在处理，请稍候。") if busy else app.destroy())
    refresh()
    app.after(500, track_progress)
    if packaged:
        app.after(2500, check_for_updates)
    app.mainloop()


if __name__ == "__main__":
    parser = ArgumentParser(description="ShuffleRelay")
    parser.add_argument("--library", type=Path, default=DEFAULT_LIBRARY, help="initial music folder")
    main(parser.parse_args().library)
