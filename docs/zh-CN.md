<img align="right" src="assets/radar.svg" width="64" height="64" alt="">

# Colab Radar 中文指南

**在 Colab 网页拿到 GPU 后，让 Mac 上的 Claude Code 或 Codex 接手。** Radar 可以核验显卡，按你的授权传文件、运行 Python 脚本、取回结果。接手时继续用原来的虚拟机，无需 SSH 隧道，也不会再申请一张卡。

[**下载 v0.4 Alpha 1 源码 ZIP**](https://github.com/calvindiao/colab-radar/archive/refs/tags/v0.4.0-alpha.1.zip) · [版本说明](https://github.com/calvindiao/colab-radar/releases/tag/v0.4.0-alpha.1) · [English](../README.md) · [Google 配置](google.md) · [Agent 接入](agents.md) · [MIT 许可证](../LICENSE)

<img src="assets/mac-zh.png" width="510" alt="Mac 离线演示，已核验模拟 A100 的型号和显存">

## 网页拿到 GPU 后，交给 Claude Code 或 Codex

**实验功能。** v0.4 Alpha 1 使用 Google 官方 CLI 0.8.1 的内部接口。新版已通过模拟测试，真实网页实例的完整接管仍待验证。请先下载并解压上方源码包。

1. 使用官方 `google-colab-cli 0.8.1`。尚未安装时可用 `uv tool install google-colab-cli==0.8.1`。在自己的终端运行 `colab sessions` 登录。
2. 在项目目录运行一次 `./scripts/install-skill.sh both`，然后新开一个本地 Claude Code 或 Codex 对话。
3. 在 Colab 网页连接 GPU。打开 Radar，选「交给 AI」，找到网页刚分配的型号。只选择你确认属于本次任务的实例。
4. 点击「复制接手指令」。Radar 先在本机检查 CLI 版本。将指令粘贴给其中一个 Agent。核对它返回的型号和显存，再指定训练脚本或文件。Agent 使用同一台虚拟机，网页里的 Python 变量不一定共享。

也可以直接告诉 Agent「我在网页刚拿到一张 A100，用 colab-radar 接手并核验显存，先不要训练」。这条路径无需后台服务。纯云端对话需要有权在本机运行命令。

**解除关联只断开本地任务，实例可能仍在计费。** 保存结果后请在 Colab 网页结束实例。不要向对话粘贴令牌、实例地址或登录文件。遇到超时先核对进度，避免重复启动训练。[命令示例和故障恢复](agents.md#use-a-browser-gpu)

## 在 Mac 上试用

离线体验无需登录 Google，也不会消耗计算单元。图形界面需要 macOS 13 或更高版本、Swift 工具链和 Python 3.9 或更高版本。

1. [下载源码 ZIP](https://github.com/calvindiao/colab-radar/archive/refs/tags/v0.4.0-alpha.1.zip) 并解压。
2. 在访达中双击 **Colab Radar.command**。首次启动时，程序会在本机编译应用。
3. 依次点击「离线体验 → 交给 AI → 查找已分配的显卡 → 模拟接手」。看到「显卡已核验」后，试试「解除关联」。其他模式也支持模拟 GPU 和 TPU。

以后可以直接打开 `dist/Colab Radar.app`。请保留整个项目目录。移动项目后，运行 `./scripts/build-mac.sh` 重新构建。也可以使用下方的终端菜单，无需安装 Swift。

## 选择工作方式

| 功能 | 使用场景 | 费用与实例归属 |
| --- | --- | --- |
| **连接已有** | 选择 GPU 或 TPU 及其型号，点击「查找并打开 Colab」。有多个匹配项时手动选择。 | 只查账号已有的实例。原客户端负责关闭，原实例仍可能计费。 |
| **交给 AI** | 网页已经拿到 GPU，希望由本机 Agent 操作。 | 授权后核验显卡，仍由用户在网页结束实例。 |
| **等卡通知** | 已有其他客户端负责申请，Radar 每 5 分钟读取一次分配结果。 | 发现匹配设备时通知，不创建或释放实例。 |
| **限时申请** | 希望 Radar 帮忙申请时，先核对型号、次数和时间，再明确确认。 | 分配成功就可能扣费。接手后需自行关闭。 |

默认使用已登录的 [Google Colab CLI](https://github.com/googlecolab/google-colab-cli)。在终端运行一次 `colab sessions` 完成登录。也可在「账号与设置」里切换到 Radar API，列出实例需要管理权限。只读登录能查看账号资格。后台等待和限时申请需要先在设置里启用后台检查。

离线体验不会发出真实通知或打开真实实例。退出体验后再使用真实账号。窗口默认跟随系统语言，可以在设置中切换中英文。

### 训练和渲染

用 `./colab-radar connect --gpu A100` 或 `./colab-radar connect --tpu V5E1` 打开已分配设备。已有任务则使用 `./colab-radar open TASK_ID`。程序只在能核验地址时尝试打开空白笔记本。网页打开后，请核对账号、连接状态和实际设备，再运行训练、视频渲染或其他代码。TPU 适用于支持它的训练框架，需要 CUDA 的渲染任务请选择 GPU。单纯打开网页不会上传文件或执行脚本。

### 在发起任务的 Agent 线程里接收

在本机项目目录运行 `./scripts/install-skill.sh both`，可选地为 Claude Code 和 Codex 各添加一个技能链接。也可以把 `both` 改为 `claude` 或 `codex`。无需启动 MCP 服务。

```sh
./colab-radar watch --gpu A100 --max-minutes 60 --return-to caller --json
```

这条命令让原线程等待本地结果。工具调用提前超时时，先用 `status --json` 找回任务号，再用 `receive TASK_ID --timeout 300 --json` 接着等。关闭等待命令不会取消后台任务。纯云端会话无法直接读取 Mac 的本地任务。如需向指定线程推送，请先查看[可选推送配置](agents.md#optional-detached-notices)。推送可能唤醒模型。收到通知不会自动接手，也不会延长倒计时。

## 用终端体验

如果已经解压源码，只需要在项目目录执行最后一条命令。也可以用 Git 下载这个版本。演示使用临时数据库，无需安装额外依赖、登录 Google 或申请显卡。

```sh
git clone --depth 1 --branch v0.4.0-alpha.1 https://github.com/calvindiao/colab-radar.git
cd colab-radar
./colab-radar demo
```

也可以运行 `./colab-radar menu`。终端菜单默认打开离线模拟，按 **L** 切换语言，按 **Q** 退出。每个场景都可以独立试用。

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
2. 按[首次配置说明](google.md#read-only-first)保存桌面客户端。双击 **Sign in with Google.command** 或在菜单按 **S**，在浏览器只读授权后自动查看订阅等级和可申请的 GPU 和 TPU。下次打开菜单按 **G → 1** 可复用登录。这里显示的是 Colab 返回的订阅等级。它不能确认 Google AI 套餐、实时库存、剩余 CU 或显存容量。
3. 用 `./colab-radar plan --gpu A100` 在本地预览。默认只等 A100。TPU 可以使用 `--tpu V5E1,V6E1`，不要同时指定 GPU 和 TPU。仅在确实接受两种型号时才填 `A100,L4`。当前只申请标准配置。主机内存规格无法说明 GPU 显存有多大。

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

## 验证范围与隐私

这个预览版只提供源码。我们在 macOS 上测试了离线窗口、官方 CLI 查询已有实例、只读登录、账号资格查询和通知提交。申请、接手与自动释放有模拟测试。用真实算力完成申请、连接同一实例和释放的全流程仍待验证。本地接管功能已使用模拟服务离线验证，真实网页实例的完整接管仍需实测。

Colab Radar 是独立项目，与 Google 无隶属关系。请参阅[隐私说明](../SECURITY.md)和[贡献指南](../CONTRIBUTING.md)。
