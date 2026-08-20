# 盘舟 PanVault

盘舟是一个邀请制的百度网盘自动转存与同名监控网站。它提供网页和 Excel 任务入口、每小时目录扫描、精确同名分组、一次性删除票据、审计日志以及版本化 REST API。

## 功能与安全边界

- 每位成员绑定自己的百度 OAuth 账号，数据按用户隔离。
- 应用目录模式可使用仓库内 `baidu-drive` skill / `bdpan` 适配器完成转存、扫描和删除。
- 全盘模式使用官方 OAuth API 扫描；全盘删除依赖隔离浏览器，是实验功能，必须人工双重确认，未校准或状态变化时失败关闭。
- Token、提取码、Cookie、真实工作簿和浏览器配置不会进入 Git，也不会出现在 API 响应中。

## 本地开发

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

生成 Fernet 主密钥：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

运行测试与检查：

```bash
pytest
ruff check .
python manage.py check
```

## Linux VPS 部署

1. 注册百度网盘开放平台应用，配置生产 HTTPS 回调地址。
2. 将 `.env.example` 复制为 `.env` 并替换所有示例密钥。
3. 将 TLS 证书放到 `deploy/certs/fullchain.pem` 和 `deploy/certs/privkey.pem`，修改 `deploy/nginx.conf` 域名。
4. 运行 `docker compose up -d --build`。
5. 创建管理员：`docker compose exec web python manage.py createsuperuser`。

数据库备份脚本位于 `deploy/backup.sh`，建议由宿主机 cron 每日调用。恢复前应停止 Web 与 Worker，并先保留当前数据库快照。

## API

入口为 `/api/v1/`，包含 `drive-connections`、`transfers`、`imports`、`monitor-rules`、`duplicate-groups`、`deletion-tickets` 和只读 `audit-events`。使用 Django 会话认证和 CSRF 保护。

## 宝塔迁移

宝塔可继续使用 Compose，或分别配置 Gunicorn、Celery Worker、Celery Beat、PostgreSQL、Redis 与 Nginx。必须保留同一 `PANVAULT_MASTER_KEY`，否则已有加密凭据将无法解密。
