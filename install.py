"""설치 도우미 - install.bat 이 부른다. 있는 것은 건너뛰고 없는 것만 받는다. 여러 번 돌려도 된다."""
import json
import os
import shutil
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
VENV = os.path.join(HERE, ".venv")
PY = os.path.join(VENV, "Scripts", "python.exe")


def say(s):
    print("\n" + s, flush=True)


def pip(*a):
    if subprocess.call([PY, "-m", "pip", "install", "--disable-pip-version-check", *a]):
        say("내려받지 못했습니다. 인터넷 연결을 확인하고 install.bat 을 다시 눌러 주세요. 받은 데서부터 이어집니다.")
        sys.exit(1)


def nvidia():
    try:
        return subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ollama():
    """ollama.exe 의 자리. 막 설치해서 PATH 에 아직 없어도 찾는다."""
    here = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
    return shutil.which("ollama") or (here if os.path.exists(here) else None)


def models(url):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url + "/models", timeout=5) as r:
        return [m["id"] for m in json.load(r).get("data") or []]


def outside():
    """가상환경 밖 - 가상환경을 만들고 파이썬 부품을 깐다."""
    if not (3, 10) <= sys.version_info[:2] <= (3, 13) or sys.maxsize < 2 ** 32:
        say("64비트 파이썬 3.10 ~ 3.13 이 필요합니다. 지금은 %s 입니다." % sys.version.split()[0])
        sys.exit(1)
    free = shutil.disk_usage(HERE).free / 2 ** 30
    if free < 15:
        say("주의: 이 드라이브에 %.0fGB 남았습니다. 전부 받으려면 15GB 쯤 비워 두는 것이 좋습니다." % free)
    if not os.path.exists(PY):
        say("[1/4] 이 폴더 안에 전용 파이썬 자리를 만듭니다")
        subprocess.check_call([sys.executable, "-m", "venv", VENV])
    say("[2/4] 파이썬 부품을 받습니다 (약 100MB)")
    pip("-r", os.path.join(HERE, "requirements.txt"))
    if nvidia():
        say("엔비디아 그래픽카드가 있어 그 부품도 받습니다 (약 1.1GB)")
        pip("-r", os.path.join(HERE, "requirements-nvidia.txt"))
    else:
        say("엔비디아 그래픽카드가 없어 CPU 로 받아씁니다. 덜 정확하고 느립니다.")
    sys.exit(subprocess.call([PY, "-X", "utf8", os.path.abspath(__file__), "inside"]))


def inside():
    """가상환경 안 - Whisper 모델과 AI 모델."""
    import settings
    from ears import card_parts, fetch
    c = settings.load()
    names = [c["cpu"]] + ([c["gpu"]] if nvidia() and card_parts() else [])
    say("[3/4] 받아쓰기 모델(Whisper)을 받습니다: %s" % ", ".join(names))
    for n in names:
        try:
            fetch(n)
        except Exception as e:
            say("받아쓰기 모델 %s 을(를) 받지 못했습니다 (%s). install.bat 을 다시 눌러 주세요." % (n, str(e)[:120]))
            sys.exit(1)
    say("[4/4] 번역할 AI 를 확인합니다: %s" % c["model"])
    if ":11434" not in c["url"]:
        say("설정.ini 에 다른 AI 주소가 적혀 있어 Ollama 는 건너뜁니다.")
    else:
        exe = ollama()
        if not exe:
            say("Ollama 가 없습니다. https://ollama.com/download/windows 에서 받아 설치한 뒤 install.bat 을 다시 눌러 주세요.")
            sys.exit(2)
        try:
            have = models(c["url"])
        except OSError:
            say("Ollama 가 꺼져 있습니다. 시작 메뉴에서 Ollama 를 켠 뒤 install.bat 을 다시 눌러 주세요.")
            sys.exit(2)
        if c["model"] not in have and subprocess.call([exe, "pull", c["model"]]):
            say("AI 모델을 받지 못했습니다. install.bat 을 다시 눌러 주세요.")
            sys.exit(1)
    say("다 됐습니다. run.bat 을 누르면 번역쾌가 켜집니다.\n회의 전에 회의메모.txt 에 내 이름 · 회사 · 회의 목적을 적어 두면 대답 제안이 정확해집니다.")


if __name__ == "__main__":
    inside() if sys.argv[1:] == ["inside"] else outside()
