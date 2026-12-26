"""듣기 - 소리를 Whisper 로 받아쓴다. 엔비디아 그래픽카드가 있으면 큰 모델, 없거나 바쁘면 CPU 로 가벼운 모델을 쓴다."""
import ctypes
import glob
import os
import re
import sysconfig
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Late

import numpy as np

from loopback import RATE

LATE = 2.0            # 그래픽카드가 이보다 오래 답이 없으면 그 말은 가벼운 모델로 받아쓴다(초)
ROOM = 2200           # 그래픽카드 빈 메모리가 이만큼은 있어야 큰 모델을 올린다(MB)
STEP = 0.5            # 새 소리가 이만큼 쌓일 때마다 받아쓴다(초)
PAUSE = 0.5           # 이만큼 조용하면 말이 끝난 것으로 본다
LONGEST = 9.0         # 쉬지 않고 말해도 이 길이에서는 끊는다
SLOW = 0.7            # 받아쓰기 한 번이 이보다 오래 걸리면 말하는 도중의 받아쓰기를 줄인다(초)
# 상대가 쓰는 말: (이름, Whisper 언어, 대본을 쓸 말, 받아쓰기 보기글)
# 일본어 · 중국어는 보기글이 없으면 문장부호 없이 붙여 써서 문장을 끊지 못한다. 보기글의 쉼표 · 물음표는 반각이어야 한다(전각은 글자가 깨져 나온다).
LANGS = {
    "en": ("영어", "en", "English", None),
    "ja": ("일본어", "ja", "Japanese", "会議を始めます。よろしいですか? では、資料の三ページをご覧ください。"),
    "zh": ("중국어", "zh", "Mandarin Chinese, simplified characters", "您好,现在开始开会。可以吗? 那么,请看资料的第三页。"),
    "tw": ("대만 중국어", "zh", "Taiwanese Mandarin, traditional characters and Taiwan wording", "您好,現在開始開會。可以嗎? 那麼,請看資料的第三頁。"),
    "yue": ("광동어(홍콩)", "yue", "spoken Hong Kong Cantonese, traditional characters. For READ, take the Cantonese jyutping of every character, never Mandarin (你好 네이호우, 多謝 또제, 我哋 응오데이, 會 우이, 關於 관위, 兩個月 렝고윳)", "你好,而家開始開會。可唔可以呀? 咁,請睇資料嘅第三頁。"),
    "es": ("스페인어", "es", "Spanish", None),
}
ONE_OF = ("zh", "tw", "yue")     # 소리로는 서로 가리지 못해 한 번에 하나만 고른다
# 말끝의 조용한 데서 Whisper 가 지어내는 유튜브 자막 투 인사말 - 회의에서는 나올 일이 거의 없어 지운다
MADE_UP = re.compile(r"(我们下期再见|我們下期再見|(谢谢|謝謝|感谢|感謝)(大家)?(的)?(观看|觀看|收看|收听|收聽)|ご視聴ありがとうございました|チャンネル登録(を)?お願いします"
                     r"|¡?Gracias por ver el v[ií]deo!?|Subtítulos (realizados )?por la comunidad de Amara\.org)[。.!！]?")
CJK = r"[\u3040-\u30ff\u3400-\u9fff]"


def asks(text):
    """묻는 말인지 - 물음표가 빠져도 일본어 · 중국어의 묻는 끝말은 알아본다."""
    return bool(re.search(r"[?？]$|(か|吗|嗎|呢|咩)[。.]?$", text))


def much(text):
    """말의 길이(낱말 수). 띄어 쓰지 않는 말은 두 글자를 한 낱말로 친다."""
    return len(re.findall(CJK, text)) // 2 or len(text.split())


def card_room():
    """그래픽카드 빈 메모리(MB). 엔비디아 카드가 없으면 0."""
    try:
        n, h, m = ctypes.WinDLL("nvml.dll"), ctypes.c_void_p(), (ctypes.c_ulonglong * 3)()
        if n.nvmlInit_v2() or n.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) or n.nvmlDeviceGetMemoryInfo(h, m):
            return 0
        return m[1] // 2 ** 20
    except (OSError, AttributeError):
        return 0


def card_parts():
    """그래픽카드로 받아쓸 때 필요한 엔비디아 부품(cuBLAS · cuDNN)이 있으면 찾는 길을 열고 True.

    없는 채로 그래픽카드를 쓰면 프로그램이 통째로 꺼지므로 먼저 확인한다."""
    dirs = glob.glob(os.path.join(sysconfig.get_paths()["purelib"], "nvidia", "*", "bin"))
    seen = dirs + os.environ["PATH"].split(os.pathsep)
    if not all(any(os.path.exists(os.path.join(d, f)) for d in seen) for f in ("cublas64_12.dll", "cudnn_ops64_9.dll")):
        return False
    for d in dirs:
        os.add_dll_directory(d)
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
    return True


def fetch(name):
    """Whisper 모델이 있는 폴더. 이 컴퓨터에 없으면 내려받는다(처음 한 번)."""
    from faster_whisper import download_model
    try:
        path = download_model(name, local_files_only=True)
        if os.path.exists(os.path.join(path, "model.bin")):
            return path
    except Exception:                                 # 아직 받은 적이 없다
        pass
    return download_model(name)


class Ears(threading.Thread):
    """소리를 받아 문장이 끝나는 대로 say(글, 말이 끝난 시각, 받아쓴 시각, 쉬었는지, 어느 말인지) 를 부른다. 말하는 도중의 글은 partial(글)."""

    def __init__(self, gpu, cpu, say, partial, state, light=lambda on: None, loaded=lambda: None):
        super().__init__(daemon=True, name="ears")
        self.gpu, self.cpu = gpu, cpu
        self.say, self.partial, self.state, self.light, self.loaded = say, partial, state, light, loaded
        self.lock, self.new = threading.Lock(), 0
        self.buf, self.end = np.zeros(0, np.float32), time.perf_counter()
        self.langs, self.on, self.sure = ["en"], True, None       # langs 는 LANGS 의 이름들

    def feed(self, a):
        with self.lock:
            if self.on:
                self.buf = np.concatenate([self.buf, a])[-RATE * 30:]
                self.new += len(a)
            self.end = time.perf_counter()

    def clear(self):
        with self.lock:
            self.buf, self.new = np.zeros(0, np.float32), 0

    def _load(self):
        """큰 모델을 그래픽카드에 올린다(뒤에서). 자리가 없으면 None - 나중에 다시 해 본다."""
        from faster_whisper import WhisperModel
        if not self.card or card_room() < ROOM:
            return None
        m = WhisperModel(fetch(self.gpu), device="cuda", compute_type="int8_float16")
        list(m.transcribe(np.zeros(RATE, np.float32), language="en", beam_size=1, temperature=0)[0])
        return m

    def _which(self, m, a):
        """고른 말이 여럿이면 지금 들리는 소리가 그중 어느 말인지 알아본다."""
        langs = self.langs
        if len(langs) == 1 or self.sure in langs:
            return langs[0] if len(langs) == 1 else self.sure
        p = dict(m.detect_language(a)[2])
        near = lambda c: p.get("zh" if c in ONE_OF else LANGS[c][1], 0)      # noqa: E731  소리만으로는 광동어도 중국어로 나온다
        c = max(langs, key=near)
        if len(a) > 2 * RATE and near(c) > 0.8:
            self.sure = c                          # 이 말이 끝날 때까지 다시 알아보지 않는다(한 번에 0.2초)
        return c

    def _code(self, m, c):
        return "zh" if c == "yue" and m is self.small else LANGS[c][1]          # 가벼운 모델은 광동어를 몰라 중국어로 듣는다

    def _hear(self, a, words):
        """받아쓴 조각들과 어느 말인지. 그래픽카드가 제때 답하지 않으면 가벼운 모델로 바로 다시 받아쓴다."""
        def run(m):
            c = self._which(m, a)
            sample = LANGS[c][3]
            segs, _ = m.transcribe(a, language=self._code(m, c), beam_size=1, temperature=0, condition_on_previous_text=False, initial_prompt=sample,
                                   max_new_tokens=60 + len(a) // RATE * 20, word_timestamps=words, without_timestamps=not words)
            return [s for s in segs if s.compression_ratio < 2.6 and not (s.no_speech_prob > 0.8 and s.avg_logprob < -0.8)   # 지어낸 글 · 되풀이를 거른다
                    and not (sample and len(s.text.strip()) > 5 and s.text.strip() in sample)], c                            # 잡음에 보기글을 따라 읊은 것
        now = time.perf_counter()
        if self.job.done():
            if self.big is None:                   # 큰 모델을 올리던 일이 끝났다
                self.big = None if self.job.exception() else self.job.result()
                if self.big is None and self.card and now > self.rest:
                    self.rest, self.job = now + 20, self.pool.submit(self._load)
            if self.big and now > self.rest:
                self.job = self.pool.submit(run, self.big)
                try:
                    r = self.job.result(timeout=LATE)
                    self.light(False)
                    return r
                except Late:
                    self.rest = time.perf_counter() + 10
                except Exception:                  # 그래픽카드 오류(자리 부족 등) - 내렸다가 다시 올린다
                    self.big, self.rest = None, time.perf_counter() + 20
        self.light(True)
        return run(self.small)

    def run(self):
        try:
            self._run()
        except Exception as e:
            self.state("받아쓰기를 하지 못했습니다 - 껐다 켜 주세요 (%s)" % str(e)[:80])

    def _run(self):
        self.state("음성인식 준비 중 - 처음 한 번은 모델을 내려받느라 오래 걸립니다")
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        from faster_whisper import WhisperModel
        self.card = card_parts()
        took, asked = 0.0, 0                      # 받아쓰기 한 번에 걸린 시간 · 마지막으로 받아쓴 길이
        self.small = WhisperModel(fetch(self.cpu), device="cpu", compute_type="int8", cpu_threads=min(6, os.cpu_count() or 4))
        self.big, self.rest, self.pool = None, 0.0, ThreadPoolExecutor(1)
        self.job = self.pool.submit(self._load)
        self.job.add_done_callback(lambda _: self.loaded())
        self.state("듣는 중")
        opt = VadOptions(threshold=0.5, min_silence_duration_ms=250, speech_pad_ms=60, min_speech_duration_ms=150)
        while True:
            with self.lock:
                ready = self.new >= STEP * RATE
                a, end = self.buf.copy(), self.end
                if ready:
                    self.new = 0
            if not ready:
                time.sleep(0.03)
                continue
            spans = get_speech_timestamps(a, opt)
            if not spans:                          # 말이 없다 - 마지막 0.4초만 남긴다
                self._cut(len(a) - int(0.4 * RATE))
                self.partial("")
                asked = 0
                continue
            quiet = (len(a) - spans[-1]["end"]) / RATE
            if took > SLOW and quiet < PAUSE and len(a) / RATE < min(LONGEST, asked + 2 * took):
                continue                           # 밀리는 중 - 말이 끝나거나 꽤 쌓일 때까지 기다린다
            t0, asked = time.perf_counter(), len(a) / RATE
            if quiet >= PAUSE:                     # 말이 끝났으니 전부 확정 - 낱말마다의 시각이 필요 없어 더 빠르다
                segs, lang = self._hear(a, False)
                text = MADE_UP.sub("", "".join(s.text for s in segs)).strip()
                now = time.perf_counter()
                took, asked = now - t0, 0
                self._cut(spans[-1]["end"] + int(0.3 * RATE))
                if text:
                    self.say(text, end - quiet, now, True, lang)
                self.partial("")
                continue
            segs, lang = self._hear(a, True)
            words = [w for s in segs for w in s.words]
            now = time.perf_counter()
            took = now - t0
            if not words:
                continue
            n = self._until(words, len(a) / RATE)
            if n:
                stop = words[n - 1].end
                self._cut(int(min(stop + 0.05, words[n].start if n < len(words) else stop + 0.05) * RATE))
                asked = 0
                self.say("".join(w.word for w in words[:n]).strip(), min(end, end - len(a) / RATE + stop), now, False, lang)
            self.partial("".join(w.word for w in words[n:]).strip())

    @staticmethod
    def _until(words, length):
        """말이 이어지는 동안 확정할 낱말 수. 문장이 끝났고 다음 말이 두 낱말(일본어 · 중국어는 다섯 글자) 이상 이어졌으면 거기까지."""
        last = len(words) - (6 if re.search(CJK, "".join(w.word for w in words[-3:])) else 3)
        for i in range(last, -1, -1):
            if re.search(r"[.?!。？！]$", words[i].word) and not re.search(r"\b(Mr|Mrs|Ms|Dr|vs|St|No)\.$", words[i].word):
                return i + 1
        if length > LONGEST:
            for i in range(last, len(words) // 3, -1):
                if words[i].word.endswith((",", ";", ":", "、", "，", "；", "：")):
                    return i + 1
            return max(1, last)
        return 0

    def _cut(self, n):
        with self.lock:
            if n > 0:
                self.buf, self.sure = self.buf[n:], None
