# Open AG Patcher：Antigravity 2.42.0 兼容修复计划

- 制定时间：2026-12-20（Asia/Shanghai）
- 状态：已完成（执行结果与偏差见第 7 节）
- 上游仓库：`https://github.com/trustybird/AvenCores-open-antigravity-patcher`（提交 `b59258fbc2f4c397e3b752c5a9033b5185bd9641`，Release `1.3.8`）
- 已确认的失败原因：安装的 Antigravity 2.42.0（x86-64）在 `language_server.exe` 的校验位置使用带 32 位位移的栈读取指令 `mov rdx, [rsp+0x88]`（8 字节）；上游 1.3.8 的 `MANAGER_GATE_X64` 只接受单字节位移的短编码（5 字节），真实文件命中 0 次，报 `gate signature not found (unsupported version?)`，未写入任何内容。

## 1. 目标与范围

在用户自己的 GitHub 账号下保存一份可维护的修改版，使补丁工具既能识别旧版短编码，也能识别 Antigravity 2.40/2.41/2.42 这一线的长编码；补丁实际写入的字节和位置规则保持不变。

范围内：
1. Fork 上游到一个新的个人仓库，并拉取独立工作副本。
2. 只改 `source/patcher/manager/patcher.py` 的 x86-64 Manager 校验门匹配规则及必要注释。
3. 增加独立的 Manager 门测试，覆盖旧、新、已修补、缺失和重复命中。
4. 在隔离副本上验证真实 Antigravity 2.42.0 的识别与写入，构建 Windows 可执行文件，提交并推送到个人仓库。

范围外：
- 不改 ARM64、IDE、CLI、VS Code 扩展的补丁规则。
- 不直接修改本机已安装的 `%LOCALAPPDATA%\Programs\antigravity` 文件。
- 不向上游提 Pull Request（用户未要求）。
- 内嵌更新检查仍指向旧地址的问题单独列为后续项；本次不以它作为兼容修复的前置条件，也不让它混入核心改动。

## 2. Git 与凭据处理

- 认证账号：`Azhang2024-dev`（已通过 GitHub `/user` 验证令牌有效，未回显令牌）。
- 令牌只从 User 级环境变量 `Github_personal_access_token_1` 在命令进程内读取，用于 HTTPS API/Push。
- 不把令牌写入脚本、配置文件、Git remote URL、提交信息、日志或报告；远程地址保持不含凭据的 HTTPS 地址。
- Git 没有全局 `user.name`/`user.email`；仅在此仓库本地配置提交身份 `Azhang2024-dev` 与 GitHub noreply 地址，不改全局配置。
- Fork 名称：`Azhang2024-dev/AvenCores-open-antigravity-patcher`。
- 新分支：`fix/antigravity-2.42-gate`，从 `upstream/main` 创建。
- `origin` 指向个人 Fork，`upstream` 指向 `trustybird` 上游。
- 计划文档单独提交为第一个提交，再提交代码改动，便于审计“先计划、后修改”。

## 3. 代码改动设计

### 3.1 识别两种合法指令编码

保留当前写入意图：命中位置 `offset=0`，把 `cmp byte ptr [rax+8], 0; je ...` 共 6 字节替换为 `mov byte ptr [rax+8], 1; nop; nop`，即 `\xc6\x40\x08\x01\x90\x90`。

把 `MANAGER_GATE_X64` 的未修补与已修补模板中固定长度的短读取段，改为同时允许：
- 旧式：`48 8b <ModRM> 24 <disp8>`，读取 `[rsp+disp8]`；
- 新式：`48 8b <ModRM> 24 <disp32>`，读取 `[rsp+disp32]`，例如 2.42.0 的 `48 8b 94 24 88 00 00 00`。

仍保留原模板其余上下文（前导 `cmp/je`、后续向 `[rax+0x60]` 存值），不按版本号猜偏移，也不使用固定文件偏移写死补丁。

### 3.2 安全性保持

- `Gate.find` 先找已修补状态，再找未修补状态；两者都要更新，避免已修补的新版被误判为 unknown。
- 继续使用严格唯一性：没有命中抛 `LookupError`；命中多于一次抛 `LookupError`，不猜位置。
- 写入仍由原有 `apply_patches_to_data` 检查范围、长度和预期字节。
- 不改备份扩展名 `.agybak`，不改回滚逻辑。

### 3.3 新增测试

新增 `test-manager/test_manager_gate.py`（仅用标准库 `unittest`），至少覆盖：
1. 旧式短编码未修补样本 → unpatched，偏移正确；
2. 2.42.0 真实 18 字节窗口（长编码）→ unpatched，偏移正确；
3. 分别对旧、新状态应用 6 字节替换后 → patched，且再次识别偏移不变；
4. 旧模板不再匹配长编码样本；
5. 不相关字节/缺测试特征 → `LookupError`；
6. 两个相同候选 → `LookupError`（不唯一，拒绝猜测）；
7. ARM64 以外的 x64 主路径不回归（原函数接口 `MANAGER_GATE.resolve` 仍返回三元组）。

## 4. 验证方案

1. 运行新增单元测试并保留日志。
2. 对已安装的原始 `language_server.exe` 只读扫描：
   - `MANAGER_GATE.resolve` 返回 `unpatched`，偏移 `0x25350A1`（RVA `0x2535AA1`）；
   - 不再抛出版本/签名错误。
3. 复制真实文件到工作目录的临时验证文件夹，只对副本调用 Manager 修补流程：
   - 副本从 unpatched 变为 patched；
   - 副本文件大小不变；逐字节比较原件，变化仅限预期的 6 字节窗口，其中 5 个字节的值实际不同；
   - 备份 `.agybak` 与原始 SHA-256 一致；
   - 重新运行 `get_status` 命中已修补模板；
   - 本机已安装原件 SHA-256 前后不变；
   - 验证后删除临时副本或将其留在明确标注的隔离目录，不运行被修改的 Antigravity。
4. 检查补丁工具代码改动只影响目标模式，不引入额外联网/遥测/依赖。
5. 按上游 `source/build.txt` 的 Windows 参数在隔离构建环境构建：`pyinstaller --onefile --uac-admin --icon=icon.ico --name=Open_AG_Patcher_Windows --noupx --clean --version-file=version.txt main.py`，产物只留在本地 `dist`，不提交进 Git。
6. 构建产物冒烟验证：仅让其识别真实安装（只读），或对隔离副本执行；不点击对真实安装的写入。

## 5. 交付与发布

- 本地工作目录：`D:\some_other_stuff\antigravity_patcher_work\repo`。
- 计划文件：本文件；在初始分支提交中保留。
- 代码提交建议：`fix(manager): support disp32 stack loads in x64 gate`。
- 推送分支：`origin/fix/antigravity-2.42-gate`。
- 最终报告列明：GitHub 仓库/分支/提交、修改文件、测试与真实副本验证结果、构建产物路径、未做的项目（真实安装未写入；上游 PR 未创建；实际绕过后的服务端效果未验证）。

## 6. 验收标准

- [x] 个人账号下存在新的 Fork 仓库，且远程包含独立修复分支。
- [x] 计划、修复两份提交可在远程查看。
- [x] 新测试全部通过；真实 2.42.0 原件只读扫描命中唯一 unpatched 位置。
- [x] 真实文件副本可完成修补并匹配 patched 模板，原件哈希不变。
- [x] 构建出的 Windows 可执行文件已通过隔离副本端到端验证；仓库工作区不包含令牌和构建缓存。

## 7. 执行后记（2026-12-20）

1. 已创建 Fork `Azhang2024-dev/AvenCores-open-antigravity-patcher`，分支 `fix/antigravity-2.42-gate`；本计划先单独提交。
2. 核心修改位于 `source/patcher/manager/patcher.py`：x64 Manager 校验门的读取段改为明确接受合法的 disp8（`44/4c/54/5c/64/6c/74/7c`）和 disp32（`84/8c/94/9c/a4/ac/b4/bc`）两种 `[rsp+disp]` ModRM 编码；补丁的 6 个替换字节不变。新增 `test-manager/test_manager_gate.py`，7 项测试在 Python 3.12 与 3.14 下均通过。
3. 只读扫描本机原始 2.42.0：`MANAGER_GATE.resolve` 唯一命中 `unpatched`，偏移 `0x25350a1`（RVA `0x2535aa1`），`get_status` 返回 `unpatched`。
4. 使用项目自身 `do_patch_manager` 修补 `validation/isolated/language_server.exe` 成功（仅隔离副本）：文件大小 `251,691,160` 不变，仅偏移 `0x25350a1, 0x25350a2, 0x25350a4, 0x25350a5, 0x25350a6`（共5处字节值变化，位于原6字节改写窗口）不同；修改后 SHA-256 为 `167f98503bb1c6ef29547bb8dc9f4fe326efe80b6d6c9159e413102acabf523e`，状态 `patched`，`.agybak` 哈希等于原件。安装位置原件的 SHA-256 前后均为 `2d697d329d0653b2cc0252898e2bf59e877d977aa9e53e554c89f8a6dc91073c`。
5. 构建偏差：按上游参数用 PyInstaller 6.22.3（Python 3.12）构建的单文件 EXE 在本自动化环境启动时失败，报 `Could not create temporary directory!`；换 PyInstaller 6.16.0、Python 3.14，以及用最小 hello 程序复测均在同一启动阶段失败，说明这是本地 PyInstaller onefile 运行时解包问题，非补丁源码问题。改用 `--onedir`（Python 3.14.6 + PyInstaller 6.16.0，保留 `--uac-admin --icon --name --noupx --version-file`，版本资源仍为 1.3.8）构建成功；输出不提交到 Git。
6. `release/Open_AG_Patcher_Windows/Open_AG_Patcher_Windows.exe` 已对第二份隔离副本实际执行菜单 `[2]`：显示 `PATCH COMPLETE`、门 `hasValidAuth=true (x64) @ 0x25350a1`，副本 SHA-256 与源码验证结果相同，备份哈希等于原件，本机安装文件哈希不变。验证后停在菜单等待输入，由诊断方终止；补丁动作本身已经完成。
7. `dist/` 中的实验性 onefile 产物为失败试验，不用于交付；可用构建位于 `release/`。未修改本机安装的 Antigravity，未向其写入补丁，也未验证被修改程序的运行/网络效果。
