# Media Compressor v2 重寫設計

> 2026-12-13，主人指定：複製一份樹（`~/media-compressor-v2`，分支 `rewrite-v2`），
> 根據現有設計的功能重寫新版，作為新模型能力測試。
> 舊版完整程式碼與測試保留在 git 歷史（`f236c5a`）與原倉庫 `~/media-compressor`。

## 目標

1. **功能 parity**：舊版約 50 個功能點全部保留（見下方矩陣），含全部安全契約。
2. **架構升級**：決策與執行分離、型別化模型、例外分類、共用工具去重。
3. **新增能力**（不動舊功能）：headless CLI、`--dry-run` 印指令、Settings 序列化（`--config`）。
4. **可驗證**：單元測試移植舊版所有關鍵邊界案例＋真實 ffmpeg 整合測試＋GUI offscreen 測試。

## 架構

```
mc/
├── models.py        # enums + dataclasses + 常數表 + Settings（驗證/序列化）
├── errors.py        # 例外分類（McError 家族）
├── util.py          # fmt_size 等共用小工具（舊版散在 4 處副本）
├── scanner.py       # 掃描 + 分類 + 載入過濾（include_video/image、ext_filter）
├── probe.py         # ffprobe → MediaInfo（型別化，取代舊版 raw dict）
├── plans.py         # 純決策層：MediaInfo + Settings → VideoPlan（完整 argv）
├── ffmpeg_runner.py # 子程序執行：強硬取消 + stderr 背景排空（cp950 安全）
├── images.py        # Pillow 圖片引擎（含多幀保留與存後幀數驗證）
├── safety.py        # 暫存檔命名 / 原子替換 / 備份 / 驗證 / 備份清理
├── pipeline.py      # 雙並行池編排 + 狀態機 + 統計 → RunResult
├── testlevels.py    # 多等級壓縮比較（Test levels）
├── cli.py           # argparse CLI（compress / scan / test / dry-run）
├── __main__.py      # python -m mc
└── gui/             # 薄 PySide6 層（只做串接與顯示）
    ├── app.py           # QApplication 單例
    ├── main_window.py   # 主視窗 + 拖放 + 工作執行緒 + 完成/驗證對話框
    ├── file_table.py    # 檔案清單（狀態色碼）
    ├── settings_panel.py# 設定表單
    └── log_view.py      # 時間戳 log
```

### 關鍵設計決策

| # | 決策 | 理由（對照舊版） |
|---|------|------------------|
| 1 | **決策與執行分離**：`plans.py` 是純函式，吃 `MediaInfo`+`Settings` 吐完整 ffmpeg argv；`ffmpeg_runner.py` 只負責執行與取消 | 舊版把容器解析、碼率推算、CRF 查詢全混在 `pipeline._process_video` 內，只能靠 mock 測。純函式可無 subprocess 全表測，`--dry-run` 是白得的紅利 |
| 2 | **型別化模型**：`MediaKind/ItemStatus/VideoCodec/Container/RateMode/ImageOutput/QualityPreset` 列舉取代魔法字串；`MediaInfo` 取代 probe 的 raw dict；`RunResult` dataclass 取代結果 dict | 呼叫端少看文件少猜字串；IDE 與型別檢查可以直接抓錯 |
| 3 | **例外分類**：`ToolNotFound / ProbeError / TranscodeError / CancelledError / ImageFormatError`（都繼承 `McError`） | 舊版用裸 `RuntimeError/ValueError`，log 與 GUI 訊息分不出死因 |
| 4 | **Settings 驗證＋序列化**：`__post_init__` 範圍驗證（舊版只靠 GUI spinbox 夾住，CLI/設定檔無保護）；`to_dict/from_dict` 支援 `--config settings.json` | CLI 需要；防止組態檔寫壞數字 |
| 5 | **安全邏輯集中 `safety.py`**：暫存檔命名、原子替換、備份、verify、備份清理 | 舊版分散在 replace/backup/pipeline 三處；`fmt_size` 更有 4 份副本 → `util.py` 單一來源 |
| 6 | **`MediaItem.path` 不可變＋`out_path` 記錄結果位置** | 舊版 done 後直接改 `item.path`，`verify_files` 依賴這個隱含突變；新版契約明確 |
| 7 | **GUI 保持薄層**：所有邏輯在 mc 核心，GUI 只收設定→丟 pipeline→顯示 | 沿用舊版設計原則（原設計文件第 58 行），並讓 CLI 與 GUI 共用同一引擎 |

## 功能 parity 矩陣

| 功能群 | 功能點 | v1 位置 | v2 位置 |
|--------|--------|---------|---------|
| 掃描 | 遞迴/非遞迴掃描、隱藏檔/`__backup__`/`__test_output__`/`_tmp` 排除、副檔名分類、定序 | scanner.py | scanner.py |
| 掃描 | 載入過濾：include_video/include_image/ext_filter | main_window._on_files_loaded | scanner.filter_items |
| 影片 | 編碼器：NVENC h264/hevc/av1＋CPU x264/x265/svtav1 | ffmpeg_util | models.VideoCodec + plans |
| 影片 | 三模式：CRF / 目標碼率 / 原檔百分比（無碼率資訊退階 CRF、下限 100k） | pipeline._process_video | plans.make_video_plan（含 percent 正規化修正） |
| 影片 | 品質預設 high/balanced/smallest＋Custom CRF 0-63 覆蓋 | models/pipeline | models.QUALITY_PRESETS + plans |
| 影片 | NVENC `-rc vbr -cq -b:v 0 -preset p4`；CPU `-crf -preset`；碼率模式 `-b:v/-maxrate 1.5x/-bufsize 2x` | build_video_cmd | plans.build_video_cmd |
| 影片 | `-hwaccel cuda` 僅 NVENC＋非 AVCHD 來源＋無濾鏡 | build_video_cmd | plans |
| 影片 | 音訊：容器支援→copy；m2ts→最近合法 AC3 碼率；webm→libopus；預設 aac；無音軌→`-an` | build_video_cmd | plans |
| 影片 | 容器：keep/mp4/mov/mkv；AVCHD(mts/m2ts)→m2ts＋`-f mpegts -mpegts_m2ts_mode 1`；mp4/mov `+faststart` | build_video_cmd | plans |
| 影片 | 容器相容解析：webm 需 AV1 編碼（否則 mp4）；字幕相容（mp4/mov: mov_text/subrip/text；webm: webvtt；m2ts: hdmv_pgs）否則 mkv | resolve_video_container | plans.resolve_video_container |
| 影片 | 字幕映射：`-map 0:s -c:s copy`；mp4/mov→mov_text；mkv→＋附屬軌 `-map 0:t? -c:t copy`＋mov_text→srt 逐串 | build_video_cmd | plans |
| 影片 | 交錯偵測→bwdif；max_height→`scale=-2:min(ih,H)`（只縮不放大）；h264_nvenc＋濾鏡→`-pix_fmt yuv420p` | probe/build_video_cmd | probe + plans |
| 影片 | 強硬取消：0.1s 輪詢、kill、CancelledError；stderr 背景排空（bytes＋UTF-8 replace，cp950 安全）；probe 120s 逾時 | video_worker/probe | ffmpeg_runner + probe |
| 圖片 | 輸出 keep/png/jpg/webp；JPEG 白底 flatten（RGBA/LA/P）；quality＋optimize | image_worker | images |
| 圖片 | PNG 無損重存保留 tEXt（pnginfo 重建）；remove_metadata 剝除（copy＋清 info，不走 frombytes） | image_worker | images |
| 圖片 | PNG 有損 1-9 量化（色數表、MEDIANCUT、alpha 用 putalpha 保留） | image_worker | images |
| 圖片 | WEBP method=4；AVIF/HEIF quality；HEIC/HEIF 需 pillow-heif（缺→明確錯誤） | image_worker | images |
| 圖片 | 多幀：同格式保留全部幀（loop/duration/APNG default_image/TIFF raw）；換格式或無損 PNG 限制→明確拒絕；**存後驗證幀數，不符→刪檔拒絕** | _save_multiframe | images |
| 管線 | 雙並行池（影片預設 3、圖片預設 16）、狀態機 pending/processing/done/failed/skipped/cancelled | pipeline | pipeline |
| 管線 | 非媒體檔跳過＋log、不進進度總數 | pipeline | pipeline |
| 管線 | skip_larger（結果不小於原檔→丟暫存、跳過） | pipeline | pipeline |
| 管線 | 備份開關：copy2 到檔旁 `__backup__/`（跨碟安全：以檔案自身 parent 為基準） | backup.py | safety |
| 管線 | output_template `{stem}/{ext}`；模板名不得逃逸資料夾 | pipeline/replace | safety + plans |
| 管線 | 原子替換：同檔路徑（case-only rename 先改名後換入）、新檔名路徑、**絕不覆蓋已存在檔**（lock＋FileExistsError）、失敗清暫存 | replace.py | safety |
| 管線 | 暫存檔 uuid 唯一＋`_tmp` 結尾（掃描器排除孤兒）；失敗/取消必清（best-effort，不蓋原始錯誤） | pipeline._tmp_path/_drop_tmp | safety |
| 管線 | 統計：成功/失敗/跳過/取消、failed_files、(副檔名,動作) 計數、總與各格式節省、耗時 | pipeline | pipeline.RunResult |
| 管線 | verify_files（起/迄數量＋缺少清單）、GUI OK(刪備份)/KEEP(留備份)、delete_backups | pipeline | safety |
| 比較 | Test levels：影片 8 CRF＋4 碼率、圖片 8 品質、PNG 無損/有損 1/3/5/7/9，輸出 `__test_output__/` | test_worker | testlevels |
| GUI | 拖放（資料夾/檔案）、清單色碼、設定表單（模式連動能見度）、固定高度操作列＋捲動設定（按鈕永不消失）、狀態列即時速度/ETA/目前檔、完成統計彈窗、ffmpeg 缺失彈窗、10s 狀態刷新 | gui/* | gui/* |
| 打包 | build_windows.ps1（PyInstaller onefile windowed） | 根目錄 | 根目錄（更新入口） |

## 改進與修正（相對 v1 的行為差異）

1. **修正（v1 真 bug）**：percent 模式下 v1 pipeline 算出目標碼率卻以 `mode="percent"` 傳進 `build_video_cmd`，而後者只認 `mode=="bitrate"`——percent 實際走 CRF、算出的碼率被靜默丟棄。v2 在 `make_video_plan` 正規化：percent＋已知碼率→BITRATE、percent＋未知碼率→CRF（保留退階），三層測試驗證。
2. **修正**：`image_out=webp` 時 v1 `new_ext=None`，會把 WebP 資料寫進 `.png` 名稱的檔；v2 正確給 `.webp`。
3. **修正**：v1 拖放載入遞迴硬編碼 `recursive=True`，忽略設定面板的遞迴勾選；v2 跟隨設定。
4. **修正**：Test levels 舊版永遠挑「第一個媒體檔」；v2 挑 GUI 目前選取列（無選取時退回首個）。
5. **新增**：CLI（`python -m mc scan/plan/compress/test-levels/config`）、`--dry-run`（印 ffmpeg argv 不執行）、`--config`（Settings JSON 載入/匯出）。
6. **新增**：Settings 範圍驗證、`MediaItem.error` 欄位（失敗原因隨 item 走，GUI/CLI 可直接顯示）。
7. **去重**：`fmt_size` 4 份副本 → 1 份；狀態常數、副檔名表集中 models。
8. 其餘全部**行為保持**：安全契約（不覆蓋、唯一暫檔、多幀保留、原子替換、強硬取消、cp950 解碼、skip_larger、備份、verify）一字不漏移植，並由移植測試證明。
9. **符號連結加固**：`__backup__` 若被置換成符號連結，`delete_backups` 只 unlink 連結本身、絕不跟進樹外（加固前 `shutil.rmtree` 對符號連結會噴 OSError，且跟隨連結可能刪到樹外資料夾）。
10. **已知行為（非 bug、與 v1 一致）**：掃描時 `resolve()` 路徑——資料夾內的符號連結檔會解析成**目標檔**就地壓縮（目標可能在拖入資料夾之外）；符號連結目錄則不會走訪（`os.walk` 預設不跟隨）。無資料遺失（目標仍走完整安全契約），但拖含外部連結的資料夾前要知道這點。由 `tests/test_hostile.py` 錨定此行為。
11. **前端樣式重寫**（交付後追加）：`mc/gui/theme.py` 代管全部設計 token（zinc 暗色、luminance stepping、單一紫色強調色）＋ QPalette＋QSS；狀態色換暗底可讀亮色（v1 的 darkGray/darkYellow 在暗底看不見）；log 依嚴重度著色；拖放高亮；Fusion 基底確保跨平台 QSS 一致。8 個 theme 測試守 token 與接線。

## 測試策略

- **單元**：`tests/test_<module>.py` 逐模組對應；移植舊版全部關鍵邊界：case-only rename、兩來源撞同一輸出名、暫檔碰撞、多幀保留/拒絕/存後驗證、取消清理、any-to-any 矩陣、percent 退階、音訊容器矩陣、字幕相容矩陣。
- **整合**（`tests/test_integration_real.py`，無 ffmpeg 自動 skip）：用 lavfi `testsrc2` 生成小影片→實際轉碼→驗證變小、ffprobe 可讀、容器/字幕/多幀 e2e、不覆蓋 e2e。
- **GUI**：offscreen（conftest 設 `QT_QPA_PLATFORM=offscreen`）：建構、模式連動、get_settings 往返、拖放入口、worker 執行緒（mock 引擎）、按鈕可見性回歸。
- **驗收**：全套綠＋整合檔真實跑過＋README 指令實測。
