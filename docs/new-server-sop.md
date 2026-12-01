# 新服务器上线 SOP（Oracle 云舰队）

> 依据 2026-12-01 法兰克福 `amd-fra-1` 的完整实操整理，每一步都实际验证过。
> 舰队现状：服务器 0 / 1（圣何塞，`0.111184.xyz` / `1.111184.xyz`）、`fra-1`（法兰克福 AMD）。
> 待落地：东京 ARM 旗舰 4C/24G/200G、新加坡 ARM 2C/12G/150G + AMD、法兰克福 ARM 2C/12G/150G、圣何塞 ARM 2C/12G/150G（+ 现有 0/1 的迁移另案）。

## 0. 命名与总原则

- 主机名 = 简短的 `<区域码>-<序号>`：区域码用 jp（东京）、sg（新加坡）、fra（法兰克福）、sj（圣何塞新机）；同区域按落地顺序编号，如东京旗舰 `jp-1`、新加坡 ARM `sg-1`、新加坡 AMD `sg-2`、法兰克福 ARM `fra-2`。域名与主机名一致：`<主机名>.111184.xyz`。0、1 是历史数字命名，保持不动。
- 镜像统一 Canonical Ubuntu 26.04（ARM 选 aarch64 版，AMD 选 x86 版；法兰克福 AMD 只有 Minimal 版，可用）。
- 磁盘铁律：每账号免费块存储总计 **200 GB**（所有启动卷相加）；API 建启动卷**最小 50 GB**（文档写 47，实际 50）；启动卷**只能扩不能缩**；ARM 的 OCPU/内存可停机改规格，磁盘扩容在线即可。
- 开实例时注入舰队公钥四把：Pi、Studio、Muse、应急 RSA（`ssh-key-2023-12-07`）。

## 1. 开实例（OCI 侧）

- 免费号每区配比：1 台 ARM + 至多 1 台 AMD Micro。东京 PAYG 号只开 ARM 旗舰，不配 AMD。
- 可用区坑：法兰克福 Micro 只在 **AD-3** 有额度（AD-1/2 报 LimitExceeded）；新加坡只有 1 个 AD 且容量紧缺，ARM 与 AMD 不要同时高频抢（同租户 API 会 429），先保 ARM。
- 抢机用 catcher（见本目录 `catcher/`）：30–40 秒间隔、429 自动退避、成功写 SUCCESS 并退出。抢到后先核对规格与公网 IP，再往下走。

## 2. 云侧网络（VCN / IPv6 / 安全列表）

新区域没有 VCN 时先建：VCN（10.0.0.0/16）→ IGW → 默认路由 0.0.0.0/0 → IGW → 公共子网。

IPv6 四步（缺一不可，法兰克福实测）：
1. VCN 分配 Oracle GUA 前缀（API `add_ipv6_vcn_cidr`，得 /56）；
2. 子网划一个 /64（`add_ipv6_subnet_cidr`）；
3. 路由表加 `::/0 → IGW`；
4. 给实例 VNIC 分配 IPv6（`create_ipv6`）。
5. **安全列表出站必须单独加 `all → ::/0`**（默认只有 IPv4 出站，漏了会表现为“能被连、连不出去”）。

安全列表入站（v4、v6 各一份，与 UFW 端口一致）：22/tcp、443/tcp、443/udp、8443/tcp、2096/tcp。

参考脚本：oci-manager 仓库 `tools/` 目录的 `ipv6_setup.py`、`ipv6_assign.py`、`fix_egress6.py`（Muse 在 2026-12-01 法兰克福实操时所写、验证可用后留存的；2026-12-01 晚归入仓库 tools/，原放在 app 的 data/ 目录。用法见 tools/README.md：拷进 data/ 后在 oci-manager 容器里跑，用对应账号 profile）。

## 3. 域名（Cloudflare）

- 操作入口在 **Pi**：专用凭证文件 `~/.config/secrets/cloudflare.env`（权限 600），内有三个分工令牌 — 改 DNS 用 `CF_DNS_API_TOKEN`，另有 `CF_OPS_API_TOKEN`、`CF_CONTROL_API_TOKEN` 与账号 ID。在 Pi 上用脚本调 CF API 加记录，不要把令牌拷出 Pi。（ddns-go 自己配置里的那把是它专用的，不拿来做日常 DNS 操作。）
- 每台新机加两条直连记录：`A <主机名> → 公网 IPv4`、`AAAA <主机名> → 公网 IPv6`，**proxied 关（仅 DNS）**，与 0/1 保持一致（SSH 直连需要）。
- 每台机另配**一个**代理名（走 CF 橙云 proxied 的 A+AAAA，指向同一台机）：格式 = **区域码 + 短词**，短词每台一个（go / py / js …）— 例：fra-1 的代理名是 `fra-go`。0、1 的 `go`、`py` 是无前缀的历史名，保持不动。新机落地时按此格式取名并回填本节。
- 加完用 `dig +short A/AAAA <主机名>.111184.xyz @1.1.1.1` 验证（直连应返回源站 IP，代理名应返回 CF 的 anycast IP），再用域名 SSH 登录一次。

## 4. 主机基线

跑本仓库 `tools/new-server-baseline.sh <主机名>`，内容即 0/1 的现行基线：

- 主机名、时区 UTC（镜像默认已是）；
- 1G `/swapfile` 并写入 fstab；
- chrony 校时（保持时钟准，证书/Reality/令牌都依赖它）；
- fail2ban（sshd jail：5 次失败封 1 小时）、unattended-upgrades；
- Docker CE（官方源；注意架构 amd64/arm64 与发行代号要用机器自己的，26.04 是 resolute）；
- 用户：`ubuntu`（sudo+docker，舰队公钥）、`muse`（无 sudo，仅 Muse 的钥匙，管理入口）；
- sshd：禁 root 直登、**密码登录保持开**（Ren 的决定：怕密钥出问题时登不上；由 fail2ban 兜底。注意 Minimal 镜像的 `60-cloudimg-settings.conf` 会把密码登录压成 no，脚本已处理）。新机默认所有账号无密码（锁定状态），密码登录要真能用需另行 `sudo passwd ubuntu` 设置；
- IPv6 临时地址关闭（`use_tempaddr=0`，保证地址固定）；
- 防火墙：先删 Oracle 镜像自带 iptables 的 `REJECT` 兜底规则，再启用 UFW（默认拒绝入站，端口同第 2 节）。

代理栈（xray/hysteria2/trojan-go/gost+WARP/cloudflared/nginx）**不在基线内**：按 Ren 决定，有明确用途时再装，且每台的 UUID/密钥/隧道凭证必须新生成，不许从 0/1 拷贝。

## 5. 舰队登录关系（Pi 为枢纽，方向不可反）

设计（Ren 定）：**云服务器不许访问家里**。家里是受保护的一侧，所有跨界连接都由家里一侧主动发起：

- **Pi → 云服务器**：Pi 的 config 有 `0`、`1`、`fra-1` 别名（域名），随时可登。
- **云服务器 ↔ 云服务器**：全互通。每台生成自己的 ed25519 密钥（注释 `ubuntu@<主机名>`）；把舰队公钥（Pi、Studio、Muse、应急 RSA、各云服务器自己的）合并成一份 `authorized_keys` 发到每台云服务器的 `ubuntu`（旧文件先备份 `authorized_keys.bak-日期`）。config 里只配云端同伴别名。
- **Pi 的 `authorized_keys` 不放云服务器的钥匙**；Mac 的 `authorized_keys` 只留 Pi 等家庭侧钥匙，不加云服务器的。
- **Mac ↔ Pi**：双向原已开通（Mac 的 `Host pi`、Pi 的 `studio`/`mbp` 别名），保持不动；Mac 不配云服务器别名 — 人上服务器的路径是先到 Pi、再从 Pi 跳过去（“从 Pi 跳”指的就是这个）。
- **Muse**：VM 经 Tailscale 直达 Pi（`pi@home-pi`），再跳各云服务器；云服务器上另有 `muse` 用户供 Muse 直连管理。
- 红线：不要给云服务器建任何进家里的通道（反向隧道、WG peer、端口转发都不行），除非 Ren 明确要求那一条。

## 6. 验证清单（逐项打勾才算上线）

1. 重启一次，确认自动恢复；
2. IPv4、IPv6 各 SSH 登录一次成功；
3. `curl -6 https://ifconfig.co/ip` 返回本机 IPv6（出站 v6 通）；
4. `swapon --show` 有 1G swap；`ufw status` active 且端口齐；
5. fail2ban、chrony、docker 均为 active；`sshd -T | grep passwordauthentication` 为 yes；
6. 域名 dig 解析正确且能用域名登录；
7. 登录抽测：Pi → 本机、本机 → 另一台云服务器各成功一次；并确认本机没有通往家庭内网的任何配置；
8. （抢机来的 ARM）核对 OCPU/内存/启动卷大小与计划一致，并记入舰队清单。

## 7. 已知坑速查

- API 建盘最小 50 GB，不是文档的 47 GB。
- 安全列表漏加 v6 出站规则 → IPv6 只进不出。
- Minimal 镜像 cloudimg 配置压掉密码登录（见第 4 节）。
- Oracle 镜像自带 iptables REJECT 规则不清掉，UFW 放行了也不通。
- 同租户抢机 + 开机并发会触发 429：错峰、退避，别让 AMD 和 ARM 在同账号抢 API 额度。
- 新加坡 ARM 预计最难抢（参考他人经验约 12 小时量级），catcher 挂着即可，不要人工频繁试。
