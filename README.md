# YYLOGS 1.84 · 离线战斗复盘

YYLOGS 是《燕云十六声》的 Windows PVE 复盘工具。导入已保存的战斗日志，就能查看队伍输出、技能明细、Buff 和 Boss 时间轴。1.84 优化了长战斗中 Boss 状态页的拖动与缩放。

这里公开的是 **1.84 离线复盘源码**。运行时不用启动游戏或授予管理员权限。公开版不含实时采集、悬浮窗、远程公告或自动更新。

## 从源码启动

在 Windows x64 上使用 Python 3.12。下载或克隆仓库后，在源码根目录打开 PowerShell：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m yylogs.app
```

首次启动时列表为空，导入战斗日志后就能开始复盘。默认数据目录为 `%LOCALAPPDATA%\YYLOGS-Offline`。可在「设置」中更改目录，重启后生效；已有数据不会自动搬移。

## 导入与复盘

1. 在保存了战斗的 YYLOGS 中选中一场战斗，点「导出报告 → 战斗记录包 · ZIP」，保存为 `.yylogs` 文件。
2. 打开离线版，点「导入日志包」并选择该文件。兼容的战斗日志 ZIP 和 JSON 也可导入；CSV 和诊断压缩包不能导回。
3. 在左侧列表双击一场战斗，切换上方的分析标签。总览中的队员可打开技能明细，Boss 状态页支持拖动和缩放时间轴。
4. 通过「导出报告」保存记录或统计结果。分享导出文件前，请检查其中是否含有角色名等信息。

| 页面 | 可以查看 |
| --- | --- |
| 总览 | 队伍总伤害、战斗时长、队员 DPS 和技能明细 |
| 队员 Buff | 各队员已记录的 Buff 覆盖、层数和来源 |
| Boss 状态 | 已记录的血量、真气与 Debuff 变化 |
| 队员状态 | 队员的分段输出及血量变化 |
| 玩家动作 | 已记录的动作顺序、时间和间隔 |

图表以日志实际保存的数据为准。缺失的观测无法通过导入补回；公开版未附带游戏名称表和 rDPS 估算规则，部分名称会显示为编号，rDPS 估算不可用。

## 界面效果

以下为 YYLOGS 1.84 的界面示例。图中的副本与 Boss 名称、玩家标识已打码；公开离线版保留对应复盘页面。

### 总览

![YYLOGS 1.84 战斗总览](docs/images/01-overview.png)

### 队员 Buff

![YYLOGS 1.84 队员 Buff 观测](docs/images/02-team-buff.png)

### Boss 状态

![YYLOGS 1.84 Boss 状态观测](docs/images/03-boss-status.png)

### 队员状态

![YYLOGS 1.84 队员状态观测](docs/images/04-member-status.png)

### 玩家动作

![YYLOGS 1.84 玩家动作观测](docs/images/05-player-actions.png)

## 许可

源码采用 **GPL-3.0-or-later**，见 [LICENSE](LICENSE)。第三方图标许可见 [LICENSE.lucide](yylogs/resources/icons/LICENSE.lucide)。
