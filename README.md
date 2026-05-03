# QQ / 飞书 / 钉钉 统一部署机器人

## 功能概览

- 统一 Dashboard 管理 AI、飞书、QQ、钉钉配置
- AI 支持自定义模型列表、一键切换、在线测试
- 支持主机器人进程重启
- 飞书提供 Dashboard 承载与消息回调能力
- QQ 提供 OneBot 11 / go-cqhttp 接入
- 钉钉已补齐配置面板、配置读写、状态检查与接入文档字段

## 当前平台能力矩阵

| 平台 | 配置管理 | 状态查看 | 连接测试 | 消息收发 |
|---|---|---|---|---|
| AI | ✅ | ✅ | ✅ | ✅ |
| 飞书 | ✅ | ✅ | ✅ | ✅ |
| QQ | ✅ | ✅ | ✅（health） | ✅ |
| 钉钉 | ✅ | ✅ | ✅（字段检查） | ⏳ |

> 说明：钉钉控制台与配置接口已接通，但消息回调链路仍需继续实现后才能做到和飞书 / QQ 一样的闭环收发。

## Dashboard 接口

由飞书 HTTP 服务统一承载：

- `GET /dashboard`
- `GET /api/dashboard/config`
- `POST /api/dashboard/config`
- `GET /api/dashboard/status`
- `POST /api/dashboard/restart`
- `POST /api/dashboard/test-chat`
- `POST /api/dashboard/test-platform`

兼容旧接口：

- `GET /api/config`
- `POST /api/config`
- `POST /api/chat`
- `POST /api/restart-bot`

## 主要配置项

### AI

```yaml
ai:
  enabled: true
  provider: openrouter
  model: minimax/minimax-m2.5:free
  api_key: sk-or-v1-xxx
  http_referer: https://example.com
  system_prompt: 你是一个有帮助的助手。
  temperature: 0.7
  max_tokens: 1000
  models: []
```

### 飞书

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

### QQ

```yaml
qq:
  enabled: false
  ws_host: 127.0.0.1
  ws_port: 8080
  bot_qq: '0'
  access_token: ''
  go_cqhttp_path: ./go-cqhttp
```

### 钉钉

```yaml
dingtalk:
  enabled: false
  bot_name: dingtalk-bot
  listen_host: 0.0.0.0
  listen_port: 8082
  callback_path: /dingtalk/callback
  client_id: ''
  client_secret: ''
  app_key: ''
  app_secret: ''
  token: ''
  secret: ''
  robot_code: ''
```

## Windows 本机调试

1. 创建虚拟环境并安装依赖：

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

2. 复制示例配置：

```powershell
copy config.local.example.yaml config.local.yaml
```

3. 填写 `config.local.yaml` 中至少以下内容：
   - `ai.api_key`
   - `feishu.app_id`
   - `feishu.app_secret`

4. 启动：

```powershell
.\.venv\Scripts\python main.py -c config.local.yaml
```

5. 打开控制台：

- `http://127.0.0.1:8081/dashboard`

如果使用 `file://` 打开 `dashboard.html`，可先在浏览器控制台执行：

```js
localStorage.setItem('feishuDashboardApi', 'http://127.0.0.1:8081')
```

## Linux / 服务器启动

```bash
pip install -r requirements.txt
python main.py --config config.yaml
```

或：

```bash
pm2 start ecosystem.config.js
pm2 save
```

## 验证建议

### AI
- 在 Dashboard 保存 AI 配置
- 点击“测试 AI”
- 在右侧聊天窗口发送一条消息

### 飞书
- 在 Dashboard 保存飞书配置
- 点击“测试飞书”
- 配置事件回调到 `/feishu/callback`

### QQ
- 启动 go-cqhttp
- 在 Dashboard 保存 QQ 配置
- 点击“测试 QQ”
- 确认 `http://host:port/health` 可访问

### 钉钉
- 在 Dashboard 保存钉钉字段
- 点击“测试钉钉”
- 当前测试会检查必要字段是否完整

## 文档

- [QQ_SETUP.md](QQ_SETUP.md)
- [FEISHU_SETUP_COMPLETE.md](FEISHU_SETUP_COMPLETE.md)
- [DINGTALK_SETUP.md](DINGTALK_SETUP.md)

## 安全提醒

- 不要把含真实密钥的 `config.yaml` / `config.local.yaml` 上传到 GitHub
- 建议提交前只保留 `config.local.example.yaml` 这样的脱敏模板
- Dashboard 保存时，密码字段留空不会覆盖服务端现有密钥
