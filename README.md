# Media Compressor v2 媒體壓縮機

> 拖入資料夾，一鍵把一堆圖片、影片「原地瘦身」。
> 影片走 NVIDIA NVENC 硬體加速（也可 CPU），圖片走多路 CPU 並行，壓縮完自動替換原檔（可選備份）。
> **v2 = 完全重寫**：決策與執行分離的型別化核心引擎、同一套引擎驅動 GUI 與 CLI、`--dry-run` 先印指令再看。

一個用 **PySide6** 寫的媒體壓縮工具（GUI＋CLI 共用同一核心）。專為「抓了一堆圖/影片想省空間」的場景設計：
拖放資料夾 → 選設定 → 按 Compress → 看統計報告。

---

## 功能特色

- **拖放即掃描**：把資料夾或檔案拖進視窗，遞迴抓取所有圖片與影片（自動排除隱藏檔、`__backup__`、`__test_output__`、`*_tmp` 暫存檔）。遞迴與否跟隨設定面板。
- **影片硬體加速**：NVENC（H.264 / HEVC / AV1）並行轉碼，也可選 CPU 編碼（x264 / x265 / SVT-AV1）。
- **三種影片壓縮模式**：
  - `Quality (CRF)`：畫質優先（不一定變小）
  - `Target bitrate`：指定目標碼率（Mbps），**保證比原檔小**
  - `Percent of original`：自動偵測原碼率，壓到原檔的 X%（偵測不到碼率時自動退階 CRF）
- **影片精細調整**：自訂 CRF（勾 Custom CRF 直接輸入 0-63）、x264/x265 編碼 preset（ultrafast~veryslow）、音訊 bitrate（32-512 kbps）、最大解析度（只縮小不放大，0=不限）。
- **自訂輸出檔名**：Output name template 用 `{stem}`（原檔名）/`{ext}`（輸出副檔名）佔位，例如 `{stem}_compressed.{ext}` → `photo_compressed.jpg`；留空 = 保留原檔名。模板名不得逃逸資料夾。
- **any-to-any 容器/編碼相容解析**：webm 容器需 AV1（否則自動降 mp4）、字幕軌不相容時自動改 mkv 或轉 mov_text、AVCHD 來源固定 m2ts 輸出。
- **圖片多路 CPU 並行**（Pillow）：
  - 可轉 JPG / PNG / WebP
  - **PNG 無損 / 有損可調**（詳見下方「PNG 壓縮設定」）
  - 可移除圖片 metadata（EXIF / XMP / PNG tEXt，例如 gallery-dl 抓來的 artist、source 資訊；預設關）
  - **多幀圖（GIF / APNG / TIFF）保留全部幀**；換格式或無損 PNG 限制會明確拒絕而不是偷偷降幀，存檔後驗證幀數、不符就刪檔報錯
- **變大不替換**（預設開）：壓縮結果如果沒有比原檔小，自動跳過、保留原檔，不會把檔案弄大。
- **備份開關**（預設關）：替換前把原檔複製到 `__backup__/`（保留修改時間），可反悔。
- **檔案驗證**：壓縮完成後自動比對開始/結束的檔案數量；若有檔案消失，會列出缺少的檔案，按 **OK** 刪除備份、按 **KEEP** 保留備份（方便還原）。
- **過濾**：可勾選「只處理圖片 / 只處理影片」，或用副檔名過濾（如 `.png,.jpg,.webp`）。
- **Test levels 按鈕**：挑一個檔案（GUI 中先選取資料列，沒選就用第一檔），一次跑多種壓縮等級，log 出每種的大小與縮減百分比，方便你挑「夠用又夠小」的參數。
- **進度與統計**：即時進度列 + 速度 + 預估剩餘時間；完成後顯示「成功 / 跳過 / 取消 / 失敗」與「節省空間」，並依格式分組統計（例：`177 PNGs 壓縮`、`120 MOVs 壓縮並轉換為 MP4`）。
- **強硬取消**：按 Cancel 會**立即終止進行中的 ffmpeg 程序**（0.1 秒內），排隊中的檔案直接標記為取消——卡在奇怪檔案（例如被鎖定的系統檔）上也能馬上停下來。
- **非媒體檔自動跳過**：拖進來的資料夾裡混了 `desktop.ini` 之類的非媒體檔，會自動跳過並寫進 log，不會卡住進度條（進度只計算媒體檔）。
- **版面（v2 重寫）**：頂部**固定工具列**（Compress / Test levels / Cancel / Log・Settings 收合開關 / 進度列）在所有分割器之外——設定表單再長，按鈕永遠不會被擠出畫面；左側主檔清單的**空狀態就是整面拖放區**，載入後表格自己接續吃拖放（不加檔不必找條狀拖放區）；右側設定 inspector 與底部 log 抽屜都可一鍵收合；狀態列在最底。
- **深色介面**：zinc 暗色主題（luminance stepping 做層次、單一紫色強調色、狀態色全部換成暗底可讀的亮色）、log 依嚴重度著色（OK 綠 / FAIL 紅 / SKIP 灰 / CANCELLED 琥珀）、拖放時 DropArea 邊框變紫高亮、表格斑馬紋＋選取列紫色調。
- **Headless CLI**（v2 新增）：同一套引擎的命令行介面，可 `--dry-run` 印出實際 ffmpeg 指令、用 JSON 設定檔批量跑、或單獨做 scan / plan / test-levels。

---

## 安裝（Windows 10/11）

1. **裝 Python 3.10+**（安裝時記得勾 Add to PATH）：https://python.org
2. **裝 ffmpeg 並加入 PATH**（影片壓縮需要）：https://www.gyan.dev/ffmpeg/builds/
   - 下載 `ffmpeg-release-essentials.zip`，解壓後把 `bin` 資料夾加進系統 PATH。
   - 驗證：開新終端機打 `ffmpeg -version` 有輸出即成功。
3. **安裝相依套件**：
   ```powershell
   cd media_compressor_v2
   pip install -r requirements.txt
   ```
4. **執行 GUI**：
   ```powershell
   python main.py
   ```
   **執行 CLI**：
   ```powershell
   python -m mc --help
   ```

### 打包成單檔 exe（選做）

```powershell
powershell -ExecutionPolicy Bypass -File build_windows.ps1
```
完成後在 `dist\MediaCompressor.exe`。（ffmpeg 仍需另外裝好並在 PATH。）

> **注意：打包需要先安裝 Visual Studio Build Tools（含「使用 C++ 的桌面開發」工作負載）**，
> 否則 PyInstaller 無法編譯 bootloader，會直接報錯。
> 下載：https://visualstudio.microsoft.com/zh-hant/downloads/#build-tools-for-visual-studio-2022
> 安裝時勾選「使用 C++ 的桌面開發」即可（不需要完整 VS IDE）。

---

## 使用方式（GUI）

1. 把資料夾（或檔案）拖進上方虛線框。
2. 右側設定面板調整參數（預設值已調好，可直接用）。
3. 按 **Compress** 開始。
4. 完成後彈出統計視窗；原檔已被「更小的版本」原地替換（若開備份，原檔在 `__backup__/`）。

### 想先看看哪組參數最合適？

按 **Test levels**（先在清單選取想測的檔案；沒選就用第一檔）：跑一組不同壓縮等級，在下方 log 列出每種的大小與縮減百分比。
- 影片：CRF 各等級 + 4/8/12/16 Mbps
- 圖片：JPG Q30~Q100 + PNG 無損/有損各強度

測試檔會輸出到該檔案所在資料夾的 `__test_output__/`（不會被下次掃描抓進壓縮清單）。

---

## CLI 用法（v2 新增）

GUI 與 CLI 共用同一核心引擎（`mc/`），設定、安全契約、行為完全一致。

```bash
# 列出某路徑下的媒體檔（JSON 或人讀格式）
python -m mc scan ~/Pictures

# 看單一影片會怎麼壓（解析容器/編碼/字幕/碼率，印出完整 ffmpeg argv，不執行）
python -m mc plan input.mov

# 原地批量壓縮（可多路徑；--dry-run 只印計畫不改檔；--backup 強制開備份）
python -m mc compress ~/Pictures --dry-run
python -m mc compress ~/Pictures --backup

# 用 JSON 設定檔跑（GUI 也可匯出/載入同格式）
python -m mc config --save settings.json      # 匯出預設設定
python -m mc compress ~/Videos --config settings.json

# 單檔多等級測試（輸出到 __test_output__/）
python -m mc test-levels photo.png
```

設定檔是 Settings 的 JSON（含編碼器、模式、CRF、並行數、過濾等全部參數），寫壞的數字（超範圍、未知鍵）會直接報錯而不是默默吞掉。

---

## PNG 壓縮設定（重要）

設定面板的 **「PNG 壓縮 (0=無損 / 1-9=有損)」** 控制 PNG 怎麼壓：

| 數值 | 模式 | 說明 |
|------|------|------|
| **0** | **無損** | 不壓縮，保留全部顏色。檔案通常**不會變小**（原圖若已優化甚至可能略變大）。 |
| **1** | 有損（最輕） | 量化到 256 色，幾乎看不出差別，檔案明顯變小。 |
| **3** | 有損 | 128 色，插畫/動漫圖通常仍很乾淨。 |
| **5** | 有損（中等） | 64 色，開始有可察覺的色階帶（banding）。 |
| **7** | 有損 | 32 色，明顯色塊。 |
| **9** | 有損（最狠） | 16 色，檔案最小，但顏色會糊、色階帶明顯。 |

> **為什麼無損 PNG 常常壓不縮？** PNG 是無損格式，如果原圖（例如 gallery-dl 抓來的）已經壓得很極致，重存一次不會變小。
> 想讓 PNG 真的變小，把數值調到 **1~3**（有損量化）通常最有效；要更小就往上加，但顏色會開始糊。
> 有損 PNG 是「量化顏色」，對色塊分明/透明背景的插畫效果最好；對連續漸層的照片效果較差（那種建議轉 JPG 或 WebP）。

**JPG 預設品質 = 95**（畫質優先，幾乎看不出差異）。

---

## 技術架構

```
media_compressor_v2/
├── main.py                  # GUI 入口：create_app() + MainWindow()
├── requirements.txt         # PySide6, Pillow, pillow-heif
├── requirements-dev.txt     # pytest（跑測試用）
├── build_windows.ps1        # PyInstaller 單檔 exe 打包
├── mc/                      # 核心套件（GUI 與 CLI 共用，不依賴 Qt）
│   ├── models.py            # 列舉/常數表/MediaInfo/MediaItem/Settings(驗證+JSON)
│   ├── errors.py            # McError 家族：ToolNotFound/ProbeError/TranscodeError/...
│   ├── util.py              # fmt_size 等共用小工具（單一來源）
│   ├── scanner.py           # 遞迴掃描 + 分類 + 載入過濾
│   ├── probe.py             # ffprobe → 型別化 MediaInfo（bytes 解碼防 cp950、逾時）
│   ├── plans.py             # 純決策層：MediaInfo + Settings → 完整 ffmpeg argv
│   ├── ffmpeg_runner.py     # 子程序執行：強硬取消 + stderr 背景排空
│   ├── images.py            # Pillow 圖片引擎（多幀保留 + 存後幀數驗證）
│   ├── safety.py            # 暫存檔/原子替換/備份/驗證/備份清理（安全契約集中）
│   ├── pipeline.py          # 雙並行池編排 + 狀態機 + 統計 → RunResult
│   ├── testlevels.py        # Test levels：多等級壓縮比較
│   ├── cli.py               # argparse CLI（scan/plan/compress/test-levels/config）
│   └── gui/                 # 薄 PySide6 層（只做串接與顯示）
│       ├── main_window.py   # 主視窗 + 拖放 + 工作執行緒 + 完成/驗證對話框
│       ├── file_table.py    # 檔案清單（狀態色碼）
│       ├── settings_panel.py# 設定表單（型別化 Settings 雙向轉換）
│       └── log_view.py      # 時間戳 log
├── docs/REWRITE-V2.md       # v2 重寫設計文件（parity 矩陣、決策、修正清單）
└── tests/                   # 226 個測試（含真實 ffmpeg 整合 + offscreen GUI）
```

**設計重點**

- **決策與執行分離**：`plans.py` 是純函式（吃 `MediaInfo`+`Settings` 吐完整 ffmpeg argv），可無 subprocess 全表測試；`--dry-run` 是這個架構白得的紅利。
- **型別化**：列舉取代魔法字串、`MediaInfo` 取代 raw dict、`Settings` 是驗證過的 frozen dataclass（可 JSON 序列化、拒未知鍵）。
- **例外分類**：`ToolNotFound / ProbeError / TranscodeError / CancelledError / ImageFormatError`，log 與 GUI 訊息分得出死因。
- **雙並行池**：影片（NVENC，預設 3 路）與圖片（CPU，預設 16 路）各自跑 `ThreadPoolExecutor`，互不阻塞。
- **原子替換＋絕不覆蓋**：先寫同目錄唯一暫存檔再 `os.replace`；目標已存在檔一律報錯不覆蓋；中斷不會壞檔；容器改變（如 .mov→.mp4）時換副檔名、刪原檔。
- **跨碟安全**：備份用檔案自己的 parent 當基準，不會因為資料夾跨碟（F:\ 與 M:\）而炸。
- **編碼安全**：ffmpeg/ffprobe 輸出以 bytes 接收 + `errors="replace"` 解碼，避免 Windows 繁體中文（cp950）環境下 `UnicodeDecodeError` 卡死管道。

---

## 測試

```bash
# Linux / 無顯示器環境（conftest 已自動設 QT_QPA_PLATFORM=offscreen）
python -m pytest tests/ -q
```

226 個測試涵蓋：
- **單元**：掃描、ffmpeg argv 全矩陣（編碼器×模式×容器×音訊×字幕×濾鏡）、圖片壓縮（多幀保留/拒絕/存後驗證、metadata、量化）、安全契約（不覆蓋、case-only rename、暫檔清理）、Settings 驗證與序列化、pipeline 統計/取消/備份/驗證。
- **整合**（`tests/test_integration_real.py`，無 ffmpeg 自動跳過）：用 lavfi 生成小影片實際轉碼——probe、原地替換＋備份、percent 模式端到端、容器變更、取消不動檔、12 級 test-levels、CLI 壓縮。
- **GUI**（offscreen）：清單/設定/Log 元件、模式連動能見度、Settings 雙向往返、拖放掃描、真實壓縮流程（worker 執行緒→完成彈窗）、選取列 Test levels、ffmpeg 缺失擋下、取消。

---

## 授權

MIT
