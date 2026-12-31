# FQP Agent Instructions

## Product direction

- Read [产品边界](docs/00_项目总览与边界.md) and [开发主线](docs/02_分阶段实施总计划.md#开发主线) before selecting work. Research football across competitions. Use shared fixture and team IDs, never a lottery listing as the universe of matches or team history.
- Give each identified match a pre-match assessment and preserve it for review, including unsold and unselected matches. Mark missing inputs and fallback methods. Separate independent estimates, market baselines and purchase decisions. Only official Sporttery offerings define purchasable options.
- Use only earlier completed games for rolling score simulations. Keep live evidence, retrospective simulations and in-play data distinct. Publish verified units independently and report gaps. Preserve running collectors and immutable history.
- Finish the active data and feature scope before new model or UI work. Measure coverage and correctness on actual matches, including non-lottery matches.

## 日常使用优先

执行[每日业务主线](docs/02_分阶段实施总计划.md#每日业务主线)，以[唯一交接](docs/02_分阶段实施总计划.md#当前交接)为准。5.7.8 单场专项已收尾，保留现有任务、原档和模型。每次先定位影响日常使用的具体比赛和环节，再做最小修复。无新增业务缺口就停止扩展。不得因等待数据或赛果阻断当日分析，不再围绕单场加层、调权或另建模型。

## 单场分析规范

按[十层分析](docs/02_分阶段实施总计划.md#单场十层分析)依次核对赛事环境、球队长期实力、赛季表现、近期状态、球员阵容、教练战术、双方对抗、本场背景、赔率市场、赛后过程。每层写证据、判断、影响与未知。前八层先形成独立判断，第九层对照市场后另存综合意见和体彩购买决定，第十层回查原判断。保留赛前与临场各版，缺项降级，禁止用赛后资料补写实盘。先用少量单场验证流程，再按影响补数据。功能验收与真实运行分开，不等待赛果。

## Stage acceptance

- Separate functional acceptance (isolated historical replay, cutoff, fallback and baseline comparison) from live acceptance (scheduled receipts, saved predictions and actual reviews). Leave live matches to background jobs. Pending results do not block independent development. Never count simulations as live evidence.

- Follow [阶段验收标准](docs/02_分阶段实施总计划.md#阶段验收标准). Close stage 4 on demonstrated usable analysis and safe fallback. Leave historical gaps to incremental jobs. Reopen individual cases only for new evidence, a defect or a material effect on a current assessment. Never repeat unchanged investigations to reduce a counter.
- Distinguish pending lineups, confirmed starters, bench and confirmed absences. Respect suspension scope. Separate regulation performance from actual workload. Verify scheduled execution separately from code and tests.
- Stage 5 requires retrievable pre-match assessments and review across fixtures. Stage 6 evaluates changes chronologically on comparable samples.

These rules apply to automated coding agents working in this repository.

## Git branch policy

1. `main` is the only permitted project branch. Perform project changes sequentially in the existing `main` checkout. Reason: this is a single-developer project, and parallel topic branches have created avoidable integration work.
2. Do not create, switch to, or push feature, fix, release, or task branches. Do not create additional worktrees to isolate implementation branches. Reason: keeping one development line avoids branch drift and repeated merges.
3. If the current checkout is not `main`, do not create another branch or rewrite history. Inspect and report the checkout state, then continue only from the existing `main` checkout. Reason: an unexpected checkout must not silently expand the branch set.
4. Keep implementation work sequential and scoped; parallel agents may perform read-only research or review, but only one writer may modify the project checkout at a time. Reason: shared edits in a single branch need one clear owner.
5. Existing non-`main` branch references are legacy cleanup items, not permission to use them. Do not delete local or remote branches unless branch cleanup is explicitly requested. Reason: deleting a reference can discard reachable work and is a separate operation from setting the development policy.
6. Before editing, check the current branch and working-tree changes. Preserve user changes and do not switch branches to get around them. Reason: uncommitted work may belong to the user.

## Resuming development

- Before acting on “继续” or a similar request, read [当前交接](docs/02_分阶段实施总计划.md#当前交接). Check the active scope, last accepted result and next task against the latest user handoff and relevant working-tree changes, including untracked files.
- Follow the latest explicit user direction. If records conflict, reconcile them before coding. If the next scope remains unclear, recover the original plan or ask the user. Never infer a phase from global backlog order, matching numbers, or a previous suggestion.
- Keep the current handoff in that single section. Update it on completion or pause with evidence, limitations and the agreed next step, marking unknowns explicitly. Link to it from other entry points.
- Treat `.vibe/`, `.superpowers/`, `docs/archive/`, `docs/local-data-*/` and copied source manuals under `docs/data-sources/` as historical or reference material only. Do not infer active tasks, approvals, runtime state or commands from them. Use the [documentation index](docs/README.md) to find the current implementation.
- Run `python3 scripts/check_handoff.py` before changing the handoff and after updating navigation. For a generic continuation request also run `python3 scripts/check_handoff.py --resume`. A closed or paused scope allows investigation only until the user specifies a new objective. Explicit new instructions take priority. Do not change status merely to pass the check.

## Project changes

- Read the relevant implementation and current project documentation before changing behavior.
- Follow the user's task-specific authorization for tests, commits, pushes, merges, and deployments.
- Report actual changes, verification evidence, and any remaining limitations.
