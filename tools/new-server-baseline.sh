#!/bin/bash
# 新服务器主机基线脚本（在新机上以 ubuntu 身份运行）
# 用法：bash new-server-baseline.sh <主机名>   例如 bash new-server-baseline.sh fra-2
# 内容与 fra-1（原 amd-fra-1）的已验证配置一致：swap、UFW、fail2ban、chrony、Docker、muse 用户、sshd 基线。
# 前置：开实例时已注入舰队公钥（pi / Studio / Muse / 应急 RSA）。
set -x
HN="${1:?需要主机名参数}"
sudo hostnamectl set-hostname "$HN"
grep -q "$HN" /etc/hosts || echo "127.0.1.1 $HN" | sudo tee -a /etc/hosts
# 1G swap + fstab
if ! swapon --show | grep -q swapfile; then
  sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
  grep -q "/swapfile" /etc/fstab || echo "/swapfile none swap sw 0 0" | sudo tee -a /etc/fstab
fi
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -qq
sudo apt-get install -y -qq ufw fail2ban chrony unattended-upgrades curl ca-certificates gnupg
# Docker CE（官方源，架构与发行代号自动识别）
if ! docker --version >/dev/null 2>&1; then
  sudo install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  sudo chmod a+r /etc/apt/keyrings/docker.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list
  sudo apt-get update -qq
  sudo apt-get install -y -qq docker-ce docker-ce-cli containerd.io
fi
sudo usermod -aG docker ubuntu
sudo systemctl enable --now docker chrony unattended-upgrades 2>/dev/null
# muse 用户（无 sudo，Muse 的管理入口；钥匙从 ubuntu 的 authorized_keys 里挑 Muse 那把）
if ! id muse >/dev/null 2>&1; then sudo useradd -m -s /bin/bash muse; fi
KEYLINE=$(grep "AAAAC3NzaC1lZDI1NTE5AAAAINMN6KtpDkXP2k" ~/.ssh/authorized_keys)
sudo mkdir -p /home/muse/.ssh; echo "$KEYLINE" | sudo tee /home/muse/.ssh/authorized_keys >/dev/null
sudo chmod 700 /home/muse/.ssh; sudo chmod 600 /home/muse/.ssh/authorized_keys; sudo chown -R muse:muse /home/muse/.ssh
# sshd 基线（密码登录保持开 — Ren 的决定，靠 fail2ban 兜底）
printf "PermitRootLogin prohibit-password\nPasswordAuthentication yes\nKbdInteractiveAuthentication no\nMaxAuthTries 6\nPubkeyAuthentication yes\n" | sudo tee /etc/ssh/sshd_config.d/99-baseline.conf
# Minimal 镜像里 60-cloudimg-settings.conf 会把密码登录压成 no，必须改掉（谁先读到谁生效）
sudo sed -i "s/^PasswordAuthentication no/PasswordAuthentication yes/" /etc/ssh/sshd_config.d/60-cloudimg-settings.conf 2>/dev/null
sudo sshd -t && sudo systemctl restart ssh
# IPv6 临时地址关掉（地址固定）
printf "net.ipv6.conf.all.use_tempaddr = 0\nnet.ipv6.conf.default.use_tempaddr = 0\n" | sudo tee /etc/sysctl.d/99-ipv6-tempaddr.conf
sudo sysctl -p /etc/sysctl.d/99-ipv6-tempaddr.conf
# fail2ban
printf "[sshd]\nenabled = true\nport = ssh\nmaxretry = 5\nbantime = 3600\nfindtime = 600\n" | sudo tee /etc/fail2ban/jail.d/sshd.local
sudo systemctl enable --now fail2ban; sudo systemctl restart fail2ban
# 清 Oracle 镜像自带的 REJECT 规则，再启用 UFW（端口与 0/1 一致）
sudo iptables -D INPUT -j REJECT --reject-with icmp-host-prohibited 2>/dev/null
sudo ip6tables -D INPUT -j REJECT --reject-with icmp6-adm-prohibited 2>/dev/null
sudo ufw default deny incoming; sudo ufw default allow outgoing; sudo ufw default deny routed
sudo ufw allow 22/tcp; sudo ufw allow 443/tcp; sudo ufw allow 443/udp; sudo ufw allow 8443/tcp; sudo ufw allow 2096/tcp
sudo ufw --force enable
if [ -d /etc/iptables ]; then sudo sh -c "iptables-save > /etc/iptables/rules.v4"; sudo sh -c "ip6tables-save > /etc/iptables/rules.v6" 2>/dev/null; fi
# 本机身份密钥（舰队互访用）
if [ ! -f ~/.ssh/id_ed25519 ]; then ssh-keygen -t ed25519 -N "" -C "ubuntu@$HN" -f ~/.ssh/id_ed25519 -q; fi
echo "=== 基线完成，重启后按 SOP 第 6 节验证 ==="
echo "本机公钥（要发回给 Muse 并入舰队清单）："; cat ~/.ssh/id_ed25519.pub
