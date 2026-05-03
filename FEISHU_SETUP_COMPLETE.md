# 飞书机器人完整部署流程

## 当前能力

飞书侧目前承担两部分职责：

1. 飞书消息回调与回复
2. Dashboard 页面与统一配置 API 承载

## 对应配置

```yaml
feishu:
  enabled: true
  app_id: cli_xxx
  app_secret: xxx
  bot_name: aibot
  verification_token: ''
  encrypt_key: ''
  listen_host: 0.0.0.0
  listen_port: 8081
  url_prefix: ''
```

## 飞书开放平台配置

### 1. 创建企业自建应用

在飞书开放平台创建应用，并记录：

- App ID
- App Secret

### 2. 添加机器人能力

为应用启用机器人能力。

### 3. 添加权限

至少需要：

- `im:message`
- `im:chat:readonly`

### 4. 配置事件回调

回调地址：

```text
https://你的域名/feishu/callback
```

并记录页面给出的：

- Verification Token
- Encrypt Key（如果开启）

## Dashboard 访问

默认：

```text
http://127.0.0.1:8081/dashboard
```

如果通过 Nginx 挂在子路径，例如：

```text
https://example.com/feishu/dashboard
```

则需要把：

```yaml
feishu:
  url_prefix: /feishu
```

与浏览器访问路径保持一致。

## 可用接口

飞书服务当前还承载以下接口：

- `GET /api/dashboard/config`
- `POST /api/dashboard/config`
- `GET /api/dashboard/status`
- `POST /api/dashboard/restart`
- `POST /api/dashboard/test-chat`
- `POST /api/dashboard/test-platform`

## 本地验证

1. 填写飞书配置
2. 启动主程序
3. 打开 `/dashboard`
4. 点击“测试飞书”
5. 若测试通过，说明可成功获取 `tenant_access_token`

## 反向代理建议

Nginx 反向代理目标：

```text
http://127.0.0.1:8081
```

如果面板走子路径，请同时设置 `url_prefix`。

## 常见问题

### 1. Dashboard 404

检查：

- 飞书服务是否已启动
- 访问路径是否和 `url_prefix` 一致
- 本地是否错误地直接双击打开 HTML

### 2. 测试飞书失败

检查：

- `app_id` / `app_secret` 是否正确
- 飞书应用是否已发布
- 外网环境是否能访问飞书开放平台

### 3. 聊天接口报 401

通常是 AI 配置中的 API Key 无效，不是飞书凭据本身出错。

## 安全建议

- 不要把真实 `app_secret` 提交到 GitHub
- 提交代码时优先保留 `config.local.example.yaml` 作为模板
