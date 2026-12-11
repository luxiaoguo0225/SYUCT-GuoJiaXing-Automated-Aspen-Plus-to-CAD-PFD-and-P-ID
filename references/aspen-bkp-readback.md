# Aspen Plus 文件只读回读

通过 [本地 Aspen 接入与排错](aspen-local-connection.md) 找到 Windows 上已注册的 Aspen Plus、配置许可并验证实际打开。COM 回读和保存结果读取由本技能随附脚本完成。

## 选择入口

```powershell
python "<skill>\scripts\aspen_local.py" probe "<model.apwz>" --tree '\Data\Streams'
python "<skill>\scripts\aspen_cad.py" inspect-aspen "<model.apwz>" --out "<native-topology>"
python "<skill>\scripts\aspen_cad.py" inspect-bkp "<source.bkp>" --out "<topology>"
python "<skill>\scripts\read_saved_results.py" "<model.apwz>" --out "<saved-results.json>" --stream "<native-id>" --component H2O
```

1. 用原生文本读取 `FLOWSHEET` 与 `BLOCK BLKID` 的流向、两端设备和内部端口，从模块配置补热冷侧、塔板及产品相态。`PFSVData` 的坐标、主框和专题框用于定位和分段核对。有模糊端口、重号或框名乱码时，保留原记录，再用 Aspen 原生回读或当前工程图的界区厘清。[设备职责和工段](process-and-sections.md)
2. `.apwz`、`.apw`、`.bkp`、`.inp` 共用 `inspect-aspen`。需要交叉核对文本 BKP 时，也可给原有 `inspect-bkp` 加 `--native-com`。脚本在隔离目录打开副本，用 V14 的 `Export(1, ...)` 在同一临时目录生成原生 BKP，再抽取设备类型、端口、流股两端和图框范围。`source.sha256` 绑定原件。找到 Aspen 树且成功导出只证明文件能回读，出图仍需核对设备、流股和原生图示。
3. 用 `read_saved_results.py` 从原格式副本读取保存结果。`--stream` 和 `--component` 可重复。省略 `--stream` 读取模型中已保存的流股列表。用 `probe --tree '\Data\Blocks'` 查原生位号，用 `--node` 读取已确认的设备、物性或自定义字段路径。输入文件和空白模板可能没有保存值。无数据时沿用 `UNVERIFIED`，并查同版报告或带结果的工程。

## 从模型结果到工程图

- `read_saved_results.py` 为每个标量保留 `path`、原生单位、值及状态。常见字段为 `RES_TEMP`、`RES_PRES`、`RES_MOLEFLOW`、`RES_MASSFLOW`、`RES_VFRAC` 和 `HMX_FLOW\MIXED`，基本路径为 `\Data\Streams\<流股>\Output\`。组分质量流量、质量分率及摩尔分率分别读取 `MASSFLOW\MIXED`、`MASSFRAC\MIXED`、`MOLEFRAC\MIXED` 下的原生组分号。缺路径、空值和非有限的数值保留待核，读出的单位按具体图表复核。
- `PER_ERROR` 是原模型保存的运行状态，读取结果用于对照原图或当前模型。核对相态或组分基准后再用数，`RES_VFRAC` 的原始字段单独保存。已确认的数据按图示单位和显示精度填写。默认不把原生分率当作质量汽相分率。[物流表取数与填图](reference-drawings.md#pfd-物流表取数与填图)
- 图号、设备位号、BKP 流股号、PFD 物流号及 P&ID 管段号分别核对。同号只用于检索。以工艺用途、上下游、热冷侧和真实管口确认，然后比较保存结果与表格。一个模型块可展开为一组实物设备。参考尺寸、字号、管线图层和控制实施由当前工程证据确定。[跨项目取舍](transfer-and-conflicts.md)

P&ID 用 `inspect-aspen` 获取原生拓扑，BKP 可用 `inspect-bkp`，再按 [锚点发散工作流](pid-anchor-workflow.md) 展开附属设备与公用工程。读 Aspen 原生输入或树，核对显式换热流股及 `COND-UTIL`、`REB-UTIL`、`UTILITY-ID` 等公用工程引用及其定义。`process.json` 未列出的介质继续回查同源工程。数值取证用 `read_saved_results.py`。
