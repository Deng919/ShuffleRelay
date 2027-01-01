"""Shuffle the files in a folder and let the QQ Music desktop app play them."""

import os
from pathlib import Path
from queue import Empty, SimpleQueue
import random
from threading import Thread
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.messagebox import showerror

import win32event

from qq_native import PlaybackError, QQMusic, find_player, player_command_batches


DEFAULT_LIBRARY = Path(r"F:\音乐")
AUDIO_EXTENSIONS = frozenset("""
    .mp3 .flac .wav .m4a .aac .ogg .opus .wma .ape .aif .aiff .mpc
    .mflac .mgg .mmp4 .qmc0 .qmc2 .qmc3 .qmc4 .qmc6 .qmc8 .qmcflac .qsc3 .tkm
""".split())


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


def start_round(folder: Path, report) -> list[Path]:
    songs = scan_music(folder)
    if not songs:
        raise PlaybackError("这个文件夹及其子文件夹里没有支持的音频。")
    random.SystemRandom().shuffle(songs)
    player = QQMusic(find_player())
    commands = list(player_command_batches(player.executable, songs))
    lock = win32event.CreateMutex(None, False, r"Local\QQMusicLocalShuffle")
    acquired = False
    try:
        acquired = win32event.WaitForSingleObject(lock, 0) in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED)
        if not acquired:
            raise PlaybackError("另一个随机播放窗口正在提交队列。")
        report(f"已洗牌 {len(songs)} 个文件，正在准备 QQ 音乐。")
        player.open()
        player.set_ordered()
        player.reset_audition()
        player.reset_queue()
        report(f"已切换为顺序播放，正在提交 {len(songs)} 个文件。")
        player.play(commands)
    finally:
        if acquired:
            win32event.ReleaseMutex(lock)
        lock.Close()
    return songs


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
            songs = start_round(folder_path, lambda message: work.put(("progress", message)))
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
        play.state(["!disabled"])
        if kind == "error":
            status.set("本轮提交中止。")
            app.deiconify()
            showerror("QQ 音乐随机播放", payload, parent=app)
            return
        queue_list.delete(0, "end")
        queue_list.insert("end", *(f"{index:>3}  {path.stem}" for index, path in enumerate(payload, 1)))
        status.set(f"已向 QQ 音乐提交 {len(payload)} 个文件。")

    def launch() -> None:
        folder_path = Path(folder.get().strip().strip('"')).expanduser()
        if not folder.get().strip() or not folder_path.is_dir():
            showerror("QQ 音乐随机播放", "请选择一个能打开的音乐文件夹。", parent=app)
            return
        path_entry.state(["disabled"])
        browse.state(["disabled"])
        play.state(["disabled"])
        status.set("正在扫描音频文件……")
        Thread(target=run, args=(folder_path,), daemon=True).start()
        app.after(100, poll)

    play = ttk.Button(body, text="洗牌并用 QQ 音乐播放", command=launch)
    play.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 13))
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
