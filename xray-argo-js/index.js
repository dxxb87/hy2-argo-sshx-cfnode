'use strict';
/*
 * xray-argo-js — 纯 JS 版 Xray + Argo 隧道节点（给只有 Node 入口的 PaaS / Bot 平台）
 *
 * 和 bash 版 sbox-v2.sh 的分工：
 *   - bash 版：sing-box 核心，TUIC / HY2 / Reality 直连 + Argo 只带一条 VLESS
 *   - 本 JS 版：Xray 核心，靠 Xray 的 fallback 让 VLESS / VMess / Trojan 三条
 *     Argo 链接共用一个入口端口、一条隧道、同时全活；可选一个 Reality 直连。
 *     没有 TUIC（Xray 不支持），没有 HY2（Xray 的 HY2 还不成熟，不用）。
 *
 * 全部配置走环境变量（平台的环境变量面板里填），变量名和 bash 版对齐：
 *   UUID           不填自动生成并存 .npm/uuid.txt
 *   PUSH_SOURCE    本机在面板里的名字（或 NAME），默认主机名
 *   PUSH_TOKEN     cf-node-hub 的 token，填了才推送
 *   PUSH_HUB       默认 https://jd.dsb.loc.cc
 *   ARGO_AUTH      固定隧道 token（和 ARGO_DOMAIN 都填 = 固定隧道）
 *   ARGO_DOMAIN    固定隧道域名（后台指到 http://localhost:8001）
 *   ARGO_PORT      隧道入口端口，默认 8001（只经隧道访问，不用对外映射）
 *   REALITY_PORT   空/0 = 不开 Reality 直连；填了 = 开（TCP 端口，要能对外连）
 *   REALITY_SNI    默认 www.nazhumi.com
 *   CFIP           链接里用的优选地址，默认 cookiebot.com；填其他优选可换，显式填空 = 不用优选
 *   KOMARI_SERVER  Komari 面板地址；再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一就跑探针
 *   KOMARI_TOKEN / KOMARI_AD_KEY
 *   SSHX_ENABLE    1 = 开 sshx 网页终端（链接上报到面板 SSHX 区块）
 *                  （布尔开关在代码配置段直接改数字：1=开、0=关；环境变量填了 1/0 时听环境变量的，没填才看代码，同 shell 版）
 *   PORT           平台给的 HTTP 端口（健康检查 + /sub 本地订阅），默认 3000
 *   FORCE_DOWNLOAD 1 = 忽略 .npm 二进制缓存、强制重新下载（排障用）
 *   QUIET_MODE     和 bash 版同名同义：默认 1 = 安静模式，从启动第一行起
 *                  不输出例行日志（子进程输出也不打、argo.log 不落盘），
 *                  终端全程只有一行 [主循环] 状态（每分钟原地刷新，
 *                  非终端时只打一次），只有致命错误才打印；
 *                  设 0 = 日志模式，全程完整日志 + argo.log 落盘（排障用）。
 *                  临时隧道域名和 sshx 链接的抓取不受安静模式影响，且走
 *                  累积缓冲匹配（2026-12-10 加固）：子进程输出分片到达，
 *                  域名/链接被切在两个数据块之间时单块正则会漏抓或抓到
 *                  半截、静默没节点；sshx 只认带结束边界的完整链接
 *
 * 每天北京时间 05:00 + 本机偏移（按机器名哈希 0~20 分钟）全量重启一次子进程。
 * 数据目录 .npm（和 bash 版同名）：uuid / Reality 密钥 / 二进制缓存都在里面，
 * 平台会清文件系统的话，每次重启等于换一台新机器（推送会自动更新面板）。
 */
const fs = require('fs');
const path = require('path');
const http = require('http');
const https = require('https');
const zlib = require('zlib');
const crypto = require('crypto');
const os = require('os');
const { spawn, execFile } = require('child_process');

const FP = path.join(__dirname, '.npm');
fs.mkdirSync(FP, { recursive: true });

const env = process.env;
const cleanName = (s) => (s || '').replace(/[^\w.-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '').slice(0, 64);
const cfg = {
  UUID: env.UUID || '',
  PUSH_SOURCE: env.PUSH_SOURCE || env.NAME || '',  // 本机在面板里的名字（服务器名称），空 = 自动取主机名
  PUSH_HUB: env.PUSH_HUB || 'https://jd.dsb.loc.cc',
  PUSH_TOKEN: env.PUSH_TOKEN || '',
  ARGO_AUTH: env.ARGO_AUTH || '',
  ARGO_DOMAIN: env.ARGO_DOMAIN || '',
  ARGO_PORT: parseInt(env.ARGO_PORT || '8001', 10),
  REALITY_PORT: parseInt(env.REALITY_PORT || '0', 10) || 0,
  REALITY_SNI: env.REALITY_SNI || 'www.nazhumi.com',
  CFIP: env.CFIP === undefined ? 'cookiebot.com' : env.CFIP,
  KOMARI_SERVER: env.KOMARI_SERVER || '',
  KOMARI_TOKEN: env.KOMARI_TOKEN || '',
  KOMARI_AD_KEY: env.KOMARI_AD_KEY || '',
  SSHX_ENABLE: 0,  // 1 = 开 sshx 网页终端，0 = 关
  PORT: parseInt(env.PORT || '3000', 10),
  XRAY_VERSION: env.XRAY_VERSION || '',
  QUIET_MODE: 1,   // 1 = 安静模式，0 = 日志模式
  FORCE_DOWNLOAD: 0,  // 1 = 强制重新下载（排障用），0 = 用缓存
};
// 开关优先级：先看环境变量，填了 1/0 就听环境变量的；没填才看上面代码里的数字
for (const k of ['SSHX_ENABLE', 'QUIET_MODE', 'FORCE_DOWNLOAD'])
  if (env[k]) cfg[k] = env[k] === '1' ? 1 : 0;
// 服务器名称：PUSH_SOURCE（或 NAME 别名）优先，空 = 自动取主机名
cfg.NAME = cleanName(cfg.PUSH_SOURCE || os.hostname()) || 'node';

const ARGO_FIXED = !!(cfg.ARGO_AUTH && cfg.ARGO_DOMAIN);
if (!cfg.QUIET_MODE && ((cfg.ARGO_AUTH && !cfg.ARGO_DOMAIN) || (!cfg.ARGO_AUTH && cfg.ARGO_DOMAIN))) {
  console.log('[Argo] ARGO_AUTH 和 ARGO_DOMAIN 要一起填，只填一个，固定隧道不生效，走临时隧道');
}

let UUID = '';
let REALITY = null;         // { privateKey, publicKey }
let CUR_IP = '';
let ISP = '';
let ARGO_HOST = ARGO_FIXED ? cfg.ARGO_DOMAIN : '';
let LINKS = [];
let stopping = false;

const ts = () => new Date().toISOString().slice(11, 19);
const log = (...a) => { if (!cfg.QUIET_MODE) console.log(ts(), ...a); };
const warn = (...a) => { if (!cfg.QUIET_MODE) console.log(ts(), '[!]', ...a); };

/* ---------------- 下载（跟随重定向） ---------------- */
function download(url, dest, redirects = 5) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: { 'User-Agent': 'xray-argo-js' } }, (res) => {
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
  await download(url, tmp);
  const buf = fs.readFileSync(tmp);
  fs.unlinkSync(tmp);
  return buf;
}
function fetchText(url, timeoutMs = 10000) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: { 'User-Agent': 'xray-argo-js' } }, (res) => {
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

/* ---------------- 纯 JS 解 zip（取一个文件）/ 解 tar.gz（取一个文件） ---------------- */
function unzipEntry(buf, wanted) {
  let eocd = -1;
  const min = Math.max(0, buf.length - 22 - 65557);
  for (let i = buf.length - 22; i >= min; i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error('不是有效的 zip');
  const count = buf.readUInt16LE(eocd + 10);
  let off = buf.readUInt32LE(eocd + 16);
  for (let n = 0; n < count; n++) {
    if (buf.readUInt32LE(off) !== 0x02014b50) break;
    const method = buf.readUInt16LE(off + 10);
    const csize = buf.readUInt32LE(off + 20);
    const nlen = buf.readUInt16LE(off + 28), elen = buf.readUInt16LE(off + 30), clen = buf.readUInt16LE(off + 32);
    const lho = buf.readUInt32LE(off + 42);
    const name = buf.toString('utf8', off + 46, off + 46 + nlen);
    if (path.posix.basename(name) === wanted) {
      const lnlen = buf.readUInt16LE(lho + 26), lelen = buf.readUInt16LE(lho + 28);
      const start = lho + 30 + lnlen + lelen;
      const data = buf.subarray(start, start + csize);
      return method === 8 ? zlib.inflateRawSync(data) : Buffer.from(data);
    }
    off += 46 + nlen + elen + clen;
  }
  return null;
}
function untarGzEntry(buf, wanted) {
  const tar = zlib.gunzipSync(buf);
  let off = 0;
  while (off + 512 <= tar.length) {
    const name = tar.toString('utf8', off, off + 100).replace(/\0[\s\S]*$/, '');
    if (!name) break;
    const size = parseInt((tar.toString('utf8', off + 124, off + 136).replace(/\0[\s\S]*$/, '').trim() || '0'), 8);
    if (path.posix.basename(name) === wanted) return Buffer.from(tar.subarray(off + 512, off + 512 + size));
    off += 512 + Math.ceil(size / 512) * 512;
  }
  return null;
}

/* ---------------- 二进制获取（缓存 + 随机改名，和 bash 版同套路） ---------------- */
const ARCH = (() => {
  switch (process.arch) {
    case 'x64': return { xray: '64', cf: 'amd64', komari: 'amd64', sshx: 'x86_64-unknown-linux-musl' };
    case 'arm64': return { xray: 'arm64-v8a', cf: 'arm64', komari: 'arm64', sshx: 'aarch64-unknown-linux-musleabihf' };
    case 'arm': return { xray: 'arm32-v7a', cf: 'arm', komari: 'arm', sshx: 'armv7-unknown-linux-musleabihf' };
    case 's390x': return { xray: 's390x', cf: null, komari: null, sshx: null };
    case 'ia32': return { xray: '32', cf: '386', komari: '386', sshx: null };
    default: return { xray: null, cf: null, komari: null, sshx: null };
  }
})();
const randName = () => path.join(FP, crypto.randomBytes(3).toString('hex'));
async function acquire(name, url, extractor) {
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
  log(`[下载] ${name} <- ${url}`);
  const dest = randName();
  if (extractor === 'zip-xray') {
    const buf = await downloadBuf(url);
    const bin = unzipEntry(buf, 'xray');
    if (!bin || !bin.length) throw new Error('zip 里没找到 xray');
    fs.writeFileSync(dest, bin);
  } else if (extractor === 'targz-sshx') {
    const buf = await downloadBuf(url);
    const bin = untarGzEntry(buf, 'sshx');
    if (!bin || !bin.length) throw new Error('tar.gz 里没找到 sshx');
    fs.writeFileSync(dest, bin);
  } else {
    await download(url, dest);
  }
  fs.chmodSync(dest, 0o755);
  fs.writeFileSync(savedFile, dest);
  log(`[下载] ${name} 完成`);
  return dest;
}

/* ---------------- 身份（UUID / Reality 密钥，只生成一次） ---------------- */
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
function loadRealityKeys(xrayBin) {
  const f = path.join(FP, 'reality.json');
  try { REALITY = JSON.parse(fs.readFileSync(f, 'utf8')); if (REALITY && REALITY.privateKey) return; } catch {}
  const out = require('child_process').execFileSync(xrayBin, ['x25519'], { encoding: 'utf8' });
  // 新版 xray 输出是三行：PrivateKey: / Password (PublicKey): / Hash32:
  const priv = (out.match(/PrivateKey:\s*(\S+)/) || out.match(/Private key:\s*(\S+)/) || [])[1];
  const pub = (out.match(/\(PublicKey\):\s*(\S+)/) || out.match(/Password:\s*(\S+)/) || out.match(/Public key:\s*(\S+)/) || [])[1];
  if (!priv || !pub) throw new Error('xray x25519 输出解析失败: ' + out);
  REALITY = { privateKey: priv, publicKey: pub };
  fs.writeFileSync(f, JSON.stringify(REALITY), { mode: 0o600 });
  log('[密钥] Reality 密钥对已生成并保存');
}

/* ---------------- 公网 IP / ISP ---------------- */
async function getPublicIp() {
  for (const u of ['https://ipv4.ip.sb', 'https://api.ipify.org', 'https://ipv4.icanhazip.com']) {
    try { const ip = (await fetchText(u, 8000)).trim(); if (/^\d+\.\d+\.\d+\.\d+$/.test(ip)) return ip; } catch {}
  }
  for (const u of ['https://api6.ipify.org', 'https://ipv6.ip.sb', 'https://v6.ident.me']) {
    try { const ip = (await fetchText(u, 8000)).trim(); if (ip.includes(':') && /^[0-9a-fA-F:.]+$/.test(ip)) return ip; } catch {}
  }
  return '';
}
async function fetchIsp() {
  try {
    const t = await fetchText('https://www.cloudflare.com/cdn-cgi/trace', 8000);
    const loc = (t.match(/loc=(\S+)/) || [])[1];
    if (loc) return loc;
  } catch {}
  return '';
}

/* ---------------- Xray 配置（fallback 一口三协议，照 eooce 的结构） ---------------- */
function buildXrayConfig() {
  const P = cfg.ARGO_PORT, VL = P + 1, VM = P + 2, TR = P + 3;
  const sniff = { enabled: true, destOverride: ['http', 'tls', 'quic'], metadataOnly: false };
  const inbounds = [
    {
      tag: 'argo-in', port: P, listen: '::', protocol: 'vless',
      settings: {
        clients: [{ id: UUID, flow: 'xtls-rprx-vision' }], decryption: 'none',
        fallbacks: [
          { dest: VL },
          { path: '/vless-argo', dest: VL },
          { path: '/vmess-argo', dest: VM },
          { path: '/trojan-argo', dest: TR },
        ],
      },
      streamSettings: { network: 'tcp' },
    },
    { tag: 'vless-ws', port: VL, listen: '127.0.0.1', protocol: 'vless', settings: { clients: [{ id: UUID, level: 0 }], decryption: 'none' }, streamSettings: { network: 'ws', security: 'none', wsSettings: { path: '/vless-argo' } }, sniffing: sniff },
    { tag: 'vmess-ws', port: VM, listen: '127.0.0.1', protocol: 'vmess', settings: { clients: [{ id: UUID, alterId: 0 }] }, streamSettings: { network: 'ws', wsSettings: { path: '/vmess-argo' } }, sniffing: sniff },
    { tag: 'trojan-ws', port: TR, listen: '127.0.0.1', protocol: 'trojan', settings: { clients: [{ password: UUID }] }, streamSettings: { network: 'ws', security: 'none', wsSettings: { path: '/trojan-argo' } }, sniffing: sniff },
  ];
  if (cfg.REALITY_PORT) {
    inbounds.push({
      tag: 'reality-in', port: cfg.REALITY_PORT, listen: '::', protocol: 'vless',
      settings: { clients: [{ id: UUID, flow: 'xtls-rprx-vision' }], decryption: 'none' },
      streamSettings: {
        network: 'tcp', security: 'reality',
        realitySettings: { show: false, dest: `${cfg.REALITY_SNI}:443`, xver: 0, serverNames: [cfg.REALITY_SNI], privateKey: REALITY.privateKey, shortIds: [''] },
      },
      sniffing: sniff,
    });
  }
  return { log: { loglevel: 'warning' }, inbounds, outbounds: [{ protocol: 'freedom', tag: 'direct' }] };
}

/* ---------------- 链接 ---------------- */
function buildLinks() {
  const links = [];
  if (ARGO_HOST) {
    const addr = cfg.CFIP || ARGO_HOST;
    const suf = ISP ? `-${ISP}` : '';
    const ed = (p) => encodeURIComponent(p + '?ed=2560');
    links.push(`vless://${UUID}@${addr}:443?encryption=none&security=tls&sni=${ARGO_HOST}&fp=firefox&type=ws&host=${ARGO_HOST}&path=${ed('/vless-argo')}#VLESS-Argo${suf}`);
    const vmess = { v: '2', ps: `VMess-Argo${suf}`, add: addr, port: '443', id: UUID, aid: '0', scy: 'auto', net: 'ws', type: 'none', host: ARGO_HOST, path: '/vmess-argo?ed=2560', tls: 'tls', sni: ARGO_HOST, alpn: '', fp: 'firefox' };
    links.push('vmess://' + Buffer.from(JSON.stringify(vmess)).toString('base64'));
    links.push(`trojan://${UUID}@${addr}:443?security=tls&sni=${ARGO_HOST}&fp=firefox&type=ws&host=${ARGO_HOST}&path=${ed('/trojan-argo')}#Trojan-Argo${suf}`);
  }
  if (cfg.REALITY_PORT && CUR_IP && REALITY) {
    const host = CUR_IP.includes(':') ? `[${CUR_IP}]` : CUR_IP;
    const suf = ISP ? `-${ISP}` : '';
    links.push(`vless://${UUID}@${host}:${cfg.REALITY_PORT}?encryption=none&flow=xtls-rprx-vision&security=reality&sni=${cfg.REALITY_SNI}&fp=firefox&pbk=${REALITY.publicKey}&type=tcp#Reality${suf}`);
  }
  return links;
}

/* ---------------- 推送到 cf-node-hub ---------------- */
async function pushLinks(why) {
  if (!cfg.PUSH_TOKEN) return;
  if (!LINKS.length) { warn('[推送] 暂无链接可推（', why, '）'); return; }
  for (let i = 1; i <= 3; i++) {
    try {
      await postJson(cfg.PUSH_HUB + '/push', cfg.PUSH_TOKEN, { source: cfg.NAME, links: LINKS });
      log(`[推送] 已推送 ${LINKS.length} 条链接到面板（${why}）`);
      return;
    } catch (e) {
      warn(`[推送] 第 ${i} 次失败: ${e.message}`);
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
  warn('[推送] 推送失败（已重试 3 次），不影响节点运行，下个周期再试');
}
async function postSshx(url) {
  if (!cfg.PUSH_TOKEN || !url) return;
  for (let i = 1; i <= 3; i++) {
    try { await postJson(cfg.PUSH_HUB + '/sshx', cfg.PUSH_TOKEN, { source: cfg.NAME, url }); log('[sshx] 链接已上报面板'); return; }
    catch (e) { warn(`[sshx] 第 ${i} 次上报失败: ${e.message}`); await new Promise((r) => setTimeout(r, 3000)); }
  }
}

/* ---------------- 子进程托管（挂了自动拉起） ---------------- */
const children = new Map(); // name -> { child, start(), noRestart }
function supervise(name, startFn) {
  children.set(name, { child: null, startFn });
  startFn();
}
function spawnChild(name, bin, args, opts = {}) {
  const rec = children.get(name);
  const child = spawn(bin, args, { cwd: opts.cwd || FP, stdio: ['ignore', 'pipe', 'pipe'] });
  if (rec) { rec.child = child; rec.lastStart = Date.now(); }
  const onData = opts.onData || ((d) => { if (!cfg.QUIET_MODE) process.stdout.write(`[${name}] ${d}`); });
  child.stdout.on('data', onData);
  child.stderr.on('data', onData);
  child.on('exit', (code, sig) => {
    if (rec && rec.child === child) rec.child = null;
    if (stopping) return;
    // 秒退就退避：3s 起、翻倍、最多 60s，免得把隧道服务商打限流（活过 10 秒算正常，计数清零）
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
function startXray() {
  spawnChild('xray', BIN.xray, ['run', '-c', path.join(FP, 'config.json')], {
    onData: (d) => { if (!cfg.QUIET_MODE) process.stdout.write('[xray] ' + d); },
  });
}
function startCloudflared() {
  if (ARGO_FIXED) {
    spawnChild('cloudflared', BIN.cloudflared,
      ['tunnel', '--edge-ip-version', 'auto', '--no-autoupdate', 'run', '--token', cfg.ARGO_AUTH],
      { onData: () => {} });
    log(`[Argo] 固定隧道启动中，域名: ${cfg.ARGO_DOMAIN}`);
    return;
  }
  // 临时隧道：日志模式输出打进主日志并留 argo.log；安静模式只抓域名，不打不落盘
  const logStream = cfg.QUIET_MODE ? null : fs.createWriteStream(path.join(FP, 'argo.log'), { flags: 'a' });
  let buf = ''; // 累积缓冲：域名可能被切在两个数据块之间，单块匹配会漏抓
  spawnChild('cloudflared', BIN.cloudflared,
    ['tunnel', '--edge-ip-version', 'auto', '--no-autoupdate', '--protocol', 'http2', '--url', `http://localhost:${cfg.ARGO_PORT}`],
    {
      onData: (d) => {
        if (!cfg.QUIET_MODE) process.stdout.write('[cloudflared] ' + d);
        if (logStream) logStream.write(d);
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
  spawnChild('komari', BIN.komari, args, { cwd: FP, onData: () => {} });
}
function startSshx() {
  let buf = ''; let posted = '';
  spawnChild('sshx', BIN.sshx, ['-q', '--shell', fs.existsSync('/bin/bash') ? '/bin/bash' : '/bin/sh'], {
    onData: (d) => {
      buf = (buf + d.toString()).slice(-8192);
      // 必须等链接后面的边界字符到达才认，避免分片末尾先抓到半截链接上报
      const m = buf.match(/https:\/\/sshx\.io\/s\/[A-Za-z0-9]+#[A-Za-z0-9]+(?=[^A-Za-z0-9])/);
      const url = m && m[0];
      if (url && url !== posted) { posted = url; log('[sshx] 已启动（链接已上报面板，不在日志里显示）'); postSshx(url); }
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
  for (const c of cfg.NAME) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return h % 21;
}
function scheduleDailyRestart() {
  const offset = dailyOffset();
  const now = Date.now();
  // 北京时间 = UTC+8；算到下一个 05:00+offset 的毫秒数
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
    CUR_IP = await getPublicIp();
    ISP = await fetchIsp();
    await new Promise((r) => setTimeout(r, 1000));
    for (const rec of children.values()) rec.startFn();
    setTimeout(() => { LINKS = buildLinks(); pushLinks('每日重启'); }, 5000);
    scheduleDailyRestart();
  }, wait);
}

/* ---------------- 安静模式状态行（和 bash 版同格式） ---------------- */
// 全活只报个数；有挂的只列挂掉的简称：XR=xray AG=cloudflared KO=Komari SH=sshx（没启用的不算）
const SHORT_NAME = { xray: 'XR', cloudflared: 'AG', komari: 'KO', sshx: 'SH' };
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
  log(`[启动] 机器名=${cfg.NAME} Argo=${ARGO_FIXED ? '固定(' + cfg.ARGO_DOMAIN + ')' : '临时'} Reality=${cfg.REALITY_PORT ? '开(' + cfg.REALITY_PORT + ')' : '关'} Komari=${cfg.KOMARI_SERVER ? '开' : '关'} sshx=${cfg.SSHX_ENABLE ? '开' : '关'} 推送=${cfg.PUSH_TOKEN ? '开' : '关'}`);
  startHttp(); // 先占住平台端口，健康检查别超时

  if (!ARCH.xray) { console.error('不支持的架构:', process.arch); process.exit(1); }
  const ver = cfg.XRAY_VERSION ? `/download/v${cfg.XRAY_VERSION}/` : '/latest/download/';
  BIN.xray = await acquire('xray', `https://github.com/XTLS/Xray-core/releases${ver}Xray-linux-${ARCH.xray}.zip`, 'zip-xray');
  if (!ARCH.cf) { console.error('这个架构没有 cloudflared 官方构建:', process.arch); process.exit(1); }
  BIN.cloudflared = await acquire('cloudflared', `https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${ARCH.cf}`, 'plain');

  loadUuid();
  if (cfg.REALITY_PORT) loadRealityKeys(BIN.xray);

  CUR_IP = await getPublicIp();
  ISP = await fetchIsp();
  if (cfg.REALITY_PORT && !CUR_IP) warn('[IP] 没取到公网 IP，Reality 链接先不生成，下个周期补');

  const configPath = path.join(FP, 'config.json');
  fs.writeFileSync(configPath, JSON.stringify(buildXrayConfig(), null, 2), { mode: 0o600 });
  await new Promise((resolve, reject) => {
    execFile(BIN.xray, ['run', '-test', '-c', configPath], (e, stdout, stderr) => {
      if (e) { console.error('[xray] 配置校验失败:', stdout, stderr); reject(new Error('xray config test failed')); }
      else { log('[xray] 配置校验通过'); resolve(); }
    });
  });

  if (cfg.KOMARI_SERVER && (cfg.KOMARI_TOKEN || cfg.KOMARI_AD_KEY)) {
    try { BIN.komari = await acquire('komari', `https://github.com/komari-monitor/komari-agent/releases/latest/download/komari-agent-linux-${ARCH.komari}`, 'plain'); }
    catch (e) { warn('[Komari] Agent 下载失败，跳过:', e.message); }
  } else if (cfg.KOMARI_SERVER || cfg.KOMARI_TOKEN || cfg.KOMARI_AD_KEY) {
    warn('[Komari] KOMARI_SERVER 必填且要配 TOKEN 或自动发现密钥其一，没配全，跳过');
  }
  if (cfg.SSHX_ENABLE) {
    if (!ARCH.sshx) warn('[sshx] 这个架构没有官方 sshx 构建，跳过');
    else {
      try { BIN.sshx = await acquire('sshx', `https://s3.amazonaws.com/sshx/sshx-${ARCH.sshx}.tar.gz`, 'targz-sshx'); }
      catch (e) { warn('[sshx] 下载失败，跳过:', e.message); }
    }
  }

  supervise('xray', startXray);
  supervise('cloudflared', startCloudflared);
  if (BIN.komari) supervise('komari', startKomari);
  if (BIN.sshx) supervise('sshx', startSshx);

  LINKS = buildLinks();
  if (LINKS.length) log('[链接]\n' + LINKS.join('\n'));
  await pushLinks('启动');
  setInterval(() => {
    (async () => {
      const ip = await getPublicIp();
      if (ip && ip !== CUR_IP) { CUR_IP = ip; ISP = await fetchIsp(); LINKS = buildLinks(); }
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
