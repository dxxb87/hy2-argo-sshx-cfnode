#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
singbox-py — 纯 Python 版 sing-box 节点脚本（shell 版 sbox-v2.sh 的移植）

和仓库里其他版本的分工：
  - shell/sbox-v2.sh：bash 版，sing-box 核心，TUIC / Hysteria2 / Reality
    直连 + Argo 只带一条 VLESS+WS。功能最全，本文件与它同功能。
  - 本 Python 版：同样的 sing-box 核心与协议，单文件、零 pip 依赖
    （只用 Python 3.8+ 标准库），给只有 Python 入口的 PaaS / Bot 平台，
    也可在 VPS / 容器上直接跑。长驻脚本 `python3 app.py`，不是 WSGI。
  - xray-argo-py / xray-argo-js：Xray 核心，Argo 三协议共用一条隧道，
    没有 TUIC / HY2。

全部配置走环境变量，变量名与 shell 版同名同义：
  TUIC_PORT      TUIC 端口，空/0 = 不开
  HY2_PORT       Hysteria2 端口，默认 25618，空/0 = 不开
  REALITY_PORT   VLESS Reality 端口，空/0 = 不开
  SB_VERSION     sing-box 版本，默认 1.14.8（官方源钉版本，镜像兜底）
  UUID           不填自动生成并存 .npm/uuid.txt
  PUSH_HUB       cf-node-hub 地址，默认 https://jd.dsb.loc.cc
  PUSH_TOKEN     面板 token，填了才推送（启动 + 每小时 + 域名变化时）
  PUSH_SOURCE    本机在面板里的名字，空 = 自动取主机名
  KOMARI_SERVER  Komari 面板地址；再配 KOMARI_TOKEN 或 KOMARI_AD_KEY
                 其一才跑探针，都填 TOKEN 优先
  KOMARI_TOKEN / KOMARI_AD_KEY
  SSHX_ENABLE    1 = 开 sshx 网页终端，链接上报到面板 SSHX 区块
  ARGO_TEMP      1 = 临时隧道（随机 *.trycloudflare.com，每次重启变）
                 （布尔开关在代码配置段直接改数字：1=开、0=关；环境变量填了 1/0 时听环境变量的，没填才看代码，同 shell 版）
  ARGO_AUTH      固定隧道 token（和 ARGO_DOMAIN 都填 = 固定隧道，优先固定）
  ARGO_DOMAIN    固定隧道域名（后台指到 http://localhost:8001）
  ARGO_PORT      Argo 本地 WS 入站端口，默认 8001，只听 127.0.0.1
  CFIP           Argo 优选地址：默认 cookiebot.com，链接地址处用它，
                 sni/host 保持隧道域名；填其他优选可换，显式填空 = 不用优选
  QUIET_MODE     不填/空/填 1 = 安静模式（默认）：无例行日志、不写
                 .log/list.txt/sub.txt/sshx.txt，终端只有一行亮绿
                 [主循环] 状态（TTY 每分钟原地刷新，非 TTY 只打一次），
                 致命错误走 stderr；填 0 = 日志模式：完整日志 +
                 argo.log/list.txt/sub.txt/sshx.txt 落盘，排障用。
                 临时域名/sshx 链接抓取走累积缓冲，防输出分片漏抓；
                 sshx 只认带结束边界的完整链接，不抓半截上报。
  FORCE_DOWNLOAD 1 = 忽略 .npm 二进制缓存、强制重新下载（排障用）
  PORT           平台 HTTP 端口，默认 3000：/ 健康检查、/sub base64
                 订阅、/links 明文链接（PaaS 必需，shell 版没有）

注意 PaaS 限制：TUIC / HY2 是 UDP 入站，多数 Node/Python PaaS 不给
UDP 端口，在那种平台上这两条链接不通，实际只能用 Argo（+ 分配了 TCP
端口时的 Reality）；VPS / 容器上则全协议可用。

每天北京时间 05:00 + 本机偏移（机器名哈希 0~20 分钟）全量重启子进程
并重查 IP、重推。数据目录 .npm：uuid / Reality 密钥 / 证书 / 二进制
缓存 / Komari 自动发现身份都在里面，平台清文件系统等于换新机器
（推送会自动更新面板，但 Komari 会重复注册，尽量让 .npm 持久化）。
"""
import base64
import calendar
import ipaddress
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import uuid as uuid_lib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
FP = BASE_DIR / ".npm"
FP.mkdir(parents=True, exist_ok=True)

env = os.environ


def _env_or(name, default):
    # 变量未设置才用默认；显式设为空字符串 = 用户主动关掉/留空
    return env[name] if name in env else default


def _clean_name(s):
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", s or "")
    s = re.sub(r"^[-.]+|[-.]+$", "", s)
    return s[:64]



class Cfg:
    TUIC_PORT = _env_or("TUIC_PORT", "")
    HY2_PORT = _env_or("HY2_PORT", "25618")
    REALITY_PORT = _env_or("REALITY_PORT", "")
    SB_VERSION = env.get("SB_VERSION") or "1.14.8"
    UUID = env.get("UUID") or ""
    PUSH_HUB = env.get("PUSH_HUB") or "https://jd.dsb.loc.cc"
    PUSH_TOKEN = env.get("PUSH_TOKEN") or ""
    PUSH_SOURCE = env.get("PUSH_SOURCE") or ""  # 本机在面板里的名字（服务器名称），空 = 自动取主机名
    NAME = _clean_name(PUSH_SOURCE or socket.gethostname()) or "unknown"
    KOMARI_SERVER = env.get("KOMARI_SERVER") or ""
    KOMARI_TOKEN = env.get("KOMARI_TOKEN") or ""
    KOMARI_AD_KEY = env.get("KOMARI_AD_KEY") or ""
    SSHX_ENABLE = 0  # 1 = 开 sshx 网页终端，0 = 关
    ARGO_TEMP = 0    # 1 = 开临时隧道，0 = 关
    ARGO_AUTH = env.get("ARGO_AUTH") or ""
    ARGO_DOMAIN = env.get("ARGO_DOMAIN") or ""
    ARGO_PORT = _env_or("ARGO_PORT", "8001")
    CFIP = env.get("CFIP", "cookiebot.com")
    PORT = env.get("PORT") or "3000"
    QUIET_MODE = 1   # 1 = 安静模式，0 = 日志模式
    FORCE_DOWNLOAD = 0  # 1 = 强制重新下载（排障用），0 = 用缓存


cfg = Cfg

# 开关优先级：先看环境变量，填了 1/0 就听环境变量的；没填才看上面代码里的数字
for _k in ("SSHX_ENABLE", "ARGO_TEMP", "QUIET_MODE", "FORCE_DOWNLOAD"):
    if env.get(_k):
        setattr(Cfg, _k, 1 if env[_k] == "1" else 0)

# --- 智能开关：填了才跑，不填不跑（同 shell 版）---
PUSH_ON = bool(cfg.PUSH_TOKEN)
KOMARI_ON = False
KOMARI_MODE = ""
SSHX_ON = cfg.SSHX_ENABLE
ARGO_ON = False
ARGO_MODE = ""  # "fixed" / "temp"
ARGO_FAILED = False  # 启用了但 cloudflared 下载失败：状态行显示 AG✗


def _init_switches():
    global KOMARI_ON, KOMARI_MODE, ARGO_ON, ARGO_MODE
    if cfg.KOMARI_SERVER and cfg.KOMARI_TOKEN:
        KOMARI_ON, KOMARI_MODE = True, "token"
        if cfg.KOMARI_AD_KEY:
            warn("[Komari] TOKEN 和自动发现密钥都填了，优先用 TOKEN，自动发现不生效")
    elif cfg.KOMARI_SERVER and cfg.KOMARI_AD_KEY:
        KOMARI_ON, KOMARI_MODE = True, "auto"
    elif cfg.KOMARI_SERVER or cfg.KOMARI_TOKEN or cfg.KOMARI_AD_KEY:
        warn("[Komari] KOMARI_SERVER 必填，且要再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一，没配全，跳过 Komari")
    if cfg.ARGO_AUTH and cfg.ARGO_DOMAIN:
        ARGO_ON, ARGO_MODE = True, "fixed"
    elif cfg.ARGO_AUTH or cfg.ARGO_DOMAIN:
        warn("[Argo] ARGO_AUTH 和 ARGO_DOMAIN 要一起填，只填一个，固定隧道不生效")
        if cfg.ARGO_TEMP:
            ARGO_ON, ARGO_MODE = True, "temp"
    elif cfg.ARGO_TEMP:
        ARGO_ON, ARGO_MODE = True, "temp"


UUID = ""
PRIVATE_KEY = ""
PUBLIC_KEY = ""
CUR_IP = ""
ISP = "0.0"
ARGO_HOST = cfg.ARGO_DOMAIN if (cfg.ARGO_AUTH and cfg.ARGO_DOMAIN) else ""
LINKS = []
stopping = False
_state_lock = threading.RLock()  # 必须可重入：持锁时调用 build_links() 内部也要拿锁


def ts():
    return time.strftime("%H:%M:%S")


def log(*args):
    if cfg.QUIET_MODE:
        return
    print("\x1b[1;32m" + ts(), *args, "\x1b[0m", flush=True)


def warn(*args):
    if cfg.QUIET_MODE:
        return
    print("\x1b[1;33m" + ts(), "[!]", *args, "\x1b[0m", flush=True)


def err(*args):
    print("\x1b[1;31m", *args, "\x1b[0m", file=sys.stderr, flush=True)


def fatal(*args):
    err(*args)
    sys.exit(1)


def _chmod600(path):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# ---------------- 端口校验 ----------------
def port_enabled(name, val):
    """空/0 = 未启用返回 None；启用返回 int；非法直接致命退出（同 shell）。"""
    v = str(val).strip()
    if v == "" or v == "0":
        return None
    if not v.isdigit():
        fatal(f"[配置] {name}={val} 不是数字，无法启动")
    p = int(v)
    if p < 1 or p > 65535:
        fatal(f"[配置] {name}={val} 超出 1-65535，无法启动")
    return p


PORTS = {}  # name -> int 或 None，validate_ports() 填充


def validate_ports():
    seen = {}
    for name in ("TUIC_PORT", "HY2_PORT", "REALITY_PORT"):
        p = port_enabled(name, getattr(cfg, name))
        PORTS[name] = p
        if p is not None:
            if p in seen:
                fatal(f"[配置] 端口 {p} 被重复启用，无法启动")
            seen[p] = name
    PORTS["ARGO_PORT"] = None
    if ARGO_ON:
        p = port_enabled("ARGO_PORT", cfg.ARGO_PORT)
        if p is None:
            fatal("[配置] Argo 已启用但 ARGO_PORT 为空/0，无法启动")
        if p in seen:
            fatal(f"[配置] 端口 {p} 被重复启用，无法启动")
        PORTS["ARGO_PORT"] = p
    if not any(PORTS[n] for n in ("TUIC_PORT", "HY2_PORT", "REALITY_PORT")) and not ARGO_ON:
        fatal("[配置] 没有启用任何端口（TUIC/HY2/REALITY 全为空且 Argo 没开），无法启动")


def direct_ports_on():
    return any(PORTS.get(n) for n in ("TUIC_PORT", "HY2_PORT", "REALITY_PORT"))


def http_port():
    try:
        p = int(str(cfg.PORT).strip())
        return p if 1 <= p <= 65535 else 3000
    except Exception:
        return 3000


# ---------------- 下载 / HTTP 小工具 ----------------
def _open(url, timeout=120, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    # urllib 默认 ProxyHandler 会读环境变量里的 http(s)_proxy，和系统行为一致
    opener = urllib.request.build_opener()
    return opener.open(req, timeout=timeout)


def download(url, dest):
    headers = {"User-Agent": "singbox-py"}
    with _open(url, timeout=120, headers=headers) as res:
        if getattr(res, "status", 200) != 200:
            raise RuntimeError(f"HTTP {res.status} {url}")
        with open(dest, "wb") as out:
            shutil.copyfileobj(res, out, 1024 * 256)
    if not os.path.getsize(dest):
        raise RuntimeError(f"下载失败或文件为空: {url}")


def fetch_text(url, timeout=3):
    headers = {"User-Agent": "singbox-py"}
    with _open(url, timeout=timeout, headers=headers) as res:
        if getattr(res, "status", 200) != 200:
            raise RuntimeError("HTTP " + str(res.status))
        return res.read().decode("utf-8", errors="replace")


def post_json(url, token, obj):
    body = json.dumps(obj).encode("utf-8")
    headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "User-Agent": "singbox-py",
    }
    with _open(url, timeout=20, data=body, headers=headers) as res:
        data = res.read().decode("utf-8", errors="replace")
        status = getattr(res, "status", 200)
        if not (200 <= status < 300):
            raise RuntimeError(f"HTTP {status}: {data[:120]}")
        return data


# ---------------- 架构 ----------------
def _arch_map():
    m = platform.machine().lower()
    # sb = sing-box release 命名；mirror = ssss.nyc.mn 镜像子域（只有这三个有）
    table = {
        "x86_64":  ("amd64", "amd64", "amd64", "amd64", "x86_64-unknown-linux-musl"),
        "amd64":   ("amd64", "amd64", "amd64", "amd64", "x86_64-unknown-linux-musl"),
        "aarch64": ("arm64", "arm64", "arm64", "arm64", "aarch64-unknown-linux-musl"),
        "arm64":   ("arm64", "arm64", "arm64", "arm64", "aarch64-unknown-linux-musl"),
        "armv7l":  ("armv7", None, "arm", "arm", "armv7-unknown-linux-musleabihf"),
        "armv7":   ("armv7", None, "arm", "arm", "armv7-unknown-linux-musleabihf"),
        "armv6l":  ("armv6", None, "arm", "arm", "arm-unknown-linux-musleabihf"),
        "armv5l":  ("armv5", None, "arm", "arm", None),
        "armv5tel": ("armv5", None, "arm", "arm", None),
        "s390x":   ("s390x", "s390x", None, None, None),
        "i386":    ("386", None, "386", "386", None),
        "i686":    ("386", None, "386", "386", None),
        "loongarch64": ("loong64", None, None, "loong64", None),
        "riscv64": ("riscv64", None, None, None, None),
    }
    sb, mirror, cf, komari, sshx = table.get(m, (None, None, None, None, None))
    return {"sb": sb, "mirror": mirror, "cf": cf, "komari": komari, "sshx": sshx}


ARCH = _arch_map()


def _rand_name():
    # 6 位随机名（同 shell 版 random_name 形态），保证不存在
    while True:
        n = FP / secrets.token_hex(3)
        if not n.exists():
            return n


def _reuse_cache(name):
    """缓存命中则随机改名复用，返回新路径；未命中返回 None。"""
    saved = FP / f".{name}.path"
    try:
        old = saved.read_text(encoding="utf-8").strip()
    except OSError:
        old = ""
    if not cfg.FORCE_DOWNLOAD and old and os.path.isfile(old) and os.path.getsize(old) > 0 \
            and os.access(old, os.X_OK):
        nw = _rand_name()
        os.rename(old, nw)
        os.chmod(nw, 0o755)
        saved.write_text(str(nw), encoding="utf-8")
        return str(nw)
    return None


def acquire_plain(name, url):
    """下载单个裸二进制（或复用缓存并随机改名），同 shell acquire_plain。"""
    hit = _reuse_cache(name)
    if hit:
        log(f"[缓存] {name} 跳过下载，复用上次文件并改名")
        return hit
    dest = _rand_name()
    download(url, dest)
    os.chmod(dest, 0o755)
    (FP / f".{name}.path").write_text(str(dest), encoding="utf-8")
    log(f"下载 {name} 完成")
    return str(dest)


def acquire_sshx(url):
    """sshx 是 tar.gz：解出里面的 sshx 二进制，缓存+随机改名同 shell。"""
    hit = _reuse_cache("sshx")
    if hit:
        log("[缓存] sshx 跳过下载，复用上次文件并改名")
        return hit
    tmp_tar = FP / ".sshx-download.tar.gz"
    try:
        download(url, tmp_tar)
        data = None
        with tarfile.open(tmp_tar, "r:gz") as tf:
            for member in tf.getmembers():
                if Path(member.name).name == "sshx" and member.isfile():
                    fobj = tf.extractfile(member)
                    if fobj is not None:
                        data = fobj.read()
                    break
        if not data:
            raise RuntimeError("sshx 压缩包里没有 sshx 二进制")
    finally:
        try:
            tmp_tar.unlink()
        except OSError:
            pass
    dest = _rand_name()
    Path(dest).write_bytes(data)
    os.chmod(dest, 0o755)
    (FP / ".sshx.path").write_text(str(dest), encoding="utf-8")
    log("下载 sshx 完成")
    return str(dest)


def _sb_version_ok(path):
    try:
        r = subprocess.run([str(path), "version"], capture_output=True, timeout=15)
        return r.returncode == 0
    except Exception:
        return False


def acquire_singbox():
    """官方 GitHub 为主、第三方镜像兜底，缓存来源标记语义同 shell 版：
    标记与想要的官方版本一致才复用缓存；官方下不到先复用任何旧缓存，
    旧缓存也没有才现下镜像版。"""
    saved = FP / ".sing-box.path"
    marker = FP / ".sing-box.src"
    want = f"official-{cfg.SB_VERSION}"
    try:
        old = saved.read_text(encoding="utf-8").strip()
    except OSError:
        old = ""
    try:
        have_src = marker.read_text(encoding="utf-8").strip()
    except OSError:
        have_src = ""
    cache_ok = bool(old and os.path.isfile(old) and os.path.getsize(old) > 0
                    and os.access(old, os.X_OK))

    if not cfg.FORCE_DOWNLOAD and cache_ok and have_src == want:
        nw = _rand_name()
        os.rename(old, nw)
        os.chmod(nw, 0o755)
        saved.write_text(str(nw), encoding="utf-8")
        log(f"[缓存] sing-box 跳过下载，复用官方版 {cfg.SB_VERSION} 并改名")
        return str(nw)

    # --- 主源：官方 GitHub Release tar.gz，解压取里面的 sing-box ---
    ourl = (f"https://github.com/SagerNet/sing-box/releases/download/"
            f"v{cfg.SB_VERSION}/sing-box-{cfg.SB_VERSION}-linux-{ARCH['sb']}.tar.gz")
    tmp_tar = FP / ".sb-download.tar.gz"
    try:
        download(ourl, tmp_tar)
        data = None
        with tarfile.open(tmp_tar, "r:gz") as tf:
            for member in tf.getmembers():
                if Path(member.name).name == "sing-box" and member.isfile():
                    fobj = tf.extractfile(member)
                    if fobj is not None:
                        data = fobj.read()
                    break
        if data:
            dest = _rand_name()
            Path(dest).write_bytes(data)
            os.chmod(dest, 0o755)
            if _sb_version_ok(dest):
                if cache_ok and old != str(dest):
                    try:
                        os.unlink(old)
                    except OSError:
                        pass
                saved.write_text(str(dest), encoding="utf-8")
                marker.write_text(want, encoding="utf-8")
                log(f"下载 sing-box 完成（官方 v{cfg.SB_VERSION}）")
                return str(dest)
            try:
                os.unlink(dest)
            except OSError:
                pass
    except Exception as e:
        warn(f"[sing-box] 官方源下载失败（{e}），退回镜像源")
    finally:
        try:
            tmp_tar.unlink()
        except OSError:
            pass

    # --- 兜底 1：有任何旧缓存就先复用（不管之前是官方还是镜像）---
    if cache_ok:
        nw = _rand_name()
        os.rename(old, nw)
        os.chmod(nw, 0o755)
        saved.write_text(str(nw), encoding="utf-8")
        log(f"[缓存] sing-box 复用旧缓存并改名（来源: {have_src or '未知'}）")
        return str(nw)

    # --- 兜底 2：现下镜像版裸二进制（只有 amd64/arm64/s390x 有）---
    if not ARCH["mirror"]:
        raise RuntimeError("官方源下载失败，且此架构没有镜像源")
    dest = _rand_name()
    download(f"https://{ARCH['mirror']}.ssss.nyc.mn/sb", dest)
    os.chmod(dest, 0o755)
    if not _sb_version_ok(dest):
        try:
            os.unlink(dest)
        except OSError:
            pass
        raise RuntimeError("镜像源 sing-box 版本校验失败")
    saved.write_text(str(dest), encoding="utf-8")
    marker.write_text("mirror", encoding="utf-8")
    log("下载 sing-box 完成（镜像源）")
    return str(dest)


# ---------------- 身份：UUID / Reality 密钥 / 证书（只生成一次）----------------
def load_uuid():
    global UUID
    if cfg.UUID:
        UUID = cfg.UUID
        return
    f = FP / "uuid.txt"
    try:
        UUID = f.read_text(encoding="utf-8").strip()
    except OSError:
        UUID = ""
    if UUID:
        warn(f"[UUID] 复用固定 UUID: {UUID}")
    else:
        UUID = str(uuid_lib.uuid4())
        f.write_text(UUID, encoding="utf-8")
        _chmod600(f)
        log(f"[UUID] 首次生成并永久保存: {UUID}")


def load_reality_key(sb_bin):
    global PRIVATE_KEY, PUBLIC_KEY
    f = FP / "key.txt"
    if f.is_file():
        warn("[密钥] 检测到已有 Reality 密钥，复用...")
        text = f.read_text(encoding="utf-8", errors="replace")
    else:
        log("[密钥] 首次生成 Reality 密钥对...")
        r = subprocess.run([sb_bin, "generate", "reality-keypair"],
                           capture_output=True, text=True)
        text = r.stdout
        if r.returncode != 0 or "PrivateKey:" not in text:
            fatal(f"[密钥] Reality 密钥生成失败: {r.stdout} {r.stderr}")
        f.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        _chmod600(f)
        log("[密钥] 密钥已保存，重启后保持不变")
    m_priv = re.search(r"PrivateKey:\s*(\S+)", text)
    m_pub = re.search(r"PublicKey:\s*(\S+)", text)
    PRIVATE_KEY = m_priv.group(1) if m_priv else ""
    PUBLIC_KEY = m_pub.group(1) if m_pub else ""
    if not PRIVATE_KEY or not PUBLIC_KEY:
        fatal("[密钥] Reality 密钥读取失败（key.txt 损坏？），无法启动")


def ensure_cert(sb_bin):
    """自签证书只生成一次：用 sing-box generate tls-keypair 现生成，
    不依赖 openssl，绝不用写死的共享私钥。"""
    cert = FP / "cert.pem"
    key = FP / "private.key"
    if cert.is_file() and cert.stat().st_size > 0 and key.is_file() and key.stat().st_size > 0:
        warn("[证书] 检测到已有证书，复用...")
        _chmod600(key)
        return
    log("[证书] 首次生成自签证书...")
    r = subprocess.run([sb_bin, "generate", "tls-keypair", "bing.com", "-m", "120"],
                       capture_output=True, text=True)
    out = r.stdout
    m_key = re.search(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
                      out, re.S)
    m_cert = re.search(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", out, re.S)
    if r.returncode != 0 or not m_key or not m_cert:
        fatal(f"[证书] 证书生成失败（sing-box tls-keypair 不可用）: {out} {r.stderr}")
    key.write_text(m_key.group(0) + "\n", encoding="utf-8")
    cert.write_text(m_cert.group(0) + "\n", encoding="utf-8")
    _chmod600(key)
    log("[证书] 证书已保存，重启后保持不变")


# ---------------- 公网 IP / ISP ----------------
def _valid_ip(text, version):
    try:
        return ipaddress.ip_address(text).version == version
    except ValueError:
        return False


def get_public_ip():
    """IPv4 优先，拿不到退 IPv6（纯 AAAA 探测站，没 v6 必然拿不到）。"""
    for u in ("https://ipv4.ip.sb", "https://api.ipify.org", "https://ipv4.icanhazip.com"):
        try:
            ip = re.sub(r"\s+", "", fetch_text(u, 3))
            if ip and _valid_ip(ip, 4):
                return ip
        except Exception:
            pass
    for u in ("https://api6.ipify.org", "https://ipv6.ip.sb", "https://v6.ident.me"):
        try:
            ip = re.sub(r"\s+", "", fetch_text(u, 3))
            if ip and _valid_ip(ip, 6):
                return ip
        except Exception:
            pass
    return ""


def fetch_isp():
    try:
        j = json.loads(fetch_text("https://speed.cloudflare.com/meta", 3))
        isp = f"{j.get('country', '')}-{j.get('colo') or j.get('asn', '')}"
        return isp if isp not in ("", "-", "0.0-") else "0.0"
    except Exception:
        return "0.0"


# ---------------- sing-box 配置（与 shell 版 gen_config 一致）----------------
def argo_path():
    return "/argo-" + UUID[:8]


def build_config():
    inbounds = []
    if PORTS.get("TUIC_PORT"):
        inbounds.append({
            "type": "tuic",
            "listen": "::",
            "listen_port": PORTS["TUIC_PORT"],
            "users": [{"uuid": UUID, "password": UUID}],
            "congestion_control": "bbr",
            "tls": {"enabled": True, "alpn": ["h3"],
                    "certificate_path": str(FP / "cert.pem"),
                    "key_path": str(FP / "private.key")},
        })
    if PORTS.get("HY2_PORT"):
        inbounds.append({
            "type": "hysteria2",
            "listen": "::",
            "listen_port": PORTS["HY2_PORT"],
            "users": [{"password": UUID}],
            "masquerade": "https://bing.com",
            "tls": {"enabled": True, "alpn": ["h3"],
                    "certificate_path": str(FP / "cert.pem"),
                    "key_path": str(FP / "private.key")},
        })
    if PORTS.get("REALITY_PORT"):
        inbounds.append({
            "type": "vless",
            "listen": "::",
            "listen_port": PORTS["REALITY_PORT"],
            "users": [{"uuid": UUID, "flow": "xtls-rprx-vision"}],
            "tls": {
                "enabled": True,
                "server_name": "www.nazhumi.com",
                "reality": {
                    "enabled": True,
                    "handshake": {"server": "www.nazhumi.com", "server_port": 443},
                    "private_key": PRIVATE_KEY,
                    "short_id": [""],
                },
            },
        })
    if ARGO_ON:
        # Argo 的 VLESS+WS 入站：只听本机，TLS 在 CF 边缘终结，本地不配证书
        inbounds.append({
            "type": "vless",
            "listen": "127.0.0.1",
            "listen_port": PORTS["ARGO_PORT"],
            "users": [{"uuid": UUID}],
            "transport": {"type": "ws", "path": argo_path(), "max_early_data": 2560,
                          "early_data_header_name": "Sec-WebSocket-Protocol"},
        })
    return {"log": {"disabled": True}, "inbounds": inbounds,
            "outbounds": [{"type": "direct"}]}


def write_config():
    p = FP / "config.json"
    p.write_text(json.dumps(build_config(), indent=2), encoding="utf-8")
    _chmod600(p)
    return p


# ---------------- 链接（与 shell 版 gen_links 逐字一致）----------------
def build_links():
    with _state_lock:
        cur_ip, isp, argo_host = CUR_IP, ISP, ARGO_HOST
    links = []
    host = f"[{cur_ip}]" if ":" in cur_ip else cur_ip
    if PORTS.get("TUIC_PORT") and cur_ip:
        links.append(f"tuic://{UUID}:{UUID}@{host}:{PORTS['TUIC_PORT']}"
                     f"?sni=www.bing.com&alpn=h3&congestion_control=bbr&allowInsecure=1#TUIC-{isp}")
    if PORTS.get("HY2_PORT") and cur_ip:
        links.append(f"hysteria2://{UUID}@{host}:{PORTS['HY2_PORT']}/"
                     f"?sni=www.bing.com&insecure=1#Hysteria2-{isp}")
    if PORTS.get("REALITY_PORT") and cur_ip:
        links.append(f"vless://{UUID}@{host}:{PORTS['REALITY_PORT']}?encryption=none"
                     f"&flow=xtls-rprx-vision&security=reality&sni=www.nazhumi.com"
                     f"&fp=firefox&pbk={PUBLIC_KEY}&type=tcp#Reality-{isp}")
    if ARGO_ON and argo_host:
        # 注意路径不能带 ?ed=2560（那是 Xray 的玩法）：sing-box 服务端按全路径
        # 精确匹配，带查询串会 bad path 404；早数据走 Sec-WebSocket-Protocol 头
        enc_path = argo_path().replace("/", "%2F")
        links.append(f"vless://{UUID}@{cfg.CFIP or argo_host}:443?encryption=none&security=tls"
                     f"&sni={argo_host}&fp=firefox&type=ws&host={argo_host}"
                     f"&path={enc_path}#Argo-{isp}")
    return links


def refresh_links():
    """重拼链接进内存；日志模式同时落盘 list.txt/sub.txt（安静模式不生成）。"""
    global LINKS
    with _state_lock:
        LINKS = build_links()
        links = list(LINKS)
    if not cfg.QUIET_MODE and links:
        text = "".join(l + "\n" for l in links)
        (FP / "list.txt").write_text(text, encoding="utf-8")
        _chmod600(FP / "list.txt")
        (FP / "sub.txt").write_text(
            base64.b64encode(text.encode("utf-8")).decode("ascii"), encoding="utf-8")
        _chmod600(FP / "sub.txt")
    return links


# ---------------- 推送到 cf-node-hub ----------------
def push_links(why=""):
    if not PUSH_ON:
        return
    with _state_lock:
        links = list(LINKS)
    last = ""
    for i in range(1, 4):
        try:
            resp = post_json(cfg.PUSH_HUB + "/push", cfg.PUSH_TOKEN,
                             {"source": cfg.NAME, "links": links})
            if '"ok":true' in resp.replace(" ", ""):
                log(f"[推送] 已推送 [{cfg.NAME}] 节点到 cf-node-hub")
                return
            last = resp
        except Exception as e:
            last = str(e)
        warn(f"[推送] 第 {i} 次失败: {last or '无响应'}")
        if i < 3:
            time.sleep(3)
    warn("[推送] 推送失败（已重试 3 次），不影响代理运行，下个周期再试")


def post_sshx(url):
    if not PUSH_ON or not url:
        return
    last = ""
    for i in range(1, 4):
        try:
            resp = post_json(cfg.PUSH_HUB + "/sshx", cfg.PUSH_TOKEN,
                             {"source": cfg.NAME, "url": url})
            if '"ok":true' in resp.replace(" ", ""):
                log(f"[sshx] 链接已上报面板: {url}")
                return
            last = resp
        except Exception as e:
            last = str(e)
        warn(f"[sshx] 第 {i} 次上报失败: {last or '无响应'}")
        if i < 3:
            time.sleep(3)
    if cfg.QUIET_MODE:
        warn("[sshx] 链接上报失败（安静模式不存本地文件，下个周期重试）")
    else:
        warn("[sshx] 链接上报失败（不影响使用，本地 sshx.txt 里有）")


# ---------------- 子进程托管 ----------------
class ChildRec:
    def __init__(self, name, start_fn):
        self.name = name
        self.start_fn = start_fn
        self.proc = None
        self.last_start = 0.0
        self.fails = 0
        self.intentional_kill = False


children = {}
_children_lock = threading.Lock()


def supervise(name, start_fn):
    rec = ChildRec(name, start_fn)
    with _children_lock:
        children[name] = rec
    start_fn()
    return rec


def register_down(name):
    """启用了但二进制没下到的进程：占位登记，状态行显示简称✗，不假装正常。"""
    rec = ChildRec(name, lambda: None)
    with _children_lock:
        children[name] = rec
    return rec


def spawn_child(name, bin_path, args, cwd=None, on_data=None, log_path=None, echo=False):
    with _children_lock:
        rec = children.get(name)
    try:
        proc = subprocess.Popen(
            [bin_path] + list(args),
            cwd=cwd or str(FP),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    except Exception as e:
        warn(f"[{name}] 启动出错: {e}")
        if rec is not None and not stopping:
            _schedule_restart(rec, alive=0)
        return None
    if rec is not None:
        rec.proc = proc
        rec.last_start = time.time()
        rec.intentional_kill = False
    log(f"[{name}] 已启动 PID={proc.pid}")

    log_file = None
    if log_path is not None and not cfg.QUIET_MODE:
        try:
            log_file = open(log_path, "ab")
        except OSError:
            log_file = None

    def _reader():
        # 持续排空子进程输出，防管道写满把子进程/主进程卡死；read1 按块读，
        # 分片到达的域名/链接靠 on_data 里的累积缓冲拼回完整
        try:
            stream = proc.stdout
            read_chunk = getattr(stream, "read1", None) or (lambda n: stream.read(n))
            while True:
                raw = read_chunk(4096)
                if not raw:
                    break
                if log_file is not None:
                    try:
                        log_file.write(raw)
                        log_file.flush()
                    except Exception:
                        pass
                if echo and not cfg.QUIET_MODE:
                    try:
                        sys.stdout.write(f"[{name}] " + raw.decode("utf-8", errors="replace"))
                        sys.stdout.flush()
                    except Exception:
                        pass
                if on_data is not None:
                    try:
                        on_data(raw)
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            if log_file is not None:
                try:
                    log_file.close()
                except Exception:
                    pass

    threading.Thread(target=_reader, daemon=True).start()

    def _watcher():
        code = proc.wait()
        if rec is not None and rec.proc is proc:
            rec.proc = None
        if stopping:
            return
        if rec is not None and rec.intentional_kill:
            rec.intentional_kill = False
            return
        alive = time.time() - (rec.last_start if rec else time.time())
        _schedule_restart(rec, alive=alive, code=code)

    threading.Thread(target=_watcher, daemon=True).start()
    return proc


def _schedule_restart(rec, alive, code=None):
    if rec is None or stopping:
        return
    # 秒退退避：3s 起翻倍、最多 60s（活过 10 秒算正常，计数清零）
    if alive < 10:
        rec.fails = (rec.fails or 0) + 1
    else:
        rec.fails = 0
    delay = min(3000 * (2 ** rec.fails), 60000) / 1000.0
    warn(f"[保活] {rec.name} 不在了（code={code}），{int(round(delay))} 秒后拉起")

    def _restart():
        if not stopping:
            rec.start_fn()

    t = threading.Timer(delay, _restart)
    t.daemon = True
    t.start()


def kill_child(name):
    with _children_lock:
        rec = children.get(name)
    if rec is not None and rec.proc is not None:
        rec.intentional_kill = True
        proc = rec.proc
        rec.proc = None
        try:
            proc.terminate()
        except Exception:
            pass

        def _force():
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        threading.Thread(target=_force, daemon=True).start()


# ---------------- 各子进程 ----------------
BIN = {}


def start_singbox():
    spawn_child("singbox", BIN["singbox"], ["run", "-c", str(FP / "config.json")],
                log_path=FP / "singbox.log")


def start_cloudflared():
    if ARGO_MODE == "fixed":
        spawn_child("cloudflared", BIN["cloudflared"],
                    ["tunnel", "--edge-ip-version", "auto", "--no-autoupdate",
                     "run", "--token", cfg.ARGO_AUTH],
                    log_path=FP / "cloudflared.log")
        log(f"[Argo] 固定隧道已启动，域名: {cfg.ARGO_DOMAIN}")
        return
    buf = [""]  # 累积缓冲：域名可能被切在两段输出之间，单段匹配会漏抓

    def _on_data(d):
        global ARGO_HOST
        buf[0] = (buf[0] + d.decode("utf-8", errors="replace"))[-8192:]
        # 真临时域名是多单词连字符形式；排除 api.trycloudflare.com（建隧道 API 地址）
        m = re.search(r"https://((?!api\.)[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com)", buf[0])
        if m:
            host = m.group(1)
            with _state_lock:
                changed = host != ARGO_HOST
                if changed:
                    ARGO_HOST = host
            if changed:
                log(f"[Argo] 临时隧道域名: {host}")
                refresh_links()
                threading.Thread(target=push_links, args=("临时域名就绪",),
                                 daemon=True).start()

    spawn_child("cloudflared", BIN["cloudflared"],
                ["tunnel", "--edge-ip-version", "auto", "--no-autoupdate",
                 "--protocol", "http2", "--url", f"http://localhost:{PORTS['ARGO_PORT']}"],
                on_data=_on_data, log_path=FP / "argo.log", echo=True)


def start_komari():
    args = ["-e", cfg.KOMARI_SERVER, "--disable-auto-update"]
    if KOMARI_MODE == "auto":
        # 自动发现：不用 -t，Agent 首次启动拿密钥向面板注册，身份存
        # auto-discovery.json，之后靠它认自己（别删，删了会重复注册）
        args += ["--auto-discovery", cfg.KOMARI_AD_KEY]
    else:
        args += ["-t", cfg.KOMARI_TOKEN]
    # cwd=.npm：自动发现身份文件落 .npm 不丢
    spawn_child("komari", BIN["komari"], args, cwd=str(FP),
                log_path=FP / "komari.log")


def start_sshx():
    shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
    if not os.path.exists(shell) and os.environ.get("SHELL"):
        shell = os.environ["SHELL"]
    buf = [""]
    posted = [""]

    def _on_data(d):
        buf[0] = (buf[0] + d.decode("utf-8", errors="replace"))[-8192:]
        # 必须等链接后面的边界字符到达才认，避免分片末尾先抓到半截链接上报
        m = re.search(r"https://sshx\.io/s/[A-Za-z0-9]+#[A-Za-z0-9]+(?=[^A-Za-z0-9])", buf[0])
        if m:
            url = m.group(0)
            if url != posted[0]:
                posted[0] = url
                if not cfg.QUIET_MODE:
                    (FP / "sshx.txt").write_text(url + "\n", encoding="utf-8")
                    _chmod600(FP / "sshx.txt")
                log(f"[sshx] 已启动，链接: {url}")
                threading.Thread(target=post_sshx, args=(url,), daemon=True).start()

    spawn_child("sshx", BIN["sshx"], ["-q", "--shell", shell],
                on_data=_on_data, log_path=FP / "sshx.log")


# ---------------- HTTP 小服务（PaaS 健康检查 + 本地订阅）----------------
def start_http():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            with _state_lock:
                links = list(LINKS)
            if self.path == "/sub":
                body = base64.b64encode("\n".join(links).encode("utf-8"))
                ctype = "text/plain; charset=utf-8"
            elif self.path == "/links":
                body = "\n".join(links).encode("utf-8")
                ctype = "text/plain; charset=utf-8"
            else:
                body = b"ok"
                ctype = "text/plain"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    try:
        srv = ThreadingHTTPServer(("0.0.0.0", http_port()), Handler)
    except Exception as e:
        warn("[http] 监听失败:", e)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"[http] 健康检查/订阅服务监听 :{http_port()}（/sub /links）")
    return srv


# ---------------- 每天北京时间 05:00 + 偏移全量重启 ----------------
def daily_offset():
    h = 0
    for c in cfg.NAME:
        h = ((h * 31 + ord(c)) & 0xFFFFFFFF)
    return h % 21


def _next_daily_wait_seconds():
    now = time.time()
    bj_now = time.gmtime(now + 8 * 3600)  # 北京时间 = UTC+8
    target_bj_as_utc = calendar.timegm(
        (bj_now.tm_year, bj_now.tm_mon, bj_now.tm_mday, 5, daily_offset(), 0, 0, 0, 0))
    wait = (target_bj_as_utc - 8 * 3600) - now
    if wait <= 0:
        wait += 24 * 3600
    return wait


def schedule_daily_restart():
    offset = daily_offset()
    log(f"[主循环] 每天北京时间 05:{offset:02d} 全量重启（本机偏移 {offset} 分钟）")

    def _fire():
        global ARGO_HOST, CUR_IP, ISP
        if stopping:
            return
        log("[定时重启] 到点，全量重启 sing-box / Komari / sshx / cloudflared")
        with _children_lock:
            names = list(children.keys())
        for n in names:
            kill_child(n)
        if ARGO_MODE == "temp":
            with _state_lock:
                ARGO_HOST = ""
        new_ip = get_public_ip()
        with _state_lock:
            if new_ip:
                CUR_IP = new_ip
            # 取不到沿用旧 IP（同 shell），不生成死链接
        new_isp = fetch_isp()
        with _state_lock:
            ISP = new_isp
        time.sleep(1)
        with _children_lock:
            recs = list(children.values())
        for rec in recs:
            rec.start_fn()

        def _repush():
            refresh_links()
            push_links("每日重启")

        t = threading.Timer(5, _repush)
        t.daemon = True
        t.start()
        schedule_daily_restart()

    t = threading.Timer(_next_daily_wait_seconds(), _fire)
    t.daemon = True
    t.start()


def _hourly_loop():
    while not stopping:
        time.sleep(3600)
        if stopping:
            return
        global CUR_IP, ISP
        ip = get_public_ip()
        if ip:
            with _state_lock:
                changed = ip != CUR_IP
            if changed:
                log(f"[IP] 公网 IP 已变化 -> {ip}，重新生成链接")
                new_isp = fetch_isp()
                with _state_lock:
                    CUR_IP = ip
                    ISP = new_isp
                refresh_links()
        else:
            warn("[IP] 本小时取 IP 失败，沿用旧链接推送（保活心跳）")
        push_links("每小时")


SHORT_NAME = {"singbox": "SB", "cloudflared": "AG", "komari": "KO", "sshx": "SH"}


def status_line():
    with _children_lock:
        items = list(children.items())
    downs = [SHORT_NAME.get(name, name) + "✗" for name, rec in items if rec.proc is None]
    offset = daily_offset()
    if downs:
        body = f"[主循环] {' '.join(downs)}（异常自动拉起中）"
    else:
        body = (f"[主循环] {len(items)}个正常运行中 · 每小时推送一次 · "
                f"每天北京时间 05:{offset:02d} 全量重启（本机偏移 {offset} 分钟）")
    return f"\x1b[1;32m{body}\x1b[0m"


# ---------------- 主流程 ----------------
def main():
    global CUR_IP, ISP, ARGO_ON, ARGO_FAILED
    _init_switches()
    validate_ports()
    log(f"[启动] 机器名={cfg.NAME} 推送={'开' if PUSH_ON else '关'} "
        f"Komari={'开' if KOMARI_ON else '关'} sshx={'开' if SSHX_ON else '关'} "
        f"Argo={'开(' + ARGO_MODE + ')' if ARGO_ON else '关'}")
    start_http()  # 先占住平台端口，健康检查别超时

    if not ARCH["sb"]:
        fatal(f"不支持的架构: {platform.machine()}")
    try:
        BIN["singbox"] = acquire_singbox()
    except Exception as e:
        fatal(f"sing-box 下载失败（官方和镜像都不可用），无法启动: {e}")

    load_uuid()
    load_reality_key(BIN["singbox"])
    ensure_cert(BIN["singbox"])

    ip = get_public_ip()
    if not ip and direct_ports_on():
        # 直连端口开着却没 IP：链接全是死的，直接报错退出（同 shell）
        fatal("[IP] 取不到公网 IP（IPv4、IPv6 都失败），请检查网络后再运行")
    if not ip:
        warn("[IP] 取不到公网 IP，Argo-only 继续运行（直连链接不生成）")
    else:
        log(f"[IP] 当前公网 {'IPv6' if ':' in ip else 'IPv4'}: {ip}")
    isp = fetch_isp()
    with _state_lock:
        CUR_IP = ip
        ISP = isp

    # --- 下载 cloudflared：失败跳过 Argo，不拖死其他节点 ---
    if ARGO_ON:
        if not ARCH["cf"]:
            warn(f"[Argo] 架构 {platform.machine()} 没有官方 cloudflared 构建，跳过 Argo")
            ARGO_ON = False
            ARGO_FAILED = True
        else:
            try:
                BIN["cloudflared"] = acquire_plain(
                    "cloudflared",
                    f"https://github.com/cloudflare/cloudflared/releases/latest/download/"
                    f"cloudflared-linux-{ARCH['cf']}")
            except Exception as e:
                warn(f"[Argo] cloudflared 下载失败，跳过 Argo（不影响其他节点）: {e}")
                ARGO_ON = False
                ARGO_FAILED = True

    # --- 生成配置并校验（在 Argo 最终开关确定之后）---
    config_path = write_config()
    result = subprocess.run([BIN["singbox"], "check", "-c", str(config_path)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        err("[sing-box] 配置校验失败:")
        print(result.stdout, result.stderr, file=sys.stderr, flush=True)
        sys.exit(1)
    log("[sing-box] 配置校验通过")

    # --- 下载 Komari Agent ---
    if KOMARI_ON:
        if not ARCH["komari"]:
            warn(f"[Komari] 架构 {platform.machine()} 没有官方 Agent 二进制，跳过 Komari")
        else:
            try:
                BIN["komari"] = acquire_plain(
                    "komari",
                    f"https://github.com/komari-monitor/komari-agent/releases/latest/download/"
                    f"komari-agent-linux-{ARCH['komari']}")
            except Exception as e:
                warn(f"[Komari] Agent 下载失败，跳过 Komari（不影响代理）: {e}")

    # --- 下载 sshx ---
    if SSHX_ON:
        if not ARCH["sshx"]:
            warn(f"[sshx] 架构 {platform.machine()} 没有官方 sshx 构建，跳过 sshx")
        else:
            try:
                BIN["sshx"] = acquire_sshx(
                    f"https://s3.amazonaws.com/sshx/sshx-{ARCH['sshx']}.tar.gz")
            except Exception as e:
                warn(f"[sshx] 下载失败，跳过 sshx（不影响代理）: {e}")

    # --- 启动全部服务（临时隧道域名靠 cloudflared 输出抓，抓到后自动补推）---
    supervise("singbox", start_singbox)
    if ARGO_ON and BIN.get("cloudflared"):
        supervise("cloudflared", start_cloudflared)
    elif ARGO_FAILED:
        register_down("cloudflared")  # 状态行显示 AG✗，不假装正常
    if BIN.get("komari"):
        supervise("komari", start_komari)
    elif KOMARI_ON:
        register_down("komari")
    if BIN.get("sshx"):
        supervise("sshx", start_sshx)
    elif SSHX_ON:
        register_down("sshx")

    links = refresh_links()
    if not links:
        warn("[启动] 暂时没有可用链接（临时隧道域名未就绪时抓到域名会补推）")
    elif not cfg.QUIET_MODE:
        print("".join(l + "\n" for l in links), flush=True)
        log(f"{FP / 'sub.txt'} 已保存")
    push_links("启动")

    threading.Thread(target=_hourly_loop, daemon=True).start()
    schedule_daily_restart()
    log("[主循环] 运行中：子进程托管 + 每小时推送 + 每日 05:00 全量重启")
    if cfg.QUIET_MODE:
        # 只打一次状态行；终端里每分钟原地刷新，平台日志（管道）不刷屏、
        # 也不会把没人排空的管道写满卡死主循环
        print(status_line(), flush=True)

    ticks = 0
    while not stopping:
        time.sleep(1)
        ticks += 1
        if cfg.QUIET_MODE and ticks % 60 == 0 and sys.stdout.isatty():
            sys.stdout.write("\r\x1b[K" + status_line())
            sys.stdout.flush()


def shutdown(signum=None, frame=None):
    global stopping
    if stopping:
        return
    stopping = True
    with _children_lock:
        names = list(children.keys())
    for n in names:
        kill_child(n)

    def _exit():
        time.sleep(0.5)
        os._exit(0)

    threading.Thread(target=_exit, daemon=True).start()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        print("[致命错误]", e, file=sys.stderr, flush=True)
        sys.exit(1)
