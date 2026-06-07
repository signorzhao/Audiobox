# AudioBox Catalog Manager

独立的安装包目录管理工具，用于维护正式 AudioBox 目录中的
`Installers/` 和 `packages.csv`。

## 当前功能

- 扫描待导入安装包目录。
- 从 MSI 属性、EXE Windows 版本资源或文件名识别名称、厂商和版本。
- 计算 SHA-256，用于重复文件识别和完整性校验。
- 为现有 CSV 批量补全 `id`、`version`、`vendor`、`sha256`。
- 将安装包分类为更新、同版本重打包、降级、重复、疑似匹配或新增。
- 新增软件配置向导。
- 新增软件时优先推荐同厂牌已有软件中最常用的静默安装参数。
- 识别 Inno Setup、NSIS、WiX Burn、InstallShield、7-Zip SFX 和 MSI，
  并推荐常见静默参数。
- 对疑似已有软件手动指定对应的现有条目。
- 四步新增向导：基本信息、安装方式、检测与验证、确认。
- 经用户明确确认后执行真实静默安装验证，并比较安装前后的程序目录、
  卸载注册表和 VST/AAX 文件。
- 验证期间记录耗时、返回码、可见窗口、新进程、新服务和详细卸载信息，
  并生成 JSON 审计报告。
- 更新时保留原有安装参数和检测规则，只修改安装包相关字段。
- 发布前暂存文件，发布时备份旧 CSV 和旧安装包，失败时自动恢复。

## 启动

在仓库根目录执行：

```powershell
pip install -r AudioDeployTool/requirements.txt
python run_catalog_manager.py
```

默认正式目录为 `AudioDeployTool/`，默认待导入目录为
`CatalogManager/Incoming/`。

## 构建绿色版

```powershell
.\CatalogManager\build_portable.ps1 -Python python
```

产物位于：

```text
dist\AudioBoxCatalogManager\
```

## CSV 新字段

管理工具会在缺少时追加以下字段，不删除或重排已有业务字段：

- `id`：软件的稳定内部标识，首次生成后不随版本变化。
- `version`：当前安装包的软件版本。
- `vendor`：厂商。
- `sha256`：当前安装包的文件摘要。

主程序会读取这些字段，但旧 CSV 不包含它们时仍可正常运行。

## 识别原则

版本用于判断升级或降级，SHA-256 只用于判断文件是否相同。自动匹配会综合
产品名称、CSV 显示名称、文件名和厂商；低可信度结果不会自动覆盖正式文件。

## 验证安全说明

当前静默验证会在运行管理工具的 Windows 系统中真实执行安装包。界面会在执行前
再次确认，建议只在测试机或可恢复快照的虚拟机中使用。Windows Sandbox 自动化
封装、安装器数字签名识别和独立 EXE 打包仍未实现。

验证只有同时满足以下条件才判定为 `passed`：

- 返回码为 `0`、`1641` 或 `3010`。
- 安装期间没有发现新的可见窗口。
- 至少发现一项安装证据：程序目录、卸载注册表、系统服务或插件文件。

每次验证报告保存在正式目录的 `CatalogValidationReports/`。
