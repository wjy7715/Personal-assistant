# 微信公众号测试号接入

当前实现使用**公众号测试号**，不是个人微信机器人。它只处理已用绑定码配对的一个微信身份，并且默认不自动回复。

## 已完成的本地能力

- `GET /wechat/official/callback`：微信后台服务器地址验证（SHA-1 签名）。
- `POST /wechat/official/callback`：已绑定用户的文本消息进入现有总控 Agent；响应走公众号的被动回复。
- OpenID 不明文入库；授权表只存 SHA-256 哈希，通道审计也不保存消息正文。
- 陌生消息、无效签名、超大 XML、过频请求均不会进入 Agent。
- 本实现是测试号明文回调。生产号加密模式尚未支持，不能把它当成生产部署。

## 需要你完成的账号操作

我无法替你扫码、登录或修改你名下的微信公众平台账号。请在微信公众号测试号页面扫码登录，创建测试号并打开“接口配置信息”。不需要把 AppSecret、Token 或二维码发给我。

完成后告诉我“已登录测试号”，我会带你完成最后的本机配置和公网 HTTPS 验收。

## 本机配置（后续按我给出的随机值填写）

在 `.env` 中增加以下配置。实际 Token 和绑定码只留在你的电脑上：

```dotenv
ASSISTANT_WECHAT_OFFICIAL_ADAPTER=configured
WECHAT_OFFICIAL_TEST_MODE=true
WECHAT_OFFICIAL_TOKEN=这里填随机长字符串
WECHAT_OFFICIAL_BOOTSTRAP_CODE=这里填另一段随机长字符串
WECHAT_OFFICIAL_AUTO_REPLY_ENABLED=false
WECHAT_OFFICIAL_APP_ID=
WECHAT_OFFICIAL_APP_SECRET=
```

启动本地回调：

```powershell
.\.venv\Scripts\python.exe scripts\run_wechat_official.py
```

随后会启动 HTTPS 隧道并将其 `https://.../wechat/official/callback` URL 填入测试号后台。验证成功后，你先向测试号发送：

```text
绑定 <WECHAT_OFFICIAL_BOOTSTRAP_CODE>
```

看到绑定成功后，才把 `WECHAT_OFFICIAL_AUTO_REPLY_ENABLED` 改为 `true` 并重启回调服务。

## 慢任务结果回传

GitHub 搜索可能超过公众号被动回复的时间限制。为使完成结果仍能主动发送回微信，请把测试号页面显示的 AppID 与 AppSecret 仅写入本机 `.env`：

```dotenv
WECHAT_OFFICIAL_APP_ID=测试号页面的AppID
WECHAT_OFFICIAL_APP_SECRET=测试号页面的AppSecret
```

保存后重启回调服务。两项值都不能发送到聊天、截图或提交到 Git。未配置时，慢任务只会保留在网页任务中心；配置后会通过官方客服消息在你发消息后的有效窗口内回传。
