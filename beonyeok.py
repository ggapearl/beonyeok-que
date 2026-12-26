"""번역쾌 - 영상통화 상대의 말을 한글 자막으로, 대답할 대본(상대의 말 · 한글 발음)까지 화면 맨 위에 띄운다. (윈도우)

소리(PC 로 나가는 소리) -> Whisper(이 PC)로 받아쓰기 -> AI(처음 값은 이 PC 의 Ollama)로 한글 번역 · 답변 제안.
소리와 대화는 파일로 남기지 않는다(--log 로 켠 시험 때만 시각 · 글을 적는다).
"""
import argparse
import csv
import ctypes
import json
import os
import queue
import re
import sys
import time
import tkinter as tk

import settings
from brain import Brain, parse_sg
from ears import LANGS, ONE_OF, Ears, asks, much
from icons import icon
from loopback import Loopback

HERE = os.path.dirname(os.path.abspath(__file__))
SAVED = os.path.join(HERE, "창.json")            # 창 자리 · 크기 · 글자 크기 · 자동 제안


def first_in_line():
    """그래픽카드를 다른 프로그램보다 먼저 쓰게 한다 - 뒤에서 도는 작업 때문에 자막이 밀리지 않게. 안 되면 그냥 둔다."""
    try:
        me = ctypes.c_void_p(-1)
        for level in (4, 3):                      # 높음, 안 되면 보통보다 위
            if ctypes.windll.gdi32.D3DKMTSetProcessSchedulingPriorityClass(me, level) == 0:
                break
        ctypes.windll.kernel32.SetPriorityClass(me, 0x8000)
    except (OSError, AttributeError):
        pass


BG, LINE, FG, SUB, DIM = "#10141a", "#2c333d", "#ffffff", "#b9c2cc", "#7f8a96"
WARN = "#ffb454"
FONT = "Malgun Gothic"
# 이름: (아이콘, 설명)
MENU = [("close", "닫기"), ("trash", "화면 지우기"), ("memo", "회의 메모 열기"), ("big", "글자 크게"), ("small", "글자 작게"),
        ("pause", "멈춤"), ("auto", "자동 제안"), ("reply", "지금 답변 제안")]
# 원문 · 대본의 글자체 - 맑은 고딕에 없는 한자 · 가나가 섞여 보이지 않게
FACE = {"ja": "Yu Gothic UI", "zh": "Microsoft YaHei UI", "tw": "Microsoft JhengHei UI", "yue": "Microsoft JhengHei UI"}


class Window:
    def __init__(self, args):
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("QUE.Beonyeok.Open")
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        self.q, self.rows, self.next_id = queue.Queue(), [], 0
        self.last_sg, self.since, self.light, self.wrong = 0.0, 0, False, ""
        self.log = None
        if args.log:
            self.logf = open(args.log, "w", newline="", encoding="utf-8-sig")
            self.log = csv.writer(self.logf)
            self.log.writerow(["종류", "받아쓰기까지", "번역 첫 글자까지", "번역 끝까지", "영어", "한글", "받아쓴 곳"])
            self.logf.flush()
        r = self.root = tk.Tk()
        r.title("번역쾌")
        r.iconbitmap(default=os.path.join(HERE, "icon.ico"))
        r.configure(bg=BG)
        self.k = k = r.winfo_fpixels("1i") / 96
        r.tk.call("tk", "scaling", k * 96 / 72)
        self.conf = {"w": 900, "h": 400, "font": 1.0, "auto": True, "langs": ["en"]}
        try:
            with open(SAVED, encoding="utf-8") as f:
                self.conf.update(json.load(f))
        except (OSError, ValueError):
            pass
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        w, h = min(sw, int(self.conf["w"] * k)), min(sh, int(self.conf["h"] * k))
        x, y = self.conf.get("x", (sw - w) // 2), self.conf.get("y", sh - h - int(70 * k))
        r.geometry("%dx%d+%d+%d" % (w, h, max(0, min(x, sw - w)), max(0, min(y, sh - h))))
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        r.attributes("-alpha", args.alpha)
        self.auto, self.paused = self.conf["auto"] and not args.no_auto, False
        self.langs = [c for c in LANGS if c in (args.lang or self.conf["langs"])] or ["en"]
        self._build(k)
        self._fonts()
        self._buttons()
        r.after(50, self._taskbar)
        r.after(40, self._poll)
        r.after(2000, self._top)
        c = settings.load()
        self.brain = Brain(lambda *a: self.q.put(a), settings.memo, c["url"], c["model"], c["key"])
        self.ears = Ears(c["gpu"], c["cpu"], lambda *a: self.q.put(("said",) + a), lambda s: self.q.put(("partial", s)), lambda s: self.q.put(("state", s)),
                         lambda on: self.q.put(("light", on)), self.brain.go.set)
        self.ears.langs, self.brain.lang = self.langs, self.langs[0]
        self.brain.start()
        self.ears.start()
        self.sound = Loopback(self.ears.feed, lambda s: s and self.q.put(("state", s)))
        self.sound.start()
        if args.seconds:
            r.after(int(args.seconds * 1000), self.close)

    def _build(self, k):
        r, px = self.root, lambda n: int(n * k)
        self.px = px
        body = tk.Frame(r, bg=BG)
        body.pack(fill="both", expand=True, padx=px(6), pady=px(6))
        head = tk.Frame(body, bg=BG)
        head.pack(fill="x", padx=px(8), pady=(px(2), px(2)))
        self.icon = tk.PhotoImage(file=os.path.join(HERE, "icon.png")).subsample(max(1, round(256 / (24 * k))))
        a = tk.Label(head, image=self.icon, bg=BG)
        b = tk.Label(head, text="번역쾌", bg=BG, fg=FG, font=(FONT, 11, "bold"))
        self.state = tk.Label(head, text="켜는 중", bg=BG, fg=DIM, font=(FONT, 9))
        a.pack(side="left")
        b.pack(side="left", padx=(px(6), px(10)))
        self.state.pack(side="left")
        do = {"close": self.close, "trash": self.clear, "memo": lambda: os.startfile(settings.MEMO), "big": lambda: self.zoom(.1), "small": lambda: self.zoom(-.1),
              "pause": self.pause, "auto": self.toggle, "reply": self.suggest}
        self.btn, self.tips, self.tip, self.pics = {}, dict(MENU), None, {}
        for name, _ in MENU:
            x = tk.Label(head, bg=BG, cursor="hand2", padx=px(6), pady=px(5))
            x.pack(side="right", padx=px(1))
            x.bind("<Button-1>", lambda e, n=name: (self._untip(), do[n]()))
            x.bind("<Enter>", lambda e, n=name: self._hover(n))
            x.bind("<Leave>", lambda e, w=x: (w.configure(bg=BG), self._untip()))
            self.btn[name] = x
        for x in (head, a, b, self.state):
            x.bind("<Button-1>", lambda e: setattr(self, "grab", (e.x_root - r.winfo_x(), e.y_root - r.winfo_y())))
            x.bind("<B1-Motion>", lambda e: r.geometry("+%d+%d" % (e.x_root - self.grab[0], e.y_root - self.grab[1])))
            x.bind("<ButtonRelease-1>", lambda e: self.save())
        tags = tk.Frame(body, bg=BG)
        tags.pack(fill="x", padx=px(8), pady=(0, px(4)))
        self.chip = {}
        for c, x in LANGS.items():                         # 상대가 쓰는 말 - 여러 개를 켤 수 있다
            w = self.chip[c] = tk.Label(tags, text=x[0], cursor="hand2", font=(FONT, 9), padx=px(8), pady=px(2))
            w.pack(side="left", padx=(0, px(5)))
            w.bind("<Button-1>", lambda e, c=c: self.speak(c))
        foot = tk.Frame(body, bg=BG)
        foot.pack(side="bottom", fill="x", padx=px(8), pady=(0, px(4)))
        self.entry = tk.Entry(foot, bg=LINE, fg=FG, insertbackground=FG, relief="flat")
        self.entry.pack(side="left", fill="x", expand=True, ipady=px(5))
        self.hint = "하고 싶은 말을 한글로 쓰고 Enter - 상대의 말로 바꿔 드립니다"
        self._ghost()
        self.entry.bind("<FocusIn>", self._unghost)
        self.entry.bind("<FocusOut>", self._ghost)
        self.entry.bind("<Return>", self._want)
        side = tk.Frame(body, bg=BG)
        side.pack(side="bottom", fill="x", padx=px(8), pady=(px(4), px(8)))
        tk.Frame(side, bg=LINE, height=1).pack(fill="x", pady=(0, px(6)))
        self.gist = tk.Label(side, text="답변 제안이 여기에 나옵니다", bg=BG, fg=SUB, anchor="w", justify="left")
        self.gist.pack(fill="x")
        self.script = tk.Label(side, text="", bg=BG, fg=FG, anchor="w", justify="left")
        self.script.pack(fill="x")
        self.sound_as = tk.Label(side, text="", bg=BG, fg=FG, anchor="w", justify="left")     # 발음(일본어는 로마자, 나머지는 한글) - 영어가 아닐 때만 보인다
        side.bind("<Configure>", lambda e: [x.configure(wraplength=e.width - 4) for x in (self.gist, self.script, self.sound_as)])
        t = self.text = tk.Text(body, bg=BG, relief="flat", wrap="word", highlightthickness=0, padx=px(8), pady=0,
                                state="disabled", cursor="arrow", height=1)
        t.pack(fill="both", expand=True)
        t.bind("<Configure>", lambda e: t.after_idle(t.see, "end"))      # 대답 칸이 커져 줄어들어도 마지막 자막이 보이게
        self.live = ""
        r.bind("<Control-MouseWheel>", lambda e: self.zoom(.1 if e.delta > 0 else -.1))
        self._edges(px(6))

    def _edges(self, n):
        """네 변과 네 모서리를 끌어 창 크기를 바꾼다."""
        c = n * 3
        for side, cur, at in (
                ("n", "sb_v_double_arrow", dict(x=0, y=0, relwidth=1, height=n)), ("s", "sb_v_double_arrow", dict(x=0, rely=1, y=-n, relwidth=1, height=n)),
                ("w", "sb_h_double_arrow", dict(x=0, y=0, relheight=1, width=n)), ("e", "sb_h_double_arrow", dict(relx=1, x=-n, y=0, relheight=1, width=n)),
                ("nw", "size_nw_se", dict(x=0, y=0, width=c, height=n)), ("ne", "size_ne_sw", dict(relx=1, x=-c, y=0, width=c, height=n)),
                ("sw", "size_ne_sw", dict(x=0, rely=1, y=-n, width=c, height=n)), ("se", "size_nw_se", dict(relx=1, x=-c, rely=1, y=-n, width=c, height=n))):
            f = tk.Frame(self.root, bg=BG, cursor=cur)
            f.place(**at)
            f.bind("<Button-1>", self._hold)
            f.bind("<B1-Motion>", lambda e, d=side: self._pull(e, d))
            f.bind("<ButtonRelease-1>", lambda e: self.save())

    def _hold(self, e):
        r = self.root
        self.held = (e.x_root, e.y_root, r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height())

    def _pull(self, e, d):
        mx, my, x, y, w, h = self.held
        dx, dy, least_w, least_h = e.x_root - mx, e.y_root - my, self.px(420), self.px(220)
        nw = max(least_w, w + (dx if "e" in d else -dx if "w" in d else 0))
        nh = max(least_h, h + (dy if "s" in d else -dy if "n" in d else 0))
        self.root.geometry("%dx%d+%d+%d" % (nw, nh, x + w - nw if "w" in d else x, y + h - nh if "n" in d else y))

    def zoom(self, d):
        self.conf["font"] = round(min(2.2, max(0.7, self.conf["font"] + d)), 1)
        self._fonts()
        self.save()

    def _fonts(self):
        z = lambda n: max(7, round(n * self.conf["font"]))      # noqa: E731
        t = self.text
        t.configure(font=(FONT, z(15), "bold"))
        for c in LANGS:
            t.tag_configure("in_" + c, foreground=DIM, font=(FACE.get(c, FONT), z(10)), spacing1=self.px(6))
        t.tag_configure("ko", foreground=FG, font=(FONT, z(15), "bold"))
        t.tag_configure("old", foreground=SUB, font=(FONT, z(12)))
        t.tag_configure("live", foreground=DIM, font=(FACE.get(self.langs[0], FONT), z(11)), spacing1=self.px(6))
        self.gist.configure(font=(FONT, z(10)))
        self._script_font()
        self.sound_as.configure(font=(FONT, z(14), "bold"))
        self.entry.configure(font=(FONT, z(11)))
        t.see("end")

    def _script_font(self, lang=None):
        """대본은 그 말의 글자체로."""
        self.script_in = lang or getattr(self, "script_in", self.langs[0])
        face, z = FACE.get(self.script_in), lambda n: max(7, round(n * self.conf["font"]))
        self.script.configure(font=(face, z(14)) if face else (FONT, z(15), "bold"))

    def save(self):
        r = self.root
        self.conf.update(x=r.winfo_x(), y=r.winfo_y(), w=round(r.winfo_width() / self.k), h=round(r.winfo_height() / self.k), auto=self.auto, langs=self.langs)
        try:
            with open(SAVED, "w", encoding="utf-8") as f:
                json.dump(self.conf, f, ensure_ascii=False)
        except OSError:
            pass

    def close(self):
        self.root.destroy()

    def _hover(self, name):
        w, r = self.btn[name], self.root
        w.configure(bg=LINE)
        self._untip()
        self.tip = tk.Label(r, text=self.tips[name], bg=LINE, fg=FG, font=(FONT, 9), padx=self.px(8), pady=self.px(3))
        self.tip.update_idletasks()
        x = w.winfo_rootx() - r.winfo_rootx() + w.winfo_width() // 2 - self.tip.winfo_reqwidth() // 2
        self.tip.place(x=min(x, r.winfo_width() - self.tip.winfo_reqwidth() - self.px(6)), y=w.winfo_rooty() - r.winfo_rooty() + w.winfo_height() + self.px(4))

    def _untip(self):
        if self.tip:
            self.tip.destroy()
            self.tip = None

    def _ghost(self, _=None):
        if not self.entry.get():
            self.entry.insert(0, self.hint)
            self.entry.configure(fg=DIM)

    def _unghost(self, _=None):
        if self.entry.get() == self.hint:
            self.entry.delete(0, "end")
            self.entry.configure(fg=FG)

    def _taskbar(self):
        """테두리 없는 창도 작업표시줄에 아이콘이 보이게."""
        u = ctypes.windll.user32
        h = u.GetParent(self.root.winfo_id())
        u.SetWindowLongW(h, -20, (u.GetWindowLongW(h, -20) & ~0x80) | 0x40000)
        self.root.withdraw()
        self.root.after(20, self.root.deiconify)

    def _top(self):
        self.root.attributes("-topmost", True)
        self.root.after(2000, self._top)

    def _buttons(self):
        """켜고 끄는 상태를 아이콘 밝기와 설명에 보인다."""
        self.tips["auto"] = "자동 제안 켜짐 - 누르면 끔" if self.auto else "자동 제안 꺼짐 - 누르면 켬"
        self.tips["pause"] = "이어 듣기" if self.paused else "멈춤"
        for c, w in self.chip.items():
            w.configure(bg=FG if c in self.langs else LINE, fg=BG if c in self.langs else SUB)
        for name, _ in MENU:
            shape = "play" if name == "pause" and self.paused else name
            color = FG if (name == "auto" and self.auto) or (name == "pause" and self.paused) or name == "reply" else DIM if name == "auto" else SUB
            self.pics[name] = icon(shape, self.px(20), color)
            self.btn[name].configure(image=self.pics[name])

    def toggle(self):
        self.auto = not self.auto
        self._buttons()
        self.save()

    def speak(self, c):
        """상대가 쓰는 말 켜고 끄기. 하나는 늘 켜져 있다."""
        on = set(self.langs) ^ {c}
        if c in on and c in ONE_OF:
            on -= set(ONE_OF) - {c}
        self.langs = self.ears.langs = [x for x in LANGS if x in on] or [c]
        if self.brain.lang not in self.langs:
            self.brain.lang = self.langs[0]
        self._fonts()
        self._buttons()
        self.save()

    def pause(self):
        self.paused = not self.paused
        self.ears.on = not self.paused
        self.ears.clear()
        self.live = ""
        self.state.configure(text="멈춤" if self.paused else "듣는 중")
        self._buttons()
        self._draw()

    def clear(self):
        self.rows, self.live = [], ""
        self.on_sg("", True)
        self._draw()

    def suggest(self, want=None):
        self.last_sg, self.since = time.perf_counter(), 0
        self.gist.configure(text="답변을 생각하는 중")
        self.brain.put("sg", {"want": want})

    def _want(self, _):
        s = self.entry.get().strip()
        if s and s != self.hint:
            self.entry.delete(0, "end")
            self.suggest(s)

    def _poll(self):
        dirty = False
        try:
            while True:
                m = self.q.get_nowait()
                dirty |= bool(getattr(self, "on_" + m[0])(*m[1:]))
        except queue.Empty:
            pass
        if dirty:
            self._draw()
        self.root.after(40, self._poll)

    def on_state(self, s):
        self.state.configure(text=s)

    def on_light(self, on):
        self.light = on

    def on_error(self, s, ids):
        self.wrong = s
        self.state.configure(text=s)
        if not ids:
            self.gist.configure(text=s)

    def on_ready(self):
        if self.wrong:                                    # 꺼져 있던 AI 가 켜졌다
            self.wrong = ""
            self.state.configure(text="듣는 중")

    def on_partial(self, s):
        same, self.live = s == self.live, s
        return not same

    def on_said(self, text, end, written, rest, lang):
        if not re.search(r"\w", text):
            return False
        self.next_id += 1
        row = {"id": self.next_id, "text": text, "ko": "", "end": end, "written": written, "lang": lang}
        self.rows = (self.rows + [row])[-30:]
        self.live = ""
        self.brain.heard = (self.brain.heard + [text])[-12:]
        self.brain.lang = lang                             # 대답은 상대가 마지막으로 쓴 말로
        self.brain.put("tr", row)
        self.since += much(text)
        ask = asks(text) or (rest and self.since >= 8)
        if self.auto and ask and time.perf_counter() - self.last_sg > 6:
            self.suggest()
        return True

    def on_ko(self, ids, s, done):
        for r in self.rows:
            if r["id"] == ids[-1]:
                r["ko"] = s
            elif r["id"] in ids:
                r["ko"] = "" if not done else None    # 여러 조각을 한꺼번에 옮겼으면 마지막 줄에 모아 보인다
        return True

    def on_timing(self, items, ko, first, done):
        i = items[-1]
        self.state.configure(text="듣는 중 - 말이 끝나고 %.1f초 뒤 한글%s" % (done - i["end"], " - 그래픽카드가 바빠 가벼운 받아쓰기" if self.light else ""))
        if self.log:
            self.log.writerow(["번역", *("%.2f" % (x - i["end"]) for x in (i["written"], first or done, done)), " ".join(x["text"] for x in items), ko, "CPU" if self.light else "GPU"])
            self.logf.flush()

    def on_sg(self, s, done, lang=None):
        ko, script, read = parse_sg(s)
        if lang and lang != self.script_in:
            self._script_font(lang)
        if self.script_in == "en":
            read = ""
        if ko or not s:
            self.gist.configure(text=ko, fg=SUB)
        self.script.configure(text=script)
        self.sound_as.configure(text=read)
        if read:
            self.sound_as.pack(fill="x")
        else:
            self.sound_as.pack_forget()

    def on_odd(self, numbers):
        self.gist.configure(text="확인하고 말하세요 - 메모에 없는 숫자(%s)가 들어 있습니다. " % ", ".join(numbers) + self.gist["text"], fg=WARN)

    def on_sg_timing(self, t0, first, done):
        if self.log:
            self.log.writerow(["제안", "", "%.2f" % ((first or done) - t0), "%.2f" % (done - t0), self.gist["text"], self.script["text"]])
            self.logf.flush()

    def _draw(self):
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", "end")
        rows = self.rows[-8:]
        for n, r in enumerate(rows):
            if n:
                t.insert("end", "\n")
            t.insert("end", r["text"], "in_" + r["lang"])
            if r["ko"]:
                t.insert("end", "\n" + r["ko"], "ko" if n >= len(rows) - 2 else "old")
        if self.live:
            t.insert("end", ("\n" if rows else "") + self.live, "live")
        t.configure(state="disabled")
        t.see("end")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--lang", choices=LANGS, nargs="+", help="상대가 쓰는 말 - 안 적으면 지난번에 고른 것")
    p.add_argument("--alpha", type=float, default=0.86)
    p.add_argument("--no-auto", action="store_true", help="답변 자동 제안 끄고 시작")
    p.add_argument("--log", help="시험용 - 시각과 글을 이 CSV 에 적는다")
    p.add_argument("--seconds", type=float, help="시험용 - 이만큼 뒤 스스로 끝낸다")
    a = p.parse_args()
    ctypes.windll.kernel32.CreateMutexW(None, False, "beonyeok-open")
    if ctypes.windll.kernel32.GetLastError() == 183:      # 이미 켜져 있다
        sys.exit(0)
    first_in_line()
    Window(a).root.mainloop()
    os._exit(0)


if __name__ == "__main__":
    main()
