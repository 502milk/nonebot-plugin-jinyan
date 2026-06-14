# nonebot_plugin_jinyan

基于 NoneBot2 + OneBot V11 的群禁言插件。

## 功能

- `@用户 禁言 时长`
- `@用户 解禁`
- `全体禁言`
- `全体解禁`
- 支持秒、分、小时、天、星期等中英文时间单位，例如：`60秒`、`30 min`、`2h`、`3天12小时`、`1 week`
- 禁言记录会固化到 JSON 文件
- 超过 30 天的禁言会进入观测模式，插件会在单次 30 天禁言到期后自动续期
- 群成员变更、手动解禁、退群重进后会按剩余时长重新校准禁言状态
- 所有命令默认静默执行，不在群内发送任何回执消息

## 权限

默认允许以下身份执行命令，可通过环境变量关闭：

- Superuser
- 群管理员
- 群主

## 环境变量

- `JINYAN_DATA_FILE`：JSON 数据文件路径，默认 `data/nonebot_plugin_jinyan/mutes.json`
- `JINYAN_ALLOW_SUPERUSER`：是否允许 superuser，默认 `true`
- `JINYAN_ALLOW_GROUP_ADMIN`：是否允许群管理员，默认 `true`
- `JINYAN_ALLOW_GROUP_OWNER`：是否允许群主，默认 `true`
- `JINYAN_CHECK_INTERVAL`：观测循环检查间隔，默认 `60`
- `JINYAN_MUTE_TOLERANCE`：禁言剩余时间容差秒数，默认 `90`

## 加载方式

```python
nonebot.load_plugins("plugins")
```

或单独加载：

```python
nonebot.load_plugin("plugins.nonebot_plugin_jinyan")
```