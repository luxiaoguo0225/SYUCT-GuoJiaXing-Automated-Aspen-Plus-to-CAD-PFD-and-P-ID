# 连接本地 Aspen

把整个技能文件夹放在 Windows 主机的任意目录。直接 COM 路线使用本机已安装并有许可的 Aspen Plus、Python 3.10 或更新版本和 `pywin32`。`inspect-aspen` 还需要 `ezdxf` 读取制图图例。AutoCAD 在写入或核对 DWG 时使用。技能脚本和资源按自身位置查找。

## 最短验收路径

在 PowerShell 用运行技能的同一个 Python 安装依赖和测试连接。把示例路径替换为实际位置。

```powershell
$cadSkill = 'D:\skills\aspen-cad-pfd-pid'
$aspenModel = 'D:\project\flowsheet.apwz'
$reviewDir = 'D:\project\aspen-readback'
python -m pip install pywin32 ezdxf
python "$cadSkill\scripts\aspen_local.py" probe
python "$cadSkill\scripts\aspen_local.py" probe $aspenModel --tree '\Data\Streams'
python "$cadSkill\scripts\aspen_cad.py" inspect-aspen $aspenModel --out $reviewDir
```

`REGISTERED` 表示找到当前 Python 所见的 COM 注册。给定文件后的 `MODEL_READ` 表示独立会话已实际打开副本并读到 `\Data`。对流程文件还应返回非零 `native_backup_bytes`。设备、管口、保存结果和单位按 [Aspen 文件只读回读](aspen-bkp-readback.md) 验收。

首次测试可用安装附带的 `GUI\Examples\Getting Started\Process\flash.bkp` 检查打开与许可，或用 `GUI\Examples\Midstream\sour.apwz` 检查流程与保存数据。`probe` 会列出注册到的 Aspen 可执行文件。

## 在不同电脑找到正确的 Aspen

| 项目 | 查找方法和 V14 示例 |
| --- | --- |
| Aspen Plus COM ProgID | 默认 `Apwn.Document`。本机 V14 的 `CurVer` 为 `Apwn.Document.40.0`，`40.0` 是 OLE 内部版本号。 |
| 实际可执行文件 | 按 `HKEY_CLASSES_ROOT\Apwn.Document\CLSID` 找 CLSID，再读 `HKEY_CLASSES_ROOT\CLSID\{CLSID}\LocalServer32`。V14 常见位置为 `%ProgramFiles%\AspenTech\Aspen Plus V14.0\GUI\Xeq\aspenplus.exe`，以注册结果为准。 |
| Aspen Properties COM ProgID | 物性工程用 `AspenProperties.Document`，照同样的注册查询找到实际 ProgID 和 `LocalServer32`。V14 示例为 `%ProgramFiles%\AspenTech\Aspen Properties V14.0\GUI\Xeq\AspenProperties.exe`。多版本可以在当前进程用 `ASPEN_CAD_PROPERTIES_PROGID` 指定已确认的版本 ProgID。 |
| 已注册的并存版本 | PowerShell 用 `reg query HKCR /f Apwn.Document /k` 找到版本专属项。在当前进程设置 `$env:ASPEN_CAD_PROGID = 'Apwn.Document.40.0'` 可锁定已查到的版本，然后重新 `probe`。默认 ProgID 指向哪一版取决于本机注册。 |
| Aspen 类型库 | V14 本机路径示例 `%ProgramFiles%\AspenTech\AprSystem V14.0\GUI\Xeq\happ.tlb`。用安装版本的库核对 `IHapp`、`IHNode`、`HAPEXPType` 和参数。V14 的 `Export(1, ...)` 对应 BACKUP，REPORT=2，SUMMARY=3，INPUT=4，RUNMSG=6，DXF=11，SUMXML=12，HISTORY=13。 |
| Python 解释器 | `python -c "import sys, struct, win32com.client; print(sys.executable, struct.calcsize('P') * 8)"`。如果壳层选中了其他 Python，用实际解释器的绝对路径执行脚本和 `-m pip`。V14 已验证 Windows 上的 64 位 Python。出现注册差异时同时核对两种注册表视图及本机代理注册。 |

COM 调用通过 `DispatchEx` 创建本次独立对象，Windows 按 `LocalServer32` 启动 OLE 服务。无需先启动 `aspenplus.exe -Automation`，也无需附着用户已打开的工程。脚本使用 `SuppressDialogs`，按原生格式打开临时副本，读树或导出到临时目录，然后对本次对象调用 `Quit()`。

## 许可证与问题定位

1. 首先尝试沿用机器现有许可环境。需要明确指定许可服务器时，在发起 Python 或 MCP 的进程设置 `LSHOST` 和 `LSFORCEHOST`，再新开 COM 会话。企业或校园环境按实际服务器设置。本机运行 Sentinel RMS 时才使用回环地址。V14 实测的强制服务器格式包括 `<host>`、`<host>:<port>@<host>` 和本机服务的 `127.0.0.1`。

   ```powershell
   $env:LSHOST = '<实际许可服务器>'
   $env:LSFORCEHOST = $env:LSHOST
   python "$cadSkill\scripts\aspen_local.py" probe $aspenModel
   ```

2. `0x80040154` 或查不到 `LocalServer32` 时，确认安装了目标产品、当前用户和解释器能看到注册项，并用安装程序的修复功能恢复原生注册。`ImportError` 时给运行脚本的 Python 安装 `pywin32`。
3. 激活成功后在初始化遇到 `2040` 时，先核对许可服务器、进程环境、可用席位和目标版本。Sentinel RMS 本机服务可用 `Get-Service 'Sentinel RMS License Manager'` 查看。V14 实测服务使用 UDP 5093。TCP 端口测试和仅依赖广播发现的 `lswhere` 无法判定本次许可是否可用。用安装附带模型在新会话验证。
4. `2041`、打开挂起或读不到树时，拿同一 Aspen 版本的安装样例做对照，检查文件格式、归档实际内容、源版本和附带文件。将相关的工程文件放回正确的相对目录。普通旧式 APW 同名 `.appdf` 放在 APW 旁边，脚本会在同一临时目录一起复制。如果有企业数据库、外部 Excel、用户模块或绝对路径依赖，从原工程交付查清依赖并用目标版本的环境打开。必要时请模型提供方导出该版本可读的自包含 APWZ、BKP 或报告。

## 按 Aspen 文件实际类型选择入口

| 输入 | 入口和可取得的数据 |
| --- | --- |
| `.apwz`、`.apw`、`.bkp`、`.inp` 流程文件 | `inspect-aspen` 走本机 COM，读设备、端口和原生拓扑。`read_saved_results.py` 查原生树、已保存的值和单位。对具 Aspen 归档成员的 ZIP 形式 `.apw`，按 `.apwz` 名称暂存同样的字节交给 Aspen，旧式 APW 沿用原格式。 |
| 文本 `.bkp`，暂时无 Aspen | `inspect-bkp` 从原生拓扑记录和 `PFSVData` 读取。用 `--native-com` 可在有 Aspen 的机器上作交叉核对。 |
| `.apt` 模板 | `aspen_local.py probe <file.apt> --tree '\Data\Setup'` 调用 `InitFromTemplate2`。可用 `read_saved_results.py --node` 查模板的原生节点。空白模板通常只含配置。 |
| `.aprbkp`、`.aprop`、`.apropz`、`.aprinp`、`.aprt` 物性工程 | `probe` 和 `read_saved_results.py --node` 路由到 `AspenProperties.Document`。`probe --tree '\Data\Properties'` 列出可读的物性目录。模板走 `InitFromTemplate2`。文本物性备份和输入也可用 `read-text`。 |
| `.rep`、`.sum`、`.his`、`.out`、`.cpm`、`.log`、物性报告及 XML/CSV 导出 | `aspen_local.py read-text <file>`，必要时给 `--encoding`。物性报告支持 `.aprrep`、`.aprsum`、`.aprhis`、`.aprout`。数据以报告标注的行、单位、相态及运行号为准。 |
| `.aprpdf`、`.appdf` | 原生二进制物性数据包或伴随文件。V14 本机直接用文档 COM 打开独立文件返回 2041。请从所属工程读，或获取 Aspen Properties 的 `.aprbkp`、`.aprinp` 或报告。 |
| `.apm`、归档附件或其他未识别格式 | `aspen_local.py inspect-artifact <file>` 核对 SHA-256、大小和 ZIP/OLE 成员。用扩展名注册和内含成员确认所属 Aspen 产品。用户模型库、动态模型、HYSYS、EDR、ACM 等文件按各自软件或原生接口处理，拿到流程交接文件后再进入 CAD 制图。 |

## 可选的本地 MCP 接入

已安装且可访问同一 Windows 文件系统的 Aspen Co-pilot MCP 可辅助查询。若需在另一台机器重配，使用该服务器自身的依赖文件安装到其虚拟环境，将实际 Python 和入口放进 MCP 客户端的本地 `stdio` 配置。Codex 的本地配置通常在 `%USERPROFILE%\.codex\config.toml`。在配置中填入接收方机上的绝对路径。

```toml
[mcp_servers.aspen_co_pilot]
command = 'D:\aspen-co-pilot\.venv\Scripts\python.exe'
args = ['D:\aspen-co-pilot\aspen-mcp\server.py']
```

配有 `launch_aspen_copilot.py` 兼容启动器时，将 `args` 设为 `['D:\aspen-co-pilot\launch_aspen_copilot.py', '--server', 'D:\aspen-co-pilot\aspen-mcp\server.py']`，以本机原生打开和关闭测试为准。

服务器进程沿用该机器有权使用的许可证环境。先用 `list_aspen_sessions` 确认连接，再将 BKP 复制到服务器可访问的独立临时目录，使用唯一文件名。用 `open_aspen_plus(file_path=...)` 获取实际 `session_name`，调用 `get_flowsheet_topology`、`get_value`、`get_node_unit_info` 或 `list_node_children`，最终用 `close_aspen_plus(session_name=...)` 关闭这一会话。其他文件格式、原生导出和图形定位走直接 COM。若 MCP 无法可靠关闭本次会话，也用直接 COM。
