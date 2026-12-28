# 优智云家 UZEEK Home Assistant 集成（youzhiyunjia）

<p align="center">
  <img src="./custom_components/youzhiyunjia/brand/icon.png" alt="优智云家 UZEEK" width="128"/>
</p>

[![HACS Action](https://github.com/RockJesus/ha-usmartgo/actions/workflows/hacs.yaml/badge.svg)](https://github.com/RockJesus/ha-usmartgo/actions/workflows/hacs.yaml)
[![hassfest](https://github.com/RockJesus/ha-usmartgo/actions/workflows/hassfest.yaml/badge.svg)](https://github.com/RockJesus/ha-usmartgo/actions/workflows/hassfest.yaml)
[![GitHub Release](https://img.shields.io/github/v/release/RockJesus/ha-usmartgo?logo=github)](https://github.com/RockJesus/ha-usmartgo/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

把**优智云家 / UZEEK（Kiwik）智能门锁**接入 Home Assistant：账号密码登录，自动发现账号下的家庭组和门锁，实时显示开关锁、门铃、徘徊、告警等事件，支持远程开锁、事件抓拍、用户别名管理、电量/在线状态等能力。

## 功能

- 用户名 + 密码登录，自动获取 `client_id` / `user_id` / `access_token`，令牌到期自动刷新
- 自动发现家庭组下的设备（`LOCK` 类型）
- `lock` 实体：门锁状态（已上锁 / 已开锁 / 未知），支持 `lock.unlock`、`lock.open` 与远程开锁服务，声明 `OPEN` 特性
- `event` 实体：原生 HA 事件触发，覆盖开锁、上锁、远程开锁、门铃呼叫、有人徘徊、告警、低电量、用户增删、冻结等 17 类事件
- `sensor` 实体：门锁用户数、最近事件（中文摘要 + 最近 10 条历史属性）、最近事件时间；设备上报能力后自动出现主/备电池电量、信号强度
- `binary_sensor` 实体：在线状态（依据设备能力里的 WiFi/蓝牙活跃时间，设备上报能力后自动出现）
- `camera` 实体：最近一条带抓拍图片的门锁事件快照（如门铃/徘徊抓拍）
- `text` 实体：临时输入 6 位远程开锁密码；每个门锁用户自动生成别名编辑实体（修改云端备注）
- `button` 实体：一键远程开锁（使用选项里的安全密码）、确认开锁（使用临时输入密码）、刷新设备数据
- WebSocket 实时事件推送（60 秒轮询 + REST 事件兜底，事件按时间排序合并）
- 事件总线：每条新事件触发 `youzhiyunjia_event`，门铃触发 `youzhiyunjia_doorbell`，可用于自动化通知
- 远程开锁：本地按官方协议生成开锁指令，校验 App 的 6 位安全密码后通过 WebSocket 下发并校验设备回执，无需抓包

## 安装

### HACS（推荐）

1. HACS → 集成 → 右上角「自定义存储库」→ 添加本仓库地址 `https://github.com/RockJesus/ha-usmartgo`，类别选「集成」。
2. 在 HACS 中搜索「优智云家 UZEEK」下载安装并重启 Home Assistant。
3. 设置 → 设备与服务 → 添加集成 → 搜索「优智云家 UZEEK」。

### 手动安装

1. 下载 [最新 Release](https://github.com/RockJesus/ha-usmartgo/releases) 中的 `youzhiyunjia.zip`，解压到 `custom_components/youzhiyunjia/`。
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

填好远程开锁密码后，可以通过以下任一方式开锁：

- 门锁卡片上的「解锁」/「打开」按钮，或服务 `lock.unlock` / `lock.open`
- 设备页的「一键远程开锁」按钮
- 集成服务 `youzhiyunjia.remote_unlock`
- 在「远程开锁密码」文本实体里临时输入 6 位密码，再按「确认开锁」按钮（密码不持久化，开锁后自动清空）

开锁时会先生成开锁指令、用安全密码换取校验令牌，再通过 WebSocket 下发给门锁并校验设备回执；回执成功后门锁状态会先乐观更新为「已开锁」，等云端真实事件到达后再以事件为准。门锁是否真的动作取决于门锁固件安全策略（部分型号要求门铃呼入期间才能远程开锁）。

### 事件总线与自动化

每条新的事件（WebSocket 实时或轮询兜底发现）都会在 HA 总线触发 `youzhiyunjia_event`，字段包括 `device_id`、`device_name`、`event_name`、`event_type`、`event_label`、`level`、`created_at`、`user_id`、`user_alias`、`method`、`image_url`、`data`；门铃事件额外触发 `youzhiyunjia_doorbell`。也可以直接用 `event` 实体触发器（`event_type` 取值见实体属性 `event_types`）。

### 用户别名

门锁用户列表中的每个用户会自动生成一个文本实体，可以直接在 HA 里修改云端备注；修改后开锁事件属性里的 `user_alias` 会同步显示这个备注，便于自动化按人区分。

## 注意事项

- 仅支持你自己的账号与已授权设备。
- 部分门锁型号不支持远程上锁，只支持远程开锁；集成会明确提示不支持。
- 门锁新绑定、还没有任何开锁记录时，锁状态会显示为「未知」，门锁用户数为 0，这是云端暂无事件数据导致的，产生一次开锁/上锁事件后即会更新。
- 电池、在线、信号强度等实体依赖设备上报能力（`/restapi/devices/{did}/abilities`）；设备未上报或为未激活/模拟设备时不会生成这些实体。
- 事件抓拍相机只在最近事件带有 `image_uri` 抓拍地址时显示图片。

## 许可证

[MIT](./LICENSE)
