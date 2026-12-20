"""Check the existing NewToken balance and run the encrypted indicator package locally."""
import base64
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from threading import BoundedSemaphore
import time
from zipfile import BadZipFile, ZipFile

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from providers.ai import AnalysisError
from providers.quant import require_positive_balance


BASE = Path(__file__).resolve().parents[1] / "licensed"
AUD = b"stock-panel/indicators/v1"
WORKER = Path(__file__).with_name("indicator_worker.py")
_slots = BoundedSemaphore(3)


class Grant:
    def __init__(self, archive, expiry):
        self.archive = archive
        self.expiry = expiry

    def check(self):
        if time.monotonic() >= self.expiry:
            raise AnalysisError("指标授权已到期，请重新检查", 403)


def indicator_access(model, key):
    require_positive_balance(key)
    path = BASE / (sysconfig.get_platform() + "-cp311.bin")
    key_path = BASE / "indicator-key.json"
    if sys.implementation.cache_tag != "cpython-311" or not path.is_file():
        raise AnalysisError("缺少当前系统的指标包。当前发布版支持 Windows x64、Python 3.11", 503)
    if not shutil.which("node"):
        raise AnalysisError("本地指标计算需要安装 Node.js", 503)
    try:
        blob = path.read_bytes()
        config = json.loads(key_path.read_text(encoding="ascii"))
        aes = base64.b64decode(config["key"], validate=True)
        if len(aes) != 32:
            raise ValueError
        archive = AESGCM(aes).decrypt(blob[:12], blob[12:], AUD)
        return Grant(archive, time.monotonic() + 60)
    except (ValueError, KeyError, TypeError, OSError):
        raise AnalysisError("指标包损坏或版本不匹配，请重新下载工作台", 503) from None


def private_chart(bars, code, name, benchmark, funds, *, ticket, summary=False):
    with _slots:
        ticket.check()
        try:
            with ZipFile(io.BytesIO(ticket.archive)) as archive, tempfile.TemporaryDirectory() as folder:
                extension = Path(folder) / ("panel_core.pyd" if sys.platform == "win32" else "panel_core.so")
                extension.write_bytes(archive.read("core"))
                programs = {k: archive.read(k).decode("utf8") for k in archive.namelist() if k.endswith(".js")}
                data = dict(bars=bars, code=code, name=name, benchmark=benchmark, funds=funds,
                            summary=summary, programs=programs)
                result = subprocess.run([sys.executable, "-E", "-P", str(WORKER), str(extension)],
                                        input=json.dumps(data, allow_nan=False).encode(),
                                        capture_output=True, check=True, timeout=30)
                value = json.loads(result.stdout)
                ticket.check()
                return value
        except (OSError, ValueError, KeyError, BadZipFile, subprocess.SubprocessError):
            raise AnalysisError("本地指标计算失败，请检查 Python、Node.js 和指标包版本", 503) from None
