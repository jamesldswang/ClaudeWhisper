# 語音轉文字小工具（Chrome 雲端＋離線 Whisper）

Windows 桌面常駐小程式（非網頁）。按 **Alt+R** 開始錄音，每隔固定時間（預設 10 分鐘，可自選）自動切一段、在背景轉成文字，錄音不中斷；按 **Alt+X** 停止後合併成完整逐字稿並複製到剪貼簿，到任何能貼文字的地方按 **Ctrl+V** 即可貼上。錄音檔與逐字稿都留在本機資料夾。

每次啟動都用 Chrome 內建的雲端辨識，**錄音的聲音會傳到 Google**。可在選單改用離線的 [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（只到程式結束為止），聲音就不會傳出去；第一次使用離線辨識時需要下載一次模型。

## 特色

- 全域快捷鍵：在任何程式裡都能按 Alt+R / Alt+X
- 分段錄音：每 N 分鐘切一段，邊錄邊轉寫，長時間會議也不用等到最後才開始轉
- 分段長度可在系統匣選單選 1–30 分鐘，或自訂 1–240 分鐘
- 停止後合併成完整逐字稿，自動複製到剪貼簿，Ctrl+V 貼上
- 會議模式分兩階段複製：原始逐字稿先可貼上，AI 整理好後剪貼簿自動換成精準版
- 錄音檔（wav）與逐字稿（txt）保留在 `recordings\<日期_時間>\`
- 紅色呼吸燈浮動視窗，**邊講邊出字**（即時字幕，離線串流辨識，講完約半秒出現），並顯示錄音時間與目前用的辨識引擎
- 預設用雲端辨識（Chrome 內建，聲音會傳到 Google）：停止後約 1 秒就有結果；沒網路時自動改用離線 Whisper
- 中英混合自動偵測，也可固定繁中、簡中、英文、日文
- 常駐系統匣，可設定開機自動啟動
- 錄 LINE 電腦版等網路通話：音源選「通話」同時錄麥克風與電腦聲音，自動標出「我 / 對方」，設定金鑰後由 Gemini 或 Claude 整理成會議記錄（摘要、決議、待辦）
- 浮動視窗不搶輸入焦點，游標仍留在原本的輸入框

## 系統需求

- Windows 10 / 11
- Python 3.11 – 3.14（建議 3.12；3.14 已實測可執行與打包）
- 一支可用的麥克風
- 約 1 GB 磁碟空間（套件 + `small` 模型）
- 雲端辨識需要網路與 Chrome；第一次使用離線 Whisper 時也需要網路下載模型

## 快速開始

1. 把專案檔案放在同一個資料夾。
2. 雙擊 `start_whisper.bat`。第一次會自動建立 `.venv` 並安裝套件。
3. 第一次按 Alt+R 時會下載語音模型（約 460 MB），請稍候。
4. 說話，按 Alt+X 停止，等最後一段轉完（綠色 ✔），到任何地方按 Ctrl+V 貼上。

想要不依賴 Python 的版本，雙擊 `build_exe.bat` 打包，產物在 `dist\VoiceWhisper\VoiceWhisper.exe`（整個資料夾要一起保留）。

## 檔案說明

| 檔案 | 用途 |
|---|---|
| `voice_whisper.pyw` | 主程式 |
| `live_caption.py` | 即時字幕：sherpa-onnx 串流 Paraformer（中英），只顯示在浮動視窗 |
| `cloud_speech.py` | 雲端辨識：背景開隱藏的 Chrome，用它的 Web Speech API |
| `postprocess.py` | 會議模式：分辨說話者、勘誤、整理會議記錄 |
| `start_whisper.bat` | 一鍵啟動：自動找 Python、建 `.venv`、裝套件、背景啟動 |
| `requirements_whisper.txt` | 套件清單 |
| `build_exe.bat` | 打包成 exe（PyInstaller，`--onedir`） |
| `build_messages.txt` | `build_exe.bat` 顯示的中文訊息 |
| `voice_debug.log` | 執行後自動產生的診斷記錄 |
| `recordings\` | 每次錄音一個資料夾：`part_001.wav`/`.txt`…、`transcript.txt` |
| `settings.json` | 記住分段長度等設定 |
| `USER_GUIDE.md` | 使用手冊 |
| `CHANGELOG.md` | 更新紀錄（目前版本 0.8.3） |
| `SKILL.md` | 給 Claude 的維護說明 |
| `tools\` | 評估用的測試程式（見下方「測試工具」），不影響主程式 |

## 可調整的設定

在 `voice_whisper.pyw` 開頭：

| 設定 | 預設 | 說明 |
|---|---|---|
| `MODEL_SIZE` | `small` | `tiny` / `base` / `small` / `medium`，越大越準也越慢 |
| `START_KEY` / `STOP_KEY` | `R` / `X` | 快捷鍵（皆搭配 Alt） |
| `DEFAULT_CHUNK_MIN` | `10` | 預設分段長度（分鐘）；平常直接在系統匣選單改即可 |
| `CUT_GRACE_SEC` | `5` | 時間到後最多再等幾秒找安靜處再切 |
| `SLICE_SEC` / `SLICE_MAX_SEC` | `20` / `29` | 錄音中每累積幾秒（找安靜處，最長幾秒硬切）就先送一小片去背景轉寫 |
| `SPEECH_RMS` | `0.006` | 低於此音量視為安靜（用來找切段點） |
| `DEFAULT_LANG` | `auto` | 預設辨識語言 |

## 測試工具

`tools\` 裡是評估「更快出字」的測試程式（v0.6.0 的即時字幕就是依這些結果選了 Paraformer），主程式沒有用到。在專案資料夾用 PowerShell 執行：

| 指令 | 用途 |
|---|---|
| `.venv\Scripts\python.exe tools\test_streaming_asr.py mic` | 對著麥克風講 30 秒，用 sherpa-onnx 串流模型邊講邊出字（離線，聲音不外傳）。`mic 60` 改成 60 秒 |
| `.venv\Scripts\python.exe tools\test_streaming_asr.py list` | 列出最近的錄音 |
| `.venv\Scripts\python.exe tools\test_streaming_asr.py 2026-11-28_084949 paraformer` | 用舊錄音模擬即時辨識，並和 Whisper 逐字稿對照（`zipformer` 可換另一個模型） |
| `.venv\Scripts\python.exe tools\test_gemini_asr.py 錄音.wav` | 每 10 秒一片送 Gemini 轉寫，量延遲。**會把聲音傳到 Google 並計費**；環境變數 `GEMINI_MODEL` 可換模型 |
| `.venv\Scripts\python.exe tools\test_cloud_speech.py 聲音.wav` | 測試雲端辨識與延遲。**會把聲音傳到 Google** |

- 串流模型第一次使用會從 HuggingFace 下載到 `models\streaming\`（各約 200 MB）。
- 簡體轉繁體需要 `pip install opencc-python-reimplemented`，沒裝就顯示簡體字。
- 2026-11-30 實測（70 秒錄音）：Whisper 每 20 秒一片要 10～40 秒才出字；Gemini flash-lite 每 10 秒一片約 13 秒出字、準確度較差；sherpa-onnx Paraformer 講完約 0.5 秒出字、CPU 負擔約 20%，有同音錯字也沒有標點，適合當即時跑馬燈；Zipformer 字會一直重複，不採用。

## 疑難排解

詳見 `USER_GUIDE.md` 的「常見問題」。最常見的幾項：

- **按 Alt+R 沒反應**：確認系統匣有麥克風圖示；快捷鍵可能被其他軟體佔用。
- **一直顯示載入模型**：第一次下載需要網路與時間。
- **講英文變成中文**：右鍵系統匣圖示，辨識語言選「自動偵測」或「English (US)」。
- **打包時「存取被拒」**：先結束執行中的 `VoiceWhisper.exe`，再重新打包。

## 隱私

**程式每次啟動都使用「雲端 Chrome」，錄音期間的聲音會即時傳到 Google**（音源是電腦聲音時，也包含播放的內容；音源是「通話」時一律用離線，不會傳送）。「辨識引擎」改選「離線 Whisper」後，語音辨識都在你的電腦上完成，聲音不會上傳；但重開程式會回到雲端，要再選一次。程式會在第一次下載模型時連網；另外，會議模式設定了金鑰時，會把逐字稿的**文字**送到 Anthropic（Claude）或 Google（Gemini）勘誤、整理會議記錄（清除金鑰就恢復完全離線）。`tools\test_gemini_asr.py` 與 `tools\test_cloud_speech.py` 測試程式會把聲音送到 Google。錄音檔與逐字稿只存在本機 `recordings` 資料夾（不會進 git），不需要時可自行刪除。`voice_debug.log` 會記錄辨識出來的文字，如不想保留可隨時刪除。

## 授權與致謝

使用 faster-whisper、OpenAI Whisper 模型、pystray、sounddevice。各套件適用其各自的授權條款。
