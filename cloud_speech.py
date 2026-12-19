# -*- coding: utf-8 -*-
"""雲端語音辨識：借用 Chrome 內建的 Web Speech API，邊講邊出字，停止後馬上有結果。

在背景開一個看不見的 Chrome(獨立設定檔，不碰使用者平常的瀏覽器)，載入本機的一個小網頁；
主程式把錄到的聲音經 http://127.0.0.1 送進網頁，網頁把它當成音軌交給 SpeechRecognition，文字再傳回來。
瀏覽器不會自己開麥克風，所以電腦播放的聲音也能用，也和存檔的 wav 是同一份聲音。
聲音會傳到 Google 的伺服器。失敗時由主程式改用離線 Whisper，這裡任何錯誤只要如實回報。
2026-12-19 實測：停止後約 0.1 秒有結果；中文沒有標點。Edge 隱藏執行時回報 network 錯誤，不採用。
兩個人的聲音混在一起(通話)時，雲端會突然不再出字、也不回報錯誤(76 秒的通話只拿到兩句)，所以網頁要自己
監看：一直有人在講卻沒有新的文字，就回報 stalled 和最後出字的位置(cut)，之後的聲音由 Whisper 接手。
"""
import ctypes
import ctypes.wintypes as wt
import http.server
import json
import os
import queue
import secrets
import subprocess
import threading
import time
import winreg

import numpy as np

SR = 16000
READY_TIMEOUT = 15              # 瀏覽器啟動到網頁連上來最多等幾秒
SILENT_SEC = 6                  # 錄音中網頁每秒報到一次；幾秒沒消息就當作瀏覽器當掉
POLL_SEC = 20                   # 網頁等指令的長輪詢，多久沒指令就重連一次

PAGE = """<!doctype html><meta charset="utf-8"><title>cloud speech</title><script>
"use strict";
const KEY = "__KEY__", RATE = __RATE__, SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const LEAD = 0.15, MAX_LAG = 0.5, LOUD = 0.015, STALL_SEC = 8, STALL_TAIL_SEC = 4;      // 聲音提早幾秒排進去播；落後超過幾秒就跳過安靜的片段追上
// 舊版 Chrome 會忽略音軌、改聽麥克風；支援的版本收到不是音軌的東西會丟 TypeError
function trackSupported() {
  if (!SR) return false;
  const r = new SR();
  try { r.start({}); r.abort(); return false; } catch (e) { return e instanceof TypeError; }
}
// 一次只送一筆、永遠送最新的整份狀態：不會亂序，也不會越積越多
async function flush(s) {
  s.dirty = true;
  if (s.sending) return;
  s.sending = true;
  while (s.dirty) {
    s.dirty = false;
    try {
      await fetch("/event?k=" + KEY, { method: "POST", body: JSON.stringify(
        { id: s.id, finals: s.finals, interim: s.interim, error: s.error, done: s.done, cut: s.cut }) });
    } catch { break; }                  // 主程式不在了
  }
  s.sending = false;
}
function begin(id, lang) {
  const s = { id, finals: [], interim: "", error: "", done: false, cut: 0 };
  const beat = setInterval(() => flush(s), 1000);      // 報到：程序結束要很久才看得出來，不能只看程序
  const finish = (error) => { if (s.done) return; clearInterval(beat); s.error ||= error; s.done = true; flush(s); ac?.close(); };
  let ac = null;
  if (!trackSupported()) return finish("unsupported");
  ac = new AudioContext({ sampleRate: RATE });
  const dest = ac.createMediaStreamDestination(), track = dest.stream.getAudioTracks()[0];
  const hum = ac.createConstantSource();        // 持續送靜音：音軌沒有聲音流動時，辨識器不會開始
  hum.offset.value = 0; hum.connect(dest); hum.start();
  let next = 0, offset = 0, from = 0, listening = false, ended = false, held = [];
  const pos = () => Math.max(0, ac.currentTime + offset);     // 現在播到錄音的第幾秒
  const keep = (text) => { text = text.trim(); if (text) s.finals.push([from || pos(), pos(), text]); from = 0; };

  let fed = 0;                          // 已處理的錄音長度(秒)
  let unheard = 0, shown = "";          // 上次出字之後，又播了幾秒有人在講的聲音
  function stall() {                    // 雲端沒在聽了：已有的字留著，從最後出字的地方起交給 Whisper
    keep(s.interim); s.interim = "";
    finish("stalled");
    try { rec.abort(); } catch {}
  }
  function play(pcm) {
    const len = pcm.length / RATE, lag = next - ac.currentTime;
    let sum = 0;
    for (const v of pcm) sum += v * v;
    fed += len;
    if (lag > MAX_LAG && Math.sqrt(sum / pcm.length) < 0.006 * 32768) return;
    const buf = ac.createBuffer(1, pcm.length, RATE), ch = buf.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
    const src = ac.createBufferSource();
    src.buffer = buf; src.connect(dest);
    next = Math.max(next, ac.currentTime + LEAD);
    if (Math.sqrt(sum / pcm.length) >= LOUD * 32768) src.onended = () => { if (!s.done && (unheard += len) > STALL_SEC) stall(); };
    src.start(next);
    next += len;
    offset = fed - next;
  }
  function drain() {
    if (!listening) return;             // 還沒開始聽(或正在重新連線)：先留著，不會漏字
    for (const p of held) play(p);
    held = [];
    if (ended) { ended = false; setTimeout(() => { s.stopping = true; rec.stop(); }, Math.max(0, next - ac.currentTime) * 1000 + 300); }
  }
  async function pull() {
    const reader = (await fetch(`/audio/${id}?k=${KEY}`)).body.getReader();
    let rest = new Uint8Array(0);
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const all = new Uint8Array(rest.length + value.length);
      all.set(rest); all.set(value, rest.length);
      const n = all.length & ~1;
      rest = all.slice(n);
      if (n) held.push(new Int16Array(all.buffer.slice(0, n)));
      drain();
    }
    ended = true; drain();
  }

  const rec = new SR();
  rec.lang = lang; rec.continuous = true; rec.interimResults = true;
  rec.onaudiostart = () => { listening = true; drain(); };
  rec.onresult = (e) => {
    s.interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const r = e.results[i];
      if (r.isFinal) keep(r[0].transcript); else { from ||= pos(); s.interim += r[0].transcript; }
    }
    const text = s.finals.map((f) => f[2]).join("") + s.interim;
    if (text.replace(/\\s/g, "") !== shown) { shown = text.replace(/\\s/g, ""); unheard = 0; s.cut = Math.max(0, pos() - 0.7); }
    flush(s);
  };
  rec.onerror = (e) => { if (e.error !== "no-speech" && e.error !== "aborted") s.error = e.error; };
  rec.onend = () => {                   // 瀏覽器安靜一陣子會自己停：還在錄就接著聽；還沒定稿的字也留下來
    listening = false;
    keep(s.interim); s.interim = "";
    if (s.stopping || s.error) return finish(unheard > STALL_TAIL_SEC ? "stalled" : "");
    try { rec.start(track); flush(s); } catch (err) { finish(String(err)); }
  };
  ac.resume().then(() => { rec.start(track); return pull(); }).catch((err) => finish(String(err)));
}
(async () => {
  for (;;) {
    try {
      const c = await (await fetch("/cmd?k=" + KEY)).json();
      if (c.id) begin(c.id, c.lang);
    } catch { await new Promise((r) => setTimeout(r, 500)); }
  }
})();
</script>"""

ERRORS = {"stalled": "雲端聽不清楚", "network": "連不上雲端", "unsupported": "Chrome 版本太舊，請更新",
          "language-not-supported": "雲端不支援這個語言",
          "not-allowed": "Chrome 不允許語音辨識", "service-not-allowed": "Chrome 不允許語音辨識"}


def find_chrome():
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            path = winreg.QueryValue(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe").strip('"')
        except OSError:
            continue
        if os.path.exists(path):
            return path
    return None


def _kill_with_parent(proc):
    """把瀏覽器放進 Job：主程式不管怎麼結束(包括被強制關閉)，瀏覽器都會跟著關。回傳 handle，要一直留著"""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wt.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    k.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    k.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    job = k.CreateJobObjectW(None, None)
    info = (ctypes.c_ubyte * 144)()                         # JOBOBJECT_EXTENDED_LIMIT_INFORMATION (x64)
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000    # LimitFlags = KILL_ON_JOB_CLOSE
    if not (job and k.SetInformationJobObject(job, 9, info, len(info))
            and k.AssignProcessToJobObject(job, int(proc._handle))):
        raise ctypes.WinError(ctypes.get_last_error())
    return job


class CloudSpeech:
    def __init__(self, profile_dir, on_text, log):
        """on_text(str)：到目前為止的文字(含還沒定稿的)，給浮動視窗看"""
        self.profile_dir, self.on_text, self.log = profile_dir, on_text, log
        self.key = secrets.token_urlsafe(16)
        self.cv = threading.Condition()
        self.open_lock = threading.Lock()
        self.cmd = None
        self.server = self.proc = self.job = None
        self.gen = 0                    # 第幾個瀏覽器；舊瀏覽器留下的連線不能拿走新的指令
        self.connected = False
        self.seen = 0.0                 # 網頁最後一次報到的時間
        self.q = self.pending = None    # pending：這一場的聲音；finish() 之後瀏覽器可能還沒來拿
        self.state = {"id": 0, "finals": [], "interim": "", "error": "", "done": True}

    # ---- 瀏覽器 ----
    def alive(self):
        return self.proc is not None and self.proc.poll() is None and self.connected

    def open(self):
        """確定瀏覽器開著、網頁連上了。會等，請在背景執行緒呼叫；失敗丟例外"""
        with self.open_lock:
            if self.alive():
                return
            self._close()
            path = find_chrome()
            if not path:
                raise RuntimeError("找不到 Chrome")
            if self.server is None:
                self._serve()
            t0 = time.time()
            self.proc = subprocess.Popen([
                path, "--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-sync", "--mute-audio", "--autoplay-policy=no-user-gesture-required",
                f"--user-data-dir={self.profile_dir}",
                f"http://127.0.0.1:{self.server.server_address[1]}/?k={self.key}"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.job = _kill_with_parent(self.proc)
            except OSError as e:
                self.log(f"cloud: job object error {e!r}")
            with self.cv:
                self.cv.wait_for(lambda: self.connected, READY_TIMEOUT)
            if not self.alive():
                self._close()
                raise RuntimeError("Chrome 沒有回應")
            self.log(f"cloud: chrome ready ({time.time() - t0:.1f}s)")

    def close(self):
        with self.open_lock:
            self._close()

    def _close(self):
        with self.cv:
            self.gen += 1
            self.connected = False
            self.cv.notify_all()
        proc, self.proc = self.proc, None
        job, self.job = self.job, None
        if job:
            ctypes.windll.kernel32.CloseHandle(wt.HANDLE(job))      # 整組瀏覽器程序一起結束
        if proc:
            proc.kill()
            proc.wait(5)

    # ---- 一場錄音 ----
    def start(self, lang):
        """開始一場(馬上返回)，之後用 feed() 餵聲音、finish() 結束、result() 拿結果。回傳這一場的編號"""
        self.finish()
        self.q = self.pending = queue.Queue()
        with self.cv:
            sid = self.state["id"] + 1
            self.state = {"id": sid, "finals": [], "interim": "", "error": "", "done": False}
            self.cmd = {"id": sid, "lang": lang}
            self.cv.notify_all()

        def watch():
            """確定瀏覽器開著，並看著它到這一場結束；開不了或中途當掉就回報"""
            try:
                self.open()
                self.seen = time.monotonic()
                while self.state["id"] == sid and not self.state["done"]:
                    if not self.alive() or time.monotonic() - self.seen > SILENT_SEC:
                        raise RuntimeError("Chrome 中途關閉了")
                    time.sleep(0.5)
            except Exception as e:
                self.log(f"cloud: {e!r}")
                with self.cv:
                    if self.state["id"] == sid and not self.state["done"]:
                        self.state = {**self.state, "error": str(e), "done": True}
                        self.connected = False           # 下次錄音重開瀏覽器
                        self.cv.notify_all()
        threading.Thread(target=watch, daemon=True).start()
        return sid

    def feed(self, block):
        q = self.q
        if q is not None and not self.state["done"]:
            q.put((block * 32767).astype(np.int16).tobytes())

    def finish(self):
        q, self.q = self.q, None
        if q is not None:
            q.put(None)

    def failed(self, sid):
        s = self.state
        return s["id"] != sid or (s["done"] and bool(s["error"]))

    def result(self, sid, timeout=10):
        """finish() 之後等結果。回傳 ([(開始秒, 結束秒, 文字)], 錯誤訊息, 可用到第幾秒)。
        成功時錯誤訊息是空字串；中途聽不清楚時，第三個值之前的文字仍可用；其他錯誤是 0，文字都不要用"""
        with self.cv:
            ok = self.cv.wait_for(lambda: self.state["id"] != sid or self.state["done"], timeout)
            s = self.state
        if s["id"] != sid:
            return [], "已開始另一場錄音", 0
        if not ok:
            self.close()                # 卡住了：關掉，下次錄音重開
            return [], "雲端沒有回應", 0
        return ([tuple(x) for x in s["finals"]], ERRORS.get(s["error"], s["error"]),
                s["cut"] if s["error"] == "stalled" else 0)

    # ---- 本機小伺服器 ----
    def _serve(self):
        cloud = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def allowed(self):
                if self.path.endswith("?k=" + cloud.key) and self.headers.get("Host", "").startswith("127.0.0.1:"):
                    return True
                self.send_error(403)
                return False

            def reply(self, body, ctype="application/json"):
                self.send_response(200)
                self.send_header("Content-Type", ctype + "; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if not self.allowed():
                    return
                if self.path.startswith("/cmd"):
                    with cloud.cv:
                        gen, cloud.connected = cloud.gen, True
                        cloud.cv.notify_all()
                        cloud.cv.wait_for(lambda: cloud.cmd or cloud.gen != gen, POLL_SEC)
                        cmd = {}
                        if cloud.gen == gen and cloud.cmd:
                            cmd, cloud.cmd = cloud.cmd, None
                            self.server.audio = (cmd["id"], cloud.pending)
                    self.reply(json.dumps(cmd).encode())
                elif self.path.startswith("/audio/"):
                    self.stream_audio(int(self.path.split("/")[2].split("?")[0]))
                else:
                    self.reply(PAGE.replace("__KEY__", cloud.key).replace("__RATE__", str(SR)).encode("utf-8"),
                               "text/html")

            def stream_audio(self, sid):
                """錄音期間一直開著，有聲音就送；連線關閉 = 錄完了"""
                want, q = self.server.audio
                if want != sid:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                while (data := q.get()) is not None:
                    self.wfile.write(data)

            def do_POST(self):
                if not self.allowed():
                    return
                s = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with cloud.cv:
                    fresh = s["id"] == cloud.state.get("id") and not cloud.state["done"]
                    if fresh:
                        cloud.seen = time.monotonic()
                        cloud.state = s
                        cloud.cv.notify_all()
                self.reply(b"{}")
                if fresh and not s["done"]:
                    cloud.on_text(join_text([x[2] for x in s["finals"]] + [s["interim"]]))

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                pass                          # 瀏覽器關掉時連線中斷，正常

        self.server = Server(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def join_text(parts):
    """英文 / 數字相接時補空格，中文之間不加"""
    out = ""
    for p in parts:
        p = p.strip()
        if out and p and out[-1].isascii() and p[0].isascii() and p[0].isalnum():
            out += " "
        out += p
    return out
