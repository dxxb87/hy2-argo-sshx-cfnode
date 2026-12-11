#!/bin/bash
# ============================================================================
# sbox-v2.sh — sing-box 一键脚本 v2（TUIC / Hysteria2 / VLESS Reality / Argo）
#
# 在原版基础上修复 + 新增：
#   修复：补 shebang；证书只生成一次并复用（无 openssl 时用 sing-box 自带
#         `generate tls-keypair` 现生成，绝不用写死的共享私钥）；敏感文件
#         600 权限；端口数字/范围/重复校验；启动前 sing-box check 验配置、
#         启动后验活，假成功不再发生；取不到公网 IP 直接报错退出，
#         不再生成 IP_ERROR 死链接；TUIC 密码改为 UUID（不再是 admin）；
#         退出时 trap 清理全部子进程；base64 命令缺失时有兜底。
#   新增：节点推送到 cf-node-hub（填了 PUSH_TOKEN 才推，启动推一次 +
#         每小时推一次，推前重查 IP，变了就重新生成链接再推）；
#         哪吒换成 Komari Agent（KOMARI_SERVER 必填，再配 KOMARI_TOKEN
#         或自动发现密钥 KOMARI_AD_KEY 其一就跑，都填优先 TOKEN，配不全
#         警告并跳过；自动发现模式下 Agent 自己向面板注册，身份文件
#         auto-discovery.json 落在 .npm 里、删了会重复注册；无 root /
#         无 systemd / 无 tmux 都能跑，由本脚本自己托管进程）；
#         sshx 网页终端（SSHX_ENABLE=1 才开，链接通过 POST /sshx 上报到
#         cf-node-hub 面板「服务器网址」卡片里的 SSHX 区块，非安静模式
#         下同时存 .npm/sshx.txt；sshx 重启换新链接后自动重新上报）；
#         sing-box 下载改官方 GitHub 源为主（顶部 SB_VERSION 钉版本，
#         下完跑 version 验明正身；缓存带来源标记，老机器的镜像版缓存
#         会自动升级成官方版本）、第三方镜像源兜底（官方下不到先复用
#         任何旧缓存，再没有才现下镜像版）；
#         安静模式 QUIET_MODE=1（默认开，最终形态）：从启动第一行起不
#         输出任何例行日志（不清屏、无滚动历史），singbox/komari/sshx/
#         cloudflared 四个 .log 不落盘，list.txt/sub.txt/sshx.txt 也不生成——链接
#         只存内存、推送直接从内存发，sshx 抓链接的临时文件走
#         /dev/shm 且抓到即删；终端全程只有一行 [主循环] 状态，每分钟
#         原地刷新：全活显示「N个正常运行中 · 每小时推送一次 · 每天
#         北京时间 05:XX 全量重启（本机偏移 N 分钟）」，有进程挂了只
#         列挂掉的简称如「SH✗（异常自动拉起中）」（SB=sing-box、
#         KO=Komari、SH=sshx，没启用的不显示）；状态行与 log 同为
#         亮绿色（\e[1;32m 包裹）；只有致命错误才打印；
#         主循环每分钟验活自拉起；每天北京时间 05:00 + 本机偏移
#         (0~20 分钟) 全量重启一次；
#         IPv6 支持：取 IP 改双栈（v4 优先、v6 兜底，探测站用纯
#         AAAA 的 api6.ipify.org 等），纯 IPv6 机器不再报错退出；
#         生成链接时 v6 地址自动加方括号，推送/每小时重查/定时重启
#         全部走统一的 get_public_ip；
#         Argo 隧道节点（cloudflared，只带一条 VLESS+WS）：sing-box
#         单核没有 Xray 的 fallback，三个 WS 协议没法共用一个端口
#         （实测同端口第二个入站 bind 失败、整进程退出），所以只做
#         一条：WS 入站只听 127.0.0.1:ARGO_PORT（默认 8001），路径
#         /argo-<UUID 前 8 位>。固定隧道填 ARGO_AUTH+ARGO_DOMAIN
#         （后台把域名指到 http://localhost:8001，只配这一条即可）；
#         临时隧道 ARGO_TEMP=1，随机 trycloudflare 域名从 cloudflared
#         输出里抓，重启换域名后自动重拼链接并推送（面板全量快照
#         会清掉旧域名的死链接）；sshx 链接只认带结束边界的完整
#         链接，输出没写完时不抓半截上报（2026-12-10，和 JS/PY
#         版累积缓冲抓取同口径）。cloudflared 作为第 4 个托管进程
#         （状态行简称 AG），验活/05:00 重启都带上；
#         推送默认地址改 jd.dsb.loc.cc（面板绑了自定义域名后旧的
#         workers.dev 地址已 404 失效，2026-12-09）；
#         安静模式防管道卡死（2026-12-10）：stdout 不是终端时（平台
#         用管道捕获输出且没人排空），进入安静模式后直接把 stdout
#         关到 /dev/null——管道写满 64KB 会让主循环卡死在
#         pipe_write，每小时推送和验活全停（falix 机器实测停推
#         12 小时）；终端运行时照常显示状态行；
#         修复安静模式下临时隧道起不来（2026-12-10，falix 机器实测
#         发现）：ARGO_TMP_LOG 在安静模式分支里刚设好抓域名用的
#         /dev/shm 临时文件路径，紧接着又被下面的变量初始化
#         ARGO_TMP_LOG="" 覆盖成空，start_argo 里 cloudflared 的
#         输出重定向到空文件名直接失败、进程根本没启动，推送里
#         永远没有 Argo 节点（固定隧道和非安静模式不受影响）。
#         初始化已挪到安静模式分支之前；
#         Argo 优选地址 CFIP（2026-12-10）：Argo 链接的地址处用
#         CFIP，sni/host 保持隧道域名不变（CF 边缘按 sni/host 认
#         隧道，地址只决定连哪个边缘节点）；默认 cookiebot.com，
#         填其他优选域名/IP 可换，显式填空 = 不用优选、地址直接
#         用隧道域名。与 xray-argo-js/py 的 CFIP 同名同义。
#         FORCE_DOWNLOAD 显式化（2026-12-11）：原先只藏在下载函数里
#         判断非空，顶部配置看不到、填 0 也会强制重下；现顶部独立
#         一行，只有 =1 才忽略二进制缓存强制重下，与 JS/PY 版同义。
#         布尔开关代码内默认值说明（2026-12-11）：SSHX_ENABLE /
#         ARGO_TEMP / QUIET_MODE / FORCE_DOWNLOAD 本就是
#         ${变量:-默认值} 写法，顶部配置注释里点明改冒号后面的
#         0/1 即可在代码里直接开/关，不必设环境变量；环境变量
#         填了以环境变量为准。JS/PY 版同语义：配置段开关就是
#         一个数字（1=开、0=关），配置段后统一做一次环境变量
#         覆盖——环境变量填了听环境变量的，没填才看代码数字。
#         修复临时隧道假域名（2026-12-11，singbox-py 实机发现，
#         五版同修）：cloudflared 日志里建隧道的
#         https://api.trycloudflare.com 一行会先于真域名出现，
#         旧抓取正则取第一个 *.trycloudflare.com 匹配，把 api
#         当隧道域名生成假链接推送。真临时域名是多单词连字符
#         形式，现抓取要求标签至少含一个连字符（JS/PY 版另加
#         负向前瞻显式排除 api，双保险），api 不再误抓。
#
# IP 双栈：优先取 IPv4，拿不到退 IPv6，纯 IPv6 机器也能跑（链接自动
# 给 v6 地址加方括号）。两个都取不到才报错退出。
# 用法：改好下面顶部配置，bash sbox-v2.sh 前台运行（脚本会一直挂着）。
# ============================================================================

# ================== 顶部配置（只改这里）==================
export TUIC_PORT=${TUIC_PORT:-""}          # 空/0 = 不开 TUIC
export HY2_PORT=${HY2_PORT:-25618}         # 空/0 = 不开 Hysteria2
export REALITY_PORT=${REALITY_PORT:-""}    # 空/0 = 不开 VLESS Reality
export SB_VERSION=${SB_VERSION:-1.14.8}    # sing-box 版本（官方 GitHub 源用；下不到自动退回镜像源）

# --- 推送到 cf-node-hub：PUSH_TOKEN 填了才推，不填完全不推 ---
export PUSH_HUB=${PUSH_HUB:-"https://jd.dsb.loc.cc"}
export PUSH_TOKEN=${PUSH_TOKEN:-""}        # 面板 TOKEN（各机器共用）
export PUSH_SOURCE=${PUSH_SOURCE:-""}      # 本机在面板里的名字；空 = 自动取主机名

# --- Komari 探针：SERVER 必填，再有 TOKEN 或自动发现密钥其一就跑 ---
export KOMARI_SERVER=${KOMARI_SERVER:-""}  # 例子：https://km.dsb.loc.cc
export KOMARI_TOKEN=${KOMARI_TOKEN:-""}    # 方式一：每台机器在面板单独建节点拿到的 Token
export KOMARI_AD_KEY=${KOMARI_AD_KEY:-""}  # 方式二：自动发现密钥（面板设置里那把，各机器共用，
                                           # 机器自己注册，不用逐台建节点；和 TOKEN 都填时优先用 TOKEN）

# --- sshx 网页终端：1 才开（链接等于终端钥匙，别外传）---
export SSHX_ENABLE=${SSHX_ENABLE:-0}  # 改冒号后面的 0 为 1 即可在代码里直接开；环境变量填了以环境变量为准

# --- Argo 隧道（cloudflared）：只带一条 VLESS+WS 节点，机器没公网端口也能用 ---
#     固定隧道：ARGO_AUTH + ARGO_DOMAIN 都填（CF Zero Trust 里建隧道拿到 Token，
#     域名在后台指到 http://localhost:8001，只配这一条就行）；都填时优先固定。
#     临时隧道：ARGO_TEMP=1（免账号，随机 *.trycloudflare.com 域名，每次重启必变，
#     脚本自动抓新域名、重拼链接、重新推送）。
export ARGO_TEMP=${ARGO_TEMP:-0}      # 改冒号后面的 0 为 1 即可在代码里直接开临时隧道；环境变量填了以环境变量为准
export ARGO_AUTH=${ARGO_AUTH:-""}          # 固定隧道 Token
export ARGO_DOMAIN=${ARGO_DOMAIN:-""}      # 固定隧道域名，如 vless.example.com
export ARGO_PORT=${ARGO_PORT:-8001}        # 本地 WS 入站端口（只听 127.0.0.1，不对外）
export CFIP=${CFIP-cookiebot.com}          # Argo 优选地址：默认 cookiebot.com，链接地址处用它，
                                           # sni/host 保持隧道域名；填其他优选可换，显式填空 = 不用优选

# --- 安静模式：1 = 从启动第一行起就不输出任何例行日志，终端全程只有
#     一行 [主循环] 状态（每分钟原地刷新），不需要清屏。且四个 .log 不落盘，
#     list.txt/sub.txt/sshx.txt 也不生成——链接只在内存里，推送直接从
#     内存发（重启后按 uuid/密钥/当前 IP 重新拼出来再推，不依赖旧文件）。
#     只有致命错误（配置非法/取不到 IP/下载失败等会退出的）仍会打印。
#     设 0 = 全程完整日志 + 全部文件照常生成（排障时用）---
export QUIET_MODE=${QUIET_MODE:-1}    # 改冒号后面的 1 为 0 即可在代码里直接开日志模式；环境变量填了以环境变量为准
export FORCE_DOWNLOAD=${FORCE_DOWNLOAD:-0}  # 1 = 忽略 .npm 里的二进制缓存、强制重新下载（排障用，平时填 0/不填）；改冒号后面的 0 为 1 即可在代码里直接开，环境变量填了以环境变量为准

# ================== 基础环境 ==================
cd "$(dirname "$0")" || exit 1
export FILE_PATH="${PWD}/.npm"
mkdir -p "$FILE_PATH"

CONFIG_FILE="${FILE_PATH}/config.json"
LIST_FILE="${FILE_PATH}/list.txt"
SUB_FILE="${FILE_PATH}/sub.txt"
SSHX_FILE="${FILE_PATH}/sshx.txt"
SSHX_LOG="${FILE_PATH}/sshx.log"
SB_LOG="${FILE_PATH}/singbox.log"
KOMARI_LOG="${FILE_PATH}/komari.log"
ARGO_LOG="${FILE_PATH}/cloudflared.log"

# 安静模式下日志不落盘：SB/KO 输出直送 /dev/null；SH 要先抓链接、AG 临时
# 隧道要先抓域名，改用临时文件，抓到后立刻删掉（进程句柄还指着已删除的
# 文件，不留目录痕迹）；AG 固定隧道不用抓域名，直接 /dev/null
ARGO_TMP_LOG=""
if [ "$QUIET_MODE" = "1" ]; then
  SB_LOG=/dev/null
  KOMARI_LOG=/dev/null
  ARGO_LOG=/dev/null
  if [ -d /dev/shm ] && [ -w /dev/shm ]; then
    SSHX_LOG="/dev/shm/.sshx.out.$$"   # 内存盘，不落磁盘
    ARGO_TMP_LOG="/dev/shm/.argo.out.$$"
  else
    SSHX_LOG="${FILE_PATH}/.sshx.out.tmp"
    ARGO_TMP_LOG="${FILE_PATH}/.argo.out.tmp"
  fi
fi

UUID=""
private_key=""
public_key=""
CUR_IP=""
ISP="0.0"
SOURCE_NAME=""
PUSH_ON=0
KOMARI_ON=0
KOMARI_MODE=""
SSHX_ON=0
ARGO_ON=0
ARGO_MODE=""
ARGO_HOST=""
BIN_SB=""
BIN_KOMARI=""
BIN_SSHX=""
BIN_ARGO=""
SB_HAS_CHECK=0
SINGBOX_PID=""
KOMARI_PID=""
SSHX_PID=""
ARGO_PID=""
SSHX_URL=""
ACQUIRED_PATH=""

QUIET_ACTIVE=0
RESTART_OFFSET=0

log()  { [ "$QUIET_ACTIVE" = "1" ] && return 0; echo -e "\e[1;32m$*\e[0m"; }
warn() { [ "$QUIET_ACTIVE" = "1" ] && return 0; echo -e "\e[1;33m$*\e[0m"; }
err()  { echo -e "\e[1;31m$*\e[0m" >&2; }

status_line() {
  # 全活只报个数；有挂的只列挂掉的简称：SB=sing-box AG=cloudflared KO=Komari SH=sshx（没启用的不算）
  local total=1 downs=""
  pid_alive "$SINGBOX_PID" || downs="SB✗"
  if [ "$ARGO_ON" = "1" ] && [ -n "$BIN_ARGO" ]; then
    total=$((total+1)); pid_alive "$ARGO_PID" || downs="${downs:+$downs }AG✗"
  fi
  if [ "$KOMARI_ON" = "1" ] && [ -n "$BIN_KOMARI" ]; then
    total=$((total+1)); pid_alive "$KOMARI_PID" || downs="${downs:+$downs }KO✗"
  fi
  if [ "$SSHX_ON" = "1" ] && [ -n "$BIN_SSHX" ]; then
    total=$((total+1)); pid_alive "$SSHX_PID" || downs="${downs:+$downs }SH✗"
  fi
  if [ -z "$downs" ]; then
    printf '\e[1;32m[主循环] %s个正常运行中 · 每小时推送一次 · 每天北京时间 05:%02d 全量重启（本机偏移 %s 分钟）\e[0m' "$total" "$RESTART_OFFSET" "$RESTART_OFFSET"
  else
    printf '\e[1;32m[主循环] %s（异常自动拉起中）\e[0m' "$downs"
  fi
}

# 主循环开始时打出唯一的一行状态（安静模式全程没有任何其他输出，不需要清屏）
enter_quiet() {
  [ "$QUIET_MODE" = "1" ] || return 0
  if [ -t 1 ]; then
    printf '%s\n' "$(status_line)"
  else
    # stdout 不是终端（平台管道捕获/重定向）：直接关掉输出。没人排空的
    # 管道写满 64KB 后，任何写入都会让主循环卡死在 pipe_write，每小时
    # 推送和验活全停（2026-12-10 falix 机器实测）。安静模式本来就没
    # 有例行输出，关掉零损失；致命错误走 stderr，不受影响。
    exec >/dev/null
  fi
}

# 安静模式下每分钟原地刷新那一行状态（非终端输出时什么都不做，例行日志已被 log/warn 吞掉）
refresh_status() {
  [ "$QUIET_ACTIVE" = "1" ] || return 0
  [ -t 1 ] || return 0
  printf '\r\033[K%s' "$(status_line)"
}

pid_alive() { [ -n "$1" ] && kill -0 "$1" 2>/dev/null; }

json_escape() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/	/\\t/g' | tr -d '\r\n'; }

sanitize_name() {
  printf '%s' "$1" | tr -c 'A-Za-z0-9_.-' '-' | sed -e 's/^[-.]*//' -e 's/[-.]*$//' | cut -c1-64
}

resolve_source() {
  if [ -n "$PUSH_SOURCE" ]; then
    SOURCE_NAME="$(sanitize_name "$PUSH_SOURCE")"
  else
    SOURCE_NAME="$(sanitize_name "$(hostname 2>/dev/null || echo unknown)")"
  fi
  [ -n "$SOURCE_NAME" ] || SOURCE_NAME="unknown"
}

# 端口校验：空 = 不启用（返回 1 表示未启用）；非法直接报错退出
port_enabled() {
  local name="$1" val="$2"
  [ -z "$val" ] || [ "$val" = "0" ] && return 1
  case "$val" in
    *[!0-9]*) err "[配置] $name=$val 不是数字，无法启动"; exit 1 ;;
  esac
  if [ "$val" -lt 1 ] || [ "$val" -gt 65535 ]; then
    err "[配置] $name=$val 超出 1-65535，无法启动"; exit 1
  fi
  return 0
}

validate_ports() {
  local seen="" p
  for p in "$TUIC_PORT" "$HY2_PORT" "$REALITY_PORT"; do
    [ -z "$p" ] || [ "$p" = "0" ] && continue
    case " $seen " in *" $p "*) err "[配置] 端口 $p 被重复启用，无法启动"; exit 1 ;; esac
    seen="$seen $p"
  done
  if [ "$ARGO_ON" = "1" ]; then
    # Argo 的 WS 入站只听本机，但端口照样要合法、不能和直连端口撞
    port_enabled ARGO_PORT "$ARGO_PORT" || { err "[配置] Argo 已启用但 ARGO_PORT 为空/0，无法启动"; exit 1; }
    case " $seen " in *" $ARGO_PORT "*) err "[配置] 端口 $ARGO_PORT 被重复启用，无法启动"; exit 1 ;; esac
  fi
  if ! port_enabled TUIC_PORT "$TUIC_PORT" && ! port_enabled HY2_PORT "$HY2_PORT" && ! port_enabled REALITY_PORT "$REALITY_PORT" && [ "$ARGO_ON" != "1" ]; then
    err "[配置] 没有启用任何端口（TUIC/HY2/REALITY 全为空且 Argo 没开），无法启动"
    exit 1
  fi
}

valid_ipv4() {
  local IFS=. a b c d rest
  set -- $1
  [ $# -eq 4 ] || return 1
  for x in "$@"; do
    case "$x" in ''|*[!0-9]*) return 1 ;; esac
    [ "$x" -le 255 ] || return 1
  done
  return 0
}

# IPv6 宽松校验：至少两个冒号，只含十六进制/冒号/点（容忍 ::ffff:1.2.3.4 这类尾巴）
valid_ipv6() {
  case "$1" in *:*:*) ;; *) return 1 ;; esac
  case "$1" in *[!0-9a-fA-F:.]*) return 1 ;; esac
  return 0
}

# ================== 通用下载 / HTTP（curl→wget→node→python3 兜底）==================
download_file() {
  local URL=$1 FILENAME=$2
  if command -v curl >/dev/null 2>&1; then
    curl -L -f -sS -o "$FILENAME" "$URL"
  elif command -v wget >/dev/null 2>&1; then
    wget -q -O "$FILENAME" "$URL"
  elif command -v node >/dev/null 2>&1; then
    node -e 'fetch(process.argv[1]).then(r=>{if(!r.ok) throw new Error("HTTP "+r.status); return r.arrayBuffer();}).then(b=>require("fs").writeFileSync(process.argv[2], Buffer.from(b))).catch(e=>{console.error(e.message); process.exit(1);})' "$URL" "$FILENAME"
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import sys,urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "$URL" "$FILENAME"
  else
    err "未找到 curl/wget/node/python3，都下不了"
    return 1
  fi || return 1
  if [ ! -s "$FILENAME" ]; then
    err "下载失败或文件为空: $URL"
    return 1
  fi
  return 0
}

fetch_url() {
  local url="$1"
  if command -v curl >/dev/null 2>&1; then curl -s --max-time 3 "$url" && return 0; fi
  if command -v wget >/dev/null 2>&1; then wget -qO- --timeout=3 "$url" && return 0; fi
  if command -v node >/dev/null 2>&1; then node -e 'fetch(process.argv[1],{signal:AbortSignal.timeout(3000)}).then(r=>{if(!r.ok) throw 0; return r.text();}).then(t=>process.stdout.write(t)).catch(()=>process.exit(1))' "$url" 2>/dev/null && return 0; fi
  if command -v python3 >/dev/null 2>&1; then python3 -c 'import sys,urllib.request; sys.stdout.write(urllib.request.urlopen(sys.argv[1], timeout=3).read().decode())' "$url" 2>/dev/null && return 0; fi
  return 1
}

# POST JSON，成功（HTTP 2xx）把响应体打到 stdout 并返回 0
http_post_json() {
  local url="$1" token="$2" payload="$3" body=""
  if command -v curl >/dev/null 2>&1; then
    body=$(curl -s -m 20 -X POST "$url" -H "Authorization: Bearer $token" -H "Content-Type: application/json" -d "$payload") || return 1
  elif command -v wget >/dev/null 2>&1; then
    body=$(wget -qO- --timeout=20 --header="Authorization: Bearer $token" --header="Content-Type: application/json" --post-data="$payload" "$url") || return 1
  elif command -v node >/dev/null 2>&1; then
    body=$(node -e 'const a=process.argv.slice(1); fetch(a[0],{method:"POST",headers:{Authorization:"Bearer "+a[1],"Content-Type":"application/json"},body:a[2]}).then(async r=>{const t=await r.text(); process.stdout.write(t); if(!r.ok) process.exit(2);}).catch(e=>{console.error(e.message); process.exit(1);})' "$url" "$token" "$payload") || return 1
  elif command -v python3 >/dev/null 2>&1; then
    body=$(python3 -c 'import sys,urllib.request; req=urllib.request.Request(sys.argv[1], data=sys.argv[3].encode(), headers={"Authorization":"Bearer "+sys.argv[2],"Content-Type":"application/json"}, method="POST"); sys.stdout.write(urllib.request.urlopen(req, timeout=20).read().decode())' "$url" "$token" "$payload") || return 1
  else
    return 1
  fi
  printf '%s' "$body"
  return 0
}

get_ipv4() {
  local ip src
  for src in "https://ipv4.ip.sb" "https://api.ipify.org" "https://ipv4.icanhazip.com"; do
    ip=$(fetch_url "$src" || true)
    ip="${ip//[[:space:]]/}"
    if [ -n "$ip" ] && valid_ipv4 "$ip"; then printf '%s' "$ip"; return 0; fi
  done
  return 1
}

get_ipv6() {
  local ip src
  # 这些都是只有 AAAA 记录的纯 v6 探测站，没 v6 的机器必然拿不到，不会误报
  for src in "https://api6.ipify.org" "https://ipv6.ip.sb" "https://v6.ident.me"; do
    ip=$(fetch_url "$src" || true)
    ip="${ip//[[:space:]]/}"
    if [ -n "$ip" ] && valid_ipv6 "$ip"; then printf '%s' "$ip"; return 0; fi
  done
  return 1
}

# 取公网 IP：优先 IPv4（兼容性最好），拿不到再退 IPv6（纯 v6 机器靠这条活）
get_public_ip() {
  get_ipv4 || get_ipv6
}

fetch_isp() {
  local meta=""
  meta=$(fetch_url "https://speed.cloudflare.com/meta" || echo "")
  ISP="0.0"
  [ -z "$meta" ] && return 0
  if command -v node >/dev/null 2>&1; then
    ISP=$(node -e 'try{const j=JSON.parse(process.argv[1]); console.log((j.country||"")+"-"+(j.colo||j.asn||""))}catch(e){console.log("0.0")}' "$meta" 2>/dev/null || echo "0.0")
  elif command -v python3 >/dev/null 2>&1; then
    ISP=$(python3 -c 'import sys,json; j=json.loads(sys.argv[1]); print(str(j.get("country",""))+"-"+str(j.get("colo",j.get("asn",""))))' "$meta" 2>/dev/null || echo "0.0")
  else
    ISP=$(echo "$meta" | awk -F'"' '{print $26"-"$18}')
  fi
  case "$ISP" in ""|"-"|"0.0-") ISP="0.0" ;; esac
}

b64_encode_file() {
  if command -v base64 >/dev/null 2>&1; then
    base64 "$1" | tr -d '\n'
  elif command -v openssl >/dev/null 2>&1; then
    openssl base64 -A -in "$1"
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import sys,base64; sys.stdout.write(base64.b64encode(open(sys.argv[1],"rb").read()).decode())' "$1"
  elif command -v node >/dev/null 2>&1; then
    node -e 'process.stdout.write(require("fs").readFileSync(process.argv[1]).toString("base64"))' "$1"
  else
    err "没有 base64/openssl/python3/node，无法生成 sub.txt"
    return 1
  fi
}

# 生成一个不存在的随机文件名（6 位小写字母+数字）
random_name() {
  local n
  while :; do
    n="${FILE_PATH}/$(head /dev/urandom | tr -dc a-z0-9 | head -c6)"
    [ -e "$n" ] || { echo "$n"; return 0; }
  done
}

# 下载单个二进制（或复用上次缓存并随机改名），结果路径放进 ACQUIRED_PATH
acquire_plain() {
  local name="$1" url="$2"
  local saved="${FILE_PATH}/.${name}.path" old="" new=""
  [ -f "$saved" ] && old=$(cat "$saved")
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ -n "$old" ] && [ -s "$old" ] && [ -x "$old" ]; then
    new="$(random_name)"
    mv "$old" "$new"
    chmod +x "$new"
    log "[缓存] $name 跳过下载，复用上次文件并改名: $old -> $new"
  else
    new="$(random_name)"
    download_file "$url" "$new" || return 1
    chmod +x "$new"
    log "下载 $name 完成"
  fi
  printf '%s' "$new" > "$saved"
  ACQUIRED_PATH="$new"
  return 0
}

# sshx 是 tar.gz 包：下载后解出里面的 sshx 二进制，同样走缓存+随机改名
acquire_sshx() {
  local url="$1"
  local saved="${FILE_PATH}/.sshx.path" old="" new="" tmpdir tmp_tar
  [ -f "$saved" ] && old=$(cat "$saved")
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ -n "$old" ] && [ -s "$old" ] && [ -x "$old" ]; then
    new="$(random_name)"
    mv "$old" "$new"
    chmod +x "$new"
    log "[缓存] sshx 跳过下载，复用上次文件并改名: $old -> $new"
    printf '%s' "$new" > "$saved"
    ACQUIRED_PATH="$new"
    return 0
  fi
  tmp_tar="${FILE_PATH}/.sshx-download.tar.gz"
  tmpdir="${FILE_PATH}/.sshx-extract"
  download_file "$url" "$tmp_tar" || return 1
  rm -rf "$tmpdir"; mkdir -p "$tmpdir"
  if command -v tar >/dev/null 2>&1; then
    tar -xzf "$tmp_tar" -C "$tmpdir" sshx 2>/dev/null || { err "sshx 压缩包解压失败"; rm -f "$tmp_tar"; return 1; }
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import sys,tarfile; t=tarfile.open(sys.argv[1]); t.extract("sshx", sys.argv[2])' "$tmp_tar" "$tmpdir" || { err "sshx 压缩包解压失败(python3)"; rm -f "$tmp_tar"; return 1; }
  else
    err "没有 tar/python3，无法解压 sshx"
    rm -f "$tmp_tar"
    return 1
  fi
  rm -f "$tmp_tar"
  [ -s "$tmpdir/sshx" ] || { err "sshx 压缩包里没有 sshx 二进制"; return 1; }
  new="$(random_name)"
  mv "$tmpdir/sshx" "$new"
  rm -rf "$tmpdir"
  chmod +x "$new"
  log "下载 sshx 完成"
  printf '%s' "$new" > "$saved"
  ACQUIRED_PATH="$new"
  return 0
}

# sing-box 下载：官方 GitHub 为主，第三方镜像兜底。
# 缓存带来源标记（.sing-box.src）：标记和想要的官方版本一致才复用缓存，
# 避免老机器一直复用镜像版 1.12.12 不升级；官方下不到时先复用任何旧缓存，
# 旧缓存也没有才现下镜像版。
acquire_singbox() {
  local garch="$1" mirror_url="$2"
  local saved="${FILE_PATH}/.sing-box.path" marker="${FILE_PATH}/.sing-box.src"
  local old="" want="official-${SB_VERSION}" have_src=""
  [ -f "$saved" ] && old=$(cat "$saved")
  [ -f "$marker" ] && have_src=$(cat "$marker")
  local cache_ok=0
  [ -n "$old" ] && [ -s "$old" ] && [ -x "$old" ] && cache_ok=1

  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ "$cache_ok" = "1" ] && [ "$have_src" = "$want" ]; then
    local new; new="$(random_name)"
    mv "$old" "$new"; chmod +x "$new"
    log "[缓存] sing-box 跳过下载，复用官方版 $SB_VERSION 并改名"
    printf '%s' "$new" > "$saved"
    ACQUIRED_PATH="$new"; return 0
  fi

  # --- 主源：官方 GitHub Release（tar.gz，解压找里面的 sing-box）---
  local ourl="https://github.com/SagerNet/sing-box/releases/download/v${SB_VERSION}/sing-box-${SB_VERSION}-linux-${garch}.tar.gz"
  local tmp_tar="${FILE_PATH}/.sb-download.tar.gz" tmpdir="${FILE_PATH}/.sb-extract"
  if download_file "$ourl" "$tmp_tar"; then
    rm -rf "$tmpdir"; mkdir -p "$tmpdir"
    if tar -xzf "$tmp_tar" -C "$tmpdir" 2>/dev/null || python3 -c 'import sys,tarfile; tarfile.open(sys.argv[1]).extractall(sys.argv[2])' "$tmp_tar" "$tmpdir" 2>/dev/null; then
      local found=""
      found=$(find "$tmpdir" -type f -name sing-box 2>/dev/null | head -n 1)
      if [ -n "$found" ] && [ -s "$found" ]; then
        local new2; new2="$(random_name)"
        mv "$found" "$new2"; chmod +x "$new2"
        rm -rf "$tmpdir"; rm -f "$tmp_tar"
        if "$new2" version >/dev/null 2>&1; then
          [ -n "$old" ] && [ "$old" != "$new2" ] && rm -f "$old"
          printf '%s' "$new2" > "$saved"; printf '%s' "$want" > "$marker"
          log "下载 sing-box 完成（官方 v${SB_VERSION}）"
          ACQUIRED_PATH="$new2"; return 0
        fi
        rm -f "$new2"
      fi
    fi
    rm -rf "$tmpdir"; rm -f "$tmp_tar"
  fi
  warn "[sing-box] 官方源下载失败，退回镜像源"

  # --- 兜底 1：有任何旧缓存就先复用（不管之前是官方还是镜像）---
  if [ "$cache_ok" = "1" ]; then
    local new3; new3="$(random_name)"
    mv "$old" "$new3"; chmod +x "$new3"
    log "[缓存] sing-box 复用旧缓存并改名（来源: ${have_src:-未知}）"
    printf '%s' "$new3" > "$saved"
    ACQUIRED_PATH="$new3"; return 0
  fi

  # --- 兜底 2：现下镜像版裸二进制 ---
  [ -n "$mirror_url" ] || return 1
  local new4; new4="$(random_name)"
  download_file "$mirror_url" "$new4" || return 1
  chmod +x "$new4"
  "$new4" version >/dev/null 2>&1 || { rm -f "$new4"; return 1; }
  printf '%s' "$new4" > "$saved"; printf '%s' "mirror" > "$marker"
  log "下载 sing-box 完成（镜像源）"
  ACQUIRED_PATH="$new4"; return 0
}

# ================== UUID / Reality 密钥 / 证书（全部只生成一次）==================
load_uuid() {
  local uuid_file="${FILE_PATH}/uuid.txt"
  if [ -f "$uuid_file" ]; then
    UUID=$(cat "$uuid_file")
    warn "[UUID] 复用固定 UUID: $UUID"
  else
    UUID=$(cat /proc/sys/kernel/random/uuid)
    printf '%s' "$UUID" > "$uuid_file"
    chmod 600 "$uuid_file"
    log "[UUID] 首次生成并永久保存: $UUID"
  fi
}

load_reality_key() {
  local key_file="${FILE_PATH}/key.txt" output
  if [ -f "$key_file" ]; then
    warn "[密钥] 检测到已有 Reality 密钥，复用..."
    private_key=$(grep "PrivateKey:" "$key_file" | awk '{print $2}')
    public_key=$(grep "PublicKey:" "$key_file" | awk '{print $2}')
  else
    log "[密钥] 首次生成 Reality 密钥对..."
    output=$("$BIN_SB" generate reality-keypair)
    printf '%s\n' "$output" > "$key_file"
    chmod 600 "$key_file"
    private_key=$(printf '%s' "$output" | awk '/PrivateKey:/ {print $2}')
    public_key=$(printf '%s' "$output" | awk '/PublicKey:/ {print $2}')
    log "[密钥] 密钥已保存，重启后保持不变"
  fi
  if [ -z "$private_key" ] || [ -z "$public_key" ]; then
    err "[密钥] Reality 密钥读取失败（key.txt 损坏？），无法启动"
    exit 1
  fi
}

# 证书：已有就复用；没有才生成。有 openssl 用 openssl；没有就用 sing-box
# 自带的 generate tls-keypair 现场生成一把全新密钥 —— 绝不用写死的共享私钥。
ensure_cert() {
  local cert="${FILE_PATH}/cert.pem" key="${FILE_PATH}/private.key" out
  if [ -s "$cert" ] && [ -s "$key" ]; then
    warn "[证书] 检测到已有证书，复用..."
    chmod 600 "$key"
    return 0
  fi
  log "[证书] 首次生成自签证书..."
  if command -v openssl >/dev/null 2>&1; then
    openssl ecparam -genkey -name prime256v1 -out "$key" 2>/dev/null
    openssl req -new -x509 -days 3650 -key "$key" -out "$cert" -subj "/CN=bing.com" 2>/dev/null
  else
    out=$("$BIN_SB" generate tls-keypair bing.com -m 120 2>/dev/null)
    printf '%s\n' "$out" | awk '/-----BEGIN .*PRIVATE KEY-----/{f=1} f{print} /-----END .*PRIVATE KEY-----/{f=0}' > "$key"
    printf '%s\n' "$out" | awk '/-----BEGIN CERTIFICATE-----/{f=1} f{print} /-----END CERTIFICATE-----/{f=0}' > "$cert"
  fi
  if [ ! -s "$key" ] || [ ! -s "$cert" ]; then
    err "[证书] 证书生成失败（openssl 和 sing-box tls-keypair 都不可用），无法启动"
    exit 1
  fi
  chmod 600 "$key"
  log "[证书] 证书已保存，重启后保持不变"
}

# Argo 的 WS 路径：/argo-<UUID 前 8 位>，每台机器不同、重启不变
argo_path() { printf '/argo-%s' "$(printf '%s' "$UUID" | cut -c1-8)"; }

# ================== 生成 config.json ==================
gen_config() {
  local inbounds=""
  if port_enabled TUIC_PORT "$TUIC_PORT"; then
    inbounds="${inbounds}{
      \"type\": \"tuic\",
      \"listen\": \"::\",
      \"listen_port\": $TUIC_PORT,
      \"users\": [{\"uuid\": \"$UUID\", \"password\": \"$UUID\"}],
      \"congestion_control\": \"bbr\",
      \"tls\": {\"enabled\": true, \"alpn\": [\"h3\"], \"certificate_path\": \"${FILE_PATH}/cert.pem\", \"key_path\": \"${FILE_PATH}/private.key\"}
    },"
  fi
  if port_enabled HY2_PORT "$HY2_PORT"; then
    inbounds="${inbounds}{
      \"type\": \"hysteria2\",
      \"listen\": \"::\",
      \"listen_port\": $HY2_PORT,
      \"users\": [{\"password\": \"$UUID\"}],
      \"masquerade\": \"https://bing.com\",
      \"tls\": {\"enabled\": true, \"alpn\": [\"h3\"], \"certificate_path\": \"${FILE_PATH}/cert.pem\", \"key_path\": \"${FILE_PATH}/private.key\"}
    },"
  fi
  if port_enabled REALITY_PORT "$REALITY_PORT"; then
    inbounds="${inbounds}{
      \"type\": \"vless\",
      \"listen\": \"::\",
      \"listen_port\": $REALITY_PORT,
      \"users\": [{\"uuid\": \"$UUID\", \"flow\": \"xtls-rprx-vision\"}],
      \"tls\": {
        \"enabled\": true,
        \"server_name\": \"www.nazhumi.com\",
        \"reality\": {
          \"enabled\": true,
          \"handshake\": {\"server\": \"www.nazhumi.com\", \"server_port\": 443},
          \"private_key\": \"$private_key\",
          \"short_id\": [\"\"]
        }
      }
    },"
  fi
  if [ "$ARGO_ON" = "1" ]; then
    # Argo 的 VLESS+WS 入站：只听本机，TLS 在 CF 边缘终结，本地不配证书
    inbounds="${inbounds}{
      \"type\": \"vless\",
      \"listen\": \"127.0.0.1\",
      \"listen_port\": $ARGO_PORT,
      \"users\": [{\"uuid\": \"$UUID\"}],
      \"transport\": {\"type\": \"ws\", \"path\": \"$(argo_path)\", \"max_early_data\": 2560, \"early_data_header_name\": \"Sec-WebSocket-Protocol\"}
    },"
  fi
  inbounds="${inbounds%,}"
  cat > "$CONFIG_FILE" <<EOF
{
  "log": { "disabled": true },
  "inbounds": [$inbounds],
  "outbounds": [{"type": "direct"}]
}
EOF
  chmod 600 "$CONFIG_FILE"
}

# ================== 生成订阅（用全局 CUR_IP）==================
# 链接先拼到内存变量 LINKS_TEXT，推送直接从内存发；
# 非安静模式才另外落盘 list.txt/sub.txt（安静模式不生成这两个文件）
LINKS_TEXT=""
gen_links() {
  LINKS_TEXT=""
  # IPv6 地址进链接必须加方括号：[2400:xxxx::1]:端口；IPv4 原样
  local host="$CUR_IP"
  case "$CUR_IP" in *:*) host="[${CUR_IP}]" ;; esac
  if port_enabled TUIC_PORT "$TUIC_PORT"; then
    LINKS_TEXT="${LINKS_TEXT}tuic://${UUID}:${UUID}@${host}:${TUIC_PORT}?sni=www.bing.com&alpn=h3&congestion_control=bbr&allowInsecure=1#TUIC-${ISP}
"
  fi
  if port_enabled HY2_PORT "$HY2_PORT"; then
    LINKS_TEXT="${LINKS_TEXT}hysteria2://${UUID}@${host}:${HY2_PORT}/?sni=www.bing.com&insecure=1#Hysteria2-${ISP}
"
  fi
  if port_enabled REALITY_PORT "$REALITY_PORT"; then
    LINKS_TEXT="${LINKS_TEXT}vless://${UUID}@${host}:${REALITY_PORT}?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.nazhumi.com&fp=firefox&pbk=${public_key}&type=tcp#Reality-${ISP}
"
  fi
  if [ "$ARGO_ON" = "1" ] && [ -n "$ARGO_HOST" ]; then
    # Argo 链接走 CF 边缘 443：域名/主机/SNI 都是隧道域名。
    # 注意路径不能带 ?ed=2560（那是 Xray 的玩法）：sing-box 服务端按全路径
    # 精确匹配，带查询串会 bad path 404（实测）。sing-box 的早数据走
    # Sec-WebSocket-Protocol 头，入站已配 max_early_data，不靠链接参数。
    local enc_path
    enc_path=$(printf '%s' "$(argo_path)" | sed -e 's|/|%2F|g')
    LINKS_TEXT="${LINKS_TEXT}vless://${UUID}@${CFIP:-$ARGO_HOST}:443?encryption=none&security=tls&sni=${ARGO_HOST}&fp=firefox&type=ws&host=${ARGO_HOST}&path=${enc_path}#Argo-${ISP}
"
  fi
  [ -n "$LINKS_TEXT" ] || return 1
  if [ "$QUIET_MODE" != "1" ]; then
    printf '%s' "$LINKS_TEXT" > "$LIST_FILE"
    chmod 600 "$LIST_FILE"
    b64_encode_file "$LIST_FILE" > "$SUB_FILE" || return 1
    chmod 600 "$SUB_FILE"
  fi
  return 0
}

# ================== 推送到 cf-node-hub ==================
push_payload() {
  local items="" line
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    items="$items,\"$(json_escape "$line")\""
  done <<< "$LINKS_TEXT"
  printf '{"source":"%s","links":[%s]}' "$(json_escape "$SOURCE_NAME")" "${items#,}"
}

# 推送失败只警告，绝不拖死代理
push_links() {
  [ "$PUSH_ON" = "1" ] || return 0
  local payload resp try=1
  payload=$(push_payload)
  while [ $try -le 3 ]; do
    resp=$(http_post_json "${PUSH_HUB}/push" "$PUSH_TOKEN" "$payload") && case "$resp" in
      *'"ok":true'*) log "[推送] 已推送 [$SOURCE_NAME] 节点到 cf-node-hub"; return 0 ;;
    esac
    warn "[推送] 第 $try 次失败: ${resp:-无响应}"
    try=$((try + 1)); sleep 3
  done
  warn "[推送] 推送失败（已重试 3 次），不影响代理运行，下个周期再试"
  return 0
}

# sshx 链接上报到面板（POST /sshx，存进服务器卡片的 SSHX 区块）
post_sshx() {
  local sshx_url="$1" payload resp try=1
  [ "$PUSH_ON" = "1" ] || return 0
  [ -n "$sshx_url" ] || return 0
  payload="{\"source\":\"$(json_escape "$SOURCE_NAME")\",\"url\":\"$(json_escape "$sshx_url")\"}"
  while [ $try -le 3 ]; do
    resp=$(http_post_json "${PUSH_HUB}/sshx" "$PUSH_TOKEN" "$payload") && case "$resp" in
      *'"ok":true'*) log "[sshx] 链接已上报面板: $sshx_url"; return 0 ;;
    esac
    warn "[sshx] 第 $try 次上报失败: ${resp:-无响应}"
    try=$((try + 1)); sleep 3
  done
  if [ "$QUIET_MODE" = "1" ]; then
    warn "[sshx] 链接上报失败（安静模式不存本地文件，下个周期重试）"
  else
    warn "[sshx] 链接上报失败（不影响使用，本地 sshx.txt 里有）"
  fi
  return 0
}

# 从 sshx 日志里抓会话链接：必须等链接后面的边界字符写进文件才认，
# 避免输出还没写完时先抓到半截链接上报（和 JS/PY 版同口径，2026-12-10）
parse_sshx_url() {
  [ -f "$1" ] || return 0
  grep -oE 'https://sshx\.io/s/[A-Za-z0-9]+#[A-Za-z0-9]+[^A-Za-z0-9]' "$1" 2>/dev/null | head -n 1 | sed -e 's/.$//'
}

# ================== 进程管理 ==================
stop_pid() {
  local pid="$1" i=0
  pid_alive "$pid" || return 0
  kill "$pid" 2>/dev/null || true
  while [ $i -lt 5 ]; do
    pid_alive "$pid" || return 0
    sleep 1; i=$((i + 1))
  done
  kill -9 "$pid" 2>/dev/null || true
}

cleanup() {
  trap - EXIT INT TERM
  stop_pid "$SSHX_PID"
  stop_pid "$KOMARI_PID"
  stop_pid "$ARGO_PID"
  stop_pid "$SINGBOX_PID"
  exit 0
}

start_singbox() {
  local initial="${1:-0}"
  if [ "$SB_HAS_CHECK" = "1" ]; then
    local check_out="${FILE_PATH}/check.log"
    [ "$QUIET_MODE" = "1" ] && check_out=$(mktemp)   # 安静模式：校验输出用临时文件，用完即删
    if ! "$BIN_SB" check -c "$CONFIG_FILE" > "$check_out" 2>&1; then
      err "[sing-box] 配置校验失败:"
      cat "$check_out" >&2
      [ "$QUIET_MODE" = "1" ] && rm -f "$check_out"
      [ "$initial" = "1" ] && exit 1
      return 1
    fi
    [ "$QUIET_MODE" = "1" ] && rm -f "$check_out"
  fi
  "$BIN_SB" run -c "$CONFIG_FILE" >> "$SB_LOG" 2>&1 &
  SINGBOX_PID=$!
  sleep 2
  if ! pid_alive "$SINGBOX_PID"; then
    err "[sing-box] 启动后进程已退出，最后日志:"
    tail -n 20 "$SB_LOG" >&2 2>/dev/null
    SINGBOX_PID=""
    [ "$initial" = "1" ] && exit 1
    return 1
  fi
  log "[sing-box] 已启动 PID=$SINGBOX_PID"
  return 0
}

start_komari() {
  [ "$KOMARI_ON" = "1" ] && [ -n "$BIN_KOMARI" ] || return 0
  local -a kargs=(-e "$KOMARI_SERVER" --disable-auto-update)
  if [ "$KOMARI_MODE" = "auto" ]; then
    # 自动发现：不用 -t，Agent 首次启动拿密钥向面板注册，身份存 auto-discovery.json，
    # 之后靠它认自己（这文件别删，删了会重新注册出一台新节点）
    kargs+=(--auto-discovery "$KOMARI_AD_KEY")
  else
    kargs+=(-t "$KOMARI_TOKEN")
  fi
  # 在 .npm 里启动：自动发现的身份文件无论按工作目录还是按程序目录存，都落在 .npm 里不丢
  ( cd "$FILE_PATH" && exec "$BIN_KOMARI" "${kargs[@]}" ) >> "$KOMARI_LOG" 2>&1 &
  KOMARI_PID=$!
  sleep 2
  if pid_alive "$KOMARI_PID"; then
    log "[Komari] 已启动 PID=$KOMARI_PID -> $KOMARI_SERVER"
  else
    warn "[Komari] 启动后进程已退出，看日志 $KOMARI_LOG"
    KOMARI_PID=""
  fi
  return 0
}

sshx_shell() {
  if [ -x /bin/bash ]; then echo /bin/bash
  elif [ -n "${SHELL:-}" ]; then echo "$SHELL"
  else echo /bin/sh; fi
}

start_sshx() {
  [ "$SSHX_ON" = "1" ] && [ -n "$BIN_SSHX" ] || return 0
  : > "$SSHX_LOG"
  "$BIN_SSHX" -q --shell "$(sshx_shell)" >> "$SSHX_LOG" 2>&1 &
  SSHX_PID=$!
  SSHX_URL=""
  local i=0 url=""
  while [ $i -lt 30 ]; do
    pid_alive "$SSHX_PID" || break
    url=$(parse_sshx_url "$SSHX_LOG")
    [ -n "$url" ] && break
    sleep 1; i=$((i + 1))
  done
  if [ -n "$url" ]; then
    SSHX_URL="$url"
    if [ "$QUIET_MODE" != "1" ]; then
      printf '%s\n' "$url" > "$SSHX_FILE"
      chmod 600 "$SSHX_FILE"
    fi
    # 安静模式：链接已进内存并即将上报，临时输出文件立刻删（进程句柄不受影响）
    [ "$QUIET_MODE" = "1" ] && rm -f "$SSHX_LOG"
    log "[sshx] 已启动 PID=$SSHX_PID 链接: $url"
    post_sshx "$url"
  else
    warn "[sshx] 30 秒内没抓到链接（进程退出或网络不通），看日志 $SSHX_LOG"
  fi
  return 0
}

# 从 cloudflared 输出里抓临时隧道域名（只要主机名，不要 https:// 前缀）。
# 真临时域名是多单词连字符形式，要求标签至少含一个连字符，
# 排除 api.trycloudflare.com（建隧道 API 地址，无连字符）
parse_argo_domain() {
  [ -f "$1" ] || return 0
  grep -oE 'https://[a-z0-9]+(-[a-z0-9]+)+\.trycloudflare\.com' "$1" 2>/dev/null | head -n 1 | sed -e 's|https://||'
}

# 等临时域名出现（最多 $1 秒），抓到写进 ARGO_HOST；安静模式抓到即删抓取文件
argo_wait_domain() {
  local secs="$1" cap="$2" i=0 d=""
  while [ $i -lt "$secs" ]; do
    pid_alive "$ARGO_PID" || return 1
    d=$(parse_argo_domain "$cap")
    [ -n "$d" ] && break
    sleep 1; i=$((i + 1))
  done
  [ -n "$d" ] || return 1
  ARGO_HOST="$d"
  [ "$QUIET_MODE" = "1" ] && rm -f "$cap"
  return 0
}

# 临时隧道抓域名用的文件：安静模式走内存盘临时文件，非安静模式就是日志文件
argo_cap_file() {
  if [ "$QUIET_MODE" = "1" ]; then printf '%s' "$ARGO_TMP_LOG"; else printf '%s' "$ARGO_LOG"; fi
}

start_argo() {
  [ "$ARGO_ON" = "1" ] && [ -n "$BIN_ARGO" ] || return 0
  if [ "$ARGO_MODE" = "fixed" ]; then
    "$BIN_ARGO" tunnel --edge-ip-version auto --no-autoupdate run --token "$ARGO_AUTH" >> "$ARGO_LOG" 2>&1 &
    ARGO_PID=$!
    sleep 2
    if pid_alive "$ARGO_PID"; then
      log "[Argo] 固定隧道已启动 PID=$ARGO_PID 域名: $ARGO_DOMAIN"
    else
      warn "[Argo] cloudflared 启动后进程已退出，看日志 $ARGO_LOG"
      ARGO_PID=""
    fi
  else
    local cap; cap=$(argo_cap_file)
    : > "$cap"
    "$BIN_ARGO" tunnel --edge-ip-version auto --no-autoupdate --protocol http2 --url "http://localhost:${ARGO_PORT}" >> "$cap" 2>&1 &
    ARGO_PID=$!
    if argo_wait_domain 30 "$cap"; then
      log "[Argo] 临时隧道已启动 PID=$ARGO_PID 域名: $ARGO_HOST"
    else
      warn "[Argo] 30 秒内没抓到临时域名（进程退出或网络不通），主循环会补抓/重拉"
    fi
  fi
  return 0
}

health_check() {
  if ! pid_alive "$SINGBOX_PID"; then
    warn "[保活] sing-box 不在了，重新拉起"
    start_singbox 0 || warn "[保活] sing-box 拉起失败，下一分钟再试"
  fi
  if [ "$KOMARI_ON" = "1" ] && [ -n "$BIN_KOMARI" ] && ! pid_alive "$KOMARI_PID"; then
    warn "[保活] Komari Agent 不在了，重新拉起"
    start_komari
  fi
  if [ "$SSHX_ON" = "1" ] && [ -n "$BIN_SSHX" ]; then
    if ! pid_alive "$SSHX_PID"; then
      warn "[保活] sshx 不在了，重新拉起（链接会变，自动更新并上报）"
      start_sshx
    elif [ -z "$SSHX_URL" ]; then
      local u
      u=$(parse_sshx_url "$SSHX_LOG")
      if [ -n "$u" ]; then
        SSHX_URL="$u"
        if [ "$QUIET_MODE" != "1" ]; then
          printf '%s\n' "$u" > "$SSHX_FILE"
          chmod 600 "$SSHX_FILE"
        fi
        [ "$QUIET_MODE" = "1" ] && rm -f "$SSHX_LOG"
        log "[sshx] 补抓到链接: $u"
        post_sshx "$u"
      fi
    fi
  fi
  if [ "$ARGO_ON" = "1" ] && [ -n "$BIN_ARGO" ]; then
    if ! pid_alive "$ARGO_PID"; then
      warn "[保活] cloudflared 不在了，重新拉起（临时隧道域名会变，自动更新并推送）"
      local old_host="$ARGO_HOST"
      [ "$ARGO_MODE" = "temp" ] && ARGO_HOST=""
      start_argo
      if [ -n "$ARGO_HOST" ] && [ "$ARGO_HOST" != "$old_host" ]; then
        log "[Argo] 域名已更新 ${old_host:-无} -> $ARGO_HOST，重新生成链接并推送"
        gen_links && push_links
      fi
    elif [ "$ARGO_MODE" = "temp" ] && [ -z "$ARGO_HOST" ]; then
      # 进程还活着但启动时没抓到域名：补抓，抓到就补推一次
      if argo_wait_domain 5 "$(argo_cap_file)"; then
        log "[Argo] 补抓到临时域名: $ARGO_HOST"
        gen_links && push_links
      fi
    fi
  fi
}

full_restart() {
  log "[定时重启] 到点，全量重启 sing-box / Komari / sshx / cloudflared"
  stop_pid "$SSHX_PID"; SSHX_PID=""
  stop_pid "$KOMARI_PID"; KOMARI_PID=""
  stop_pid "$ARGO_PID"; ARGO_PID=""
  stop_pid "$SINGBOX_PID"; SINGBOX_PID=""
  [ "$ARGO_MODE" = "temp" ] && ARGO_HOST=""
  local new_ip=""
  if new_ip=$(get_public_ip); then
    CUR_IP="$new_ip"
  else
    warn "[定时重启] 取 IP 失败，沿用旧 IP $CUR_IP"
  fi
  fetch_isp
  start_singbox 0 || warn "[定时重启] sing-box 拉起失败，主循环会继续重试"
  start_komari
  start_sshx
  start_argo
  gen_links || warn "[定时重启] 链接重新生成失败，沿用旧链接"
  push_links
}

# 每天全量重启的分钟偏移：按机器名哈希取 0~20，避免所有机器同一秒重启
daily_offset() {
  local h=0
  if command -v cksum >/dev/null 2>&1; then
    h=$(printf '%s' "$SOURCE_NAME" | cksum | awk '{print $1}')
  fi
  echo $(( ${h:-0} % 21 ))
}

# ================== 主流程 ==================
main() {
  # 安静模式从第一行就生效：例行日志全程不输出，终端只留 [主循环] 一行
  [ "$QUIET_MODE" = "1" ] && QUIET_ACTIVE=1
  resolve_source

  # --- 智能开关：填了才跑，不填不跑 ---
  [ -n "$PUSH_TOKEN" ] && PUSH_ON=1
  if [ -n "$KOMARI_SERVER" ] && [ -n "$KOMARI_TOKEN" ]; then
    KOMARI_ON=1; KOMARI_MODE="token"
    [ -n "$KOMARI_AD_KEY" ] && warn "[Komari] TOKEN 和自动发现密钥都填了，优先用 TOKEN，自动发现不生效"
  elif [ -n "$KOMARI_SERVER" ] && [ -n "$KOMARI_AD_KEY" ]; then
    KOMARI_ON=1; KOMARI_MODE="auto"
  elif [ -n "$KOMARI_SERVER" ] || [ -n "$KOMARI_TOKEN" ] || [ -n "$KOMARI_AD_KEY" ]; then
    warn "[Komari] KOMARI_SERVER 必填，且要再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一，没配全，跳过 Komari"
  fi
  [ "$SSHX_ENABLE" = "1" ] && SSHX_ON=1
  if [ -n "$ARGO_AUTH" ] && [ -n "$ARGO_DOMAIN" ]; then
    ARGO_ON=1; ARGO_MODE="fixed"; ARGO_HOST="$ARGO_DOMAIN"
  elif [ -n "$ARGO_AUTH" ] || [ -n "$ARGO_DOMAIN" ]; then
    warn "[Argo] ARGO_AUTH 和 ARGO_DOMAIN 要一起填，只填一个，固定隧道不生效"
    [ "$ARGO_TEMP" = "1" ] && { ARGO_ON=1; ARGO_MODE="temp"; }
  elif [ "$ARGO_TEMP" = "1" ]; then
    ARGO_ON=1; ARGO_MODE="temp"
  fi

  validate_ports
  trap cleanup EXIT INT TERM

  log "[启动] 机器名=$SOURCE_NAME 推送=$([ $PUSH_ON = 1 ] && echo 开 || echo 关) Komari=$([ $KOMARI_ON = 1 ] && echo 开 || echo 关) sshx=$([ $SSHX_ON = 1 ] && echo 开 || echo 关) Argo=$([ $ARGO_ON = 1 ] && echo "开($ARGO_MODE)" || echo 关)"

  # --- 架构检测 & 下载 sing-box（官方 GitHub 为主、镜像兜底）---
  local ARCH GARCH="" MIRROR_URL=""
  ARCH=$(uname -m)
  case "$ARCH" in
    x86_64|amd64) GARCH="amd64"; MIRROR_URL="https://amd64.ssss.nyc.mn/sb" ;;
    aarch64|arm64) GARCH="arm64"; MIRROR_URL="https://arm64.ssss.nyc.mn/sb" ;;
    armv7l) GARCH="armv7" ;;
    armv6l) GARCH="armv6" ;;
    armv5*) GARCH="armv5" ;;
    s390x) GARCH="s390x"; MIRROR_URL="https://s390x.ssss.nyc.mn/sb" ;;
    i386|i686) GARCH="386" ;;
    loongarch64) GARCH="loong64" ;;
    riscv64) GARCH="riscv64" ;;
    *) err "不支持的架构: $ARCH"; exit 1 ;;
  esac
  acquire_singbox "$GARCH" "$MIRROR_URL" || { err "sing-box 下载失败（官方和镜像都不可用），无法启动"; exit 1; }
  BIN_SB="$ACQUIRED_PATH"
  "$BIN_SB" check --help > /dev/null 2>&1 && SB_HAS_CHECK=1

  load_uuid
  load_reality_key
  ensure_cert

  # --- 取公网 IP（v4 优先、v6 兜底）：拿不到直接报错，不再生成死链接 ---
  if ! CUR_IP=$(get_public_ip); then
    err "[IP] 取不到公网 IP（IPv4、IPv6 都失败），请检查网络后再运行"
    exit 1
  fi
  case "$CUR_IP" in
    *:*) log "[IP] 当前公网 IPv6: $CUR_IP" ;;
    *) log "[IP] 当前公网 IPv4: $CUR_IP" ;;
  esac
  fetch_isp

  # --- 下载 cloudflared（官方 GitHub Release 裸二进制；s390x 等无构建的架构跳过 Argo）---
  if [ "$ARGO_ON" = "1" ]; then
    local aarch=""
    case "$ARCH" in
      x86_64|amd64) aarch="amd64" ;;
      aarch64|arm64) aarch="arm64" ;;
      armv7l|armv6l|arm*) aarch="arm" ;;
      i386|i686) aarch="386" ;;
      *) aarch="" ;;
    esac
    if [ -z "$aarch" ]; then
      warn "[Argo] 架构 $ARCH 没有官方 cloudflared 构建，跳过 Argo"
      ARGO_ON=0
    elif acquire_plain "cloudflared" "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${aarch}"; then
      BIN_ARGO="$ACQUIRED_PATH"
    else
      warn "[Argo] cloudflared 下载失败，跳过 Argo（不影响其他节点）"
      ARGO_ON=0
    fi
  fi

  gen_config

  # --- 下载 Komari Agent（官方 GitHub Release，单文件二进制）---
  if [ "$KOMARI_ON" = "1" ]; then
    local karch=""
    case "$ARCH" in
      aarch64|arm64) karch="arm64" ;;
      x86_64|amd64) karch="amd64" ;;
      armv7l|armv6l|arm*) karch="arm" ;;
      i386|i686) karch="386" ;;
      loongarch64) karch="loong64" ;;
      *) karch="" ;;
    esac
    if [ -z "$karch" ]; then
      warn "[Komari] 架构 $ARCH 没有官方 Agent 二进制，跳过 Komari"
    elif acquire_plain "komari" "https://github.com/komari-monitor/komari-agent/releases/latest/download/komari-agent-linux-${karch}"; then
      BIN_KOMARI="$ACQUIRED_PATH"
    else
      warn "[Komari] Agent 下载失败，跳过 Komari（不影响代理）"
    fi
  fi

  # --- 下载 sshx（官方分发地址，就是 sshx.io/get 安装脚本用的 S3 地址；
  #     GitHub Release 本身不带二进制附件）。s390x 等架构没有构建，跳过。---
  if [ "$SSHX_ON" = "1" ]; then
    local sarch=""
    case "$ARCH" in
      x86_64|amd64) sarch="x86_64-unknown-linux-musl" ;;
      aarch64|arm64) sarch="aarch64-unknown-linux-musl" ;;
      armv7l) sarch="armv7-unknown-linux-musleabihf" ;;
      armv6l) sarch="arm-unknown-linux-musleabihf" ;;
      *) sarch="" ;;
    esac
    if [ -z "$sarch" ]; then
      warn "[sshx] 架构 $ARCH 没有官方 sshx 构建，跳过 sshx"
    elif acquire_sshx "https://s3.amazonaws.com/sshx/sshx-${sarch}.tar.gz"; then
      BIN_SSHX="$ACQUIRED_PATH"
    else
      warn "[sshx] 下载失败，跳过 sshx（不影响代理）"
    fi
  fi

  # --- 启动全部服务（Argo 要在生成链接之前：临时隧道的域名靠它抓）---
  start_singbox 1
  start_komari
  start_sshx
  start_argo
  gen_links || warn "[启动] 暂时没有可用链接（临时隧道域名未就绪时主循环会补推）"
  if [ "$QUIET_MODE" != "1" ] && [ -n "$LINKS_TEXT" ]; then
    printf '%s' "$LINKS_TEXT"
    log "${SUB_FILE} 已保存"
  fi
  push_links

  # --- 前台主循环：30 秒一跳，每分钟验活、每小时推送、每天 05:0x 全量重启 ---
  local now last_health=0 last_push last_day=-1 offset
  last_push=$(date +%s)
  offset=$(daily_offset)
  RESTART_OFFSET=$offset
  log "[主循环] 运行中：每小时推送一次；每天北京时间 05:$(printf '%02d' "$offset") 全量重启（本机偏移 ${offset} 分钟）"
  enter_quiet
  while true; do
    sleep 30
    now=$(date +%s)

    if [ $((now - last_health)) -ge 60 ]; then
      last_health=$now
      health_check
      refresh_status
    fi

    if [ $((now - last_push)) -ge 3600 ]; then
      last_push=$now
      local new_ip=""
      if new_ip=$(get_public_ip); then
        if [ "$new_ip" != "$CUR_IP" ]; then
          log "[IP] 公网 IP 已变化 $CUR_IP -> $new_ip，重新生成链接"
          CUR_IP="$new_ip"
          fetch_isp
          gen_links || warn "[IP] 链接重新生成失败，沿用旧文件"
        fi
      else
        warn "[IP] 本小时取 IP 失败，沿用旧链接推送（保活心跳）"
      fi
      push_links
    fi

    local bj_ts bj_day bj_h bj_m
    bj_ts=$((now + 28800))
    bj_day=$((bj_ts / 86400))
    bj_h=$(((bj_ts / 3600) % 24))
    bj_m=$(((bj_ts / 60) % 60))
    if [ "$bj_h" -eq 5 ] && [ "$bj_m" -ge "$offset" ] && [ "$bj_day" -ne "$last_day" ]; then
      last_day=$bj_day
      full_restart
      last_push=$(date +%s)
      last_health=$(date +%s)
      refresh_status
    fi
  done
}

if [ "${SBOX_LIB_ONLY:-0}" != "1" ]; then
  main "$@"
fi
