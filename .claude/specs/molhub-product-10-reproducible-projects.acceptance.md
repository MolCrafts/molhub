---
spec: molhub-product-10-reproducible-projects
created: 2026-08-09
criteria:
  - id: ac-001
    summary: "Project intent 只接受 pinned coordinates 和明确 roles"
    type: contract
    pass_when: "canonical versioned coordinates/roles 通过；latest、version range、duplicate/unknown role 和隐式 all-future-roles 被稳定拒绝或规范展开"
    status: passed
  - id: ac-002
    summary: "Lockfile 可重复生成"
    type: conformance
    pass_when: "相同 intent + registry revision 在 Python 与 Node 产生 byte-identical stable JSON，artifact/role/locator ordering 固定"
    status: passed
  - id: ac-003
    summary: "Lock evidence 不发明 artifact digest"
    type: data
    pass_when: "lock 只复制 registry published digest/size；metadata hash 名称与 artifact digest 明确区分，缺 digest 的 artifact 仍保持缺失"
    status: passed
  - id: ac-004
    summary: "Lock 可在 registry 离线时 sync"
    type: runtime
    pass_when: "仅凭 lockfile 和 source drivers 可 fetch selected roles；cache hit 的 offline sync 零网络，missing roles 有完整汇总"
    status: passed
  - id: ac-005
    summary: "Multi-artifact sync 保持 transport 安全"
    type: runtime
    pass_when: "bounded concurrent sync 中 202、截断、size/digest mismatch、单 role failure 不留下最终半文件，也不覆盖其他成功 cache entry"
    status: passed
  - id: ac-006
    summary: "Registry drift 被识别而非静默刷新"
    type: integrity
    pass_when: "相同 coordinate manifest evidence 改变时 hard error 并保留旧 lock；revision 改变但内容相同只在显式 refresh 时产生可审查 diff"
    status: passed
  - id: ac-007
    summary: "Citation 离线且可追溯"
    type: runtime
    pass_when: "从 lockfile 离线生成 plain/BibTeX/CSL，包含 coordinate/version/DOI/source revision；无 DOI 时不伪造"
    status: passed
  - id: ac-008
    summary: "不受信任 lockfile 不能逃逸或执行代码"
    type: security
    pass_when: "path traversal、absolute filename、signed URL/token fields、unknown schema 和 plugin/model executable hooks 被拒绝；sync 只写 shared cache/explicit into root"
    status: passed
  - id: ac-009
    summary: "项目文件写入可恢复"
    type: runtime
    pass_when: "init/add/remove/lock 使用原子写入；process interruption 保留原文件或完整新文件"
    status: passed
out_of_scope:
  - "环境包管理器"
  - "训练/工作流执行"
  - "自动升级 artifact version"
---

# Acceptance — Reproducible Projects

Cross-language parity 比“两个 parser 都能读”更严格：golden fixture 要比较最终 lock bytes、
sync plan、error code 和 cache relative paths。人类错误文案可以不同。

离线复现的 golden scenario 应从只有 `molhub.toml`、`molhub.lock` 和预热 shared cache 的
空项目目录开始，完全禁网后完成 status、verify、materialize 和 citation。

ac-001 已由两端的 `spec/conformance/vectors/project_intent.yaml`、独立示例校验
`regressions/pin-project-intent.py` 和本地双 CLI 用例 `regressions/project-intent.py` 验证。
ac-009 的 intent 部分已覆盖 init/add/remove。同目录发布前后注入故障见
`tests/test_project/test_file.py` 与 `packages/typescript/test/project/file.test.ts`。
ac-002、ac-003、ac-006 与 ac-009 的 lock 部分由
`spec/conformance/vectors/project-lock.yaml`、独立校验
`regressions/pin-project-lock.py` 和双 CLI 用例 `regressions/project-lock.py` 验证。
两端 conformance 在替换前后注入故障，临时文件写入失败见
`tests/test_project/test_locker.py` 和 `packages/typescript/test/project/locker.test.ts`。
ac-007 由 `spec/conformance/vectors/project-cite.yaml` 和 `regressions/project-cite.py`
验证。两端 SDK 和 CLI 与独立 golden 逐字节一致，空项目、同 DOI 多版本、缺失 DOI
或 revision、Unicode 和转义均覆盖。双 CLI 在没有 intent、registry 和缓存且禁网时
验证默认及三种指定格式、错误码和零请求。
ac-007 的科学标题用例覆盖 `CCSD(T)/CBS benchmark`、`XYZ (Å)/kcal`
和 U+0085 换行。两端 lock 解析与生成保留安全标题，拒绝跨行凭据和夹带路径。
两条 CLI 对跨行 token 在所有格式下均须报 unsafe_lock，标准输出为空，错误消息不含凭据值。
ac-007 的三种格式逐字节验证 `CCSD(T)/6-31G(d) benchmark`、
`CCSD(T)/aug-cc-pV(T+d)Z benchmark` 和 `CCSD(T)/CBS.`。lock 证据同时覆盖
紧邻基组的绝对路径和目录穿越、跨行中文引号凭据、全角赋值、加粗文件标签和角色大小写冲突。
ac-008 已覆盖 lock 解析与发布前检查，包括带前缀的凭据、明文赋值与训练脚本。
配置文本内的路径、local:///、脚本路径字段、凭据参数和 shell 默认值均有独立拒绝用例。
紧凑和带空格的参数列表、含或不含冒号的 shell 默认值均须拒绝凭据。
文件说明标签可保留，标签后的危险路径、文件 URI 和凭据仍拒绝。
Markdown 中的绝对路径、目录穿越、凭据参数和引号内的 Bearer 凭据分别验证。
行内代码中的普通文件名、远程链接、分词参数和科学单位逐字节保留。
分词器符号、布尔预处理开关和百分数字面量须逐字节保留。中文标点、括号和 Markdown 强调边界由 admission 用例覆盖。
ac-004、ac-005 与 ac-008 的写入范围见 project-sync.yaml、regressions/pin-project-sync.py、
regressions/project-sync.py 和两端 project 单测，覆盖并发、损坏缓存、传输失败、复制中断、
符号链接与路径冲突。citation 仍待验证。
ac-004 的混合用例同时包含 verified、digest_mismatch、missing 和因缓存父目录
被普通文件阻塞而产生的 project_io_error，离线返回完整有序报告并复制独立成功项。
ac-005 通过本地 HTTP 服务核对 UTF-8 文件名、查询与已有转义的请求目标，
并验证响应格式错误时继续尝试镜像，耗尽后保留原文件。
ac-008 双 CLI 对缺失路径段后经 .. 折叠到符号链接的缓存根及空 --into 均报
unsafe_destination，未创建外部文件。锁用例保留科学单位、基组及远程路径，
拒绝中文标点分隔的凭据和 URL 编码的穿越。
ac-004、ac-005 的暂存目录阻塞用例见两端 sync 单测和 `regressions/project-sync.py`，
同时检查缓存命中、损坏项、缺失项、零请求和独立复制。ac-008 的共享 admission
用例覆盖复合单位、成对基组括号、Unicode 标点、含 %20 的权重定位符及相邻危险文本。
ac-002、ac-004 和 ac-008 的代理定位符用例见 `project-lock.yaml` 与
`regressions/project-sync.py`。两端解析和生成时保留嵌套 URL 中的 set(v2)、set_、
%20 和多镜像查询。双 CLI 从同一预热缓存验证四个角色并离线复制，检查有序报告、
文件字节和零请求。嵌套目录穿越、签名及独立的本地路径参数在写入前被拒绝。
`regressions/project-lock.mjs` 验证 Node 快照不可篡改、离线状态不等待远程加载、
失败后重试及回滚与更新交错。
