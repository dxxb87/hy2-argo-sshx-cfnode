#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
xray-argo-py — 纯 Python 版 Xray + Argo 隧道节点（给只有 Python 入口的 PaaS / Bot 平台）

和 bash 版 sbox-v2.sh / JS 版 xray-argo-js 的分工：
  - bash 版：sing-box 核心，TUIC / HY2 / Reality 直连 + Argo 只带一条 VLESS
  - 本 Python 版（和 JS 版功能一致）：Xray 核心，靠 Xray 的 fallback 让
    VLESS / VMess / Trojan 三条 Argo 链接共用一个入口端口、一条隧道、
    同时全活；可选一个 Reality 直连。没有 TUIC，没有 HY2。

全部配置走环境变量（平台的环境变量面板里填），变量名和 bash / JS 版对齐：
  UUID           不填自动生成并存 .npm/uuid.txt
  PUSH_SOURCE    本机在面板里的名字（或 NAME），默认主机名
  PUSH_TOKEN     cf-node-hub 的 token，填了才推送
  PUSH_HUB       默认 https://jd.dsb.loc.cc
  ARGO_AUTH      固定隧道 token（和 ARGO_DOMAIN 都填 = 固定隧道）
  ARGO_DOMAIN    固定隧道域名（后台指到 http://localhost:8001）
  ARGO_PORT      隧道入口端口，默认 8001（只经隧道访问，不用对外映射）
  REALITY_PORT   空/0 = 不开 Reality 直连；填了 = 开（TCP 端口，要能对外连）
  REALITY_SNI    默认 www.nazhumi.com
  CFIP           链接里用的优选地址，默认 cookiebot.com；填其他优选可换，显式填空 = 不用优选
  KOMARI_SERVER  Komari 面板地址；再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一就跑探针
  KOMARI_TOKEN / KOMARI_AD_KEY
  SSHX_ENABLE    1 = 开 sshx 网页终端（链接上报到面板 SSHX 区块）
                 （布尔开关在代码配置段直接改数字：1=开、0=关；环境变量填了 1/0 时听环境变量的，没填才看代码，同 shell 版）
  PORT           平台给的 HTTP 端口（健康检查 + /sub 本地订阅），默认 3000
  FORCE_DOWNLOAD 1 = 忽略 .npm 二进制缓存、强制重新下载（排障用）
  QUIET_MODE     和 bash / JS 版同名同义：不填/空/填 1 = 安静模式（默认），
                 从启动第一行起不打日志、不写 argo.log，终端只显示一行
                 [主循环] 状态（平台日志里只出现一次）；填 0 = 日志模式，
                 排查问题时用。安静模式也是防卡死：平台用没人排空的管道
                 捕获输出时，日志攒满 64KB 会让主进程卡死在 pipe_write，
                 每小时推送全停（falix 机器 2026-12-10 实测），不打日志就没这坑。
                 临时隧道域名和 sshx 链接的抓取不受安静模式影响，且走
                 累积缓冲匹配（2026-12-10 加固）：子进程输出分片到达，
                 域名/链接被切在两段输出之间时单段正则会漏抓或抓到半截、
                 静默没节点；sshx 只认带结束边界的完整链接

每天北京时间 05:00 + 本机偏移（按机器名哈希 0~20 分钟）全量重启一次子进程。
数据目录 .npm：uuid / Reality 密钥 / 二进制缓存都在里面，
平台会清文件系统的话，每次重启等于换一台新机器（推送会自动更新面板）。

零依赖：只用 Python 标准库，平台入口为长驻脚本 `python3 app.py`（不是 WSGI）。
"""
import base64
import json
import os
import platform
import re
import secrets
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid as uuid_lib
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
FP = BASE_DIR / ".npm"
FP.mkdir(parents=True, exist_ok=True)

env = os.environ


def _parse_int(value, default):
    try:
        return int(str(value).strip())
    except Exception:
        return default


def _clean_name(s):
    s = re.sub(r"[^\w.-]+", "-", s or "")
    s = re.sub(r"^[-.]+|[-.]+$", "", s)
    return s[:64]



class Cfg:
    UUID = env.get("UUID", "") or ""
    PUSH_SOURCE = env.get("PUSH_SOURCE") or env.get("NAME") or ""  # 本机在面板里的名字（服务器名称），空 = 自动取主机名
    NAME = _clean_name(PUSH_SOURCE or socket.gethostname()) or "node"
    PUSH_HUB = env.get("PUSH_HUB") or "https://jd.dsb.loc.cc"
    PUSH_TOKEN = env.get("PUSH_TOKEN") or ""
    ARGO_AUTH = env.get("ARGO_AUTH") or ""
    ARGO_DOMAIN = env.get("ARGO_DOMAIN") or ""
    ARGO_PORT = _parse_int(env.get("ARGO_PORT") or "8001", 8001)
    REALITY_PORT = _parse_int(env.get("REALITY_PORT") or "0", 0) or 0
    REALITY_SNI = env.get("REALITY_SNI") or "www.nazhumi.com"
    CFIP = env.get("CFIP", "cookiebot.com")
    KOMARI_SERVER = env.get("KOMARI_SERVER") or ""
    KOMARI_TOKEN = env.get("KOMARI_TOKEN") or ""
    KOMARI_AD_KEY = env.get("KOMARI_AD_KEY") or ""
    SSHX_ENABLE = 0  # 1 = 开 sshx 网页终端，0 = 关
    PORT = _parse_int(env.get("PORT") or "3000", 3000)
    XRAY_VERSION = env.get("XRAY_VERSION") or ""
    QUIET_MODE = 1   # 1 = 安静模式，0 = 日志模式
    FORCE_DOWNLOAD = 0  # 1 = 强制重新下载（排障用），0 = 用缓存


cfg = Cfg

# 开关优先级：先看环境变量，填了 1/0 就听环境变量的；没填才看上面代码里的数字
for _k in ("SSHX_ENABLE", "QUIET_MODE", "FORCE_DOWNLOAD"):
    if env.get(_k):
        setattr(Cfg, _k, 1 if env[_k] == "1" else 0)

ARGO_FIXED = bool(cfg.ARGO_AUTH and cfg.ARGO_DOMAIN)
if not cfg.QUIET_MODE and ((cfg.ARGO_AUTH and not cfg.ARGO_DOMAIN) or (not cfg.ARGO_AUTH and cfg.ARGO_DOMAIN)):
    print("[Argo] ARGO_AUTH 和 ARGO_DOMAIN 要一起填，只填一个，固定隧道不生效，走临时隧道", flush=True)

UUID = ""
REALITY = None  # {"privateKey":..., "publicKey":...}
CUR_IP = ""
ISP = ""
ARGO_HOST = cfg.ARGO_DOMAIN if ARGO_FIXED else ""
LINKS = []
stopping = False
_state_lock = threading.RLock()  # 必须可重入：多处在持锁时调用 build_links()，它内部也要拿锁


def ts():
    return time.strftime("%H:%M:%S")


def log(*args):
    if cfg.QUIET_MODE:
        return
    print(ts(), *args, flush=True)


def warn(*args):
    if cfg.QUIET_MODE:
        return
    print(ts(), "[!]", *args, flush=True)


# ---------------- 下载 / HTTP 小工具 ----------------
def _open(url, timeout=120, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    # urllib 默认 ProxyHandler 会读环境变量里的 http(s)_proxy，和系统行为一致
    opener = urllib.request.build_opener()
    return opener.open(req, timeout=timeout)


def download(url, dest, redirects=5):
    # urllib 自动跟随重定向；redirects 参数保留与 JS 版签名对齐（由 urllib 内部限制）
    headers = {"User-Agent": "xray-argo-py"}
    with _open(url, timeout=120, headers=headers) as res:
        if getattr(res, "status", 200) != 200:
            raise RuntimeError(f"HTTP {res.status} {url}")
        with open(dest, "wb") as out:
            while True:
                chunk = res.read(1024 * 256)
                if not chunk:
                    break
                out.write(chunk)


def download_buf(url):
    tmp = FP / (".dl-" + secrets.token_hex(3))
    try:
        download(url, tmp)
        return tmp.read_bytes()
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def fetch_text(url, timeout_ms=10000):
    headers = {"User-Agent": "xray-argo-py"}
    with _open(url, timeout=timeout_ms / 1000.0, headers=headers) as res:
        if getattr(res, "status", 200) != 200:
            raise RuntimeError("HTTP " + str(res.status))
        return res.read().decode("utf-8", errors="replace")


def post_json(url, token, obj):
    body = json.dumps(obj).encode("utf-8")
    headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "User-Agent": "xray-argo-py",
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
    if m in ("x86_64", "amd64"):
        return {"xray": "64", "cf": "amd64", "komari": "amd64", "sshx": "x86_64-unknown-linux-musl"}
    if m in ("aarch64", "arm64"):
        return {"xray": "arm64-v8a", "cf": "arm64", "komari": "arm64", "sshx": "aarch64-unknown-linux-musleabihf"}
    if m in ("armv7l", "armv7", "arm"):
        return {"xray": "arm32-v7a", "cf": "arm", "komari": "arm", "sshx": "armv7-unknown-linux-musleabihf"}
    if m == "armv6l":
        return {"xray": "arm32-v6", "cf": "arm", "komari": "arm", "sshx": "arm-unknown-linux-musleabihf"}
    if m == "s390x":
        return {"xray": "s390x", "cf": None, "komari": None, "sshx": None}
    if m in ("i386", "i686", "x86"):
        return {"xray": "32", "cf": "386", "komari": "386", "sshx": None}
    return {"xray": None, "cf": None, "komari": None, "sshx": None}


ARCH = _arch_map()


def _rand_name():
    return FP / secrets.token_hex(3)


def acquire(name, url, extractor):
    saved_file = FP / f".{name}.path"
    old = ""
    try:
        old = saved_file.read_text(encoding="utf-8").strip()
    except OSError:
        old = ""
    if not cfg.FORCE_DOWNLOAD and old and os.path.exists(old) and os.path.getsize(old) > 0:
        nw = _rand_name()
        os.rename(old, nw)
        os.chmod(nw, 0o755)
        saved_file.write_text(str(nw), encoding="utf-8")
        log(f"[缓存] {name} 复用上次文件并改名")
        return str(nw)
    log(f"[下载] {name} <- {url}")
    dest = _rand_name()
    if extractor == "zip-xray":
        buf_path = FP / (".dl-" + secrets.token_hex(3))
        try:
            download(url, buf_path)
            with zipfile.ZipFile(buf_path) as zf:
                target = None
                for info in zf.infolist():
                    if Path(info.filename).name == "xray":
                        target = info.filename
                        break
                if target is None:
                    raise RuntimeError("zip 里没找到 xray")
                data = zf.read(target)
            if not data:
                raise RuntimeError("zip 里没找到 xray")
            Path(dest).write_bytes(data)
        finally:
            try:
                buf_path.unlink()
            except OSError:
                pass
    elif extractor == "targz-sshx":
        buf_path = FP / (".dl-" + secrets.token_hex(3))
        try:
            download(url, buf_path)
            data = None
            with tarfile.open(buf_path, "r:gz") as tf:
                for member in tf.getmembers():
                    if Path(member.name).name == "sshx" and member.isfile():
                        fobj = tf.extractfile(member)
                        if fobj is not None:
                            data = fobj.read()
                        break
            if not data:
                raise RuntimeError("tar.gz 里没找到 sshx")
            Path(dest).write_bytes(data)
        finally:
            try:
                buf_path.unlink()
            except OSError:
                pass
    else:
        download(url, dest)
    os.chmod(dest, 0o755)
    saved_file.write_text(str(dest), encoding="utf-8")
    log(f"[下载] {name} 完成")
    return str(dest)


# ---------------- 身份 ----------------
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
    if not UUID:
        UUID = str(uuid_lib.uuid4())
        f.write_text(UUID, encoding="utf-8")
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
        log("[UUID] 首次生成并保存:", UUID)


def load_reality_keys(xray_bin):
    global REALITY
    f = FP / "reality.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if data and data.get("privateKey"):
            REALITY = data
            return
    except Exception:
        pass
    out = subprocess.run([xray_bin, "x25519"], capture_output=True, text=True, check=True).stdout
    m_priv = re.search(r"PrivateKey:\s*(\S+)", out) or re.search(r"Private key:\s*(\S+)", out)
    m_pub = (
        re.search(r"\(PublicKey\):\s*(\S+)", out)
        or re.search(r"Password:\s*(\S+)", out)
        or re.search(r"Public key:\s*(\S+)", out)
    )
    if not m_priv or not m_pub:
        raise RuntimeError("xray x25519 输出解析失败: " + out)
    REALITY = {"privateKey": m_priv.group(1), "publicKey": m_pub.group(1)}
    f.write_text(json.dumps(REALITY), encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass
    log("[密钥] Reality 密钥对已生成并保存")


# ---------------- 公网 IP / ISP ----------------
def get_public_ip():
    for u in ("https://ipv4.ip.sb", "https://api.ipify.org", "https://ipv4.icanhazip.com"):
        try:
            ip = fetch_text(u, 8000).strip()
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
                return ip
        except Exception:
            pass
    for u in ("https://api6.ipify.org", "https://ipv6.ip.sb", "https://v6.ident.me"):
        try:
            ip = fetch_text(u, 8000).strip()
            if ":" in ip and re.match(r"^[0-9a-fA-F:.]+$", ip):
                return ip
        except Exception:
            pass
    return ""


def fetch_isp():
    try:
        t = fetch_text("https://www.cloudflare.com/cdn-cgi/trace", 8000)
        m = re.search(r"loc=(\S+)", t)
        if m:
            return m.group(1)
    except Exception:
        pass
    return ""


# ---------------- Xray 配置 ----------------
def build_xray_config():
    P = cfg.ARGO_PORT
    VL, VM, TR = P + 1, P + 2, P + 3
    sniff = {"enabled": True, "destOverride": ["http", "tls", "quic"], "metadataOnly": False}
    inbounds = [
        {
            "tag": "argo-in", "port": P, "listen": "::", "protocol": "vless",
            "settings": {
                "clients": [{"id": UUID, "flow": "xtls-rprx-vision"}], "decryption": "none",
                "fallbacks": [
                    {"dest": VL},
                    {"path": "/vless-argo", "dest": VL},
                    {"path": "/vmess-argo", "dest": VM},
                    {"path": "/trojan-argo", "dest": TR},
                ],
            },
            "streamSettings": {"network": "tcp"},
        },
        {"tag": "vless-ws", "port": VL, "listen": "127.0.0.1", "protocol": "vless",
         "settings": {"clients": [{"id": UUID, "level": 0}], "decryption": "none"},
         "streamSettings": {"network": "ws", "security": "none", "wsSettings": {"path": "/vless-argo"}},
         "sniffing": sniff},
        {"tag": "vmess-ws", "port": VM, "listen": "127.0.0.1", "protocol": "vmess",
         "settings": {"clients": [{"id": UUID, "alterId": 0}]},
         "streamSettings": {"network": "ws", "wsSettings": {"path": "/vmess-argo"}}, "sniffing": sniff},
        {"tag": "trojan-ws", "port": TR, "listen": "127.0.0.1", "protocol": "trojan",
         "settings": {"clients": [{"password": UUID}]},
         "streamSettings": {"network": "ws", "security": "none", "wsSettings": {"path": "/trojan-argo"}},
         "sniffing": sniff},
    ]
    if cfg.REALITY_PORT:
        inbounds.append({
            "tag": "reality-in", "port": cfg.REALITY_PORT, "listen": "::", "protocol": "vless",
            "settings": {"clients": [{"id": UUID, "flow": "xtls-rprx-vision"}], "decryption": "none"},
            "streamSettings": {
                "network": "tcp", "security": "reality",
                "realitySettings": {
                    "show": False, "dest": f"{cfg.REALITY_SNI}:443", "xver": 0,
                    "serverNames": [cfg.REALITY_SNI], "privateKey": REALITY["privateKey"], "shortIds": [""],
                },
            },
            "sniffing": sniff,
        })
    return {"log": {"loglevel": "warning"}, "inbounds": inbounds,
            "outbounds": [{"protocol": "freedom", "tag": "direct"}]}


# ---------------- 链接 ----------------
def build_links():
    links = []
    with _state_lock:
        argo_host = ARGO_HOST
        isp = ISP
        cur_ip = CUR_IP
    if argo_host:
        addr = cfg.CFIP or argo_host
        suf = f"-{isp}" if isp else ""

        def ed(p):
            return urllib.parse.quote(p + "?ed=2560", safe="")

        links.append(
            f"vless://{UUID}@{addr}:443?encryption=none&security=tls&sni={argo_host}"
            f"&fp=firefox&type=ws&host={argo_host}&path={ed('/vless-argo')}#VLESS-Argo{suf}"
        )
        vmess = {
            "v": "2", "ps": f"VMess-Argo{suf}", "add": addr, "port": "443", "id": UUID,
            "aid": "0", "scy": "auto", "net": "ws", "type": "none", "host": argo_host,
            "path": "/vmess-argo?ed=2560", "tls": "tls", "sni": argo_host, "alpn": "", "fp": "firefox",
        }
        links.append("vmess://" + base64.b64encode(json.dumps(vmess).encode("utf-8")).decode("ascii"))
        links.append(
            f"trojan://{UUID}@{addr}:443?security=tls&sni={argo_host}"
            f"&fp=firefox&type=ws&host={argo_host}&path={ed('/trojan-argo')}#Trojan-Argo{suf}"
        )
    if cfg.REALITY_PORT and cur_ip and REALITY:
        host = f"[{cur_ip}]" if ":" in cur_ip else cur_ip
        suf = f"-{isp}" if isp else ""
        links.append(
            f"vless://{UUID}@{host}:{cfg.REALITY_PORT}?encryption=none&flow=xtls-rprx-vision"
            f"&security=reality&sni={cfg.REALITY_SNI}&fp=firefox&pbk={REALITY['publicKey']}&type=tcp#Reality{suf}"
        )
    return links


# ---------------- 推送 ----------------
def push_links(why):
    if not cfg.PUSH_TOKEN:
        return
    with _state_lock:
        links = list(LINKS)
    if not links:
        warn("[推送] 暂无链接可推（", why, "）")
        return
    for i in range(1, 4):
        try:
            post_json(cfg.PUSH_HUB + "/push", cfg.PUSH_TOKEN, {"source": cfg.NAME, "links": links})
            log(f"[推送] 已推送 {len(links)} 条链接到面板（{why}）")
            return
        except Exception as e:
            warn(f"[推送] 第 {i} 次失败: {e}")
            time.sleep(3)
    warn("[推送] 推送失败（已重试 3 次），不影响节点运行，下个周期再试")


def post_sshx(url):
    if not cfg.PUSH_TOKEN or not url:
        return
    for i in range(1, 4):
        try:
            post_json(cfg.PUSH_HUB + "/sshx", cfg.PUSH_TOKEN, {"source": cfg.NAME, "url": url})
            log("[sshx] 链接已上报面板")
            return
        except Exception as e:
            warn(f"[sshx] 第 {i} 次上报失败: {e}")
            time.sleep(3)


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


def spawn_child(name, bin_path, args, cwd=None, on_data=None):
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
        # 走与退出相同的退避重启路径
        if rec is not None and not stopping:
            _schedule_restart(rec, alive=0)
        return None
    if rec is not None:
        rec.proc = proc
        rec.last_start = time.time()
        rec.intentional_kill = False
    log(f"[{name}] 已启动 PID={proc.pid}")

    def _reader():
        try:
            if proc.stdout is not None:
                for raw in iter(proc.stdout.readline, b""):
                    if not raw:
                        break
                    if on_data is not None:
                        try:
                            on_data(raw)
                        except Exception:
                            pass
                    elif not cfg.QUIET_MODE:
                        try:
                            sys.stdout.write(f"[{name}] " + raw.decode("utf-8", errors="replace"))
                            sys.stdout.flush()
                        except Exception:
                            pass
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
    if alive < 10:
        rec.fails = (rec.fails or 0) + 1
    else:
        rec.fails = 0
    delay = min(3000 * (2 ** rec.fails), 60000) / 1000.0
    warn(f"[{rec.name}] 进程退出（code={code}），{int(round(delay))} 秒后拉起")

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
        try:
            rec.proc.terminate()
        except Exception:
            pass
        rec.proc = None


# ---------------- 各子进程 ----------------
BIN = {}


def start_xray():
    def _on_data(d):
        if cfg.QUIET_MODE:
            return
        sys.stdout.write("[xray] " + d.decode("utf-8", errors="replace"))
        sys.stdout.flush()

    spawn_child("xray", BIN["xray"], ["run", "-c", str(FP / "config.json")], on_data=_on_data)


def start_cloudflared():
    if ARGO_FIXED:
        # 输出仍需排空以免管道写满阻塞；JS 版固定隧道同样丢弃输出
        spawn_child("cloudflared", BIN["cloudflared"],
                    ["tunnel", "--edge-ip-version", "auto", "--no-autoupdate", "run", "--token", cfg.ARGO_AUTH],
                    on_data=lambda d: None)
        log(f"[Argo] 固定隧道启动中，域名: {cfg.ARGO_DOMAIN}")
        return

    # 安静模式不写 argo.log（和 JS 版一致）；域名抓取不受影响
    log_file = None if cfg.QUIET_MODE else open(FP / "argo.log", "ab")
    buf = [""]  # 累积缓冲：域名可能被切在两段输出之间，单段匹配会漏抓

    def _on_data(d):
        global ARGO_HOST, LINKS
        if log_file is not None:
            try:
                log_file.write(d)
                log_file.flush()
            except Exception:
                pass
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
                with _state_lock:
                    LINKS = build_links()
                threading.Thread(target=push_links, args=("临时域名就绪",), daemon=True).start()

    spawn_child("cloudflared", BIN["cloudflared"],
                ["tunnel", "--edge-ip-version", "auto", "--no-autoupdate", "--protocol", "http2",
                 "--url", f"http://localhost:{cfg.ARGO_PORT}"],
                on_data=_on_data)


def start_komari():
    args = ["-e", cfg.KOMARI_SERVER, "--disable-auto-update"]
    if cfg.KOMARI_TOKEN:
        args += ["-t", cfg.KOMARI_TOKEN]
    else:
        args += ["--auto-discovery", cfg.KOMARI_AD_KEY]
    spawn_child("komari", BIN["komari"], args, cwd=str(FP), on_data=lambda d: None)


def start_sshx():
    shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"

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
                log("[sshx] 已启动（链接已上报面板，不在日志里显示）")
                threading.Thread(target=post_sshx, args=(url,), daemon=True).start()

    spawn_child("sshx", BIN["sshx"], ["-q", "--shell", shell], on_data=_on_data)


# ---------------- HTTP 小服务 ----------------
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
        srv = ThreadingHTTPServer(("0.0.0.0", cfg.PORT), Handler)
    except Exception as e:
        warn("[http] 监听失败:", e)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"[http] 健康检查/订阅服务监听 :{cfg.PORT}（/sub /links）")
    return srv


# ---------------- 每天北京时间 05:00 + 偏移全量重启 ----------------
def daily_offset():
    h = 0
    for c in cfg.NAME:
        h = ((h * 31 + ord(c)) & 0xFFFFFFFF)
    return h % 21


def _next_daily_wait_seconds():
    # 北京时间 = UTC+8
    now = time.time()
    bj_now = time.gmtime(now + 8 * 3600)
    # 当天 05:offset 北京时间对应的 UTC 时间戳
    import calendar
    target_bj_as_utc = calendar.timegm((bj_now.tm_year, bj_now.tm_mon, bj_now.tm_mday, 5, daily_offset(), 0, 0, 0, 0))
    target = target_bj_as_utc - 8 * 3600
    wait = target - now
    if wait <= 0:
        wait += 24 * 3600
    return wait


def schedule_daily_restart():
    offset = daily_offset()
    wait = _next_daily_wait_seconds()
    log(f"[主循环] 每天北京时间 05:{offset:02d} 全量重启（本机偏移 {offset} 分钟）")

    def _fire():
        global ARGO_HOST, CUR_IP, ISP, LINKS
        if stopping:
            return
        log("[定时重启] 到点，全量重启全部子进程")
        with _children_lock:
            names = list(children.keys())
        for n in names:
            kill_child(n)
        if not ARGO_FIXED:
            with _state_lock:
                ARGO_HOST = ""
        new_ip = get_public_ip()
        new_isp = fetch_isp()
        with _state_lock:
            CUR_IP = new_ip
            ISP = new_isp
        time.sleep(1)
        with _children_lock:
            recs = list(children.values())
        for rec in recs:
            rec.start_fn()

        def _repush():
            with _state_lock:
                LINKS = build_links()
            push_links("每日重启")

        t = threading.Timer(5, _repush)
        t.daemon = True
        t.start()
        schedule_daily_restart()

    t = threading.Timer(wait, _fire)
    t.daemon = True
    t.start()


def _hourly_loop():
    while not stopping:
        time.sleep(3600)
        if stopping:
            return
        global CUR_IP, ISP, LINKS
        ip = get_public_ip()
        if ip:
            with _state_lock:
                changed = ip != CUR_IP
            if changed:
                new_isp = fetch_isp()
                with _state_lock:
                    CUR_IP = ip
                    ISP = new_isp
                    LINKS = build_links()
        push_links("每小时")


SHORT_NAME = {"xray": "XR", "cloudflared": "AG", "komari": "KO", "sshx": "SH"}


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
    global CUR_IP, ISP, LINKS
    log(f"[启动] 机器名={cfg.NAME} Argo={'固定(' + cfg.ARGO_DOMAIN + ')' if ARGO_FIXED else '临时'} "
        f"Reality={'开(' + str(cfg.REALITY_PORT) + ')' if cfg.REALITY_PORT else '关'} "
        f"Komari={'开' if cfg.KOMARI_SERVER else '关'} sshx={'开' if cfg.SSHX_ENABLE else '关'} "
        f"推送={'开' if cfg.PUSH_TOKEN else '关'}")
    start_http()  # 先占住平台端口，健康检查别超时

    if not ARCH["xray"]:
        print("不支持的架构:", platform.machine(), file=sys.stderr, flush=True)
        sys.exit(1)
    ver = f"/download/v{cfg.XRAY_VERSION}/" if cfg.XRAY_VERSION else "/latest/download/"
    BIN["xray"] = acquire("xray", f"https://github.com/XTLS/Xray-core/releases{ver}Xray-linux-{ARCH['xray']}.zip", "zip-xray")
    if not ARCH["cf"]:
        print("这个架构没有 cloudflared 官方构建:", platform.machine(), file=sys.stderr, flush=True)
        sys.exit(1)
    BIN["cloudflared"] = acquire("cloudflared", f"https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-{ARCH['cf']}", "plain")

    load_uuid()
    if cfg.REALITY_PORT:
        load_reality_keys(BIN["xray"])

    ip = get_public_ip()
    isp = fetch_isp()
    with _state_lock:
        CUR_IP = ip
        ISP = isp
    if cfg.REALITY_PORT and not ip:
        warn("[IP] 没取到公网 IP，Reality 链接先不生成，下个周期补")

    config_path = FP / "config.json"
    config_path.write_text(json.dumps(build_xray_config(), indent=2), encoding="utf-8")
    try:
        os.chmod(config_path, 0o600)
    except OSError:
        pass
    result = subprocess.run([BIN["xray"], "run", "-test", "-c", str(config_path)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        print("[xray] 配置校验失败:", result.stdout, result.stderr, file=sys.stderr, flush=True)
        sys.exit(1)
    log("[xray] 配置校验通过")

    if cfg.KOMARI_SERVER and (cfg.KOMARI_TOKEN or cfg.KOMARI_AD_KEY):
        try:
            BIN["komari"] = acquire("komari", f"https://github.com/komari-monitor/komari-agent/releases/latest/download/komari-agent-linux-{ARCH['komari']}", "plain")
        except Exception as e:
            warn("[Komari] Agent 下载失败，跳过:", e)
    elif cfg.KOMARI_SERVER or cfg.KOMARI_TOKEN or cfg.KOMARI_AD_KEY:
        warn("[Komari] KOMARI_SERVER 必填且要配 TOKEN 或自动发现密钥其一，没配全，跳过")

    if cfg.SSHX_ENABLE:
        if not ARCH["sshx"]:
            warn("[sshx] 这个架构没有官方 sshx 构建，跳过")
        else:
            try:
                BIN["sshx"] = acquire("sshx", f"https://s3.amazonaws.com/sshx/sshx-{ARCH['sshx']}.tar.gz", "targz-sshx")
            except Exception as e:
                warn("[sshx] 下载失败，跳过:", e)

    supervise("xray", start_xray)
    supervise("cloudflared", start_cloudflared)
    if BIN.get("komari"):
        supervise("komari", start_komari)
    if BIN.get("sshx"):
        supervise("sshx", start_sshx)

    with _state_lock:
        LINKS = build_links()
        links_snapshot = list(LINKS)
    if links_snapshot:
        log("[链接]\n" + "\n".join(links_snapshot))
    push_links("启动")
    threading.Thread(target=_hourly_loop, daemon=True).start()
    schedule_daily_restart()
    log("[主循环] 运行中：子进程托管 + 每小时推送 + 每日 05:00 全量重启")
    if cfg.QUIET_MODE:
        # 只打一次状态行；终端里每分钟原地刷新，平台日志（管道）不刷屏、
        # 也不会把没人排空的管道写满卡死主循环
        print(status_line(), flush=True)

    # 长驻等待信号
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
    # 给子进程一点退出时间后结束自身（在独立线程里退出，避免信号处理里直接 exit 卡住）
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
