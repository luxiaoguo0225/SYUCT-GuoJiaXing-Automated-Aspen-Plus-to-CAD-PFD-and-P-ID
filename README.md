# SYUCT-GuoJiaXing-Automated-Aspen Plus to CAD-PFD and P&ID

一套将 Aspen Plus 模型转换为可编辑 AutoCAD 工艺流程图（PFD）和概念管道及仪表流程图（P&ID）的 Codex 技能。它在 Windows 上用本机 Aspen 只读回读设备、流股、管口和保存结果，然后按项目确认的图框、图例及工段组织制图。

## 安装

在 Windows PowerShell 执行。原生回读需要已安装且有可用许可的 Aspen Plus，以及 Python 3.10 或更新版本。生成或复核 DWG 时使用本机 AutoCAD Core Console。生成 PNG 预览需要 Matplotlib。

```powershell
$skillPath = Join-Path $env:USERPROFILE '.codex\skills\aspen-cad-pfd-pid'
git clone https://github.com/luxiaoguo0225/SYUCT-GuoJiaXing-Automated-Aspen-Plus-to-CAD-PFD-and-P-ID.git $skillPath
python -m pip install pywin32 ezdxf
```

在 Codex 中调用 `$aspen-cad-pfd-pid`，给出 Aspen 文件路径、希望出图的工段以及项目图纸或图框。首次连接、许可证配置和多版本切换见[本地 Aspen 接入指南](references/aspen-local-connection.md)。

## 快速读取

在下例中替换工程路径，拓扑输出使用新建或空目录。

```powershell
$modelPath = 'D:\project\flowsheet.apwz'
python "$skillPath\scripts\aspen_local.py" probe $modelPath
python "$skillPath\scripts\aspen_cad.py" inspect-aspen $modelPath --out 'D:\project\aspen-readback'
python "$skillPath\scripts\read_saved_results.py" $modelPath --out 'D:\project\saved-results.json'
```

- **流程文件**支持 `.apwz`、`.apw`、`.bkp` 和 `.inp`。拓扑输出包含 `process.json`、`control-plan.json` 和流程审阅说明。BKP 还可用 `inspect-bkp` 直接解析原生文本。
- **保存结果**从原格式副本读取数值和单位。缺少保存数据的字段会保留待核状态。
- **配套文件**支持 Aspen 模板、Aspen Properties 工程及文本报告和日志的对应读法。文件格式与读取入口见[文件类型对照](references/aspen-local-connection.md#按-aspen-文件实际类型选择入口)。

## 逐设备仪表预审

`inspect-aspen` 和 `inspect-bkp` 会生成 `逐设备仪表预审.csv` 与 `instrument-review.json`，列出各模型块的候选测点、流股、用途和待核条件。已有同一工程的保存结果时，可用以下命令补查进出口压力和换热器出口相态。

```powershell
python "$skillPath\scripts\aspen_cad.py" inspect-aspen $modelPath --saved-results 'D:\project\saved-results.json' --out 'D:\project\instrument-review'
```

预审按模型块统计。出图前按实物合并计算块、展开塔系附机，确认测量位置和控制权。重开图纸后可用 `scripts/sheet_audit.py` 核对设备覆盖、仪表文字、取点、信号和阀组执行器端点。接口及适用范围见[控制位点及回读方法](references/control-loops.md#逐设备复核与回读)。工程验证、报警定值和独立保护需另行审查。

## 出图与回查

1. 核对设备职责和流股两端，确定工段、循环和跨页接口。
2. 依据项目认可的图框和图例绘制 PFD，并从主设备出发核对 P&ID 的公用工程、阀组、测点和控制回路。
3. 重开 DWG 检查管口连接、物流编号、接续标志和控制信号。图中设计依据不足的部分保留待核项。

[技能说明](SKILL.md) · [通用设备与仪表图例预览](assets/LEG-REFERENCE.png) · [原生 DWG 回读方法](references/drawing-layout-and-native-qa.md)
