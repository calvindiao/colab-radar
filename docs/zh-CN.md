<img align="right" src="assets/radar.svg" width="64" height="64" alt="">

# Colab Radar 中文指南

**在 Mac 上查看 Google Colab 已分配的显卡，收到通知后交给训练客户端。** 如果已有网页或其他工具负责申请，选择只读监看即可。你也可以单独授权 Radar 申请新实例。

[English](../README.md) · [Google 配置](google.md) · [Agent 接入](agents.md) · [故障处理](google.md#recovery) · [隐私说明](../SECURITY.md)

当前为 Alpha 版。已在 macOS 上验证官方 CLI 0.8.1 查询已有实例、Google 只读登录、钥匙串复用、显卡资格查询和提交系统通知。接手回报和自动清理有离线测试。Radar 从实际申请、连接同一实例到自动释放的完整流程仍需有人在场实测。

## 先用一分钟试试

准备好 Python 3.9 或更新版本，在终端运行以下命令。演示使用临时数据库，无需安装额外依赖、登录 Google 或申请显卡。

```sh
git clone https://github.com/calvindiao/colab-radar.git
cd colab-radar
./colab-radar demo
```

也可以在 Finder 中双击 **Colab Radar.command**。菜单默认打开离线模拟，按 **L** 切换语言，按 **Q** 退出。每个场景都可以独立试用。

| 想看什么 | 菜单操作 | 预期结果 |
| --- | --- | --- |
| 完整流程 | 按 **1** | 查看四种情形下的状态变化。 |
| 网页分到了 A100 | 按 **W**，回车，再按 **6** 并回车 | 模拟 5 分钟后发现 A100，按 **H** 核对。 |
| 有人接手 | 按 **2**，回车两次，再按 **4** | A100 进入 `claimed`，自动释放已取消。 |
| 无人接手 | 按 **2**，回车两次，再按 **6** 并回车 | 推进 600 秒，空闲实例进入 `released`。 |
| 已有人使用 | 按 **2**，型号回车，场景选 **3**，再按 **6** 并回车 | 发现活动，进入 `protected`，保留实例。 |
| 也能接受 L4 | 按 **2**，输入 `A100,L4`，场景选 **2**，再按 **6** 并回车 | 模拟 A100 缺卡，第二次申请得到 L4。 |

手动模拟时，按 **6** 才会推进时间，按 **7** 可结束未完成的模拟。模拟通知只写入事件记录。要单独测试 Mac 通知，运行 `./colab-radar notify-test`。系统接受请求后仍可能因通知权限或专注模式而不显示横幅。

## 已有客户端在申请显卡

如果已登录 [Google 官方 Colab CLI](https://github.com/googlecolab/google-colab-cli)，可以直接在项目目录运行以下命令。无需另外配置 Radar OAuth。未安装时请先看[配置说明](google.md#watch-existing-assignments)。

```sh
./colab-radar discover --gpu A100
```

这条命令只查一次账号下已有的实例，不建任务、不发通知。需要立即检查并在匹配时通知，用 `./colab-radar watch --once --gpu A100`。两种方式都不需要后台服务。

要在关闭终端后继续监看，先按 **G → 7** 安装后台服务，确认 `healthy` 为真。在 Google 菜单按 **W** 并回车，或在终端运行以下命令。

```sh
./colab-radar watch --gpu A100 --interval-minutes 5 --max-minutes 300
./colab-radar status
```

默认每 **5 分钟**查一次，最多 **5 小时**。合盖后可能少查，唤醒时不会集中补查。发现匹配的实例即通知并停止检查。只读监看不会申请、保活或释放实例，原有实例仍可能计费。可用 `./colab-radar cancel TASK_ID` 提前停止监看。

- **`found`** 表示账号下已有匹配实例。按 **H** 核对原实例，无需按 **4** 接手。由原客户端连接和释放。若有多张同型号显卡，先用 `discover` 查看，再用 `watch --once --gpu A100 --ref REF` 指定其中一张。
- **`connected`** 表示训练客户端已通过 [`confirm` 回报](agents.md#report-a-connection)连接和实测显存。Radar 会重新核对实例和型号，首次确认后再发一条 Mac 通知。这个状态只记录回报时的情况，不能证明训练已启动或仍在运行。

监看时请保持官方 CLI 登录账号不变。它可能与 Radar 的 OAuth 账号不同。若明确选择 `--source api`，Google 要求授予运行时管理权限才能列出实例。两种方式都只能看到已分配的实例，无法获取全平台的空闲显卡数。

## 先查资格，再决定是否申请

> [!IMPORTANT]
> [Google 的规格接口](https://developers.google.com/colab/api/reference/rest/v1beta/runtimespecs/list)能查账号可以申请哪些显卡，不能查实时库存。**分配成功就可能开始消耗计算单元（CU）**，即使你没看到通知。

1. 按[环境配置](google.md)安装可选依赖，在自己的 Google Cloud 项目中启用 Colab API，创建桌面 OAuth 客户端。把下载的 JSON 保存在仓库之外。
2. 按[首次配置说明](google.md#read-only-first)保存桌面客户端。双击 **Sign in with Google.command** 或在菜单按 **S**，在浏览器只读授权后自动查看订阅等级和可申请的 GPU。下次打开菜单按 **G → 1** 可复用登录。这里显示的是 Colab 返回的订阅等级。它不能确认 Google AI 套餐、实时库存、剩余 CU 或显存容量。
3. 用 `./colab-radar plan --gpu A100` 在本地预览。默认只等 A100。仅在确实接受两种型号时才填 `A100,L4`。当前只申请标准配置。主机内存规格无法说明 GPU 显存有多大。

每轮最多等待 **2 小时**，最多申请 **12 次**，两次申请至少间隔 **10 分钟**。遇到限流会延长间隔，再尝试同一型号。只有明确缺卡才轮到下一款已选型号。申请结果不明时，Radar 会核对原请求，停止新申请。分配后另有最多 **10 分钟**的接手时间，请以通知或 `claim_by` 为准。

## 真实申请与接手

先确认你的客户端可以连接已有运行时，也知道如何在 Colab 中手动结束它。**同一个账号只安排一个申请方。** 每次申请前，Radar 都会先检查已有实例。找到匹配项时进入 `found`，其他实例也会阻止新申请。

1. 按[受控实测说明](google.md#supervised-live-test-only)在 Google 菜单按 **8 → 2** 授权运行时管理权限。此权限包括删除账号下的运行时。按 **9** 测试通知，按 **7** 安装当前用户的后台服务，确认 `healthy` 为真。
2. 在 Google 菜单按 **2** 选择型号，核对计划后输入 `WAIT`。后台服务通常每分钟检查一次本地任务。关闭终端不会取消任务，空闲时不会请求 Google。
3. 收到 `ready` 通知后，在 Google 菜单先按 **4** 接手，再按 **H** 核对原实例。**接手会取消自动释放。** 此时仍需在训练客户端连接同一个运行时、核对实际显卡，使用完毕后自行终止实例。连接失败也要核对费用。

## 怎么确认已经释放

| 看到的状态 | 下一步 |
| --- | --- |
| `waiting` 或 `creating` | 需要停止时用 `cancel TASK_ID`。已发出的请求可能稍后才返回，请继续查状态。 |
| `ready` | 在截止前接手。不打算使用时，可用 `release TASK_ID` 提前触发释放检查。 |
| `checking` 或 `deleting` | 仍在核对，尚未确认释放。 |
| `found`、`claimed`、`connected`、`protected` 或 `review` | 在原账号手动检查。确认实例归属和活动情况后再决定是否终止。 |
| `released` | 已确认目标实例不存在。账号上的其他实例仍可能计费。 |

表中命令需加 `./colab-radar` 前缀，并替换本地任务 ID。合盖、睡眠、断网或登录过期都可能延误清理。发现异常时先看[恢复与停用](google.md#recovery)。反馈问题请使用模拟数据，不要公开凭据、会话名或完整日志。
