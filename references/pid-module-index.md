# P&ID 阀门、仪表及控制位点模块

沿 [P&ID 锚点发散工作流](pid-anchor-workflow.md) 展开主设备、附属设备、管线与回路，再按各自实物职责选择模块。一个操作单元可组合多个条目，例如外置再沸塔同时读取 `reboiled-desorber`、`kettle-reboiler`、`utility-headers` 与 `control-station`。每个条目开头的「锚点发散与控制判断」说明从哪些接口追配套设备、用哪些工艺变量判断测点和执行器。已有项目图时，沿原生端点复核实际配置。没有项目 P&ID 时，把符合适用条件的条目作为候选画法。

| 类别 | 模块 |
| --- | --- |
| [转动设备](pid-modules/rotating.md) | `compressor` 多级压缩机、`gas-expander` 气体透平、`centrifugal-pump` 离心泵组、`liquid-expander` 液体透平泵 |
| [容器及塔器](pid-modules/vessels.md) | `surge-vessel` 缓冲容器、`packed-absorber` 填料吸收塔、`flash-desorber` 降压解吸塔、`reboiled-desorber` 外置再沸解吸塔、`stripping-column` 吹扫或气提塔 |
| [换热及公用工程](pid-modules/heat-transfer.md) | `utility-cooler` 公用工程冷却器、`process-exchanger` 工艺流股间换热、`kettle-reboiler` 外置釜式再沸器、`utility-headers` 冷媒、蒸汽和氮气 |
| [阀组及仪表](pid-modules/piping.md) | `control-station` 隔离、调节、旁通及排净、`instrument-taps` 取点与信号、`pipe-identification` 管号位置与保温保冷 |
| [反应、混合及进料](pid-modules/reaction.md) | `ratio-feed` 反应进料比值、`tubular-reactor` 管式或固定床反应器、`agitated-reactor` 搅拌反应器、`static-mixer` 静态混合器 |
| [回流、热泵及储运](pid-modules/systems.md) | `reflux-system` 冷凝回流、`heat-pump-recompression` 蒸汽再压缩、`steam-drum-salt` 汽包与熔盐、`storage-and-transfer` 储罐及装卸 |

```powershell
python "<skill>\scripts\aspen_cad.py" pid-module
python "<skill>\scripts\aspen_cad.py" pid-module compressor control-station
python "<skill>\scripts\aspen_cad.py" pid-module reboiled-desorber kettle-reboiler utility-headers
python "<skill>\scripts\aspen_cad.py" pid-module tubular-reactor ratio-feed control-station
```

读取后为当前项目记录设备、模块、物理接管或对应管段、阀门职责及相对位置、测点和被控量、控制功能、执行器及操纵对象、证据和待决项。先查设备和流股连接，再沿信号确认控制指令与回授。图例目录只有外形的设备标为「符号可用，控制未取证」。项目审阅时逐设备检查已确认、候选、资料待核及不适用项。

新案例可同时覆盖多个模块。先在项目侧核每页流程、实际阀组及取点，然后把得到的通用布置顺序、适用边界和复查要点补到相应条目。图例中有的一般设备可以按实际构型选块。只有图例证据时，控制与配管仍按项目资料判定。

用 [设备图例](cad-symbols.md) 核实际图块，按 [信号及回路检查](control-loops.md) 追到执行器。命令读取模块说明；实际出图按项目数据展开并在 AutoCAD 中重开验收。
