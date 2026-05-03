# QQ 机器人配置指南 (go-cqhttp / Lagrange)

## 作用

QQ 机器人通过 OneBot 11 协议接入本项目，Dashboard 可统一管理其配置并提供基础健康检查。

## 对应配置

```yaml
qq:
  enabled: true
  ws_host: 127.0.0.1
  ws_port: 8080
  bot_qq: '123456789'
  access_token: ''
  go_cqhttp_path: ./go-cqhttp
```

## go-cqhttp 配置重点

确保 go-cqhttp 与本项目端口一致，例如：

```yaml
server:
  ws:
    enabled: true
    host: 127.0.0.1
    port: 8080
    post:
      - url: http://127.0.0.1:8080/onebot/v11/
        secret: ''
```

## 启动顺序

1. 先启动 go-cqhttp
2. 再启动本项目主进程
3. 打开 Dashboard 保存 QQ 配置
4. 点击“测试 QQ”验证 `/health` 接口

## Dashboard 操作

在 `/dashboard` 中可以：

- 开启/关闭 QQ 配置
- 修改 `bot_qq`、`access_token`、监听地址
- 保存到服务端配置文件
- 查看 QQ 状态卡片
- 执行测试 QQ

## 验证方式

### 健康检查

Dashboard 的“测试 QQ”本质上会访问：

```text
http://<ws_host>:<ws_port>/health
```

成功时返回 JSON，说明本地 QQ 服务已监听。

### 消息验证

用另一个 QQ 号给机器人发送：

```text
部署 blog-system
```

若配置正确，机器人会进入现有 AI 解析 + 部署执行流程。

## 常见问题

### 1. 测试 QQ 失败

检查：

- go-cqhttp 是否已启动
- `ws_host` / `ws_port` 是否与 Dashboard 一致
- 本项目是否已启动

### 2. 机器人不回复消息

检查：

- `bot_qq` 是否正确
- OneBot 推送地址是否正确
- `access_token` 是否一致
- 项目日志是否报错

## 安全建议

- 生产环境建议为 `access_token` 设置值
- 不要把真实配置直接提交到 GitHub
