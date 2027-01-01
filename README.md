# ShuffleRelay

ShuffleRelay 给本地音乐文件洗牌，再把播放顺序交给 QQ 音乐 Windows 客户端。支持歌手权重、队列预览和续播。

## 安装与启动

需要 Windows 10 或 11、已安装的 QQ 音乐桌面版，以及带 Tkinter 的 Python 3.12 或 3.13。可以从 GitHub 下载 ZIP，解压后在项目目录打开 PowerShell。使用 Git 时，先在你选好的目录运行 `git clone https://github.com/Deng919/ShuffleRelay.git`，再进入 `ShuffleRelay`。

在项目目录运行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe shuffle.py
```

使用 Python 3.13 时，把第一行的 `-3.12` 换成 `-3.13`。如果安装时没有启用 `py` 启动器，可以用相应版本的 `python.exe` 创建虚拟环境。

安装后也可以双击 `打开随机播放.cmd`。程序打开后，点「选择文件夹」选择音乐目录。初始目录是 Windows 用户目录下的 `Music`，扫描范围包括选定目录及其子目录。也可以用 `--library` 指定打开时的目录。

```powershell
.\.venv\Scripts\python.exe shuffle.py --library "E:\Music Collection"
```

## 播放

- 「预览新一轮」会重新扫描文件夹并洗牌，每个文件排一次。选中行后可移到队尾或本轮跳过，也可以直接点「播放本轮」。
- 「继续上次」会沿用保存的顺序，从记下的那首歌开头开始播放。工具开启时会在歌曲可以唯一匹配的情况下，根据 QQ 音乐窗口标题保存位置。也可以在上次队列中选一首，再点「从选中歌曲继续」。
- 提交后会读 QQ 音乐右下角「播放队列」显示的总数，与计划提交数对照。无法读到时会提示数量未核实。续播时已移走的文件会跳过并显示数量。

## 排歌规则

点「歌手优先度」可以搜索并选中歌手，设为「普通」「优先」或「更优先」，再保存。三档权重是 1、2、4，优先歌手的文件平均会排得更靠前。歌手根据文件名中的「歌名 - 歌手」识别，两位歌手合唱时采用他们当中较高的优先度。

可以设置前 20 首至少安排多少首优先歌手的歌曲，默认值 0 表示关闭。优先歌曲数量不足时，预览会显示实际数量。目标可能优先于开头避让和相邻错开。两个避让选项默认开启。

开始播放或续播会替换 QQ 音乐的「试听列表」和当前「播放队列」，并设置顺序播放。QQ 音乐负责读取各文件和判断下载权限。配置、上轮开头和续播进度保存在项目目录已忽略的 `settings.json`、`recent.json`、`round.json`。

## 兼容性与项目文件

已用 QQ 音乐 18.37.29 验证。工具通过 QQ 音乐在 Windows 注册的文件关联查找客户端，用本地 OCR 读取队列数量。提交队列时请让 QQ 音乐的普通主窗口留在前台。客户端界面更新后，按钮识别可能受影响。

`shuffle.py` 负责窗口、文件扫描和设置。`shuffle_order.py` 生成播放顺序。`qq_native.py` 将文件按顺序交给桌面端注册的播放及入队命令。`controls/` 保存用于定位 QQ 音乐按钮的小图。测试记录见 [MEMORY.md](MEMORY.md)。
