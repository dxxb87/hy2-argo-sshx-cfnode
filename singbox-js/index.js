'use strict';
/*
 * singbox-js — 纯 JS 版 sing-box 节点脚本（shell 版 sbox-v2.sh 的单文件移植）
 *
 * 分工：
 *   - shell 版 sbox-v2.sh：bash 入口，VPS / 容器 / Bot 机器
 *   - 本 JS 版：Node 入口，功能与 shell 版一致（sing-box 核心，TUIC / HY2 /
 *     Reality 直连 + Argo 一条 VLESS+WS），零 npm 依赖，只用 Node 标准库，
 *     给只有 Node 入口的 PaaS / Bot 平台，或不想依赖 bash 的机器
 *   - xray-argo-js：Xray 核心版，Argo 三协议共存，但没有 TUIC / HY2
 *
 * 全部配置走环境变量，变量名与 shell 版同名同义：
 *   TUIC_PORT      空/0 = 不开 TUIC
 *   HY2_PORT       默认 25618；空/0 = 不开 Hysteria2
 *   REALITY_PORT   空/0 = 不开 VLESS Reality
 *   SB_VERSION     sing-box 版本，默认 1.14.8（官方源钉版本，镜像兜底）
 *   PUSH_HUB       默认 https://jd.dsb.loc.cc
 *   PUSH_TOKEN     cf-node-hub 的 token，填了才推送（启动 + 每小时 + 域名变化时）
 *   PUSH_SOURCE    本机在面板里的名字，空 = 主机名
 *   KOMARI_SERVER  Komari 面板地址；再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一才跑，
 *                  都填时 TOKEN 优先（自动发现身份文件落在 .npm，别删）
 *   SSHX_ENABLE    1 = 开 sshx 网页终端，链接上报面板 SSHX 区块
 *   ARGO_TEMP      1 = 临时隧道（随机 *.trycloudflare.com，每次重启变）
 *                  （布尔开关在代码配置段直接改数字：1=开、0=关；环境变量填了 1/0 时听环境变量的，没填才看代码，同 shell 版）
 *   ARGO_AUTH + ARGO_DOMAIN  都填 = 固定隧道（优先于临时），
 *                  域名在 CF 后台指到 http://localhost:8001
 *   ARGO_PORT      Argo 本地 WS 入站端口，默认 8001，只听 127.0.0.1
 *   CFIP           Argo 优选地址：默认 cookiebot.com，链接地址处用它，
 *                  sni/host 保持隧道域名；填其他优选可换，显式填空 = 不用优选
 *   QUIET_MODE     不填/空/1 = 安静模式（默认）：无例行日志、不写 .log 与
 *                  list.txt/sub.txt/sshx.txt，终端只有一行 [主循环] 状态；
 *                  0 = 日志模式：完整日志 + argo.log 等文件落盘（排障用）
 *   UUID           不填自动生成存 .npm/uuid.txt（shell 版没有此变量，方便 PaaS 固定身份）
 *   FORCE_DOWNLOAD 1 = 忽略 .npm 二进制缓存、强制重新下载（排障用）
 *   PORT           平台 HTTP 端口，默认 3000：/ 健康检查、/sub 本地订阅、
 *                  /links 明文链接（shell 版没有，PaaS 必需）
 *
 * 注意 PaaS 限制：TUIC / HY2 是 UDP 入站，多数 Node PaaS 不分配 UDP 端口，
 * 在那种平台上这两条链接连不通，实际只能用 Argo（和分到 TCP 端口时的
 * Reality）；VPS / 容器上则全协议可用。
 *
 * 每天北京时间 05:00 + 本机偏移（机器名哈希 0~20 分钟）全量重启子进程。
 * 数据目录 .npm：uuid / Reality 密钥 / 自签证书 / 二进制缓存都在里面，
 * 平台清文件系统的话每次重启等于换新机器（推送会自动更新面板）。
 */
const fs = require('fs');
const path = require('path');
const http = require('http');
const https = require('https');
const zlib = require('zlib');
const crypto = require('crypto');
const os = require('os');
const { spawn, execFile, execFileSync } = require('child_process');

const FP = path.join(__dirname, '.npm');
fs.mkdirSync(FP, { recursive: true });

const env = process.env;
// 端口变量保留原始字符串做校验：undefined 用默认值，空/0 = 关闭
const portVar = (name, dflt) => (env[name] === undefined ? dflt : env[name].trim());
const cfg = {
  TUIC_PORT: portVar('TUIC_PORT', ''),
  HY2_PORT: portVar('HY2_PORT', '25618'),
  REALITY_PORT: portVar('REALITY_PORT', ''),
  SB_VERSION: env.SB_VERSION || '1.14.8',
  PUSH_HUB: env.PUSH_HUB || 'https://jd.dsb.loc.cc',
  PUSH_TOKEN: env.PUSH_TOKEN || '',
  PUSH_SOURCE: env.PUSH_SOURCE || '',
  KOMARI_SERVER: env.KOMARI_SERVER || '',
  KOMARI_TOKEN: env.KOMARI_TOKEN || '',
  KOMARI_AD_KEY: env.KOMARI_AD_KEY || '',
  SSHX_ENABLE: 0,  // 1 = 开 sshx 网页终端，0 = 关
  ARGO_TEMP: 0,    // 1 = 开临时隧道，0 = 关
  ARGO_AUTH: env.ARGO_AUTH || '',
  ARGO_DOMAIN: env.ARGO_DOMAIN || '',
  ARGO_PORT: portVar('ARGO_PORT', '8001'),
  CFIP: env.CFIP === undefined ? 'cookiebot.com' : env.CFIP,
  UUID: env.UUID || '',
  PORT: parseInt(env.PORT || '3000', 10) || 3000,
  QUIET_MODE: 1,   // 1 = 安静模式，0 = 日志模式
  FORCE_DOWNLOAD: 0,  // 1 = 强制重新下载（排障用），0 = 用缓存
};
// 开关优先级：先看环境变量，填了 1/0 就听环境变量的；没填才看上面代码里的数字
for (const k of ['SSHX_ENABLE', 'ARGO_TEMP', 'QUIET_MODE', 'FORCE_DOWNLOAD'])
  if (env[k]) cfg[k] = env[k] === '1' ? 1 : 0;
const cleanName = (s) => (s || '').replace(/[^\w.-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '').slice(0, 64);
const NAME = cleanName(cfg.PUSH_SOURCE || os.hostname()) || 'unknown';

const ARGO_FIXED = !!(cfg.ARGO_AUTH && cfg.ARGO_DOMAIN);
const ARGO_ON = ARGO_FIXED || cfg.ARGO_TEMP;
const KOMARI_ON = !!(cfg.KOMARI_SERVER && (cfg.KOMARI_TOKEN || cfg.KOMARI_AD_KEY));

let UUID = '';
let REALITY = null;         // { privateKey, publicKey }
let CUR_IP = '';
let ISP = '0.0';
let ARGO_HOST = ARGO_FIXED ? cfg.ARGO_DOMAIN : '';
let LINKS = [];
let stopping = false;

const ts = () => new Date().toISOString().slice(11, 19);
const log = (...a) => { if (!cfg.QUIET_MODE) console.log(ts(), ...a); };
const warn = (...a) => { if (!cfg.QUIET_MODE) console.log(ts(), '[!]', ...a); };
const fatal = (...a) => { console.error(...a); process.exit(1); };

/* ---------------- 端口校验（同 shell 版 validate_ports） ---------------- */
function portEnabled(name, val) {
  if (val === '' || val === '0') return 0;
  if (!/^\d+$/.test(val)) fatal(`[配置] ${name}=${val} 不是数字，无法启动`);
  const n = parseInt(val, 10);
  if (n < 1 || n > 65535) fatal(`[配置] ${name}=${val} 超出 1-65535，无法启动`);
  return n;
}
const PORTS = {
  tuic: portEnabled('TUIC_PORT', cfg.TUIC_PORT),
  hy2: portEnabled('HY2_PORT', cfg.HY2_PORT),
  reality: portEnabled('REALITY_PORT', cfg.REALITY_PORT),
  argo: ARGO_ON ? portEnabled('ARGO_PORT', cfg.ARGO_PORT) : 0,
};
(function validatePorts() {
  const seen = new Set();
  for (const [name, p] of Object.entries(PORTS)) {
    if (!p) continue;
    if (seen.has(p)) fatal(`[配置] 端口 ${p} 被重复启用，无法启动`);
    seen.add(p);
  }
  if (ARGO_ON && !PORTS.argo) fatal('[配置] Argo 已启用但 ARGO_PORT 为空/0，无法启动');
  if (!PORTS.tuic && !PORTS.hy2 && !PORTS.reality && !ARGO_ON) {
    fatal('[配置] 没有启用任何端口（TUIC/HY2/REALITY 全为空且 Argo 没开），无法启动');
  }
})();
const DIRECT_ON = !!(PORTS.tuic || PORTS.hy2 || PORTS.reality);

/* ---------------- 下载 / HTTP（只用标准库） ---------------- */
function download(url, dest, redirects = 5) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: { 'User-Agent': 'singbox-js' } }, (res) => {
      if ([301, 302, 303, 307, 308].includes(res.statusCode)) {
        res.resume();
        if (redirects <= 0) return reject(new Error('重定向过多'));
        return resolve(download(new URL(res.headers.location, url).href, dest, redirects - 1));
      }
      if (res.statusCode !== 200) { res.resume(); return reject(new Error(`HTTP ${res.statusCode} ${url}`)); }
      const out = fs.createWriteStream(dest);
      res.pipe(out);
      out.on('finish', () => out.close(() => resolve()));
      out.on('error', reject);
    });
    req.setTimeout(120000, () => req.destroy(new Error('下载超时')));
    req.on('error', reject);
  });
}
async function downloadBuf(url) {
  const tmp = path.join(FP, '.dl-' + crypto.randomBytes(3).toString('hex'));
  try {
    await download(url, tmp);
    return fs.readFileSync(tmp);
  } finally {
    try { fs.unlinkSync(tmp); } catch {}
  }
}
function fetchText(url, timeoutMs = 5000) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: { 'User-Agent': 'singbox-js' } }, (res) => {
      if (res.statusCode !== 200) { res.resume(); return reject(new Error('HTTP ' + res.statusCode)); }
      let data = '';
      res.on('data', (c) => { data += c; });
      res.on('end', () => resolve(data));
    });
    req.setTimeout(timeoutMs, () => req.destroy(new Error('timeout')));
    req.on('error', reject);
  });
}
function postJson(url, token, obj) {
  return new Promise((resolve, reject) => {
    const body = JSON.stringify(obj);
    const u = new URL(url);
    const lib = u.protocol === 'http:' ? http : https;
    const req = lib.request({
      hostname: u.hostname, port: u.port || (u.protocol === 'http:' ? 80 : 443), path: u.pathname, method: 'POST',
      headers: { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) },
    }, (res) => {
      let data = '';
      res.on('data', (c) => { data += c; });
      res.on('end', () => (res.statusCode >= 200 && res.statusCode < 300) ? resolve(data) : reject(new Error(`HTTP ${res.statusCode}: ${data.slice(0, 120)}`)));
    });
    req.setTimeout(20000, () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.end(body);
  });
}

/* ---------------- 纯 JS 解 tar.gz（取一个文件） ---------------- */
function untarGzEntry(buf, wanted) {
  const tar = zlib.gunzipSync(buf);
  let off = 0;
  while (off + 512 <= tar.length) {
    let name = tar.toString('utf8', off, off + 100).replace(/\0[\s\S]*$/, '');
    if (!name) break;
    // ustar 前缀字段（长路径）
    const prefix = tar.toString('utf8', off + 345, off + 500).replace(/\0[\s\S]*$/, '');
    if (prefix) name = prefix + '/' + name;
    const size = parseInt((tar.toString('utf8', off + 124, off + 136).replace(/\0[\s\S]*$/, '').trim() || '0'), 8);
    if (path.posix.basename(name) === wanted) return Buffer.from(tar.subarray(off + 512, off + 512 + size));
    off += 512 + Math.ceil(size / 512) * 512;
  }
  return null;
}

/* ---------------- 架构映射（同 shell 版 uname -m 分支） ---------------- */
const ARCH = (() => {
  const m = (typeof os.machine === 'function' ? os.machine() : '') || process.arch;
  // sb: sing-box release 命名 / mirror: 镜像子域 / cf: cloudflared / ko: Komari / sshx
  switch (m) {
    case 'x86_64': case 'amd64': case 'x64':
      return { sb: 'amd64', mirror: 'amd64', cf: 'amd64', ko: 'amd64', sshx: 'x86_64-unknown-linux-musl' };
    case 'aarch64': case 'arm64':
      return { sb: 'arm64', mirror: 'arm64', cf: 'arm64', ko: 'arm64', sshx: 'aarch64-unknown-linux-musl' };
    case 'armv7l': case 'armv7': case 'arm':
      return { sb: 'armv7', mirror: null, cf: 'arm', ko: 'arm', sshx: 'armv7-unknown-linux-musleabihf' };
    case 'armv6l': case 'armv6':
      return { sb: 'armv6', mirror: null, cf: 'arm', ko: 'arm', sshx: 'arm-unknown-linux-musleabihf' };
    case 'armv5tel': case 'armv5l': case 'armv5':
      return { sb: 'armv5', mirror: null, cf: 'arm', ko: 'arm', sshx: null };
    case 's390x':
      return { sb: 's390x', mirror: 's390x', cf: null, ko: null, sshx: null };
    case 'i386': case 'i686': case 'ia32':
      return { sb: '386', mirror: null, cf: '386', ko: '386', sshx: null };
    case 'loongarch64': case 'loong64':
      return { sb: 'loong64', mirror: null, cf: null, ko: 'loong64', sshx: null };
    case 'riscv64':
      return { sb: 'riscv64', mirror: null, cf: null, ko: null, sshx: null };
    default:
      return { sb: null, mirror: null, cf: null, ko: null, sshx: null, raw: m };
  }
})();

/* ---------------- 二进制获取（缓存 + 随机改名，同 shell 版） ---------------- */
const randName = () => path.join(FP, crypto.randomBytes(3).toString('hex'));
function cacheReuse(name) {
  const savedFile = path.join(FP, `.${name}.path`);
  let old = '';
  try { old = fs.readFileSync(savedFile, 'utf8').trim(); } catch {}
  if (!cfg.FORCE_DOWNLOAD && old && fs.existsSync(old) && fs.statSync(old).size > 0) {
    const nw = randName();
    fs.renameSync(old, nw);
    fs.chmodSync(nw, 0o755);
    fs.writeFileSync(savedFile, nw);
    log(`[缓存] ${name} 复用上次文件并改名`);
    return nw;
  }
  return null;
}
async function acquirePlain(name, url) {
  const cached = cacheReuse(name);
  if (cached) return cached;
  log(`[下载] ${name} <- ${url}`);
  const dest = randName();
  await download(url, dest);
  if (!fs.statSync(dest).size) throw new Error(`${name} 下载为空`);
  fs.chmodSync(dest, 0o755);
  fs.writeFileSync(path.join(FP, `.${name}.path`), dest);
  log(`[下载] ${name} 完成`);
  return dest;
}
async function acquireTarGz(name, url, entry) {
  const cached = cacheReuse(name);
  if (cached) return cached;
  log(`[下载] ${name} <- ${url}`);
  const bin = untarGzEntry(await downloadBuf(url), entry);
  if (!bin || !bin.length) throw new Error(`${name} 压缩包里没找到 ${entry}`);
  const dest = randName();
  fs.writeFileSync(dest, bin);
  fs.chmodSync(dest, 0o755);
  fs.writeFileSync(path.join(FP, `.${name}.path`), dest);
  log(`[下载] ${name} 完成`);
  return dest;
}
function sbVersionOk(bin) {
  try { execFileSync(bin, ['version'], { stdio: 'ignore', timeout: 10000 }); return true; }
  catch { return false; }
}
// sing-box：官方 GitHub 为主、镜像兜底；缓存带来源标记，语义同 shell 版
async function acquireSingbox() {
  const savedFile = path.join(FP, '.sing-box.path');
  const markerFile = path.join(FP, '.sing-box.src');
  const want = `official-${cfg.SB_VERSION}`;
  let old = '', haveSrc = '';
  try { old = fs.readFileSync(savedFile, 'utf8').trim(); } catch {}
  try { haveSrc = fs.readFileSync(markerFile, 'utf8').trim(); } catch {}
  const cacheOk = !!(old && fs.existsSync(old) && fs.statSync(old).size > 0);
  const reuseOld = (why) => {
    const nw = randName();
    fs.renameSync(old, nw);
    fs.chmodSync(nw, 0o755);
    fs.writeFileSync(savedFile, nw);
    log(`[缓存] sing-box ${why}`);
    return nw;
  };
  if (!cfg.FORCE_DOWNLOAD && cacheOk && haveSrc === want) {
    return reuseOld(`跳过下载，复用官方版 ${cfg.SB_VERSION} 并改名`);
  }
  const ourl = `https://github.com/SagerNet/sing-box/releases/download/v${cfg.SB_VERSION}/sing-box-${cfg.SB_VERSION}-linux-${ARCH.sb}.tar.gz`;
  try {
    log(`[下载] sing-box 官方版 v${cfg.SB_VERSION}`);
    const bin = untarGzEntry(await downloadBuf(ourl), 'sing-box');
    if (!bin || !bin.length) throw new Error('官方包里没找到 sing-box');
    const dest = randName();
    fs.writeFileSync(dest, bin);
    fs.chmodSync(dest, 0o755);
    if (!sbVersionOk(dest)) { try { fs.unlinkSync(dest); } catch {} throw new Error('官方版 version 校验失败'); }
    if (cacheOk && old !== dest) { try { fs.unlinkSync(old); } catch {} }
    fs.writeFileSync(savedFile, dest);
    fs.writeFileSync(markerFile, want);
    log(`[下载] sing-box 完成（官方 v${cfg.SB_VERSION}）`);
    return dest;
  } catch (e) {
    warn(`[sing-box] 官方源下载失败（${e.message}），退回镜像源`);
  }
  if (cacheOk) return reuseOld(`复用旧缓存并改名（来源: ${haveSrc || '未知'}）`);
  if (!ARCH.mirror) throw new Error('官方源不可用且此架构没有镜像源');
  const dest = randName();
  await download(`https://${ARCH.mirror}.ssss.nyc.mn/sb`, dest);
  fs.chmodSync(dest, 0o755);
  if (!sbVersionOk(dest)) { try { fs.unlinkSync(dest); } catch {} throw new Error('镜像版 version 校验失败'); }
  fs.writeFileSync(savedFile, dest);
  fs.writeFileSync(markerFile, 'mirror');
  log('[下载] sing-box 完成（镜像源）');
  return dest;
}

/* ---------------- 身份（UUID / Reality 密钥 / 自签证书，只生成一次） ---------------- */
function loadUuid() {
  if (cfg.UUID) { UUID = cfg.UUID; return; }
  const f = path.join(FP, 'uuid.txt');
  try { UUID = fs.readFileSync(f, 'utf8').trim(); } catch {}
  if (!UUID) {
    UUID = crypto.randomUUID();
    fs.writeFileSync(f, UUID, { mode: 0o600 });
    log('[UUID] 首次生成并保存:', UUID);
  }
}
function loadRealityKeys(sbBin) {
  const f = path.join(FP, 'key.txt');
  let text = '';
  try { text = fs.readFileSync(f, 'utf8'); } catch {}
  if (!text) {
    text = execFileSync(sbBin, ['generate', 'reality-keypair'], { encoding: 'utf8' });
    fs.writeFileSync(f, text.endsWith('\n') ? text : text + '\n', { mode: 0o600 });
    log('[密钥] Reality 密钥对已生成并保存');
  }
  const priv = (text.match(/PrivateKey:\s*(\S+)/) || [])[1];
  const pub = (text.match(/PublicKey:\s*(\S+)/) || [])[1];
  if (!priv || !pub) fatal('[密钥] Reality 密钥读取失败（key.txt 损坏？），无法启动');
  REALITY = { privateKey: priv, publicKey: pub };
}
function ensureCert(sbBin) {
  const cert = path.join(FP, 'cert.pem');
  const key = path.join(FP, 'private.key');
  const ok = (p) => { try { return fs.statSync(p).size > 0; } catch { return false; } };
  if (ok(cert) && ok(key)) { try { fs.chmodSync(key, 0o600); } catch {} return; }
  // 用 sing-box 自带生成，不依赖 openssl，绝不用写死的共享私钥
  const out = execFileSync(sbBin, ['generate', 'tls-keypair', 'bing.com', '-m', '120'], { encoding: 'utf8' });
  const keyPem = (out.match(/-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?-----END [^-]*PRIVATE KEY-----/) || [])[0];
  const certPem = (out.match(/-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----/) || [])[0];
  if (!keyPem || !certPem) fatal('[证书] 证书生成失败（sing-box tls-keypair 输出解析失败），无法启动');
  fs.writeFileSync(key, keyPem + '\n', { mode: 0o600 });
  fs.writeFileSync(cert, certPem + '\n');
  log('[证书] 自签证书已生成并保存');
}

/* ---------------- 公网 IP / ISP ---------------- */
const validIpv4 = (ip) => {
  const p = ip.split('.');
  return p.length === 4 && p.every((x) => /^\d+$/.test(x) && Number(x) <= 255);
};
const validIpv6 = (ip) => (ip.match(/:/g) || []).length >= 2 && /^[0-9a-fA-F:.]+$/.test(ip);
async function getPublicIp() {
  for (const u of ['https://ipv4.ip.sb', 'https://api.ipify.org', 'https://ipv4.icanhazip.com']) {
    try { const ip = (await fetchText(u)).replace(/\s/g, ''); if (validIpv4(ip)) return ip; } catch {}
  }
  // 纯 AAAA 探测站：没 v6 的机器必然拿不到，不会误报
  for (const u of ['https://api6.ipify.org', 'https://ipv6.ip.sb', 'https://v6.ident.me']) {
    try { const ip = (await fetchText(u)).replace(/\s/g, ''); if (validIpv6(ip)) return ip; } catch {}
  }
  return '';
}
async function fetchIsp() {
  try {
    const j = JSON.parse(await fetchText('https://speed.cloudflare.com/meta'));
    const isp = `${j.country || ''}-${j.colo || j.asn || ''}`;
    ISP = (!isp || isp === '-' || isp === '0.0-') ? '0.0' : isp;
  } catch { ISP = '0.0'; }
  return ISP;
}

/* ---------------- sing-box 配置（入站结构与 shell 版 gen_config 一致） ---------------- */
const argoPath = () => `/argo-${UUID.slice(0, 8)}`;
function buildConfig() {
  const inbounds = [];
  const cert = path.join(FP, 'cert.pem');
  const key = path.join(FP, 'private.key');
  if (PORTS.tuic) {
    inbounds.push({
      type: 'tuic', listen: '::', listen_port: PORTS.tuic,
      users: [{ uuid: UUID, password: UUID }],
      congestion_control: 'bbr',
      tls: { enabled: true, alpn: ['h3'], certificate_path: cert, key_path: key },
    });
  }
  if (PORTS.hy2) {
    inbounds.push({
      type: 'hysteria2', listen: '::', listen_port: PORTS.hy2,
      users: [{ password: UUID }],
      masquerade: 'https://bing.com',
      tls: { enabled: true, alpn: ['h3'], certificate_path: cert, key_path: key },
    });
  }
  if (PORTS.reality) {
    inbounds.push({
      type: 'vless', listen: '::', listen_port: PORTS.reality,
      users: [{ uuid: UUID, flow: 'xtls-rprx-vision' }],
      tls: {
        enabled: true, server_name: 'www.nazhumi.com',
        reality: {
          enabled: true,
          handshake: { server: 'www.nazhumi.com', server_port: 443 },
          private_key: REALITY.privateKey, short_id: [''],
        },
      },
    });
  }
  if (ARGO_ON) {
    // Argo 的 VLESS+WS 入站：只听本机，TLS 在 CF 边缘终结，本地不配证书。
    // 路径不能带 ?ed=2560（Xray 玩法）：sing-box 按全路径精确匹配会 404，
    // 早数据走 Sec-WebSocket-Protocol 头。
    inbounds.push({
      type: 'vless', listen: '127.0.0.1', listen_port: PORTS.argo,
      users: [{ uuid: UUID }],
      transport: { type: 'ws', path: argoPath(), max_early_data: 2560, early_data_header_name: 'Sec-WebSocket-Protocol' },
    });
  }
  return { log: { disabled: true }, inbounds, outbounds: [{ type: 'direct' }] };
}

/* ---------------- 链接（格式与 shell 版 gen_links 逐字一致） ---------------- */
function buildLinks() {
  const links = [];
  const host = CUR_IP ? (CUR_IP.includes(':') ? `[${CUR_IP}]` : CUR_IP) : '';
  if (host && PORTS.tuic) {
    links.push(`tuic://${UUID}:${UUID}@${host}:${PORTS.tuic}?sni=www.bing.com&alpn=h3&congestion_control=bbr&allowInsecure=1#TUIC-${ISP}`);
  }
  if (host && PORTS.hy2) {
    links.push(`hysteria2://${UUID}@${host}:${PORTS.hy2}/?sni=www.bing.com&insecure=1#Hysteria2-${ISP}`);
  }
  if (host && PORTS.reality) {
    links.push(`vless://${UUID}@${host}:${PORTS.reality}?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.nazhumi.com&fp=firefox&pbk=${REALITY.publicKey}&type=tcp#Reality-${ISP}`);
  }
  if (ARGO_ON && ARGO_HOST) {
    const encPath = argoPath().replace(/\//g, '%2F');
    links.push(`vless://${UUID}@${cfg.CFIP || ARGO_HOST}:443?encryption=none&security=tls&sni=${ARGO_HOST}&fp=firefox&type=ws&host=${ARGO_HOST}&path=${encPath}#Argo-${ISP}`);
  }
  if (!cfg.QUIET_MODE && links.length) {
    // 日志模式落盘（安静模式只存内存）
    fs.writeFileSync(path.join(FP, 'list.txt'), links.join('\n') + '\n', { mode: 0o600 });
    fs.writeFileSync(path.join(FP, 'sub.txt'), Buffer.from(links.join('\n') + '\n').toString('base64'), { mode: 0o600 });
  }
  return links;
}

/* ---------------- 推送到 cf-node-hub ---------------- */
async function pushLinks(why) {
  if (!cfg.PUSH_TOKEN) return;
  if (!LINKS.length) { warn(`[推送] 暂无链接可推（${why}）`); return; }
  for (let i = 1; i <= 3; i++) {
    try {
      const resp = await postJson(cfg.PUSH_HUB + '/push', cfg.PUSH_TOKEN, { source: NAME, links: LINKS });
      if (!resp.includes('"ok":true')) throw new Error(resp.slice(0, 120) || '无响应');
      log(`[推送] 已推送 [${NAME}] ${LINKS.length} 条节点到 cf-node-hub（${why}）`);
      return;
    } catch (e) {
      warn(`[推送] 第 ${i} 次失败: ${e.message}`);
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
  warn('[推送] 推送失败（已重试 3 次），不影响代理运行，下个周期再试');
}
async function postSshx(url) {
  if (!cfg.PUSH_TOKEN || !url) return;
  for (let i = 1; i <= 3; i++) {
    try {
      const resp = await postJson(cfg.PUSH_HUB + '/sshx', cfg.PUSH_TOKEN, { source: NAME, url });
      if (!resp.includes('"ok":true')) throw new Error(resp.slice(0, 120) || '无响应');
      log('[sshx] 链接已上报面板');
      return;
    } catch (e) {
      warn(`[sshx] 第 ${i} 次上报失败: ${e.message}`);
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
  warn('[sshx] 链接上报失败，下个周期重试');
}

/* ---------------- 子进程托管（挂了自动拉起，输出持续排空） ---------------- */
const children = new Map(); // name -> { child, startFn, fails, lastStart }
function supervise(name, startFn) {
  children.set(name, { child: null, startFn, fails: 0, lastStart: 0 });
  startFn();
}
function spawnChild(name, bin, args, opts = {}) {
  const rec = children.get(name);
  const child = spawn(bin, args, { cwd: opts.cwd || FP, stdio: ['ignore', 'pipe', 'pipe'] });
  if (rec) { rec.child = child; rec.lastStart = Date.now(); }
  // 日志模式落盘（argo.log / singbox.log / komari.log / sshx.log），安静模式不写
  const logStream = (!cfg.QUIET_MODE && opts.logFile)
    ? fs.createWriteStream(path.join(FP, opts.logFile), { flags: 'a' }) : null;
  const onData = (d) => {
    if (logStream) logStream.write(d);
    if (opts.onData) opts.onData(d);
    else if (!cfg.QUIET_MODE) process.stdout.write(`[${name}] ${d}`);
  };
  child.stdout.on('data', onData);
  child.stderr.on('data', onData);
  child.on('exit', (code, sig) => {
    if (logStream) logStream.end();
    if (rec && rec.child === child) rec.child = null;
    if (stopping) return;
    // 秒退退避：3s 起翻倍至 60s（活过 10 秒算正常，计数清零）
    let delay = 3000;
    if (rec) {
      const alive = Date.now() - (rec.lastStart || 0);
      rec.fails = alive < 10000 ? (rec.fails || 0) + 1 : 0;
      delay = Math.min(3000 * Math.pow(2, rec.fails), 60000);
    }
    warn(`[${name}] 进程退出（code=${code} sig=${sig || ''}），${Math.round(delay / 1000)} 秒后拉起`);
    setTimeout(() => { if (!stopping && rec) rec.startFn(); }, delay);
  });
  child.on('error', (e) => warn(`[${name}] 启动出错: ${e.message}`));
  log(`[${name}] 已启动 PID=${child.pid}`);
  return child;
}
function killChild(name) {
  const rec = children.get(name);
  if (rec && rec.child) { try { rec.child.kill('SIGTERM'); } catch {} rec.child = null; }
}

/* ---------------- 各子进程 ---------------- */
let BIN = {};
function startSingbox() {
  spawnChild('singbox', BIN.singbox, ['run', '-c', path.join(FP, 'config.json')], {
    logFile: 'singbox.log',
    onData: (d) => { if (!cfg.QUIET_MODE) process.stdout.write('[sing-box] ' + d); },
  });
}
function startCloudflared() {
  if (ARGO_FIXED) {
    spawnChild('cloudflared', BIN.cloudflared,
      ['tunnel', '--edge-ip-version', 'auto', '--no-autoupdate', 'run', '--token', cfg.ARGO_AUTH],
      { logFile: 'argo.log', onData: () => {} });
    log(`[Argo] 固定隧道启动中，域名: ${cfg.ARGO_DOMAIN}`);
    return;
  }
  let buf = ''; // 累积缓冲：域名可能被切在两个数据块之间，单块匹配会漏抓
  spawnChild('cloudflared', BIN.cloudflared,
    ['tunnel', '--edge-ip-version', 'auto', '--no-autoupdate', '--protocol', 'http2', '--url', `http://localhost:${PORTS.argo}`],
    {
      logFile: 'argo.log',
      onData: (d) => {
        if (!cfg.QUIET_MODE) process.stdout.write('[cloudflared] ' + d);
        buf = (buf + d.toString()).slice(-8192);
        // 真临时域名是多单词连字符形式；排除 api.trycloudflare.com（建隧道 API 地址）
        const m = buf.match(/https:\/\/((?!api\.)[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com)/);
        if (m && m[1] !== ARGO_HOST) {
          ARGO_HOST = m[1];
          log(`[Argo] 临时隧道域名: ${ARGO_HOST}`);
          LINKS = buildLinks();
          pushLinks('临时域名就绪');
        }
      },
    });
}
function startKomari() {
  const args = ['-e', cfg.KOMARI_SERVER, '--disable-auto-update'];
  if (cfg.KOMARI_TOKEN) args.push('-t', cfg.KOMARI_TOKEN);
  else args.push('--auto-discovery', cfg.KOMARI_AD_KEY);
  // cwd=.npm：自动发现身份文件 auto-discovery.json 落在 .npm 里不丢
  spawnChild('komari', BIN.komari, args, { cwd: FP, logFile: 'komari.log', onData: () => {} });
}
function startSshx() {
  const shell = fs.existsSync('/bin/bash') ? '/bin/bash' : (process.env.SHELL || '/bin/sh');
  let buf = ''; let posted = '';
  spawnChild('sshx', BIN.sshx, ['-q', '--shell', shell], {
    logFile: 'sshx.log',
    onData: (d) => {
      buf = (buf + d.toString()).slice(-8192);
      // 必须等链接后面的边界字符到达才认，避免分片末尾先抓到半截链接上报
      const m = buf.match(/https:\/\/sshx\.io\/s\/[A-Za-z0-9]+#[A-Za-z0-9]+(?=[^A-Za-z0-9])/);
      const url = m && m[0];
      if (url && url !== posted) {
        posted = url;
        if (!cfg.QUIET_MODE) fs.writeFileSync(path.join(FP, 'sshx.txt'), url + '\n', { mode: 0o600 });
        log('[sshx] 已启动（链接已上报面板，不在日志里显示）');
        postSshx(url);
      }
    },
  });
}

/* ---------------- HTTP 小服务（健康检查 + 本地订阅） ---------------- */
function startHttp() {
  const srv = http.createServer((req, res) => {
    if (req.url === '/sub') {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(Buffer.from(LINKS.join('\n')).toString('base64'));
    } else if (req.url === '/links') {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(LINKS.join('\n'));
    } else {
      res.writeHead(200, { 'Content-Type': 'text/plain' });
      res.end('ok');
    }
  });
  srv.listen(cfg.PORT, () => log(`[http] 健康检查/订阅服务监听 :${cfg.PORT}（/sub /links）`));
  srv.on('error', (e) => warn('[http] 监听失败:', e.message));
}

/* ---------------- 每天北京时间 05:00 + 偏移全量重启 ---------------- */
function dailyOffset() {
  let h = 0;
  for (const c of NAME) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return h % 21;
}
function scheduleDailyRestart() {
  const offset = dailyOffset();
  const now = Date.now();
  const bjNow = new Date(now + 8 * 3600 * 1000);
  const target = Date.UTC(bjNow.getUTCFullYear(), bjNow.getUTCMonth(), bjNow.getUTCDate(), 5, offset, 0) - 8 * 3600 * 1000;
  let wait = target - now;
  if (wait <= 0) wait += 24 * 3600 * 1000;
  log(`[主循环] 每天北京时间 05:${String(offset).padStart(2, '0')} 全量重启（本机偏移 ${offset} 分钟）`);
  setTimeout(async () => {
    if (stopping) return;
    log('[定时重启] 到点，全量重启全部子进程');
    for (const name of [...children.keys()]) killChild(name);
    if (!ARGO_FIXED) ARGO_HOST = '';
    const ip = await getPublicIp();
    if (ip) CUR_IP = ip; else warn(`[定时重启] 取 IP 失败，沿用旧 IP ${CUR_IP}`);
    await fetchIsp();
    await new Promise((r) => setTimeout(r, 1000));
    for (const rec of children.values()) rec.startFn();
    setTimeout(() => { LINKS = buildLinks(); pushLinks('每日重启'); }, 5000);
    scheduleDailyRestart();
  }, wait);
}

/* ---------------- 安静模式状态行（同 shell 版格式） ---------------- */
const SHORT_NAME = { singbox: 'SB', cloudflared: 'AG', komari: 'KO', sshx: 'SH' };
function statusLine() {
  const downs = [];
  for (const [name, rec] of children) if (!rec.child) downs.push(SHORT_NAME[name] + '✗');
  const offset = dailyOffset();
  const body = downs.length
    ? `[主循环] ${downs.join(' ')}（异常自动拉起中）`
    : `[主循环] ${children.size}个正常运行中 · 每小时推送一次 · 每天北京时间 05:${String(offset).padStart(2, '0')} 全量重启（本机偏移 ${offset} 分钟）`;
  return `\x1b[1;32m${body}\x1b[0m`;
}

/* ---------------- 主流程 ---------------- */
async function main() {
  if ((cfg.ARGO_AUTH && !cfg.ARGO_DOMAIN) || (!cfg.ARGO_AUTH && cfg.ARGO_DOMAIN)) {
    warn('[Argo] ARGO_AUTH 和 ARGO_DOMAIN 要一起填，只填一个，固定隧道不生效' + (cfg.ARGO_TEMP ? '，走临时隧道' : ''));
  }
  if (cfg.KOMARI_SERVER && cfg.KOMARI_TOKEN && cfg.KOMARI_AD_KEY) {
    warn('[Komari] TOKEN 和自动发现密钥都填了，优先用 TOKEN，自动发现不生效');
  } else if (!KOMARI_ON && (cfg.KOMARI_SERVER || cfg.KOMARI_TOKEN || cfg.KOMARI_AD_KEY)) {
    warn('[Komari] KOMARI_SERVER 必填，且要再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一，没配全，跳过 Komari');
  }
  log(`[启动] 机器名=${NAME} TUIC=${PORTS.tuic || '关'} HY2=${PORTS.hy2 || '关'} Reality=${PORTS.reality || '关'} Argo=${ARGO_ON ? (ARGO_FIXED ? '固定(' + cfg.ARGO_DOMAIN + ')' : '临时') : '关'} Komari=${KOMARI_ON ? '开' : '关'} sshx=${cfg.SSHX_ENABLE ? '开' : '关'} 推送=${cfg.PUSH_TOKEN ? '开' : '关'}`);
  startHttp(); // 先占住平台端口，健康检查别超时

  if (!ARCH.sb) fatal(`不支持的架构: ${ARCH.raw || process.arch}`);
  BIN.singbox = await acquireSingbox().catch((e) => fatal(`[sing-box] 下载失败（官方和镜像都不可用）: ${e.message}`));

  loadUuid();
  loadRealityKeys(BIN.singbox);
  ensureCert(BIN.singbox);

  CUR_IP = await getPublicIp();
  if (!CUR_IP && DIRECT_ON) fatal('[IP] 取不到公网 IP（IPv4、IPv6 都失败），直连端口已启用，无法启动');
  if (!CUR_IP) warn('[IP] 取不到公网 IP，Argo-only 继续运行');
  else log(`[IP] 当前公网 ${CUR_IP.includes(':') ? 'IPv6' : 'IPv4'}: ${CUR_IP}`);
  await fetchIsp();

  if (ARGO_ON) {
    if (!ARCH.cf) {
      warn('[Argo] 此架构没有官方 cloudflared 构建，跳过 Argo（不影响其他节点）');
    } else {
      try {
        BIN.cloudflared = await acquirePlain('cloudflared',
          `https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${ARCH.cf}`);
      } catch (e) {
        warn(`[Argo] cloudflared 下载失败，跳过 Argo（不影响其他节点）: ${e.message}`);
      }
    }
  }

  const configPath = path.join(FP, 'config.json');
  fs.writeFileSync(configPath, JSON.stringify(buildConfig(), null, 2), { mode: 0o600 });
  await new Promise((resolve, reject) => {
    execFile(BIN.singbox, ['check', '-c', configPath], (e, stdout, stderr) => {
      if (e) { console.error('[sing-box] 配置校验失败:', stdout, stderr); reject(new Error('sing-box check failed')); }
      else { log('[sing-box] 配置校验通过'); resolve(); }
    });
  });

  if (KOMARI_ON) {
    if (!ARCH.ko) warn('[Komari] 此架构没有官方 Agent 二进制，跳过 Komari');
    else {
      try {
        BIN.komari = await acquirePlain('komari',
          `https://github.com/komari-monitor/komari-agent/releases/latest/download/komari-agent-linux-${ARCH.ko}`);
      } catch (e) { warn(`[Komari] Agent 下载失败，跳过 Komari（不影响代理）: ${e.message}`); }
    }
  }
  if (cfg.SSHX_ENABLE) {
    if (!ARCH.sshx) warn('[sshx] 此架构没有官方 sshx 构建，跳过 sshx');
    else {
      try {
        BIN.sshx = await acquireTarGz('sshx', `https://s3.amazonaws.com/sshx/sshx-${ARCH.sshx}.tar.gz`, 'sshx');
      } catch (e) { warn(`[sshx] 下载失败，跳过 sshx（不影响代理）: ${e.message}`); }
    }
  }

  supervise('singbox', startSingbox);
  // 首次启动验活：sing-box 秒退多半是配置/端口问题，致命退出而不是假成功
  await new Promise((r) => setTimeout(r, 1500));
  if (!children.get('singbox').child) {
    stopping = true;
    fatal('[sing-box] 启动后进程已退出（日志模式看 singbox.log），无法启动');
  }
  if (ARGO_ON) {
    if (BIN.cloudflared) supervise('cloudflared', startCloudflared);
    else children.set('cloudflared', { child: null, startFn: () => {}, fails: 0, lastStart: 0 }); // 状态行显示 AG✗
  }
  if (BIN.komari) supervise('komari', startKomari);
  if (BIN.sshx) supervise('sshx', startSshx);

  LINKS = buildLinks();
  if (LINKS.length) log('[链接]\n' + LINKS.join('\n'));
  await pushLinks('启动');
  setInterval(() => {
    (async () => {
      const ip = await getPublicIp();
      if (ip && ip !== CUR_IP) { CUR_IP = ip; await fetchIsp(); LINKS = buildLinks(); }
      pushLinks('每小时');
    })();
  }, 3600 * 1000);
  scheduleDailyRestart();
  log('[主循环] 运行中：子进程托管 + 每小时推送 + 每日 05:00 全量重启');
  if (cfg.QUIET_MODE) {
    console.log(statusLine());
    setInterval(() => {
      if (process.stdout.isTTY) process.stdout.write('\r\x1b[K' + statusLine());
    }, 60 * 1000);
  }
}

function shutdown() {
  if (stopping) return;
  stopping = true;
  for (const name of [...children.keys()]) killChild(name);
  setTimeout(() => process.exit(0), 500);
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);

main().catch((e) => { console.error('[致命错误]', e.message); process.exit(1); });
