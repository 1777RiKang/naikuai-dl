# naikuai-dl

## 简介

基于 VPS 的 GitHub 加速下载站，支持搜索项目、一键下载 release 文件、文件管理。自带 Web 界面，无需手动复制链接。

## 功能

- **GitHub 搜索**：输入项目名称或 `owner/repo`，直接搜索 GitHub 项目
- **Release 下载**：展示所有 release 版本及附件，一键通过 VPS 代理下载
- **文件管理**：已下载文件列表，支持搜索、排序、删除
- **认证保护**：Nginx Basic Auth + Flask API Key 双重认证
- **GitHub Token**：支持配置 Token，突破 API 速率限制

## 演示

> 演示站为公共服务，如有大规模使用需求请自行部署。

**方式一：使用域名（推荐）**

需要先将域名 DNS 解析到 VPS IP，然后配置 SSL 证书：
```bash
# 安装 certbot
apt install certbot python3-certbot-nginx

# 申请证书（自动配置 Nginx）
certbot --nginx -d dl.yourdomain.com
```

访问：https://dl.yourdomain.com

**方式二：使用 IP 直接访问**

无需域名，直接通过 IP 访问（HTTP）：

```
http://你的VPS_IP
```

> 注意：IP 直接访问无法使用 HTTPS，浏览器可能会提示不安全。
> 如需 HTTPS，可以使用自签名证书：
> ```bash
> # 生成自签名证书
> openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
>   -keyout /etc/ssl/private/selfsigned.key \
>   -out /etc/ssl/certs/selfsigned.crt
> ```

## 部署

### 环境要求

- VPS：1 核 / 512MB+ 内存即可
- Python 3 + pip
- Nginx
- curl, wget（通常系统已预装）
- GitHub Personal Access Token（推荐）

### 1. 安装依赖

```bash
pip install flask requests
# 也需要 curl 和 wget（通常已预装）
sudo apt install curl wget
```

### 2. 部署后端

```bash
# 创建目录
mkdir -p /opt/github-proxy

# 上传 github_proxy.py 到 /opt/
cp github_proxy.py /opt/github_proxy.py

# 创建 systemd 服务
cat > /etc/systemd/system/github-proxy.service << 'EOF'
[Unit]
Description=GitHub Proxy Download Service
After=network.target

[Service]
Type=simple
EnvironmentFile=/opt/github-proxy.env
ExecStart=/usr/bin/python3 /opt/github_proxy.py
Restart=always
RestartSec=5
WorkingDirectory=/opt

[Install]
WantedBy=multi-user.target
EOF

# 配置环境变量
cat > /opt/github-proxy.env << 'EOF'
GITHUB_TOKEN=你的token
API_KEY=随机生成的密钥
EOF

# 生成随机 API_KEY
# openssl rand -hex 16 >> /opt/github-proxy.env

# 启动服务
systemctl daemon-reload
systemctl enable github-proxy
systemctl start github-proxy
```

### 3. 部署前端

```bash
# 上传 index.html 到 /var/www/downloads/
mkdir -p /var/www/downloads
cp index.html /var/www/downloads/index.html

# 创建下载目录
mkdir -p /downloads
```

### 4. 配置 Nginx

**方式一：使用域名（HTTPS）：**

```nginx
server {
    server_name dl.yourdomain.com;
    root /var/www/downloads;

    auth_basic "Download Station";
    auth_basic_user_file /etc/nginx/.htpasswd;

    location / {
        try_files $uri $uri/ =404;
    }

    location /api/ {
        auth_basic off;
        alias /downloads/;
        autoindex on;
        autoindex_format json;
    }

    location /dl/ {
        alias /downloads/;
        add_header Content-Disposition "attachment";
    }

    location /gh/ {
        proxy_pass http://127.0.0.1:5000/gh/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        # !!! 重要：将下面的 你的API_KEY 替换为你在 .env 文件中设置的 API_KEY !!!
        proxy_set_header X-API-Key 你的API_KEY;
        proxy_read_timeout 300s;
    }

    listen 443 ssl;
    ssl_certificate /path/to/fullchain.pem;
    ssl_certificate_key /path/to/privkey.pem;
}

# 重载 Nginx
nginx -t && systemctl reload nginx
```

**方式二：无域名（IP 直接访问）：**

```nginx
server {
    listen 80;
    server_name _;

    root /var/www/downloads;

    auth_basic "Download Station";
    auth_basic_user_file /etc/nginx/.htpasswd;

    location / {
        try_files $uri $uri/ =404;
    }

    location /api/ {
        auth_basic off;
        alias /downloads/;
        autoindex on;
        autoindex_format json;
    }

    location /dl/ {
        alias /downloads/;
        add_header Content-Disposition "attachment";
    }

    location /gh/ {
        proxy_pass http://127.0.0.1:5000/gh/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-API-Key 你的API_KEY;
        proxy_read_timeout 300s;
    }
}
```

重载 Nginx：
```bash
nginx -t && systemctl reload nginx
```

### 5. 配置 Basic Auth

```bash
# 安装 htpasswd 工具
apt install apache2-utils

# 创建用户
htpasswd -c /etc/nginx/.htpasswd 你的用户名
```

### 认证说明

本项目采用双重认证机制：

1. **Nginx Basic Auth**：所有页面访问需要用户名密码
2. **Flask API Key**：Nginx 在代理请求时自动注入 `X-API-Key` 头，Flask 验证该 Key

API Key 仅在 Nginx 配置中设置，前端代码中不包含任何密钥。

## 项目结构

```
├── github_proxy.py      # Flask 后端
├── index.html           # 前端页面
├── nginx.conf           # Nginx 配置模板
├── github-proxy.service # systemd 服务文件
├── LICENSE              # MIT License
└── README.md            # 本文件
```

## License

MIT
