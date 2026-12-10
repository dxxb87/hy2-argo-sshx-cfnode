# hy2-argo-sshx-cfnode

五套同功能的节点脚本，适配不同运行环境，统一推送节点到 cf-node-hub 面板，并可选 Komari 探针与 sshx 网页终端。

| 目录 | 入口 | 核心 | 适用环境 |
| --- | --- | --- | --- |
| `shell/` | `sbox-v2.sh` | sing-box（TUIC / Hysteria2 / Reality + Argo VLESS） | VPS、容器、Bot 机器 |
| `singbox-js/` | `index.js` | sing-box（同 shell 版，纯 JS 单文件） | 只有 Node 入口的机器 |
| `singbox-py/` | `app.py` | sing-box（同 shell 版，纯 Python 单文件） | 只有 Python 入口的机器 |
| `xray-argo-js/` | `index.js` | Xray（VLESS / VMess / Trojan 共用一条 Argo 隧道） | 只有 Node 入口的 PaaS |
| `xray-argo-py/` | `app.py` | Xray（同 JS 版） | 只有 Python 入口的 PaaS |

共同点：

- Argo 隧道（固定域名或临时 trycloudflare 域名），没公网端口也能用
- 节点自动推送到 cf-node-hub，临时隧道换域名后自动重推
- 可选 Komari Agent（Token 或自动发现密钥）
- 可选 sshx 网页终端，链接上报面板
- `QUIET_MODE` 安静/日志模式开关（默认安静，只一行状态）
- 每分钟验活自拉起；每天北京时间 05:00 + 本机偏移全量重启

仓库内均为干净模板，不含任何真实 token，部署时自行填写。

## shell 版（sbox-v2.sh）

sing-box 核心：TUIC / Hysteria2 / VLESS Reality 直连 + Argo 一条 VLESS+WS
（sing-box 没有 Xray 的 fallback，三个 WS 协议没法共用一个端口）。
配置改脚本顶部：端口开关、`PUSH_TOKEN`/`PUSH_SOURCE`、Komari、sshx、
`ARGO_TEMP=1` 临时隧道或 `ARGO_AUTH`+`ARGO_DOMAIN` 固定隧道、
`CFIP` 优选地址（同下）、`QUIET_MODE`。
前台运行 `bash sbox-v2.sh`，脚本自己托管全部子进程，无 root/systemd 也能跑。

## sing-box JS / Python 版（singbox-js、singbox-py）

shell 版的纯 JS / 纯 Python 移植，功能全保留：TUIC / Hysteria2 / Reality /
Argo VLESS、推送、Komari、sshx、安静模式、每日重启，环境变量与 shell 版
同名同义（`TUIC_PORT`/`HY2_PORT` 默认 25618/`REALITY_PORT` 端口开关，
`ARGO_TEMP=1` 临时隧道或 `ARGO_AUTH`+`ARGO_DOMAIN` 固定隧道，
`CFIP` 默认优选 `cookiebot.com`，Argo 链接地址处用优选、sni/host 保持隧道域名，显式填空不用优选）。
零依赖：JS 版只用 Node 标准库，Python 版只用标准库（需 Python 3.8+）；
sing-box 官方源下载（`SB_VERSION` 钉版本）+ 镜像兜底，证书和 Reality
密钥用 sing-box 自带命令生成，不依赖 openssl。
另加 `PORT`（默认 3000）健康检查 + `/sub`、`/links` 本地订阅（PaaS 必需）。
注意 TUIC / HY2 是 UDP 入站：平台不给 UDP 端口时这两条链接连不上，
那种环境实际只能用 Argo（+ 分配了 TCP 端口时的 Reality）。

## Xray JS / Python 版（xray-argo-js、xray-argo-py）

Xray 核心，靠 fallback 让 VLESS / VMess / Trojan 三条 Argo 链接共用一个
入口端口、一条隧道；可选一个 Reality 直连。没有 TUIC，HY2 不成熟不用。
零依赖：JS 版只用 Node 标准库，Python 版只用标准库（需 Python 3.8+）。

跑法：平台启动命令 `node index.js`（或 `npm start`）/ `python3 app.py`
（长驻脚本，不是 WSGI），配置全走环境变量：

| 变量 | 说明 |
|---|---|
| `UUID` | 不填自动生成，存 `.npm/uuid.txt` |
| `PUSH_SOURCE` | 本机在 cf-node-hub 面板里的名字，默认主机名 |
| `PUSH_TOKEN` | 面板 token，填了才推送（启动 + 每小时 + 域名变化时） |
| `PUSH_HUB` | 默认 `https://jd.dsb.loc.cc` |
| `ARGO_AUTH` + `ARGO_DOMAIN` | 都填 = 固定隧道；域名在 CF 后台指到 `http://localhost:8001` |
| （不填上面两个） | 自动临时隧道，随机 `*.trycloudflare.com` 域名，每次重启变 |
| `ARGO_PORT` | 隧道入口端口，默认 8001，不用对外映射 |
| `REALITY_PORT` | 填了开 Reality 直连（TCP，要能对外连）；空 = 不开 |
| `REALITY_SNI` | 默认 `www.nazhumi.com` |
| `CFIP` | 链接里用的优选地址，默认 `cookiebot.com`；显式填空 = 不用优选、地址用隧道域名 |
| `KOMARI_SERVER` + `KOMARI_TOKEN` 或 `KOMARI_AD_KEY` | 配全了顺带跑 Komari 探针 |
| `SSHX_ENABLE=1` | 开 sshx 网页终端，链接上报到面板 SSHX 区块 |
| `PORT` | 平台 HTTP 端口：`/` 健康检查，`/sub` 本地订阅（base64），`/links` 明文链接 |
| `QUIET_MODE` | 不填/空/填 `1` = 安静模式（默认）：不打例行日志、不写 `argo.log`，只显示一行 `[主循环]` 状态；填 `0` = 日志模式，排查问题时用 |

行为：

- 首次启动自动下载 Xray（官方 GitHub，可用 `XRAY_VERSION` 钉版本）、cloudflared、
  Komari Agent、sshx（按需），缓存在 `.npm` 并随机改名复用
- 三个 WS 入站只听 `127.0.0.1`（入口 +1/+2/+3 端口），路径固定
  `/vless-argo`、`/vmess-argo`、`/trojan-argo`，链接带 `ed=2560` 早数据
- 子进程挂了自动拉起（秒退退避：3 秒起翻倍、最多 60 秒）
- 安静模式不只是清净，也是防卡死：平台用没人排空的管道捕获输出时，
  日志攒满 64KB 会让主进程卡死、每小时推送全停；不打日志就没有这个坑，
  致命错误仍打印
- `.npm` 目录要持久化：UUID、Reality 密钥、Komari 身份都在里面，清了等于换新机器
- 全开内存约：Node 本体 ~50 MB / Python 本体 ~20–30 MB + Xray ~25 MB +
  cloudflared ~15 MB（+ Komari ~10 MB / sshx ~10 MB）

## 注意

- 临时隧道没有可用性保证（CF 官方说法），长期用请上固定隧道
- Xray 新版会警告 WS / VMess / Trojan 是 deprecated —— 目前仍可用，
  这是这类 Argo 节点的通用形态；哪天 Xray 真移除，再迁 XHTTP
