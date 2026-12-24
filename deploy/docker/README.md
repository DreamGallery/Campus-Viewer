# Docker 资源更新器

使用 Docker Hub 镜像下载、解包游戏资源并上传到 R2，供 Cloudflare 网页读取。需要 Docker 和 Compose v2。

镜像：`dreamgallery/campus-r2-updater:cf31`，架构 `linux/amd64`。

## 配置与启动

在 `deploy/docker/` 目录执行；已有配置文件请保留：

```sh
cp .env.example .env
cp ../.env.r2.example .env.r2.local
chmod 600 .env .env.r2.local
```

- `.env`：设置 `HATSUBOSHI_CREDENTIALS_DIR` 为游戏账号目录的绝对路径，`CAMPUS_UPDATER_IMAGE` 为镜像版本。
- `.env.r2.local`：填写 R2 endpoint、桶名、专用前缀、访问密钥和可选资源域名。桶名与前缀必须和 Worker 配置一致。
- 账号目录内放置 `account.json`，格式为 `{"refresh_token":"..."}`。目录权限设为 `700`、文件为 `600`，目录保持可写以保存轮换令牌。

单独部署时复制 `docker-compose.yaml`、`.env.example` 和上级目录的 `.env.r2.example`，将两个示例分别保存为 `.env`、`.env.r2.local` 后填写。实际配置与账号文件不上传仓库或镜像。

```sh
docker compose config --quiet
docker compose pull updater
docker compose up -d updater
docker compose logs -f --tail=100 updater
```

首次启动下载网站所需资源并建立增量包基线，出现 `R2: 发布完成` 后网页可读取新资源。默认每轮完成后等待六小时检查更新，失败后最多十五分钟重试。日志显示处理阶段、上传进度和下次检查时间。

## 更新与数据

原始剧情语音包保存在 `/runtime/cache/audio/banks/`。更新器校验后复用原包，按内容哈希上传网页实际引用的 ACB 文件。

镜像标签格式为 `cfN`，其中 `N` 为递增的版本号。部署时固定使用已发布的版本；修改 `.env` 后执行 `docker compose pull updater` 和 `docker compose up -d updater`，保留原有挂载、账号目录和配置。

`campus-r2-updater_runtime` 卷保存仓库、缓存、发布版本和增量基线。普通升级不要执行 `down -v`；同一 R2 前缀只运行一个更新器。

本地发布默认保留 2 份（含当前版本），每轮成功检查后清理多余版本。在 `.env.r2.local` 中设置 `CAMPUS_LOCAL_RELEASES_KEEP=1` 可仅保留当前版本，设为 `0` 关闭自动清理。缓存、R2 对象和最近五份增量下载包不受影响。

默认从游戏 API 获取 masterdb，Toolkit 配置使用 `API` 分支。容器无需开放入站端口，需要访问 GitHub、游戏资源服务和 R2。

R2、OAuth、语音分片读取与资源保留规则见[Cloudflare 部署说明](../../docs/cloudflare-deployment.md)。

## 发布更新器镜像

维护者在 GitHub Actions 的仓库 Secrets 中配置 `DOCKERHUB_USERNAME` 和 `DOCKERHUB_TOKEN`。令牌需要有目标镜像仓库的写入权限。

确认 `main` 上的发布提交后，为它创建下一个未使用的 `cfN` 标签并推送到 GitHub。[发布工作流](../../.github/workflows/publish-updater.yml) 会运行 Python 测试，构建并检查 `linux/amd64` 镜像，然后使用同名标签推送到 Docker Hub。普通分支推送不会触发发布。已有部署需要在 `.env` 中更新 `CAMPUS_UPDATER_IMAGE` 并重新拉取镜像。

如果 Git 标签已推送但没有触发构建，可在 Actions 中选择 **Publish updater to Docker Hub → Run workflow**，选择 `main` 并填写已有标签。工作流会检出该标签对应的代码，检测到 Docker Hub 已有同名镜像时会停止发布。
