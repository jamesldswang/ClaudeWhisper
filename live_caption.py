# -*- coding: utf-8 -*-
"""即時字幕：sherpa-onnx 串流 Paraformer (中英雙語，離線)，邊錄邊出字，像 Google 翻譯的麥克風。

只給浮動視窗看；正式逐字稿仍由 Whisper 產生(有標點、比較準)。
2026-11-30 實測(tools/test_streaming_asr.py)：講完約 0.5 秒出字，CPU 即時倍率約 0.2；
有同音錯字、沒有標點、數字用國字。同系列的串流 Zipformer 字會一直重複，不採用。
"""
import os
import queue
import re
import threading
import time

REPO = "https://huggingface.co/csukuangfj/sherpa-onnx-streaming-paraformer-bilingual-zh-en/resolve/main/"
FILES = {"encoder": "encoder.int8.onnx", "decoder": "decoder.int8.onnx", "tokens": "tokens.txt"}
SR = 16000
EMIT_EVERY = 0.15               # 文字有變時，最快每幾秒更新一次浮動視窗
KEEP_CHARS = 300                # 已結束的句子最多留幾個字(浮動視窗只顯示最後幾十個字)
MAX_BACKLOG_SEC = 10            # 模型載入完時，排隊的聲音超過幾秒就丟掉(每塊 0.1 秒)

_CJK_SPACE = re.compile(r"(?<=[㐀-鿿])\s+(?=[㐀-鿿])")
_SPELLED = re.compile(r"(?<![a-z])((?:[a-z] ){1,}[a-z])(?![a-z])")      # "k m" / "a p i" → "km" / "api"


class LiveCaption:
    def __init__(self, model_dir, on_text, note, log, download):
        """on_text(字幕, 錯誤訊息)：兩者擇一，另一個是 None；note(str)：狀態訊息(下載進度等，空字串 = 清除)；
        download(url, dest, label, note)：下載函式(沿用 postprocess._download)"""
        self.model_dir = model_dir
        self.on_text, self.note, self.log, self.download = on_text, note, log, download
        self.rec = None
        self.load_lock = threading.Lock()
        self.session_lock = threading.Lock()      # 同一時間只跑一場錄音，避免上一場還沒收完就混在一起
        self.q = None
        self.to_trad = None

    # ---- 模型 ----
    def paths(self):
        return {k: os.path.join(self.model_dir, f) for k, f in FILES.items()}

    def downloaded(self):
        return all(os.path.exists(p) for p in self.paths().values())

    def load(self, allow_download=True):
        """載入模型(必要時先下載)，回傳 recognizer；沒有模型又不准下載時回傳 None"""
        with self.load_lock:
            if self.rec is not None:
                return self.rec
            p = self.paths()
            if not self.downloaded():
                if not allow_download:
                    return None
                os.makedirs(self.model_dir, exist_ok=True)
                for key, fname in FILES.items():
                    if not os.path.exists(p[key]):
                        self.download(REPO + fname, p[key], "即時字幕模型", self.note)
            import sherpa_onnx
            t0 = time.time()
            self.rec = sherpa_onnx.OnlineRecognizer.from_paraformer(
                tokens=p["tokens"], encoder=p["encoder"], decoder=p["decoder"],
                num_threads=2, sample_rate=SR, feature_dim=80,
                enable_endpoint_detection=True,
                rule1_min_trailing_silence=2.4,     # 還沒出字時，安靜 2.4 秒算一句結束
                rule2_min_trailing_silence=0.8,     # 已經出字後，安靜 0.8 秒算一句結束
                rule3_min_utterance_length=20)      # 一句最長 20 秒
            try:
                import opencc                       # 模型輸出簡體字，轉成台灣繁體
                self.to_trad = opencc.OpenCC("s2twp").convert
            except Exception as e:
                self.log(f"live: opencc unavailable ({e!r}), showing simplified")
            self.log(f"live caption model loaded ({time.time() - t0:.1f}s)")
            return self.rec

    def tidy(self, text, trad):
        text = _CJK_SPACE.sub("", text.strip().lower())   # 英文模型輸出全大寫，改小寫比較好讀
        text = _SPELLED.sub(lambda m: m.group(1).replace(" ", ""), text)
        return self.to_trad(text) if trad and self.to_trad else text

    # ---- 一場錄音 ----
    def start(self, trad=True):
        """開始一場錄音的即時字幕；之後用 feed() 餵聲音、finish() 結束"""
        self.q = q = queue.Queue()
        threading.Thread(target=self._run, args=(q, trad), daemon=True).start()

    def feed(self, block):
        q = self.q
        if q is not None:
            q.put(block)

    def finish(self):
        q, self.q = self.q, None
        if q is not None:
            q.put(None)

    def _run(self, q, trad):
        with self.session_lock:
            try:
                was_ready = self.rec is not None
                rec = self.load()
                if not was_ready:
                    self.note("")                  # 下載 / 載入完成，清掉狀態訊息
                # 等模型期間累積太多聲音(例如第一次下載)就丟掉，從現在開始出字；只有幾秒就照常補上
                if not was_ready and q.qsize() > MAX_BACKLOG_SEC * 10:
                    while True:
                        try:
                            if q.get_nowait() is None:
                                return
                        except queue.Empty:
                            break
                self._loop(rec, q, trad)
            except Exception as e:
                self.log(f"live caption error: {e!r}")
                self.note("")                      # 清掉「下載中」等狀態訊息
                self.on_text(None, f"即時字幕無法使用：{e}")
                while q.get() is not None:         # 錄音還在餵，吃掉直到結束
                    pass

    def _loop(self, rec, q, trad):
        s = rec.create_stream()
        done, shown, last_emit = "", "", 0.0
        ended = False
        while not ended:
            block = q.get()
            if block is None:
                break
            s.accept_waveform(SR, block)
            while True:                            # CPU 忙時一次吃掉所有排隊的聲音再解碼，避免越拖越慢
                try:
                    b = q.get_nowait()
                except queue.Empty:
                    break
                if b is None:
                    ended = True
                    break
                s.accept_waveform(SR, b)
            while rec.is_ready(s):
                rec.decode_stream(s)
            cur = self.tidy(rec.get_result(s), trad)
            endpoint = rec.is_endpoint(s)
            if endpoint:
                rec.reset(s)
                if cur:
                    done = self._join(done, cur)[-KEEP_CHARS:]
                    cur = ""
            text = self._join(done, cur)
            now = time.time()
            if text != shown and (endpoint or now - last_emit >= EMIT_EVERY):
                self.on_text(text, None)
                shown, last_emit = text, now
        s.input_finished()
        while rec.is_ready(s):
            rec.decode_stream(s)
        text = self._join(done, self.tidy(rec.get_result(s), trad))
        if text != shown:
            self.on_text(text, None)

    @staticmethod
    def _join(a, b):
        if a and b and a[-1].isascii() and a[-1].isalnum() and b[0].isascii() and b[0].isalnum():
            return a + " " + b
        return a + b
