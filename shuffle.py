"""Shuffle the files in a folder and let the QQ Music desktop app play them."""

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import tempfile
from threading import Thread
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.messagebox import showerror

import win32event

from qq_native import PlaybackError, QQMusic, find_player, player_command_batches
from shuffle_order import LEVELS, NORMAL, OPENING_SIZE, arrange_songs, artist_key, artist_names


DEFAULT_LIBRARY = Path(r"F:\音乐")
SETTINGS_FILE = Path(__file__).with_name("settings.json")
RECENT_FILE = Path(__file__).with_name("recent.json")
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

    @classmethod
    def load(cls):
        raw = read_json(SETTINGS_FILE, {})
        if not isinstance(raw, dict):
            return cls()
        weights = raw.get("weights")
        return cls(
            weights={name: weight for name, weight in weights.items()
                     if artist_key(name) and type(weight) is int and weight in LEVELS.values() and weight != NORMAL}
            if isinstance(weights, dict) else {},
            separate_artists=raw.get("separate_artists") is not False,
            avoid_recent=raw.get("avoid_recent") is not False,
        )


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


def start_round(folder: Path, report, settings: ShuffleSettings | None = None) -> list[Path]:
    settings = settings or ShuffleSettings.load()
    folder = folder.resolve()
    songs = scan_music(folder)
    if not songs:
        raise PlaybackError("这个文件夹及其子文件夹里没有支持的音频。")
    player = QQMusic(find_player())
    lock = win32event.CreateMutex(None, False, r"Local\QQMusicLocalShuffle")
    acquired = False
    try:
        acquired = win32event.WaitForSingleObject(lock, 0) in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED)
        if not acquired:
            raise PlaybackError("另一个随机播放窗口正在提交队列。")
        recent = []
        if settings.avoid_recent:
            saved = read_json(RECENT_FILE, [])
            if isinstance(saved, list):
                recent = [path for path in saved[:OPENING_SIZE] if isinstance(path, str)]
        songs = arrange_songs(songs, settings.weights, settings.separate_artists, recent)
        commands = list(player_command_batches(player.executable, songs))
        report(f"已洗牌 {len(songs)} 个文件，正在准备 QQ 音乐。")
        player.open()
        player.set_ordered()
        player.reset_audition()
        player.reset_queue()
        report(f"已切换为顺序播放，正在提交 {len(songs)} 个文件。")
        player.play(commands)
        message = f"已向 QQ 音乐提交 {len(songs)} 个文件。"
        try:
            save_json(RECENT_FILE, [str(song) for song in songs[:OPENING_SIZE]])
        except OSError:
            message += " 开头记录保存失败。"
        report(message)
    finally:
        if acquired:
            win32event.ReleaseMutex(lock)
        lock.Close()
    return songs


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
    result = None

    def save():
        nonlocal result
        updated = ShuffleSettings({names[key]: weight for key, weight in weights.items()}, separate.get(), avoid.get())
        try:
            save_json(SETTINGS_FILE, asdict(updated))
        except OSError as error:
            showerror("未能保存歌手优先度", str(error), parent=dialog)
            return
        result = updated
        dialog.destroy()

    actions = ttk.Frame(body)
    actions.grid(row=6, column=0, sticky="e", pady=(10, 0))
    ttk.Button(actions, text="取消", command=dialog.destroy).pack(side="left", padx=(0, 6))
    ttk.Button(actions, text="保存", command=save).pack(side="left")
    search.trace_add("write", refresh)
    refresh()
    query.focus_set()
    dialog.wait_visibility()
    dialog.grab_set()
    parent.wait_window(dialog)
    return result


def main() -> None:
    app = tk.Tk()
    app.title("QQ 音乐 · 本地随机播放")
    app.iconbitmap(str(Path(__file__).with_name("shuffle.ico")))
    app.geometry("690x450")
    app.minsize(585, 370)
    app.option_add("*Font", ("Microsoft YaHei UI", 10))

    body = ttk.Frame(app, padding=(22, 20))
    body.pack(fill="both", expand=True)
    body.columnconfigure(0, weight=1)
    body.rowconfigure(5, weight=1)
    ttk.Label(body, text="本地随机播放", font=("Microsoft YaHei UI", 17, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
    folder = tk.StringVar(value=str(DEFAULT_LIBRARY))
    status = tk.StringVar(value="每轮重新洗牌，每个文件在本轮只排一次。")
    settings = ShuffleSettings.load()
    work = SimpleQueue()

    def choose_folder() -> None:
        selected = filedialog.askdirectory(parent=app, initialdir=folder.get())
        if selected:
            folder.set(selected)

    path_entry = ttk.Entry(body, textvariable=folder)
    path_entry.grid(row=1, column=0, sticky="ew", pady=(16, 8))
    browse = ttk.Button(body, text="选择文件夹", command=choose_folder)
    browse.grid(row=1, column=1, padx=(10, 0), sticky="ew")
    ttk.Label(body, text="开始新一轮会清空 QQ 音乐的试听列表和当前播放队列。").grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 9))

    def run(folder_path: Path) -> None:
        try:
            songs = start_round(folder_path, lambda message: work.put(("progress", message)), settings)
        except Exception as error:
            work.put(("error", str(error)))
        else:
            work.put(("done", songs))

    def poll() -> None:
        try:
            kind, payload = work.get_nowait()
        except Empty:
            app.after(120, poll)
            return
        if kind == "progress":
            status.set(payload)
            app.after(15, poll)
            return
        path_entry.state(["!disabled"])
        browse.state(["!disabled"])
        priorities.state(["!disabled"])
        play.state(["!disabled"])
        if kind == "error":
            status.set("本轮提交中止。")
            app.deiconify()
            showerror("QQ 音乐随机播放", payload, parent=app)
            return
        queue_list.delete(0, "end")
        queue_list.insert("end", *(f"{index:>3}  {path.stem}" for index, path in enumerate(payload, 1)))

    def launch() -> None:
        folder_path = Path(folder.get().strip().strip('"')).expanduser()
        if not folder.get().strip() or not folder_path.is_dir():
            showerror("QQ 音乐随机播放", "请选择一个能打开的音乐文件夹。", parent=app)
            return
        path_entry.state(["disabled"])
        browse.state(["disabled"])
        priorities.state(["disabled"])
        play.state(["disabled"])
        status.set("正在扫描音频文件……")
        Thread(target=run, args=(folder_path,), daemon=True).start()
        app.after(100, poll)

    def configure():
        nonlocal settings
        chosen = edit_weights(app, Path(folder.get().strip().strip('"')).expanduser(), settings)
        if chosen is not None:
            settings = chosen
            status.set(f"已保存歌手优先度，{len(settings.weights)} 位歌手设置了优先。")

    controls = ttk.Frame(body)
    controls.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 13))
    play = ttk.Button(controls, text="洗牌并用 QQ 音乐播放", command=launch)
    play.pack(side="left")
    priorities = ttk.Button(controls, text="歌手优先度…", command=configure)
    priorities.pack(side="left", padx=(8, 0))
    ttk.Label(body, textvariable=status).grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 5))
    track_panel = ttk.Frame(body)
    track_panel.grid(row=5, column=0, columnspan=2, sticky="nsew")
    queue_list = tk.Listbox(track_panel, activestyle="none", relief="solid", borderwidth=1, highlightthickness=0)
    scrollbar = ttk.Scrollbar(track_panel, orient="vertical", command=queue_list.yview)
    queue_list.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    queue_list.pack(side="left", fill="both", expand=True)
    app.mainloop()


if __name__ == "__main__":
    main()
