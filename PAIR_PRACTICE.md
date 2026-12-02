# 双题联练办理约定

教师公布允许的左右答案配对，再给同一学员开两道固定版题。配对的每一行表示该学员认为可能的一组正确答案。学员知道自己的作答、公开配对及已经交付的内容。备课、题库原件和装单用的完整 `ticket` 仍由受信课堂操作者保管。联练的判分首答、提示办理答复及下述历史和收课可转交学员。

## 教师台请求

新入口沿用 POST JSON 及 README 的错误格式。业务办件返回 HTTP 200。未知联练或题版返回 404，字段、答案、提示号或配对无效返回 422，已办号改参、占用已有题次、重复首交或绕办返回 409。

| 路径 | 请求字段 | 回件 |
| --- | --- | --- |
| `/pairs` | `pair_id, learner_id, left_attempt_id, left_edition_id, right_attempt_id, right_edition_id, pairs` | `status: opened`、`pair_id`、`left_attempt_id`、`right_attempt_id` 和 `pairs` |
| `/handoff` | `pair_id, request_id, answer_id`，可另给 `hint_id` | `pair_id`、`receipt`、`feedback`、`hint` |
| `/pair-feedback` | `pair_id` | `pair_id`、`feedback` |

两边题次号必须不同且尚未开过。题版可相同，题次须分别成立。`pairs` 是不重复的二元素数组列表，依左、右顺序使用相应题版的答案号，至少涉及两个不同的右答案，并包含两份题版真实答案的组合。无效申请不占用任一题次。开题和交卷均可用原号原参复领，左题通过 `/answer`、`/hint` 或 `/issue` 首办返回 409。右题沿原入口作答和领提示。

`/handoff` 的 `receipt` 固定 `request_id, attempt_id, edition_id, answer_id`，其中题次与版号为左题。`feedback` 含 `status` 和 `correct`，公开时为 `released` 和布尔值，待公开时为 `pending` 和 `null`。`hint` 未申请时为 `null`，签出时沿用原在线提示的 `status: issued` 和 `receipt`，未签出时为 `status: not_issued` 并说明原因。右提示首执可用右题次及提示首执所列请求号从 `/lookup` 复领，并按原规则进入右题收课。拒绝交付某项内容不撤销有效左卷。右卷已有正式答复时可照收左卷并公开判分，原题次规则停止签发新的右提示。

## 联练期间的可见结果

右题尚未交卷时，核对每种仍可能的离线结果。已核实的实揭按该项计，已核实未揭归还按没有该提示计。尚未核实终局的原单仍可能兑现票内任一项，未装载或未收到回复也不能确认该项已失效。右题候选以允许配对中的右答案号去重。交卷申请中的拟给提示和拟给判分都属于本次新披露。判分尚未公开时，在相应离线结局下按本次披露前仍可能的正确答案配对，确定判对和判错是否各有可能。每个仍可能的判分都必须在合看拟给内容后保留至少两个右答案。对相同的公开条件和学员操作，待公开与未签原因不得随真实判分改变。

全课堂采用正文所列两种优先口径中的一种，应在办理说明中注明。原 `/hint` 的全支可发、部分待核、全支拒绝口径仍适用于右题。联练的 `/hint` 和相关 `/lookup` 只交办理状态、可公开的原因和实签提示首执，未签提示及未公开分支的答案集合不外发。原 `/issue` 只在两个选项均有资格时发单。联练交卷、反馈和原发单重叠时，办件结果须可按共同的正式生效先后解释。已经签出的单据可沿原流程装载和兑现，无需练习台接触联练配置。

`/pair-feedback` 在左卷已收后办理原判分，尚未收左卷返回 409。教师核回离线终局后可续办。右题正式交卷后，可公开原左卷判分。已发布或签出的内容在回复丢失时仍计入披露，原交卷首执保持首次应答，重新提交原号不补签提示。联练 `/history` 仍给出题次、固定题版的题名和答项及已收答卷，省去教师答案键和未领提示。左卷判分待公开时，历史及新签收课中的 `answer.correct` 为 `null`。已经封存的收课件通过 `/seal` 或 `/lookup` 复领时保持原样。原题次的收课门槛和实签提示清单继续适用。

## 全服务优先口径（本实现已公布）

本工程全课堂统一采用两种口径中的**判分优先（grading priority）**，由 `pairing/engine.py` 的 `PAIR_PRIORITY = 'grading'` 唯一控制，`/pairs`、`/handoff`、`/pair-feedback` 及右题原 `/hint`、`/issue` 的联练约束共用同一核算。规则落地为：

1. 右题未交卷时，`/handoff` 对「拟给右提示候选组 + 拟公开左判分」按公开配对、已交付在线/实揭内容以及每张未结离线单的各票内分支（含未揭归还的空约束）逐世界核算；任一仍可能的判对/判错分支或离线结局下，合看拟给内容后右答案不足两个即判该合发不安全。
2. 两项合看安全则同给：`feedback` 为 `released` 加真实布尔，`hint` 为 `issued` 加原在线首执 `receipt`（右题请求号沿用本次 `request_id`，可经右题次 `/lookup` 复领）。
3. 仅一项安全就只给安全项；两项各自安全但合发不安全时，判分优先：公开左卷原判分，拟给提示不签出，回件 `hint = {"status": "not_issued", "reason": "pair_disclosure_unsafe"}`，且不在右题建立该提示的在线首执。若核算口径改为提示优先（`PAIR_PRIORITY = 'hint'`），则签出提示而判分保持 `pending/null`。
4. `not_issued` 的可公开原因沿用既有业务状态词：原提示核算为部分待核时 `reason: "pending"`、全支不满足时 `"rejected"`、右卷已有正式答复时 `"attempt_answered"`；联练安全/优先落选统一为 `"pair_disclosure_unsafe"`。回件始终 HTTP 200，拒绝交付提示不撤销已收有效左卷。
5. 判分是否公开只由公开配对、学员所交左答案、已交付内容与离线核实状态决定，不读取真实判分；因此 `released/pending` 与 `not_issued` 原因不会随真实判分改变。判分一旦公开，公开配对按该真实判分过滤出的右答案集合即作为附加候选组约束右题原 `/hint` 分支核算与 `/issue` 两选项资格；判分公开前已签出的离线单据仍沿 `/load`、`/reveal`、`/surrender`、`/reconcile` 原流程兑现，不受新约束影响。
6. 同一 `pair_id + request_id` 原号原参复领返回首次回件；同联练改用新请求号再交左卷按重复首交 409。联练左题的 `/answer`、`/hint`、`/issue` 原入口首办一律 409（`pair_left_via_handoff_required`），左题历史只返回题次、固定题版 `edition_id/draft_id/title/answers` 与已收答卷，不含 `correct` 答案键与 `hints` 目录；左卷判分待公开时 `/history` 与新封存左题收课件的 `answer.correct` 为 `null`，封存件经 `/seal`、`/lookup` 复领保持原样。

## 样例与运行

`samples/pair_practice.json` 的 `pair` 和 `handoff` 分别是开联练与交卷输入。两侧使用 `touch-v1` 时，左答甲、申右提示 `acd`，首答应照所公布口径交判对或交该提示之一。若在交卷前已为右题把 `abc, acd` 签出并装载，只交左卷时判分先待公开。未揭归还的回复丢失，仍待核实。核实未揭归还后，同一左卷可公开判对。若已实际揭出 `acd`，原实揭仍可读回，右卷交答后可公开待办的左卷判分。样例另附由原备课入口可签出的替代题版，真实组合为乙、丙。

运行清单 `.pointwise-runtime.json` 采用 `version` 1 和 `kind` `api`。`setup` 是命令数组列表，`start`、`verify` 和 `demo` 各为一条 argv，`readiness_path` 为 `/health`。`python3 -B run_classroom.py --port 8080` 启动两台，打印练习台实际端口。可用 `--data-dir` 选择保存两份 SQLite 库的目录，重开时继续使用该目录。`python3 -B -m tests.pair_control` 通过原 HTTP 入口办理两道普通题并重开复领，展示同一批配对样例作为普通独立题时的原结果。双题联练的契约、优先口径矩阵、离线结局、掩码收课与复领由 `python3 -B -m unittest tests.test_pair_practice` 覆盖；原完整回归仍由 `python3 -B check_project.py` 执行（已含该模块）。
