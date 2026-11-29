"""測試：用 Gemini 取代 Whisper 轉寫，每 10 秒一片，看「跑馬燈」多快出字。

拿一段已錄好的 wav，模擬即時錄音：每滿 10 秒切一片送給 Gemini，
印出「這片在錄音第幾秒時可以顯示」與轉出的文字，最後和原本 Whisper 的逐字稿對照。

注意：執行時會把這段錄音的「聲音」傳送到 Google (Gemini API)，並依用量計費。

用法 (在專案資料夾)：
    .venv\\Scripts\\python.exe tools\\test_gemini_asr.py               # 用最新一次錄音的 part_001.wav
    .venv\\Scripts\\python.exe tools\\test_gemini_asr.py 某檔.wav       # 指定檔案
    .venv\\Scripts\\python.exe tools\\test_gemini_asr.py 某檔.wav 5     # 改成每 5 秒一片
"""
import base64
import re
import glob
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")   # 可用環境變數 GEMINI_MODEL 換模型
URL = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
PROMPT = ("請逐字轉寫這段錄音。中文一律用繁體中文(台灣用語)，英文保持英文原文，不要翻譯、不要摘要、"
          "不要加說明或時間標記。只輸出轉寫出來的文字；如果沒有人說話，就什麼都不要輸出。")


def find_key():
    for p in ("dist/VoiceWhisper/settings.json", "settings.json"):
        try:
            with open(os.path.join(ROOT, p), encoding="utf-8") as f:
                k = str(json.load(f).get("gemini_api_key", "")).strip()
            if k:
                return k
        except (OSError, ValueError):
            pass
    sys.exit("找不到 Gemini 金鑰：請先在系統匣「會議記錄金鑰 (Gemini)…」設定")


def find_wav():
    files = []
    for d in ("dist/VoiceWhisper/recordings", "recordings"):
        files += glob.glob(os.path.join(ROOT, d, "*", "part_*.wav"))
    if not files:
        sys.exit("找不到錄音檔，請指定 wav 路徑")
    return max(files, key=os.path.getmtime)


def transcribe(key, wav_bytes, prev_text):
    text = PROMPT + (f"\n\n(前一段的內容是：「{prev_text[-150:]}」，僅供參考，不要重複輸出)" if prev_text else "")
    gen = {"temperature": 0, "thinkingConfig": {"thinkingBudget": 0}}
    data = None
    for attempt in range(4):
        body = json.dumps({
            "contents": [{"role": "user", "parts": [
                {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav_bytes).decode()}},
                {"text": text}]}],
            "generationConfig": gen,
        }).encode("utf-8")
        req = urllib.request.Request(URL.format(m=MODEL), data=body, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:300]
            if e.code == 400 and "thinkingConfig" in gen:
                gen.pop("thinkingConfig")          # 這個模型不接受關閉思考，拿掉再試
                continue
            if e.code in (429, 500, 503) and attempt < 3:
                print(f"  (HTTP {e.code}，{attempt + 1} 秒後重試)")
                time.sleep(attempt + 1)
                continue
            return f"[錯誤 HTTP {e.code}] {msg[:160]}"
        except (TimeoutError, urllib.error.URLError) as e:
            if attempt < 3:
                print(f"  (逾時或連線失敗 {e!r}，重試)")
                continue
            return f"[錯誤 連線失敗] {e!r}"
    if data is None:
        return "[錯誤 重試多次仍失敗]"
    cands = data.get("candidates") or []
    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    return CJK_SPACE.sub("", text)          # flash-lite 有時會在中文字之間加空白


CJK_SPACE = re.compile(r"(?<=[㐀-鿿，。、？！])\s+(?=[㐀-鿿，。、？！])")


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else find_wav()
    slice_sec = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0
    key = find_key()
    with wave.open(path, "rb") as w:
        params, sr = w.getparams(), w.getframerate()
        frames = w.readframes(w.getnframes())
    width = params.sampwidth * params.nchannels
    total = len(frames) / width / sr
    step = int(slice_sec * sr) * width
    print(f"檔案：{path}\n長度 {total:.1f} 秒，每 {slice_sec:g} 秒一片，模型 {MODEL}\n")

    prev, lags, out = "", [], []
    start = time.time()
    for i, pos in enumerate(range(0, len(frames), step)):
        chunk = frames[pos:pos + step]
        if len(chunk) < sr * width // 2:            # 不到 0.5 秒不送
            break
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setparams(params)
            w.writeframes(chunk)
        end = (pos + len(chunk)) / width / sr
        wait = start + end - time.time()           # 照真實時間：錄到第 end 秒才送這一片
        if wait > 0:
            time.sleep(wait)
        t0 = time.time()
        text = transcribe(key, buf.getvalue(), prev)
        lag = time.time() - t0
        lags.append(lag)
        print(f"[錄音第 {end:5.1f} 秒切片 → 第 {end + lag:5.1f} 秒顯示，延遲 {lag:4.1f} 秒] {text}")
        if text and not text.startswith("[錯誤"):
            prev = text
            out.append(text)

    if lags:
        print(f"\n平均延遲 {sum(lags) / len(lags):.1f} 秒，最慢 {max(lags):.1f} 秒"
              f"(低於 {slice_sec:g} 秒就跟得上即時錄音)")
    print("\n===== Gemini 全文 =====\n" + "".join(out))
    txt = path[:-4] + ".txt"
    if os.path.exists(txt):
        with open(txt, encoding="utf-8") as f:
            print("\n===== 原本 Whisper 逐字稿 =====\n" + f.read().strip())


if __name__ == "__main__":
    main()
