---
slug: molhub-product-08-catalog-v2
status: in-progress
created: 2026-08-09
chain: molhub-product
position: 8
depends_on:
  - molhub-product-01-registry-contract
  - molhub-product-04-web-catalog-design
  - molhub-product-05-inspector
  - molhub-product-07-live-registry-distribution
scope_layer: catalog information architecture, artifact families, discovery metadata and UI
lifecycle: durable
---

# Catalog 2.0 — Artifact Families、科学发现与诚实的产品界面

## Summary

Catalog 2.0 把 MolHub 从少量 manifest 的静态陈列页升级成可工作的科学制品目录。用户
应能先按任务和数据形状缩小范围，再判断版本、格式、规模、license、provenance 和是否
可 Inspect，最后复制稳定 coordinate 或进入 Inspector。

Catalog 不以空分类制造产品规模感，也不使用下载量、评分或没有数据来源的“热门”排序。
当 model/plugin 尚无足够 metadata contract 或 approved entries 时，产品必须诚实地将其
标为 experimental/coming later，而不是在主要导航中展示 `0`。

## Launch content gate

Catalog 2.0 production launch 至少包含 20 个经过审核的 dataset families，并覆盖：

- 小型 browser-readable structure/trajectory；
- 大型 archive/NPZ，需要 derived inspection；
- table/property dataset；
- 多 role/split dataset；
- 不同 source platform、license 和 target shape。

数字只是最低“不是 demo”的发布门，不是长期 KPI。不得为了凑数降低 DOI、pinned locator、
size/digest 或 description 质量。每个 entry 必须有用户可理解的 title/description、明确
format/media type 和至少一个可操作 usage snippet。

一个 kind 只有在同时满足以下条件时才进入首页与主导航：

1. 有该 kind 的 typed profile contract；
2. 至少三个不同 family 的 approved production entries；
3. detail、usage 与 submission UI 能正确解释这些字段。

## Kind profiles

core manifest 继续拥有 coordinate、title、license、DOI、artifacts、targets。Dataset、model、
plugin 的差异通过 discriminated `profile` contract 表达，不能把所有可能字段堆成一个
mega-object。

### Dataset profile

至少能描述：domain/task tags、sample/structure count（已知时）、element coverage（适用时）、
split/role vocabulary 和 citation authors。科学结构/observable 的完整语义仍归 MolRec，
profile 只服务发现，不复制 record schema。

### Model profile

至少能描述：framework/format、task、supported elements、input/output contract、training
dataset coordinates、checkpoint roles 和 published evaluation evidence。训练数据引用必须是
pinned MolHub coordinate；自由文本名字不能替代 provenance。

### Plugin profile

至少能描述：host product、host version range、entry points、capabilities、install package 和
required permissions。Catalog 不执行 plugin，也不把 plugin metadata 当成安全审计结论。

### Profile wire contract

Manifest 与 aggregate entry 都可省略 `profile`，显式 null 无效。对象封闭，`kind`
必须等于外层 kind。以下字段除注明外必填。名称非空，数组保序；允许空数组表示未声明，
不构成证据。1.0 前直接更新当前 schema、生成物和消费者，不设版本门禁或迁移层。

- dataset：`domains`、`tasks`、`splits`、`roles`、`authors` 为字符串数组；
  `elements` 数组可省略，`sample_count`、`structure_count` 可省略，值为非负安全整数。
- model：`framework`、`format`、`task` 为字符串，`elements` 为字符串数组。
  `inputs`、`outputs` 为非空声明数组，每项含 `name`、`type` 和可选 `units`。
  `hyperparameters` 为可含零项的映射，键为非空字符串，值仅为字符串、布尔或有限数字，
  整数绝对值 ≤ 9007199254740991。拒绝 null 和嵌套值。YAML 中 yes/on 为字符串，
  1e-3 为数字，数字或布尔外观的文本须加引号。YAML 使用 core 标量，每个映射只允许一个合并键。多源用 `<<: [*a, *b]`，前者优先，显式字段覆盖继承值，支持链式合并。引号内的 `"<<"` 是普通字符串键。
  十进制前导零不代表八进制（`!!int 012` 等于 12），所有显式标记必须与值相符，包括合并时被覆盖的默认值。
  拒绝溢出的数值（如 1e999），文本须加引号。
  键必须为字符串，`"001"` 保留原文；禁止把数字或布尔键转换成文本。
  TypeScript 参数对象只接受由可枚举字符串数据属性组成的普通记录。
  `training_datasets` 为完整、规范、固定版本的 dataset 坐标数组，只作本地语法和
  kind 校验。`checkpoint_roles` 非空、无重复且逐一引用本 manifest 唯一的非空字符串 artifact role。
  `evaluations` 数组每项含 `metric`、有限 binary64 数值 `value`、发表出处 `reference`，
  可选 `unit`、`split` 和同样受约束的 `dataset` 坐标。
- plugin：`host`、`host_version`（版本范围）、`package` 为字符串，
  `entry_points` 为非空字符串数组，`capabilities`、`permissions` 为字符串数组。
- Python snapshot 与 builder 共用只含 `entries` 的聚合对象。
- 两端 info 以 JSON 展示 profile，无需加载数据、模型或插件。模型与插件必须指定版本。

## Artifact family and versions

Registry entry 仍对应一个不可变 coordinate。Catalog 在 read model 中把
`kind:namespace/name@version` 聚合成 family `kind:namespace/name`：

- Explore 默认每个 family 展示 head version，可显式切换“全部版本”；
- head 是 catalog navigation 信息，不产生可传给 SDK 的无版本 coordinate；
- detail 顶部提供 version selector，分享/复制始终保留具体 version；
- 旧版本显示“有更新版本”信息，但继续可访问、可 fetch；
- version comparison 展示 metadata、roles、format、size、targets、sources 和 published
  digest 的变化，不下载原始 bytes 做隐式 scientific diff。

### SDK 与 CLI 契约

- `families()` 按完整 family ID 的 Unicode code point 升序分组，不改变 search 顺序。
  `family(id, head?)` 返回 `{family, head, head_coordinate, basis, versions}`，每项
  `{label, coordinate, superseded}`。合法但不存在时返回 null，`versions(id)` 返回空列表。
  ID 必须是完整的无版本形式。CLI `versions [id]` 分别输出全表或单条。
- 先按 code point 升序排列 opaque label，再排列匹配
  `^v?[0-9]+(?:\.[0-9]+)*$` 的数字版本。逐段去前导零，按有效位数再按数字串比较，
  相同前缀短者在前，数值相同按原 label 的 code point 排序。默认 head 取末项，
  basis 为 numeric，纯 opaque 时为 fallback。显式指定已有 label 时为 override。
  仅严格小于最大数字版本的数字项 superseded，与 override 无关。beta 不比 10 新。
- `compare(left, right)` 依次解析两个 pin，允许 shorthand，返回
  `{left, right, changes}`，坐标均为完整形式。错误 ID 或 pin 用 invalid_coordinate，
  缺失 pin 或 override 用 unknown_artifact，两项存在但不同族用 family_mismatch。
- 依次比较 title、description、license、doi、targets 的 graph_level、atom_level，
  再按 code point 比较 artifacts 的 role 并集。同 role 依次比较 filename、format、
  media_type、size、locators、digest。仅比较时把空 description 和 license 归为 null，
  保留空白。每个差异为 `{path, operation, before, after}`，path 为字符串段数组，
  缺失侧为 null，从无到有 added，反向 removed，其余 changed。数组按原序整体比较，
  增删 role 保留完整 artifact。只读声明，不取文件。

- 最后比较 profile。整体增删用 `["profile"]` 和完整对象。两侧都有时按 Unicode
  code point 递归遍历对象的键并集，每个键占一个 path 段（含 hyperparameters
  的原样键）。对象键序无关，数组仍整体保序，布尔、数字和字符串严格区分。

## Discovery contract

SDK 与两个 CLI 的本地 search 已实现以下子集（Web 另验）：

- 默认 `versions=all`，`head` 先取每族默认 head 再筛选。结果始终按完整坐标的
  code point 升序，CLI `search --json` 输出坐标数组，空数组也是成功。
- query 去首尾空白后按小写子串匹配，保留 DOI、license 等原字段，profile tags
  包括所有字符串值（含嵌套声明，不含键、布尔或数字）。逐个字符串匹配，
  保留值内部的换行，不跨字段或数组元素拼接，结果与对象键顺序无关。
- 精确筛选时，显式空字符串 license 或 target 只匹配同样的空字符串，
  不匹配 null 或缺失值。CLI 省略选项表示不限，提供选项但缺少参数时报错。
- kind、namespace、license、target 区分大小写精确匹配。target 默认跨两级，
  可配 `scope=graph|atom`。所有条件取交集，source（小写 scheme，任一 locator）、
  format（声明的 artifact format）、inspectable 必须在同一 role 上精确匹配。
- inspectable 沿用 Web inspectability.ts。chgcar/cif/cube/dcd/extxyz/gro/lammps/
  lammps-dump/mol2/pdb/poscar/sdf/trr/xtc/xyz 或 chemical/x-{cif,mdl-sdfile,pdb,xyz}
  （忽略大小写）先检查 HTTP(S) source，无则 unsupported，有且大于 16 MiB 为
  derived，否则 direct（含未知大小）。其余 mrec、psmiles-csv 或 application/
  {gzip,x-tar,zip} 为 derived，其余 unsupported。不猜文件名，不请求文件。

Explore 的 URL state 至少包括：

```text
q, kind, namespace, license, source, format, inspectable, target, versions, view, sort
```

需要支持：

- free text：title、description、coordinate、role、filename、target、profile tags；
- exact/filter：kind、namespace、license、source scheme、format、inspectability；
- target 搜索区分 graph/atom scope，但普通用户可以只按名称搜索；
- card/list 切换，selection 和 filters 在刷新/分享后恢复；
- deterministic default order；无下载量时不伪造 popularity；
- mobile filters 使用 drawer/sheet，结果阅读顺序不被筛选控件打断。

当规模尚小，search 继续是静态 read model；达到需要服务端搜索的证据阈值前不增加数据库。
Registry 增长时可以生成轻量 catalog index 与 route chunks，但每个 detail 仍可预渲染，且
不得让完整 Inspector/validator/manifest payload 进入 home initial bundle。

## Home information architecture

首页首屏保持一个任务：理解 MolHub 并开始搜索。推荐结构：

1. `MolHub` + `Find, inspect, and fetch versioned molecular data.`；
2. primary search；
3. `Ready to inspect`：只来自 shared Inspectability 的真实兼容 entries；
4. curated dataset families / data shapes；
5. submit/import 入口。

不显示无内容 kind、不显示没有来源的“recent/popular”数字、不在首页加载 3D canvas。缩略图
如存在，必须是 build-time/derived preview，有 source coordinate 和 deterministic fallback；
装饰性随机 molecule 不得暗示是该 dataset 的真实内容。

## Card and detail hierarchy

### Catalog card/list row

信息顺序：

1. human title；
2. namespace/name + pinned version；
3. kind、license、targets/profile tags；
4. roles/size/format/inspectability；
5. primary `Inspect`（兼容时）或 `View details`，以及 `Copy coordinate`。

Card 整体可点击时，内部 filters/actions 必须继续键盘可达且不产生 nested interactive
冲突。颜色不能是 kind/inspectability 的唯一提示。

### Detail

详情页顶部优先显示 title、coordinate、version selector、description 和 primary actions：

- Inspect default compatible role；
- Copy coordinate / Python / CLI；
- View upstream。

长内容组织为 `Overview / Files / Usage / Provenance`，或同等清楚的 anchored sections。
Files 保留每个 role 的独立 Inspect/Fetch 信息；top-level Inspect 只是合理默认值，不隐藏
role 选择。Provenance 清楚区分 published digest、size-only verification、single source 和
derived preview，不把合法的“平台未发布 digest”渲染成安全事故。

## Visual and accessibility completion

- 保留 MolCrafts forest/cream tokens，不做与现有产品无关的品牌重画；
- 提升 title/coordinate 层级，减少所有内容同尺寸白卡片的 dashboard 感；
- 以真实 20+ entry 数据验证 desktop density 和长 title/target；
- 保存 home/explore/detail 的 desktop/mobile × light/dark screenshot baseline；
- keyboard-only 完成 search、filters、copy、version switch、Inspect；
- 自动 contrast/axe 检查之外仍人工审查 focus、truncation、empty/error/loading；
- home/explore initial JS 与 CSS 建立预算，registry 增长不能线性拖入 detail/Inspector payload。

## Delivery phases

### Phase 1 — Honest catalog

- zero-kind navigation/copy；
- title-first cards、top-level Inspect；
- visual regression matrix；
- family/head projection 使用现有 entries 验证。

### Phase 2 — Content and discovery

- 20+ curated datasets；
- format/inspectability/target/source facets；
- list/card/mobile filters 和 URL restoration。

### Phase 3 — Families and comparison

- version selector、all-version view、superseded state；
- metadata comparison；
- stable head semantics tests。

### Phase 4 — Kind expansion

- 增量 schema 与共享 conformance vectors；
- model/plugin typed profiles；
- 每个 promoted kind 的真实 entries、detail、usage 和 submission UI。

## Out of scope

- 下载量、评分、评论、排行榜或推荐 feed；
- 无版本 coordinate；
- 在 Web 中手写第二份 registry catalog；
- 自动运行不受信任 model/plugin；
- 用通用 profile mega-object复制 MolRec/MolVis semantics。
