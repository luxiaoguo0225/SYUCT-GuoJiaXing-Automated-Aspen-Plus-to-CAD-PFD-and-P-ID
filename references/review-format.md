# 用审阅文件固定设备、工段和控制位点

把下列 JSON 中的位号换成当前 `process.json` 中的位号，再按项目实际填写。以 UTF-8 保存，通过 `--review <文件>` 使用。只填写需要修订的条目。

```json
{
  "blocks": {
    "PREHT": {
      "duty": "调节反应进料温度",
      "section": "REAC",
      "position": [0, 0],
      "evidence": "沿 Aspen REACFD 到 REAC，位置按项目批准的设备布置图"
    }
  },
  "sections": {"REAC": "进料准备及反应"},
  "streams": {
    "VAPRCY": {"service": "闪蒸气相返回反应进料"}
  },
  "loops": [
    {"id": "P-FLASH"},
    {"id": "L-FLASH"},
    {
      "id": "F-BZFD",
      "variable": "F",
      "sensor": {"stream": "BZFD"},
      "actuator_stream": "BZFD",
      "status": "proposed",
      "objective": "控制新鲜进料流量",
      "evidence": "检查原料供料边界、质量流量测量及阀门压差后再确认",
      "signal": "待仪表专业确认",
      "fail_action": "待确定"
    }
  ]
}
```

- `blocks` 可更新 `symbol`、`duty`、`section`、`position`。前三项更新时提供 `evidence`。坐标为图上模型空间坐标，采用 2 mm 网格。工段编号随当前工段排序生成，工段键由原生主框 ID、核心位号或审阅文件给定。原生主框的键形如 `BKP-Z01`，从当前 `process.json` 确认。
- `streams` 可记录 `service`、修订 `kind` 或确认 `phase_role` 为 `VAPOR`、`LIQUID`。改类别或确认相态角色时同时写明 `evidence`。端点取自 BKP，需换拓扑时应先提供经确认的更新版 Aspen 文件或项目连线资料。
- 有介质和实际管线证据时，可填写 `cad_layer_role` 与 `evidence`。角色取值和 PFD、P&ID 对应关系见 [图层标准](cad-layer-standard.md)。
- 提供 `loops` 时以这份数组为选用列表。可通过已有候选 `id` 引用脚本建议。设备测点使用 `{"equipment":"FLASH","tap":"vapor_space"}`，取点可用 `vapor_space`、`liquid_inventory` 或 `side`。管线测点使用 `{"stream":"实际流股"}`。`actuator_stream` 是阀门实际装入的流股。`status` 为 `proposed` 或有批准依据的 `reviewed`。只有计划中已绘图的回路才计入图纸验收。
- 审阅后用新输出目录重生成，核对同一位号、流股、工段和控制回路在报告及各图一致。

## 绑定当前模型及登记跨来源冲突

新工程审阅从 `inspect-bkp` 输出中取 `source.sha256`，填进审阅 JSON 的 `source_sha256`。当当前 BKP 的哈希不同时，脚本会在应用位号、图块、回路修订之前报告版本不一致。原有未绑定哈希的审阅文件仍可读取。项目拓扑、图例、控制配置的取舍见 [跨工艺判读与证据取舍](transfer-and-conflicts.md)。

可追加 `conflicts` 数组。每项填 `domain`、`subject` 和至少两条 `observations`，每条观察注明 `source`、`reference`、`finding`，例如记录 BKP 原生端口、带版本的图号与对象句柄。有证据可定结论时增加 `decision`，其中 `conclusion` 写适用判断，`basis` 写取舍依据。`domain` 支持 `topology`、`section`、`value`、`symbol`、`connection` 和 `control`。登记冲突须绑定当前 BKP 哈希。

```json
{
  "domain": "symbol",
  "subject": "PREHT",
  "observations": [
    {"source": "当前 BKP", "reference": "BLOCK HEATER PREHT", "finding": "热量输入用等效模块表达"},
    {"source": "项目设备图", "reference": "设备图预审版，PREHT", "finding": "实体构型尚有两个候选"}
  ]
}
```

报告保留每项原始观察与结论。未结的图例冲突用 BKP 设备位号匹配，图纸保留端点和位号。未结的控制冲突用审阅文件里的回路 `id` 匹配，原回路留在清单中待判读。`decision` 说明结论，若结论需要改变当前图块或控制方案，另填 `blocks` 或 `loops`。模型、工段、数值和接续争议记录随报告导出，实际修订依据当前批准资料明确填写。
