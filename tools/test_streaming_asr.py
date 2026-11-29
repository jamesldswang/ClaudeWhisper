"""測試：sherpa-onnx「串流」語音辨識 (離線、邊聽邊出字，像 Google 翻譯的麥克風)。

拿一段已錄好的 wav，每 0.1 秒餵一小塊給串流模型 (和實際錄音一樣)，
印出跑馬燈每次變化時「錄音第幾秒、顯示什麼字」，並量出電腦算得夠不夠快，
最後和原本 Whisper 的逐字稿對照。全部在本機執行，聲音不會傳到任何地方。

第一次執行會從 HuggingFace 下載模型 (int8 版，各約 200 MB) 到 models/streaming/。

用法 (在專案資料夾，用 bash 時路徑要用正斜線)：
    .venv/Scripts/python.exe tools/test_streaming_asr.py                       # 最新一次錄音，兩個模型都測
    .venv/Scripts/python.exe tools/test_streaming_asr.py 某檔.wav               # 指定檔案
    .venv/Scripts/python.exe tools/test_streaming_asr.py 某檔.wav zipformer     # 只測一個 (zipformer / paraformer)
    .venv/Scripts/python.exe tools/test_streaming_asr.py list                    # 列出最近的錄音
    .venv/Scripts/python.exe tools/test_streaming_asr.py mic                     # 對著麥克風講 30 秒，即時出字 (mic 60 = 60 秒)
    .venv/Scripts/python.exe tools/test_streaming_asr.py 2026-11-21_194729 paraformer   # 用錄音資料夾名稱
"""
import glob
import os
import sys
import time
import urllib.request
import wave

import numpy as np
import sherpa_onnx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_ROOT = os.path.join(ROOT, "models", "streaming")
HF = "https://huggingface.co/csukuangfj/{repo}/resolve/main/{file}"
SR = 16000
BLOCK_SEC = 0.1                      # 和 app 錄音時一樣，每 0.1 秒一小塊

MODELS = {
    "zipformer": {
        "repo": "sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20",
        "files": {"encoder": "encoder-epoch-99-avg-1.int8.onnx", "decoder": "decoder-epoch-99-avg-1.int8.onnx",
                  "joiner": "joiner-epoch-99-avg-1.int8.onnx", "tokens": "tokens.txt"},
    },
    "paraformer": {
        "repo": "sherpa-onnx-streaming-paraformer-bilingual-zh-en",
        "files": {"encoder": "encoder.int8.onnx", "decoder": "decoder.int8.onnx", "tokens": "tokens.txt"},
    },
}

try:                                 # 模型輸出簡體字；有 OpenCC 就轉成台灣繁體
    import opencc
    _cc = opencc.OpenCC("s2twp")
    to_trad = _cc.convert
except Exception:
    to_trad = None


def download(name):
    info = MODELS[name]
    folder = os.path.join(MODEL_ROOT, name)
    os.makedirs(folder, exist_ok=True)
    paths = {}
    for key, fname in info["files"].items():
        dest = os.path.join(folder, fname)
        if not os.path.exists(dest):
            url = HF.format(repo=info["repo"], file=fname)
            print(f"下載 {name}/{fname} …", flush=True)
            req = urllib.request.Request(url, headers={"User-Agent": "VoiceWhisper"})
            with urllib.request.urlopen(req, timeout=60) as r, open(dest + ".part", "wb") as f:
                total, got, shown = int(r.headers.get("Content-Length") or 0), 0, -1
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    got += len(chunk)
                    if total and got * 10 // total != shown:
                        shown = got * 10 // total
                        print(f"  {shown * 10}%", end="", flush=True)
            print()
            if total and got != total:
                raise IOError(f"{fname} 下載不完整 ({got}/{total})")
            os.replace(dest + ".part", dest)
        paths[key] = dest
    return paths


def make_recognizer(name, p):
    common = dict(tokens=p["tokens"], num_threads=2, sample_rate=SR, feature_dim=80,
                  enable_endpoint_detection=True,
                  rule1_min_trailing_silence=2.4,     # 還沒出字時，安靜 2.4 秒算一句結束
                  rule2_min_trailing_silence=0.8,     # 已經出字後，安靜 0.8 秒算一句結束
                  rule3_min_utterance_length=20)      # 一句最長 20 秒
    if name == "zipformer":
        return sherpa_onnx.OnlineRecognizer.from_transducer(
            encoder=p["encoder"], decoder=p["decoder"], joiner=p["joiner"],
            decoding_method=os.environ.get("DECODE", "greedy_search"), max_active_paths=4, **common)
    return sherpa_onnx.OnlineRecognizer.from_paraformer(encoder=p["encoder"], decoder=p["decoder"], **common)


def tidy(text):
    text = text.strip().lower()      # 英文模型輸出全大寫，改小寫比較好讀
    return to_trad(text) if to_trad else text


def all_wavs():
    files = []
    for d in ("dist/VoiceWhisper/recordings", "recordings"):
        files += glob.glob(os.path.join(ROOT, d, "*", "part_*.wav"))
    return sorted(files, key=os.path.getmtime, reverse=True)


def list_wavs(n=15):
    print("最近的錄音 (複製資料夾名稱當參數即可，例如 2026-11-21_194729)：")
    for f in all_wavs()[:n]:
        with wave.open(f, "rb") as w:
            sec = w.getnframes() / w.getframerate()
        folder = os.path.basename(os.path.dirname(f))
        part = os.path.basename(f)
        txt = f[:-4] + ".txt"
        head = ""
        if os.path.exists(txt):
            with open(txt, encoding="utf-8") as t:
                head = t.read().strip().replace("\n", " ")[:30]
        print(f"  {folder}  {part}  {sec:6.1f} 秒  {head}")


def resolve(arg):
    """接受完整路徑，或錄音資料夾名稱 (例如 2026-11-21_194729，取其中的 part_001.wav)"""
    if os.path.isfile(arg):
        return arg
    for f in reversed(all_wavs()):
        if os.path.basename(os.path.dirname(f)) == arg.strip("/\\") and f.endswith("part_001.wav"):
            return f
    print(f"找不到錄音檔：{arg}\n")
    list_wavs()
    sys.exit(1)


def find_wav():
    files = all_wavs()
    if not files:
        sys.exit("找不到錄音檔，請指定 wav 路徑")
    return files[0]


def read_wav(path):
    with wave.open(path, "rb") as w:
        if w.getframerate() != SR or w.getsampwidth() != 2:
            sys.exit(f"只支援 16 kHz、16-bit 的 wav (這個檔是 {w.getframerate()} Hz、{w.getsampwidth() * 8}-bit)")
        ch = w.getnchannels()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    return a.reshape(-1, ch).mean(axis=1) if ch > 1 else a


def run(name, audio):
    print(f"\n######## {name}")
    p = download(name)
    t0 = time.time()
    rec = make_recognizer(name, p)
    print(f"載入模型 {time.time() - t0:.1f} 秒")

    s = rec.create_stream()
    block = int(BLOCK_SEC * SR)
    finals, shown, last_print = [], "", -1.0
    compute, worst = 0.0, 0.0
    first_text_at = None
    tail = np.zeros(int(0.8 * SR), dtype=np.float32)     # 結尾補一點安靜，讓最後幾個字吐出來
    data = np.concatenate([audio, tail])
    for pos in range(0, len(data), block):
        t = time.time()
        s.accept_waveform(SR, data[pos:pos + block])
        while rec.is_ready(s):
            rec.decode_stream(s)
        cur = tidy(rec.get_result(s))
        endpoint = rec.is_endpoint(s)
        if endpoint:
            rec.reset(s)
        cost = time.time() - t
        compute += cost
        worst = max(worst, cost)

        sec = min(pos + block, len(audio)) / SR
        if cur and first_text_at is None:
            first_text_at = sec
        # 跑馬燈：文字有變就更新；為了不洗版，最多每 0.5 秒印一次，句子結束時一定印
        if cur != shown and (endpoint or sec - last_print >= 0.5):
            mark = "  ✔ 一句結束" if endpoint else ""
            print(f"[第 {sec:5.1f} 秒] {''.join(finals)[-30:]}{cur}{mark}")
            shown, last_print = cur, sec
        if endpoint and cur:
            finals.append(cur + (" " if cur[-1].isascii() and cur[-1].isalnum() else ""))   # 英文結尾才補空白
            shown = ""
    s.input_finished()
    while rec.is_ready(s):
        rec.decode_stream(s)
    last = tidy(rec.get_result(s))
    if last:
        finals.append(last)

    dur = len(audio) / SR
    print(f"\n第一個字出現在錄音第 {first_text_at or 0:.1f} 秒")
    print(f"計算時間 {compute:.1f} 秒 / 聲音 {dur:.1f} 秒 (即時倍率 {compute / dur:.2f}，小於 1 才跟得上；"
          f"單塊最慢 {worst * 1000:.0f} ms)")
    full = "".join(finals).strip()
    print(f"===== {name} 全文 =====\n{full}")
    return full


def live(name, seconds):
    """麥克風即時模式：對著麥克風講話，字會像 Google 翻譯一樣邊講邊出現"""
    import queue
    import sounddevice as sd
    rec = make_recognizer(name, download(name))
    s = rec.create_stream()
    q = queue.Queue()
    finals, shown, last_w = [], "", 0
    print(f"\n[{name}] 請開始講話 (共 {seconds} 秒，按 Ctrl+C 可提早結束)…\n")
    t_end = time.time() + seconds
    try:
        with sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=int(BLOCK_SEC * SR),
                            callback=lambda d, f, t, st: q.put(d[:, 0].copy())):
            while time.time() < t_end:
                try:
                    s.accept_waveform(SR, q.get(timeout=0.5))
                except queue.Empty:
                    continue
                while rec.is_ready(s):
                    rec.decode_stream(s)
                cur = tidy(rec.get_result(s))
                if cur != shown:
                    left = int(t_end - time.time())
                    line = f"[剩 {left:2d} 秒] {cur[-35:]}"
                    width = sum(2 if ord(ch) > 0x2E80 else 1 for ch in line)    # 中文字佔兩格
                    # 舊版 PowerShell 不支援清除行的控制碼，改用空白蓋掉上一次比較長的字
                    print("\r" + line + " " * max(0, last_w - width), end="", flush=True)
                    last_w = width
                    shown = cur
                if rec.is_endpoint(s):
                    if cur:
                        finals.append(cur)
                        print()                          # 一句結束，換行
                    rec.reset(s)
                    shown, last_w = "", 0
    except KeyboardInterrupt:
        pass
    cur = tidy(rec.get_result(s))
    if cur:
        finals.append(cur)
    print("\n\n===== 全文 =====\n" + "\n".join(finals))


def main():
    args = sys.argv[1:]
    names = [a for a in args if a in MODELS] or list(MODELS)
    rest = [a for a in args if a not in MODELS]
    if rest and rest[0] in ("list", "--list"):
        list_wavs()
        return
    if rest and rest[0] == "mic":
        sec = int(rest[1]) if len(rest) > 1 and rest[1].isdigit() else 30
        live("paraformer" if len(names) != 1 else names[0], sec)
        return
    path = resolve(rest[0]) if rest else find_wav()
    audio = read_wav(path)
    print(f"檔案：{path}\n長度 {len(audio) / SR:.1f} 秒"
          + ("" if to_trad else "\n(沒有安裝 OpenCC，會顯示簡體字；pip install opencc-python-reimplemented 可轉繁體)"))
    for n in names:
        run(n, audio)
    txt = path[:-4] + ".txt"
    if os.path.exists(txt):
        with open(txt, encoding="utf-8") as f:
            print("\n===== 原本 Whisper 逐字稿 =====\n" + f.read().strip())


if __name__ == "__main__":
    for f in (sys.stdout, sys.stderr):      # 在 bash / cmd 裡中文不變亂碼
        try:
            f.reconfigure(encoding="utf-8")
        except Exception:
            pass
    main()
