# HystFlow

滞回曲线试验数据分析插件，面向低周往复加载和拟静力试验数据。

HystFlow 可以把 Excel 中的位移和荷载数据转换为滞回曲线、骨架曲线、刚度退化曲线、承载力退化曲线，并计算屈服点、峰值点、破坏点和延性系数。

## 功能

- 读取 Excel 位移-荷载试验数据
- 计算转角 θ 和弯矩 M
- 自动识别正向、负向峰值点
- 生成滞回曲线、骨架曲线、刚度退化曲线和承载力退化曲线
- 使用等能量法计算屈服点
- 按峰值弯矩的 85% 计算破坏点
- 计算正向、负向和平均延性系数
- 导出 CSV、多工作表 Excel 和 SVG 图表
- 安装 Chrome 或 Edge 后导出 PNG 图表

## 安装

### 从 GitHub 安装

```bash
git clone <你的 GitHub 仓库地址>
```

将克隆后的 `hystflow` 文件夹放入 Acode Studio 的插件目录，然后在 Acode Studio 中加载或安装该插件。

### 运行环境

- Python 3
- Acode Studio
- Chrome 或 Edge（仅 PNG 出图需要）

核心计算、CSV、SVG 和 Excel 导出只使用 Python 标准库，不需要额外安装第三方 Python 包。

## 异机使用

插件的 MCP 配置使用相对路径，不依赖当前电脑的用户名、盘符或插件安装目录。把仓库克隆到其他电脑后：

1. 安装 Python 3。
2. 确认命令行可以运行 `python --version`。
3. 把插件目录加载到 Acode Studio。

如果目标电脑上的 Python 命令不是 `python`，Windows 可以使用 `py`，Linux 或 macOS 可以使用 `python3`。此时修改 `.mcp.json` 中的 `command`，例如：

```json
{
  "command": "python3",
  "args": ["scripts/mcp_server.py"],
  "cwd": "."
}
```

## 输入数据格式

Excel 文件使用前两列数据：

| 列 | 内容 | 单位 |
|---|---|---|
| 第 1 列 | 位移 δ | mm |
| 第 2 列 | 荷载 F | kN |

首行可以是表头。插件会自动跳过包含字母的表头行。

## 使用参数

- `file`：Excel 文件路径
- `L`：有效长度，支持 `1350`、`1350mm`、`135cm`、`1.35m` 等写法；纯数字默认单位为 mm
- `levels`：加载级数
- `cycles`：每级循环次数

例如：

```text
file: test.xlsx
L: 1.35m
levels: 12
cycles: 3
```

## MCP 工具

### `analyze`

执行完整分析并返回 JSON，包括 θ/M 范围、正负向峰值点、骨架曲线、刚度退化、承载力退化，以及屈服、峰值、破坏和延性参数。

### `export_csv`

导出 `peaks.csv`、`skeleton.csv`、`stiffness.csv`、`capacity.csv` 和 `features.csv`。

### `export_xlsx`

导出包含原始数据、峰值点、骨架曲线、刚度退化、承载力退化和特征参数工作表的 Excel 文件。

### `render_charts`

生成滞回曲线、骨架曲线、刚度退化曲线和承载力退化曲线。优先生成 PNG；如果系统没有 Chrome 或 Edge，仍会生成 SVG。

## 计算口径

- 转角：`θ = δ / L`
- 弯矩：`M = F × L / 1000`
- 刚度：`K = M / θ`
- 承载力系数：`λ = M / Mmax`
- 骨架曲线：每级取第一个循环的正、负峰值点
- 屈服点：等能量法
- 破坏点：峰值弯矩的 85%
- 延性系数：`μ = θf / θy`

## 常见问题

### MCP 服务无法启动

检查 Python 3 是否已安装、`python --version` 是否可用、`.mcp.json` 的 `command` 是否正确，以及 `scripts/mcp_server.py` 是否存在。

### 找不到峰值点

检查 Excel 是否使用第 1 列位移、第 2 列荷载，`levels` 和 `cycles` 是否与试验数据一致，以及位移数据是否包含完整的往复加载过程。

### 只有 SVG，没有 PNG

这通常表示没有找到 Chrome 或 Edge，或浏览器截图失败。SVG 图表仍可正常使用。

## 目录结构

```text
hystflow/
├── .acode-plugin/plugin.json
├── .mcp.json
├── scripts/hysteresis.py
├── scripts/mcp_server.py
├── skills/hystflow/SKILL.md
├── .gitignore
└── README.md
```

## 许可证

请根据 GitHub 仓库实际授权方式补充许可证信息，例如 MIT License。

## 作者

孙瑞哲
