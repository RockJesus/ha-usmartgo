# 优智云家 UZEEK Home Assistant 集成（youzhiyunjia）

<p align="center">
  <img src="./custom_components/youzhiyunjia/brand/icon.png" alt="优智云家 UZEEK" width="128"/>
</p>

[![HACS Action](https://github.com/RockJesus/ha-youzhiyunjia/actions/workflows/hacs.yaml/badge.svg)](https://github.com/RockJesus/ha-youzhiyunjia/actions/workflows/hacs.yaml)
[![hassfest](https://github.com/RockJesus/ha-youzhiyunjia/actions/workflows/hassfest.yaml/badge.svg)](https://github.com/RockJesus/ha-youzhiyunjia/actions/workflows/hassfest.yaml)
[![GitHub Release](https://img.shields.io/github/v/release/RockJesus/ha-youzhiyunjia?logo=github)](https://github.com/RockJesus/ha-youzhiyunjia/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

把**优智云家 / UZEEK（Kiwik）智能门锁**接入 Home Assistant：账号密码登录，自动发现账号下的家庭组和门锁，实时显示开关锁事件，支持远程开锁。

## 功能

- 用户名 + 密码登录，自动获取 `client_id` / `user_id` / `access_token`，令牌到期自动刷新
- 自动发现家庭组下的设备（`LOCK` 类型）
- `lock` 实体：门锁状态（开锁 / 上锁 / 未知）
- `event` 实体：开锁、上锁、远程开锁请求、开锁失败
- `sensor` 实体：门锁用户数
- WebSocket 实时事件推送（60 秒轮询 + REST 事件兜底）
- 远程开锁：本地按官方协议生成开锁指令，校验 App 的 6 位安全密码后通过 WebSocket 下发，无需抓包

## 安装

### HACS（推荐）

1. HACS → 集成 → 右上角「自定义存储库」→ 添加本仓库地址 `https://github.com/RockJesus/ha-youzhiyunjia`，类别选「集成」。
2. 在 HACS 中搜索「优智云家 UZEEK」下载安装并重启 Home Assistant。
3. 设置 → 设备与服务 → 添加集成 → 搜索「优智云家 UZEEK」。

### 手动安装

1. 下载 [最新 Release](https://github.com/RockJesus/ha-youzhiyunjia/releases) 中的 `youzhiyunjia.zip`，解压到 `custom_components/youzhiyunjia/`。
2. 重启 Home Assistant 后，在 设置 → 设备与服务 中添加集成「优智云家 UZEEK」。

## 配置

### 首次添加

只需填写：

| 字段 | 说明 |
| --- | --- |
| 手机号 / 账号 | 优智云家 / USmartGo App 登录手机号（11 位手机号会自动补 `+86`） |
| 登录密码 | App 登录密码 |

提交后集成会自动登录并添加门锁和事件实体。

### 选项（远程开锁）

进入 设置 → 设备与服务 → 优智云家 UZEEK → **配置**：

| 字段 | 说明 |
| --- | --- |
| 远程开锁密码 | 在 App 里设置的 **6 位安全密码**（不是登录密码），远程开锁必需 |
| WebSocket 地址 | 默认 `wss://wsapi.kiwiot.com`，一般不用改 |
| 轮询间隔（秒） | 默认 60 秒，最小 10 秒 |

填好远程开锁密码后，门锁卡片上的「解锁」按钮（或服务 `lock.unlock` / `youzhiyunjia.remote_unlock`）会先生成开锁指令、用安全密码换取校验令牌，再通过 WebSocket 下发给门锁。门锁是否真的动作取决于门锁固件安全策略（部分型号要求门铃呼入期间才能远程开锁）。

## 注意事项

- 仅支持你自己的账号与已授权设备。
- 部分门锁型号不支持远程上锁，只支持远程开锁。
- 门锁新绑定、还没有任何开锁记录时，锁状态会显示为「未知」，门锁用户数为 0，这是云端暂无事件数据导致的，产生一次开锁/上锁事件后即会更新。

## 许可证

[MIT](./LICENSE)
