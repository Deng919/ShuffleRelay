# ShuffleRelay

ShuffleRelay 为本地音乐生成随机播放队列，再交给 QQ 音乐桌面端顺序播放。每轮每个文件只排一次，也可以把喜欢的歌手排得更靠前。

## 下载与使用

从 [GitHub Releases](https://github.com/Deng919/ShuffleRelay/releases/latest) 下载 `ShuffleRelay.exe`，双击打开。支持 Windows 10/11（x64），需已安装 QQ 音乐桌面版。EXE 已包含 Python 和所需依赖。

此版本尚无代码签名，Windows 首次打开时可能显示发布者提示。

1. 点「选择文件夹」，选中存放本地歌曲的目录。
2. 点「预览新一轮」，查看洗牌后的顺序。选中歌曲后，可以移到队尾或本轮跳过。
3. 点「播放本轮」，工具会把这轮的顺序交给 QQ 音乐，并核对实际入队数量。

开始播放或续播会替换 QQ 音乐的试听列表和当前播放队列。提交时请让 QQ 音乐的普通主窗口留在前台。

## 功能

- 歌手优先度。设为「普通」「优先」或「更优先」，也可指定前 20 首至少安排几首优先歌手的歌。歌手按「歌名 - 歌手」的文件名识别。
- 减少重复感。尽量错开相邻的同歌手歌曲，也尽量避开上轮开头的 8 首。
- 继续上次。保存整轮顺序，从记下的歌曲开头继续，也可手动选一首接着播。
- 核对入队。对照本轮计划和 QQ 音乐实际入队数量，数量不一致或读不到时会提示。
- 自动检查更新。启动时检查，也可以点「检查更新」。确认后自动下载安装并重启。v1.0.0 用户需要先从产品页下载一次新版。

产品介绍与下载见 [Shrio 上的 ShuffleRelay](https://shrio.cloud/shufflerelay/)。

<details>
<summary>开发者补充</summary>

建议用 64 位 Windows Python 3.12 或 3.13（含 Tkinter）。克隆仓库或解压源码后，在项目目录运行以下 PowerShell 命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe shuffle.py
```

用 PyInstaller 打包，在 `dist` 生成单文件 EXE。

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller ShuffleRelay.spec
```

EXE 的设置和续播记录保存在 `%LOCALAPPDATA%\ShuffleRelay`。源码运行时使用项目目录。已验证 QQ 音乐 18.37.29，客户端界面更新可能影响控件识别。实现和验证记录见 [MEMORY.md](MEMORY.md)。

发布新版时先更新 `updater.py` 的版本号，再打包。发布人员使用对应私钥生成更新清单，私钥保存在仓库外。

```powershell
.\.venv\Scripts\python.exe sign_update.py .\dist\ShuffleRelay.exe <私钥路径> .\dist\update.json
```

在对应的 GitHub Release 附加 `ShuffleRelay.exe` 和 `update.json`，核对后再发布。客户端使用内置公钥校验清单，使用签名清单中的摘要校验 EXE。

</details>
