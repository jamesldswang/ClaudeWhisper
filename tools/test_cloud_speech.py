# -*- coding: utf-8 -*-
"""測試雲端辨識：把 wav 照實際速度餵進去(等於有人在講)，印出多久出字、停止後多久拿到結果。
用法：python tools/test_cloud_speech.py 聲音.wav [語言，預設 zh-TW]
注意：這個 wav 的聲音會傳到 Google，不要拿私人錄音來測。"""
import os
import sys
import tempfile
import time
import wave

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cloud_speech

sys.stdout.reconfigure(encoding="utf-8")
lang = sys.argv[2] if len(sys.argv) > 2 else "zh-TW"
with wave.open(sys.argv[1]) as w:
    assert w.getnchannels() == 1 and w.getsampwidth() == 2, "要單聲道 16-bit wav"
    rate = w.getframerate()
    audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
n = int(len(audio) * cloud_speech.SR / rate)
audio = np.interp(np.arange(n) * rate / cloud_speech.SR, np.arange(len(audio)), audio).astype(np.float32)

t0, first = 0.0, None


def on_text(text):
    global first
    if text and first is None:
        first = time.time() - t0


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
    c = cloud_speech.CloudSpeech(profile, on_text, print)
    try:
        for name in ("瀏覽器還沒開", "瀏覽器已開著"):
            t0, first = time.time(), None
            sid = c.start(lang)
            for i in range(0, n, 1600):
                time.sleep(max(0, t0 + i / cloud_speech.SR - time.time()))
                c.feed(audio[i:i + 1600])
            t1 = time.time()
            c.finish()
            finals, err, cut = c.result(sid)
            print(f"{name}：第一個字 {first and round(first, 1)}s，停止後 {time.time() - t1:.1f}s 有結果，錯誤={err!r}" + (f"，可用到 {cut:.1f}s" if cut else ""))
            for a, b, text in finals:
                print(f"  [{a:.1f}-{b:.1f}] {text}")
    finally:
        c.close()
