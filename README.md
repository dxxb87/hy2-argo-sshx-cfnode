# argo-node-scripts

三套同功能的节点脚本，适配不同运行环境，统一推送节点到 cf-node-hub 面板，并可选 Komari 探针与 sshx 网页终端。

| 目录 | 入口 | 核心 | 适用环境 |
| --- | --- | --- | --- |
| `shell/` | `sbox-v2.sh` | sing-box（TUIC / Hysteria2 / Reality + Argo VLESS） | VPS、容器、Bot 机器 |
| `xray-argo-js/` | `index.js` | Xray（VLESS / VMess / Trojan 共用一条 Argo 隧道） | 只有 Node 入口的 PaaS |
| `xray-argo-py/` | `app.py` | Xray（同 JS 版） | 只有 Python 入口的 PaaS |

共同点：

- Argo 隧道（固定域名或临时 trycloudflare 域名），没公网端口也能用
- 节点自动推送到 cf-node-hub，临时隧道换域名后自动重推
- 可选 Komari Agent（Token 或自动发现密钥）
- 可选 sshx 网页终端，链接上报面板
- `QUIET_MODE` 安静/日志模式开关（默认安静，只一行状态）
- 每天北京时间 05:00 + 本机偏移全量重启，每分钟验活自拉起

配置：shell 版改脚本顶部配置；JS / Python 版走环境变量（见各自 README 与文件头注释）。仓库内均为干净模板，不含任何真实 token，部署时自行填写。
