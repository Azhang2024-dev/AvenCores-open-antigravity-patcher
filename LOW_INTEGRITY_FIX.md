# v1.3.10 Low integrity 构建产物修复记录

日期：2026-12-20。状态：已实现、验证、发布，并已用正式安装的 v1.3.10 完成本机 Antigravity 实际修补。

## 1. 报错与根因

v1.3.9 在真实目标上显示：

```text
Target: C:\Users\26422.AZHANG\AppData\Local\Programs\antigravity\resources\bin\language_server.exe
Size: 240.0 MB
Opening target file for writing was denied (Windows error 5).
```

根因是**我们交付的构建目录带有 Low integrity 标签，进程继承了 Low 完整性级别**，不是目标 ACL、只读属性、文件占用或 Antigravity 正在运行。

证据：

- 报错实例 `PID 25380` 的可执行文件是 v1.3.9 工作区产物；其主令牌 `TokenIntegrityLevel` 为 `S-1-16-4096`（`0x1000`，Low）。令牌用户、组成员与高完整性进程一致，唯一影响文件写检查的差异是完整性级别。
- 原目标大小为 `251,691,160` 字节，属性 `Archive`，`IsReadOnly=False`；DACL 为 SYSTEM、Administrators、当前用户 Azhang 均含继承的 Full Control；没有显式完整性标签，按 Windows 默认规则为 Medium。高完整性进程用 `GENERIC_READ | GENERIC_WRITE` 打开成功。
- 复制 `PID 25380` 的 Low 令牌启动只读探针：对原目标 `CreateFileW(GENERIC_READ|GENERIC_WRITE)` 和 Python `r+b` 均返回 Windows error 5；对继承 Low 标签的隔离副本打开成功。
- 对同一隔离副本执行 `icacls <copy> /setintegritylevel M` 后，同一个 Low 令牌立即被拒绝并返回 error 5。
- `D:\some_other_stuff` 及 `antigravity_patcher_work` 构建树均带有继承的 `Mandatory Label\Low Mandatory Level:(OI)(CI)(NW)`；PyInstaller 产物以及旧桌面快捷方式直接启动的 EXE 因此都是 Low。

Windows 完整性机制禁止 Low 进程写 Medium 及以上对象，即使 DACL 明确授予写权限。之前的隔离修补测试全部发生在 Low 继承目录中，副本也是 Low，所以没有暴露这个问题。

## 2. 代码改动

提交：`b2ea677f77fa3d249daf9bfd6145a9b56266bc17`（`fix: detect low-integrity process on write denial`）。

- `source/patcher/utils/winlock.py`：新增 `process_integrity_rid()`，通过 `OpenProcessToken(GetCurrentProcess())` + `GetTokenInformation(TokenIntegrityLevel)` + `GetSidSubAuthority` 读取当前进程完整性 RID；新增 `integrity_level_name()`。
- `source/patcher/manager/patcher.py`：写打开返回 `access_denied` 时读取进程完整性。RID 低于 Medium（`0x2000`）时直接指出 Low 进程无法写 Medium 及以上对象，并说明 EXE 可能继承了构建/解压目录的 Low 标签；保留一般 ACL/安全软件提示给 Medium 及以上进程。原有 in-use、read-only、缺失分类和修补字节不变。
- 版本升级为 **1.3.10**：`source/patcher/constants.py`、`source/version.txt`。
- 测试增加 Low/Medium 分支提示和真实令牌探针；原有锁、PID 范围、目标校验测试全部保留。

## 3. 构建与发布产物

- Python 3.14.6、PyInstaller 6.16.0，Windows x64 `onedir`，沿用 `--uac-admin --icon --noupx --version-file`。
- 构建树 `release\v1.3.10\Open_AG_Patcher_Windows`；打包后对构建目录所有文件和 ZIP 显式设为 Medium（`icacls /setintegritylevel`），字节未改变。
- EXE：`Open_AG_Patcher_Windows.exe`，`2,352,020` 字节，FileVersion/ProductVersion `1.3.10`，SHA-256 `5ea9794215dab3ef39cd9c4952b09e26f8fec74b56d878fac472d55afd71b49d`。
- ZIP：`Open_AG_Patcher_Windows_1.3.10_Antigravity-2.42-fix.zip`，`9,237,095` 字节，SHA-256 `c32b51ede54bde5ef8c5b01b429961c1c9e61360062e6aa7055bf8c8557a34c3`，18 个文件，CRC 校验通过。
- GitHub Release：<https://github.com/Azhang2024-dev/AvenCores-open-antigravity-patcher/releases/tag/v1.3.10-ag2.42-fix.3>，正式发布，资产名同上。
- 本机正式安装位置：`C:\Users\26422.AZHANG\AppData\Local\Programs\OpenAGPatcher\v1.3.10\Open_AG_Patcher_Windows\Open_AG_Patcher_Windows.exe`，由 ZIP 解压到普通用户目录，未继承 Low 标签；桌面快捷方式改指该正式副本。

## 4. 验证

- 原生 Python 3.14.6：**33/33** 测试通过（原 30 项 + Low 提示、Medium 保留 ACL 提示、真实进程完整性探针）。
- Low 构建自测：未改标签的 v1.3.10 staging EXE 启动真实原目标，输出 `runs at Low integrity (0x1000)` 和重新解压提示；原目标哈希保持 `2d697d32...91073c`，没有生成备份或改动。
- 正式安装副本（与发布 ZIP 字节一致）在普通目录启动：实际令牌完整性 RID `0x3000`（High，当前系统 UAC 已关闭且 Explorer 为 High）；复制该进程令牌对原目标做非写入 `GENERIC_READ|GENERIC_WRITE` 探针返回成功。
- 同安装 EXE 修补新的普通目录隔离副本：显示 `PATCH COMPLETE`、`hasValidAuth=true (x64) @ 0x25350a1`；补丁后 SHA-256 `167f98503bb1c6ef29547bb8dc9f4fe326efe80b6d6c9159e413102acabf523e`，备份哈希为原始 `2d697d32...91073c`。
- 在最终应用前，本机安装的 Antigravity 原文件在诊断、构建、安装和隔离验证全过程中保持原始哈希，未写入；只有隔离副本被修改。桌面快捷方式实际启动验证得到 `PID 18596`、安装目录真实路径、文件/产品版本 `1.3.10`、进程令牌 RID `0x3000`（High），验证后结束该菜单实例。
- **最终实际应用**：用正式安装的 v1.3.10 对 `%LOCALAPPDATA%\Programs\antigravity\resources\bin\language_server.exe` 正常执行菜单项 `2`。输出 `PATCH COMPLETE`、`hasValidAuth=true (x64) @ 0x25350a1`；目标大小保持 `251,691,160` 字节，SHA-256 由 `2d697d32...dc91073c` 变为 `167f98503bb1c6ef29547bb8dc9f4fe326efe80b6d6c9159e413102acabf523e`。工具在同目录创建 `language_server.exe.agybak`，备份哈希为原始 `2d697d32...dc91073c`。实际修补后已结束 patcher 进程，当前无 patcher/Antigravity 进程运行。日志：`validation\v1310-actual-install-patch.log` 与同名 JSON。

## 5. 操作建议

以后升级或重新解压本工具时，从 ZIP 解压到普通用户目录（例如 `%LOCALAPPDATA%\Programs\OpenAGPatcher\<version>`），不要直接运行 Low 标签构建目录里的 EXE。若再次看到 Low integrity 提示，按提示把发布 ZIP 重新解压到正常目录即可。