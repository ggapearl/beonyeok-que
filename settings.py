"""설정.ini · 회의메모.txt 를 읽는다. 없으면 보기 파일(settings.example.ini · memo.example.txt)로 처음 한 번 만든다."""
import configparser
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
FILE, MEMO = os.path.join(HERE, "설정.ini"), os.path.join(HERE, "회의메모.txt")


def _first(path, example):
    if not os.path.exists(path):
        shutil.copyfile(os.path.join(HERE, example), path)


def load():
    """{"url", "model", "key", "gpu", "cpu"}"""
    _first(FILE, "settings.example.ini")
    _first(MEMO, "memo.example.txt")
    c = configparser.ConfigParser(interpolation=None)
    c.read(FILE, encoding="utf-8-sig")
    ai, ear = (c[x] if c.has_section(x) else {} for x in ("AI", "받아쓰기"))
    return {"url": (ai.get("주소") or "http://127.0.0.1:11434/v1").rstrip("/"), "model": ai.get("모델") or "qwen3.5:4b",
            "key": ai.get("키") or os.environ.get("BEONYEOK_KEY", ""),
            "gpu": ear.get("그래픽카드") or "large-v3-turbo", "cpu": ear.get("CPU") or "base"}


def memo():
    """회의 메모에서 # 로 시작하는 안내 줄과 빈 줄을 뺀 것."""
    try:
        with open(MEMO, encoding="utf-8-sig") as f:
            return "\n".join(x.rstrip() for x in f if x.strip() and not x.startswith("#")) or "(empty)"
    except OSError:
        return "(empty)"
