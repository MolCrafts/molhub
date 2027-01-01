---
slug: molhub-product-10-reproducible-projects
status: in-progress
created: 2026-08-09
chain: molhub-product
position: 10
depends_on:
  - molhub-product-01-registry-contract
  - molhub-product-02-clients-transport
  - molhub-product-07-live-registry-distribution
scope_layer: project manifests, deterministic lockfiles, multi-artifact sync and citation
lifecycle: durable
---

# Reproducible Projects — 多 Artifact Lockfile、Sync 与 Citation

## Summary

真实实验通常同时依赖 dataset、model、plugin 或同一 dataset 的多个 roles。逐条运行
`molhub fetch` 可以下载文件，却没有一个可提交到 git 的记录说明“这个项目精确使用了
哪些 coordinates、roles 和 registry revision”。

MolHub 增加项目级 declarative intent 与 deterministic lockfile：

```text
molhub.toml     # 人写/CLI 编辑：pinned coordinates + selected roles
molhub.lock     # 机器生成、可读、可提交：manifest evidence + registry revision
```

这不是 Python environment manager、训练 workflow 或新的 artifact identity。Artifact
coordinate 继续是唯一科学制品地址；lockfile 只是一次项目组合的可复现快照。

## CLI workflow

```text
molhub init
molhub add dataset:molcrafts/qm9@v2 --role main
molhub add model:example/mace@1.0 --role weights
molhub remove model:example/mace@1.0
molhub lock
molhub status
molhub sync
molhub verify
molhub cite --format bibtex
```

- `init` 创建最小 `molhub.toml`，不下载；
- `add/remove` 只修改 intent，coordinate 必须含 version；
- `lock` 从当前选定 registry resolution 生成/更新 lockfile，不下载 artifact bytes；
- `sync` 按 lockfile fetch selected roles；
- `verify` 离线检查 cache 中有 published digest/size 的文件；
- `status` 比较 intent、lock、local cache 和当前 registry revision；
- `cite` 从 locked metadata/DOI 导出 citation，不需要重新联网。

没有 public `run_everything` library facade。CLI 组合 project parser、locker、fetcher 和
citation primitives；每个模块可独立单测。

## `molhub.toml` intent

示例：

```toml
schema_version = 1

[[artifacts]]
coordinate = "dataset:molcrafts/qm9@v2"
roles = ["main", "exclude"]

[[artifacts]]
coordinate = "model:example/mace@1.0"
roles = ["weights"]
```

合同：

- coordinate 必须 canonical 且含 version，不允许 version range/`latest`；
- roles 明确列出；缺省 roles 的便利输入在写盘前展开为明确列表，避免未来 manifest 新增
  role 时 `sync` 悄悄多下载；
- 手写重复 coordinate 或 role 和单次 add 重复 role 均拒绝。跨次 add 取并集，重复选择幂等。
  省略 roles（含 add 无 --role）选择当前全部，空数组非法。remove 可删除失效坐标，
  写入前验证全部保留项；
- 仅命令行和 SDK 编辑参数允许 pinned 简写。拒绝 latest（大小写无关）、通配符
  （含独立或点分段 x/X）和范围（含双点），其余合法 version label 保持不变；
- 仅支持 UTF-8、LF/CRLF、空格/tab、# 行尾注释、裸键、字面 schema_version = 1、
  [[artifacts]]、单行单引号 literal 或双引号 basic 字符串和可跨行带尾逗号的字符串数组。
  basic 转义限于 `\b \t \n \f \r \" \\ \uHHHH \UHHHHHHHH`，仅 Unicode scalar。
  初始化只写 schema_version 行。重写按 Unicode scalar 排序 coordinate 和 role，
  按示例字段顺序、双引号、表前空行、LF 和一个结尾换行，不保留注释；
- 先检查完整语法与结构，再检查坐标、重复和 registry。错误码见 spec/conformance/README.md；
- intent 不保存 locator、digest 或 registry URL，这些属于 resolution result；
- 一个项目可以引用 dataset/model/plugin，但不因 kind 自动执行 artifact。

## `molhub.lock` contract

Phase 1 实现 intent、lock 和离线 status。当前封闭格式见
`spec/project-lock.schema.yaml`。空项目示例：

```json
{"artifacts":[],"registry":{"schema":"https://molcrafts.org/schema/molhub/registry/1","source_revision":null},"schema_version":1}
```

- registry.schema 取 aggregate $id，source_revision 与 entries 取自 product-07
  同一次选择。仅有证明时记录 40 位小写 hex commit。显式输入和无证明的内置源
  记 null，绝不借用缓存版本。
- artifacts 每项为 {coordinate, selected_roles, manifest}。manifest 完整复制 aggregate
  entry（含未选文件、targets、可选 profile、标题、DOI、上游 locators 等）。
  唯一转换是省略 null digest。不合成 citation、digest 或 hash。
- 坐标、角色与对象键按 Unicode scalar 升序且唯一。其他数组保持原序，尤其 locator 优先级。
  UTF-8 无 BOM，紧凑 JSON，字符串按 JSON.stringify 转义，有限 binary64 最短
  ECMAScript 数字表示（负零为 0），末尾一个 LF。
- 先解析 intent 和完整旧 lock，再选择 registry（保留其错误码），按坐标解析
  unknown_artifact / unknown_role，验证完整候选，再比较所有保留项 manifest
  的规范字节。结构、重复键、非法证据为 invalid_lock，危险值为 unsafe_lock。
  禁止绝对路径、非单段文件名、不安全缓存名或冲突、凭据及签名链接、
  认证和执行钩子字段（含参数表）。按键名小写去标点识别 api_token、on_load、
  post_install 等保留名。禁止以 token、secret、auth_key、secret_key、account_key 等结尾
  的凭据名和明文赋值（如 db_secret=demo、password: demo）。分词器的 mask_token、additional_special_token、
  use_cls_token 等特殊符号设置除外。允许 token_count、activation、50%Fe、key=energy。
  禁止 on_、on- 或 onXxx 事件回调，以及 hook、callback、script、command 等执行字段，
  包括带阶段前缀的 pre_train_script、pre_train_script_path 及其连字符和驼峰写法。
  拒绝参数、引号或赋值中的绝对路径和目录穿越、local:/// 绝对定位符、
  命令行凭据参数（含序列化参数列表）与 shell 凭据默认值（含 `${DB_SECRET-demo}`）。
  保留 `Training file: train.xyz` 等说明文字和 `(eV /atom)` 等单位。
  `file:` 后接空白可作标签，仍检查其余内容中的文件 URI、路径、凭据与签名链接。
  Markdown 行内代码的反引号与引号同样标记边界，检查其中的本地路径、目录穿越、
  参数赋值和 Bearer 凭据。中英文标点、括号和 Markdown 强调标记同样是词法边界。检查不改写安全文本及其原始定界符。
  科学记法中紧接括号的单个基组或单位后缀（如 `CCSD(T)/CBS`、`(Å)/kcal`）
  可保留斜线。先识别基组内部的括号、正负号和句末标点（如
  `CCSD(T)/6-31G(d)`、`CCSD(T)/aug-cc-pV(T+d)Z`、`CCSD(T)/CBS.`），
  再处理引号和右括号。复合单位如 `(kcal/mol)/Å`、基组中成对的圆括号、
  方括号和花括号，以及相邻的 Unicode 标点均保留。只豁免科学分隔符，
  继续检查绝对路径、目录穿越和凭据。
  中文右引号、全角冒号和 Markdown 强调标记可分隔凭据，保留安全的加粗文件标签。
  全部角色的缓存路径经 NFC、大写再小写转换后冲突报 unsafe_lock，精确重复报 invalid_lock。
  扫描时将 Unicode White_Space、U+001C–U+001F 和 U+FEFF 作为空格，
  包括 U+0085 和所有 citation 换行符。凭据参数、Bearer、赋值和 URL
  均使用此规则。安全文本在 lock 中保持原样，仅在 citation 输出时转换换行。
  远程 URL 路径的分隔符在解码和折叠标点之前识别，%20 不截断路径，解码后仍拒绝凭据和目录穿越。
  代理查询参数内的远程 URL 同样逐个识别，保留原始定位符。外层路径可包含 & 和 ;，
  查询中的 & 和 ; 分隔参数，后续参数中的本地绝对路径不能被当作远程路径。
  凭据选项与参数之间的中文引号和全角逗号也视为分隔符。
  布尔型 on_the_fly 等预处理开关不构成事件回调。仅对 URL 片段
  解码检查凭据和签名，不要求 URL 前有空格或单词边界。解析新候选时先校验并
  分离查询结果的结构，按坐标解析所有角色后才检查候选安全性。
  首次加载不能覆盖并发 update 或 rollback 已发布的 registry 和 revision。
  Node 只公开已冻结的 registry 与 metadata 配对。远程首次加载未完成或失败时，
  离线 status 立即报告 registry_available=false、revision_changed=null，不推断缺失 pin。
  禁止保留设备名、尾点或尾空格、locator 首尾空白和控制字符。
  plugin.entry_points 仅作声明，永不执行。先拒绝非法 UTF-8 和重复键，随后
  检查安全性和 schema，再验证 pin、角色、checkpoint 引用和 cache 路径。
- status 只读 JSON。intent_present、lock_present、registry_available 独立表示可用性。
  locked_revision、available_revision 未知为 null。revision_changed 比较这两个值，
  缺 lock 或本地 registry 时为 null。added、removed、roles_changed、
  unresolved、missing、missing_roles、drift 按坐标排序。缺 intent 不推断删除，
  无本地 registry 不推断缺项，不能展开的角色记 unresolved。cache 按锁定选择列出
  相对路径及 missing / size_mismatch / present，不验证 digest。lock 无 intent 报
  project_missing，文件操作失败为 project_io_error。

## Resolution and update semantics

`molhub lock` 使用 product-07 当前选定 registry。若 intent 已有 lock：

- 相同 source revision 且 intent 未变：no-op；
- registry revision 变化但 locked coordinates 内容相同：只在显式 `lock --refresh` 时更新
  revision/evidence；
- 同 coordinate 内容变化：报告 registry immutability violation；
- coordinate 不存在：保留旧 lock，指出 missing intent entry；
- 允许主动删除；选择和 revision 同时改变（包括 null 切换）须 --refresh，
  否则 refresh_required。任何保留项证据变化均优先报 registry_drift，
  即使同 revision 或指定 --refresh 也不覆盖。

不提供 version range 自动升级。升级 artifact 是用户将 intent 中 coordinate 改为新 version，
随后查看 lock diff。未来可以增加 `versions`/`outdated` 提示，但不能自动改变 scientific
inputs。

## Sync and local layout

`sync` 必须复用 product-02 transport 和共享 cache：

```text
$MOLHUB_HOME/files/<kind>/<namespace>/<name>@<version>/<role>
```

- 先验证整个 lock schema，再开始任何下载；
- bounded concurrency，progress 按 artifact/role 显示；
- 每个 role status → temp → size/digest → atomic rename；
- 一项失败不把半截文件留在最终路径；
- 成功 cache hit 不访问网络；
- `--into` 只 materialize/link/copy 到项目目录，不改变 shared cache identity；
- 文件名冲突使用 coordinate/role 结构化目录，不扁平覆盖；
- offline sync 只接受已有可验证 cache，并汇总 missing roles。

两端 SyncPlan 只从已验证 lock 构建，按 coordinate、role 顺序输出
{coordinate, role, path, state}。path 为 files/ 开头的相对路径，into 下省略 files/。
写入前检查全部路径（含 tmp）、符号链接、NFC 和大小写冲突。
缓存根按绝对路径折叠点段，检查和实际访问使用同一路径，禁止符号链接。
空 --into 参数为 unsafe_destination。所有安全检查先于写入，普通文件系统阻塞只对
受影响的角色报告 project_io_error。在线模式下 tmp 被普通文件阻塞时，先验证缓存，
可用项仍可复制，需传输项报 project_io_error，不解析或访问镜像。离线模式不依赖 tmp。
HTTP 路径和查询按 UTF-8 编码，保留已有转义和
分隔符，失败后按原顺序尝试镜像。
最多四个并发角色，逐项报告完成。verify 和离线 sync 检查大小再检查已发布 digest。
状态为 verified、missing、size_mismatch、digest_mismatch、all_locators_failed
或 project_io_error。任意失败退出 1，保留成功项。复制到目标目录后复核临时文件再原子替换。

## Citation and provenance export

Python 和 Node 用 `ProjectCitation` 接收 `ProjectLocker.read()` 的结果。
`cite [--format plain|bibtex|csl-json]` 默认 plain。只读当前目录的 molhub.lock，
无须 intent、registry 或文件缓存。缺失报 missing_lock，保留 invalid_lock、
unsafe_lock、project_io_error，未知格式报 invalid_format。

按 coordinate 的 Unicode 码点升序遍历。非空 DOI 只折叠 ASCII 大写字母分组，
保留第一次的拼写。每个 null DOI 单独成组，URL 取码点序首个 selected role
的首个声明 locator，原样保留。组按首次出现编号 molhub1、molhub2…。
首项决定 title、version、类型（dataset 或 model/plugin 对应的 software）。
标题中的 CRLF 或单个换行符（包括 VT、FF、NEL、LS、PS）替换为一个空格。
note 以 ` | ` 连接每项的 `title (coordinate, version version值)` 和
`Source revision: 值`（null 写 unavailable），无 DOI 时再接
`Access via declared upstream locator`。不推测作者、日期或标识符。

UTF-8 输出以一个 LF 结束。plain 每行一个标签 Title、Version、DOI 或 URL、
Note，冒号加空格。BibTeX 用 @misc，同序小写字段，花括号包值，
`#$%&_` 加反斜线，左右花括号写成 `\textbraceleft{}`、`\textbraceright{}`，反斜线、波浪号、脱字符分别写成
`\textbackslash{}`、`\textasciitilde{}`、`\textasciicircum{}`。
两者组间空一行，空项目仅 LF。CSL-JSON 是按键码点排序的紧凑数组，
字段 id、type、title、version、note 和 DOI 或 URL，空项目为 `[]` 加 LF。
精确字节见 `spec/conformance/vectors/project-cite.yaml`。

未来 Inspector 可以导出一个带当前 coordinate/role/frame 的 project entry，但 frame/plot
selection 仍是 Inspector state，不进入 artifact lock identity。

## Python and TypeScript surfaces

共享语言中立 schema/conformance vectors，至少覆盖 parse、canonical ordering、lock bytes、
drift、sync plan 和 errors。

- Python 暴露小型 `ProjectManifest`、`ProjectLock`、`ProjectLocker` primitives；
- TypeScript `./node` 暴露对应 filesystem/runtime primitives；
- browser root 只暴露 lock schema/types/parse，不暴露 sync/filesystem；
- Python/Node CLI 对同一 fixture 生成 byte-identical lockfile；
- future bindings 可以只实现 parse/verify，不强制实现 filesystem sync。

## Current format and safety

- 1.0 前只读写当前结构，schema_version 为文档数据，不做版本分派、迁移或备份；
- init 用同目录临时文件同步后无覆盖发布。`add/remove/lock` 使用 temp + atomic rename，崩溃不截断项目文件；
- 默认不执行 model/plugin、不运行 post-install hooks；
- lockfile 可来自不受信任仓库，因此 paths/filenames 不能逃逸目标目录。

## Delivery phases

### Phase 1 — Contract and deterministic lock（已验证）

- language-neutral intent/lock schema；
- Python 与 Node project primitives + CLI init/add/remove/lock/status；
- deterministic and drift fixtures。

### Phase 2 — Sync and verify（已验证）

- multi-role sync plan；
- shared cache、offline、bounded concurrency、`--into`；
- failure/collision/path traversal tests。

### Phase 3 — Node parity and citation

- Node SDK/CLI parity（intent、lock、status、sync、verify 已验证）；
- cross-language byte-identical locks（已验证）；
- BibTeX/CSL/plain citation；
- docs example from empty directory to offline reproduced cache。

## Out of scope

- Python/npm/conda environment locking；
- training execution、workflow scheduling 或 experiment tracking；
- version ranges 和自动升级 scientific inputs；
- 执行 model/plugin code；
- 在 lockfile 中保存 auth token、signed URL 或本地绝对路径；
- 用自算 artifact digest 改写 manifest semantics。
