# 片語 ClipText

**片語是 Apple Silicon Mac 上的本機影音轉錄工具。** 丟入一段錄音、一支影片，或貼上公開影片的分享連結，就能把口述內容變成可複製的逐字稿和帶時間碼的字幕。用瀏覽器操作，語音與畫面辨識都在自己的 Mac 上執行，無需 API key。

例如，你可以上傳一段訪談錄音，下載 TXT 整理筆記，或下載 SRT 加到剪輯軟體。處理影片時，可以點逐字稿的時間碼回看片段。

## 可以做什麼

- **上傳影音或貼公開連結**。支援 MP4、MOV、WebM、MP3、M4A、WAV 等格式，也可嘗試 YouTube、B 站、抖音、小紅書及公開媒體直連。可以一次貼多段分享文字，依序處理，並取消個別任務。
- **轉錄語音與匯出字幕**。支援自動辨識語言，也可指定普通話、英語、日語或韓語。可複製全文、下載 TXT 和 SRT。
- **讀取影片畫面**。選擇畫面辨識後，會抽取最多 12 張影格，辨識畫面上的中英文文字並提供分類標籤，結果可下載為 JSON。
- **整理處理紀錄**。可按標題搜尋、重新命名、自訂多個分組，以及從回收筒還原。

## 安裝

需要 Apple Silicon Mac、Xcode Command Line Tools、uv 和 FFmpeg。請在原生終端執行。已安裝 Homebrew 的話，可以用以下指令準備依賴。

```bash
xcode-select --install
brew install uv ffmpeg
```

安裝時需要上網。uv 會準備 Python 3.12 和套件，安裝腳本會編譯 Apple Vision 元件並下載約 480 MB 的 Whisper small 模型。請預留數 GB 的磁碟空間，另外保留儲存媒體的空間。

```bash
git clone https://github.com/Clzcranuz/cliptext.git
cd cliptext
bash scripts/setup.sh
bash ./啟動片語.command
```

啟動後打開 [片語](http://127.0.0.1:8766/)。使用時請保留終端視窗，按 Control+C 停止。如果 8766 已被占用，請先結束佔用該連接埠的程式，再啟動這份片語。

若安裝停在模型下載，可重跑安裝指令，或從[模型檔案頁](https://huggingface.co/mlx-community/whisper-small-mlx/tree/a47d1d23faf7bc4bdd514d2fbf7c885045b20d38)手動下載 `config.json` 和 `weights.npz`，放入專案的 `data/models/whisper-small/` 後再啟動。

## 使用

1. 拖入影片或音訊檔案，也可以貼上公開影片連結。
2. 選擇語言。影片可選擇抽樣辨識畫面文字和分類。
3. 開始轉文字。完成後可以點時間碼回看片段、複製全文，或下載 TXT 和 SRT。也可下載已取得的影音檔案。

每支檔案上限為 500 MiB、4 小時。批次上限為 20 支未完成影片，一次處理一支。連結下載依來源網站供應情況而定。連結無法取得時，可上傳你有權使用的影片或音訊。畫面辨識使用抽樣，逐字稿和字幕可對照原片核對。

## 本機資料

語音和畫面辨識都在本機執行，無需 API key。上傳本機檔案後可離線處理。貼連結會連線到來源網站取得媒體。程式預設只在 `127.0.0.1` 提供單人使用。媒體副本、逐字稿、字幕及紀錄存於專案內的 `data/jobs/`，移入回收筒的資料仍會佔用磁碟空間。

## 開發

```bash
.venv/bin/python -m pytest -q
node --test tests/*.cjs
```

Node.js 僅用於前端測試。

## 授權

專案採用 [MIT 授權](LICENSE)。

## 上游元件

- [MLX Whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper)
- [Whisper small MLX 模型](https://huggingface.co/mlx-community/whisper-small-mlx)
- [Apple Vision](https://developer.apple.com/documentation/vision)
- [FFmpeg](https://ffmpeg.org/)
- [yt-dlp](https://github.com/yt-dlp/yt-dlp)
