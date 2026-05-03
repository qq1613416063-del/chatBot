# 钉钉机器人接入说明

## 当前实现范围

当前项目已经支持：

- Dashboard 中集中管理钉钉配置
- 通过 `/api/dashboard/config` 读写钉钉配置
- 通过 `/api/dashboard/status` 查看钉钉启用状态
- 通过 `/api/dashboard/test-platform` 检查钉钉必要字段

当前尚未完成：

- 钉钉事件回调服务
- 钉钉消息接收与回复闭环
- 与 DeployExecutor 的实际联动

## 推荐接入方式

建议使用**企业内部应用机器人**模式，字段与当前 Dashboard 对应：

```yaml
dingtalk:
  enabled: true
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

## 字段说明

- `bot_name`: 控制台显示名
- `listen_host`: 预留回调监听地址
- `listen_port`: 预留回调监听端口
- `callback_path`: 预留回调路径
- `client_id` / `client_secret`: 钉钉开放平台应用凭据
- `app_key` / `app_secret`: 应用标识与密钥
- `token` / `secret`: 回调验签字段
- `robot_code`: 机器人编码

## 在 Dashboard 中配置

1. 打开 `/dashboard`
2. 找到“钉钉配置”分区
3. 填写上述字段
4. 点击“保存全部配置”
5. 点击“测试钉钉”

如果提示缺少字段，请补齐：

- `client_id`
- `client_secret`
- `robot_code`

## 后续实现建议

如果要把钉钉补齐为和飞书 / QQ 一样的可用平台，下一步需要新增：

1. `modules/dingtalk_bot.py`
2. 回调验签逻辑
3. 接收消息并调用 AI / DeployExecutor
4. 发送消息接口
5. `main.py` 中的生命周期接线

## 上线前注意

- 不要把真实密钥提交到 GitHub
- 先用脱敏模板提交，再在服务器本地填写真实配置
