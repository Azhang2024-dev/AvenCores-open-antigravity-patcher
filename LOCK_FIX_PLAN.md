# 补丁工具目标校验与文件锁处理修改计划

制定日期：2026-12-20。状态：已实现并通过隔离验证；执行记录见第 8 节。

## 0. 先说眼前怎么用

当前运行中的 1.3.8 实例已经把 `Antigravity.exe` 保存在自己的内存里；重启前不需要改任何代码。退出旧窗口后从新快捷方式重开，自动发现会回到 `resources\bin\language_server.exe`（240.0 MB）。下面的修改是让工具以后不接收错目标，并把“锁”提示改准确。

## 1. 问题要修两层

1. **目标选错**：`resolve_manager_path()` 收到任意已存在的文件都会原样返回，所以 `Antigravity.exe` 被当成 Manager 目标；界面还把扫描未知状态显示成 `not patched`。
2. **锁的含义和提示太粗**：`is_locked()` 只要 `open(r+b)` 失败就判定“正在运行”，无法区分共享冲突、权限不足、只读等；提示硬编码为 Antigravity Manager；自动关闭按进程名全杀，固定等 1.5 秒只重试一次。

## 2. 修改一：Manager 目标只接受真正的后端（P0）

文件：`source/patcher/manager/discovery.py`、`source/patcher/cli.py`。

- 给 Manager 路径解析增加明确的校验层，不再把任意文件当 Manager。
- 用户若选了 `...\antigravity\Antigravity.exe`：这是 Electron 主程序，不直接使用；若同安装下存在 `resources\bin\language_server.exe`，自动改写为这个后端并在界面说明“已从主程序切换到 Manager 后端”。若后端缺失，明确报“选到了主程序，未找到后端”，不进入补丁流程。
- 用户若直接选 `language_server.exe`（或有效安装根目录）：继续接受，保持现有目录解析行为。
- 其他任意 EXE、文本、随便命名的文件：拒绝作为 Manager 目标，并给出期望路径示例。
- 初始信息区区分 `unknown` 与 `unpatched`：错误目标显示 `invalid target`，不能显示 `not patched`。手动指定路径时增加一行 `Source: manual override`，与自动发现区分。
- 不改动 CLI/agy、IDE、VS Code 的发现规则。

这样即使以后再选到 `Antigravity.exe`，也会回到正确文件或在动手前停止，不会再出现“去锁主程序并试图打补丁”的情况。

## 3. 修改二：锁诊断改为分类结果（P0）

文件：`source/patcher/manager/patcher.py`，新增独立的小模块（例如 `patcher/utils/winlock.py`）封装 Windows 查询，便于测试。

把布尔值 `is_locked(path)` 改为明确状态，例如 `TargetAccess(state, winerror, holders)`：

| 状态 | 判据 | 提示 |
|---|---|---|
| `writable` | `r+b` 打开成功并立即关闭 | 正常继续 |
| `in_use` | Windows `winerror` 32（sharing violation）或 33（lock violation） | “文件正被占用”，并列出可确认的占用者 |
| `access_denied` | `winerror` 5 / 权限拒绝 | “打开文件被拒绝（权限/ACL/安全软件）”，不称 running |
| `read_only` | 只读属性或写入被拒的对应错误 | “目标是只读文件” |
| `missing` / `other` | 文件不存在或其他 OSError | 对应原始错误及错误码，保留未知就写未知 |

占用者查询以 Windows 标准库 `ctypes` 实现，不增加运行时依赖：先比对正在运行进程的规范可执行路径是否等于目标；再可用 Restart Manager 查询其他文件句柄。输出 PID + 进程名，例如 `PID 1234 (Antigravity.exe)`。查询不到时只报告“文件被占用或打开失败，未能识别占用进程”，不再断言是 Manager。

## 4. 修改三：自动关闭只处理相关进程，并等待释放（P1）

- 用户仍明确回答 `y` 后才尝试关闭。
- 不再按 `Antigravity`、`language_server` 等名称全机 `taskkill`。只结束：① 被确认持有该目标文件的 PID；② 同一安装根目录下、会拉起后端的 Antigravity 主进程（按规范 ExecutablePath 严格限定，不碰其他安装副本或同名程序）。
- 等待策略由固定 1.5 秒改为轮询，例如每 250 ms 检查一次、上限 10 秒；一旦目标可读写立即继续，不必空等。
- 超时仍占用：显示重新查询到的占用者或“无法确认”，提示手动退出；不自动重复强杀。
- 日志只记录路径、PID、状态和错误码，不读取或输出用户文件内容。

## 5. 测试与验收

新增/扩展 `test-manager`（标准库 unittest，现有 7 项回归保留）：

1. 根目录 → 返回正确的 `language_server.exe`；直接指定后端 → 接受。
2. 指定 `Antigravity.exe` → 有后端时自动映射到后端，无后端时给出明确错误。
3. 任意其他已存在文件 → 拒绝，状态不显示为 `not patched`。
4. 临时可写文件 → `writable`。
5. 另一个辅助进程以独占方式打开临时文件 → `in_use`，能找到该测试 PID；关闭辅助进程后 → `writable`。
6. 只读属性文件、拒绝写入的 ACL（可 mock 错误码）→ `read_only` / `access_denied`，不冒充 running。
7. 自动关闭只终止测试辅助进程，不终止无关同名进程；轮询在释放后提前返回，超时给出剩余占用者。
8. 重跑现有 7 项门匹配测试；对原始 2.42.0 做只读扫描；只对隔离副本执行 patch → patched 及字节差异/HASH 复核，本机安装保持未修改。

验收：错选 `Antigravity.exe` 时永不进入该文件的写锁/补丁流程；正确目标仍唯一命中 `0x25350a1` 并可完成副本修补；状态与真实原因一致。

## 6. 版本、发布与快捷方式

1. 从当前修复分支 `fix/antigravity-2.42-gate`（`ecee46b`）新建分支，例如 `fix/manager-target-and-lock-diagnostics`。先提交计划，再按上表提交源码和测试。
2. 版本号从 1.3.8 升到 **1.3.9**：更新 `source/patcher/constants.py`、`source/version.txt`，确保界面和 EXE 属性可区分新旧。
3. 用已验证的 Python 3.14.6 + PyInstaller 6.16.0 重建 onedir 包；旧 1.3.8 Release 和已发布资产保留，新发一个非草稿 Release（tag 建议 `v1.3.9-ag2.42-fix.2`）。
4. 实机验证后，把桌面快捷方式改指新版本目录；当前仍在运行的旧 1.3.8 进程需要先退出，否则 Windows 会锁住正在运行的 EXE。

本次不混入其它改动：Antigravity 二进制补丁语义不变，不修改本机 Antigravity，也不顺手重写内置更新检查（旧仓库地址问题是独立项）。

## 8. 执行记录（2026-12-20）

- 计划提交：`a75f88d`（新分支 `fix/manager-target-and-lock-diagnostics` 的首个提交）。
- 实现提交：`a1bf6a0` `fix(manager): validate targets and diagnose file locks`，版本号升至 1.3.9（`constants.py`、`version.txt`）。
- 新增/修改：Manager 目标解析返回结构化结果并自动改写桌面启动器；CLI 显示 `Source`、`invalid target`、`not applicable` 和 `unknown (signature not matched)`；`winlock.py` 使用 Win32 `CreateFileW` 获取真实错误码、枚举进程路径/句柄持有者、只终止确认的 PID、轮询释放；`do_patch_manager` 双重校验目标。
- 自动测试：`test-manager` 30 项通过（原 7 项门匹配 + 目标解析 9 + CLI 展示 2 + 消息/流程安全 5 + Windows 真实锁/范围关闭/轮询 7）。测试使用本机原生 Python 3.14.6；其 `test_winlock` 用独立辅助进程独占文件，确认识别 PID、只终止该 PID、同名旁观进程存活、解除后继续。
- 源码真实副本验证：`validation/v139-validation.json` 全部断言通过。原始 2.42.0 安装未修改；未锁副本修补后为预期哈希 `167f9850…cabf523e`；第二份副本由真实辅助进程锁定，报 `in_use` / WinError 32，列出 PID、只关闭该 PID、轮询到可写并完成修补。桌面启动器作为参数/目标自动回到 `language_server.exe`。
- 构建：Python 3.14.6 + PyInstaller 6.16.0 onedir 成功，EXE 产品/文件版本 1.3.9，位于 `release/v1.3.9/Open_AG_Patcher_Windows/Open_AG_Patcher_Windows.exe`（2,352,020 字节，SHA-256 `E004BA4F…4800C3E1`）。ZIP 9,540,946 字节，SHA-256 `4E674EA5…3C67C2B7`。
- 构建 EXE 只读探测：正常启动显示 v1.3.9、Target `language_server.exe`、Source `auto-detected`、240.0 MB、not patched；带 Antigravity.exe 参数时明确说明改写为后端，Source `command-line argument`。
- 构建 EXE 隔离副本：`validation/v139-exe-validation.json` 验证对 `v139-exe-normal/language_server.exe` 完成修补并显示 `PATCH COMPLETE @ 0x25350a1`，副本哈希与源码验证一致，备份等于原件，安装原件不变。成功界面后进程由验证方终止，因为原 CLI 的 pause 使用 msvcrt.getch 直接读控制台，管道不能发送回车；退出码1是终止所致。
- 已知构建运行时差异：冻结的 PyInstaller EXE 中 Restart Manager `RmStartSession` 返回29，故非映像路径的任意句柄持有者可能只显示“holder could not be identified”，不会误报 PID，也不会自动关闭未知进程；按可执行映像路径匹配不依赖该 API，冻结探针已确认能找到自身 EXE 的 PID。实际 Antigravity 占用 `language_server.exe`/`Antigravity.exe` 属于映像路径匹配；任意临时文件辅助进程的 PID 识别由原生源码测试覆盖。
- GitHub Release 标签：`v1.3.9-ag2.42-fix.2`；资产：`Open_AG_Patcher_Windows_1.3.9_Antigravity-2.42-fix.zip`；正式发布与下载回验、桌面快捷方式切换结果见独立交付报告。
