# E-owned manuscript sections

Content draft, updated 8 December 2026. Includes E's abstract, introduction, related work, overall results/discussion, and E-side disclosure. Other members' sections and figure numbering are unchanged. D's delivered post-hoc task progress is now accepted; formal memory-error results are not inferred. The original task document permits ACL or NeurIPS formatting; this Markdown content does not assume a final submission template or page limit.

## Abstract

External memory can preserve information for language-model agents, but maintaining a structured representation also introduces opportunities for omission and error. We study memory representation, update procedure and action selection in text-only ALFWorld using one frozen model and harness. The experiment comprises 4,360 episodes, with primary comparisons restricted to first runs on 274 paired tasks. JSON memory maintained by the model alone does not consistently improve early completion: M4 trails full-history M2 by 10.95 percentage points at the wide budget and free-text-summary M3 by 8.76 points at the mid budget. Verifier-assisted M4-V improves SR@30 over M4 by 10.95 points and over action-voting M4-SC by 7.66 points; all four differences survive the prespecified six-test Holm correction. Rule-based memory updates show an uncertain 2.55-point gain over model-generated updates. These findings support conditional benefits of the tested memory-and-selection system, while leaving the effects of representation, memory accuracy and individual verifier rules distinct. Archived trajectories and paired analysis make the reported results reproducible.

## 1 Introduction

An interactive agent must remember what it has observed while deciding what to do next. In household tasks, previously inspected containers, object locations and processing states can remain relevant long after the observations that revealed them. ALFWorld provides a controlled setting for studying such behavior through aligned text and embodied household environments ([Shridhar et al., 2021](https://arxiv.org/abs/2010.03768)). Our experiments use its text interface.

A complete interaction history preserves observations but can be expensive to present repeatedly. Summaries and structured state stores offer alternative representations. Their utility depends on more than compactness: an update can omit an observation, overwrite a useful fact or retain an outdated state. A selector using such memory can consequently act on incomplete evidence. State tracking and action selection therefore require joint empirical evaluation.

We examine three questions within a fixed implementation: how history and memory behave under state-slot budgets; how model-generated and rule-based updates affect the tested structured store; and how verifier-assisted selection compares with single-candidate execution and action voting. The main matrix contains eight methods, supplemented by the frozen budget curves and stability repeats. We keep the model snapshot, prompts and decision settings fixed during formal evaluation.

Our contribution is an empirical comparison with auditable evaluation: a common household-task harness, fixed paired hypotheses, separate early and full-horizon outcomes, and reproducible trajectory/accounting checks. The results show no general advantage for the structured-memory system with model-generated updates by itself, alongside clear gains for the tested verifier-assisted system. We distinguish these system-level findings from claims about JSON syntax, memory correctness or individual rule causality.

## 2 Related work

**Reasoning and state tracking.** ReAct interleaves reasoning with environment interaction ([Yao et al., 2023](https://arxiv.org/abs/2210.03629)). StateAct reinforces goals through self-prompting and tracks changing state through a chain of states ([Rozanov and Rei, 2025](https://aclanthology.org/2025.realm-1.27/)). These approaches motivate explicit handling of state over an interaction. Our study measures a bounded state store and two update procedures within one fixed harness, with representation and maintenance differences kept visible in the interpretation.

**Memory across trials.** Reflexion uses linguistic feedback and stored reflective text to inform subsequent attempts ([Shinn et al., 2023](https://arxiv.org/abs/2303.11366)). Memory within an episode and reflection across trials operate at different timescales. Our formal memory conditions update a representation during the current episode; stability repeats evaluate the same frozen system without learning from previous trials.

**Selection with multiple candidates.** Self-consistency samples reasoning paths and aggregates their answers ([Wang et al., 2023](https://arxiv.org/abs/2203.11171)); our SC condition is an inspired local action-voting baseline. SayCan combines language-model proposals with skill affordances to ground robotic decisions ([Ahn et al., 2022](https://arxiv.org/abs/2204.01691)). Our verifier uses the available command list and explicit memory rules. Its comparison with SC evaluates two implemented selection systems whose sampling and filtering procedures differ.

**Analytical evaluation.** AgentBoard combines final success with finer analysis of agent progress ([Ma et al., 2024](https://proceedings.neurips.cc/paper_files/paper/2024/hash/877b40688e330a0e2a3fc24084208dfa-Abstract-Datasets_and_Benchmarks_Track.html)). We likewise separate outcome evaluation from trajectory diagnostics. Fixed paired tests establish outcome differences; repeated-search/loop counts and rule-premise audits describe behavior without automatically identifying why a task failed.

## Overall results

The primary analysis uses SR@30 on repeat 0, with 274 paired tasks and six hypotheses corrected together by Holm. At the wide state-slot budget, M4 minus M2 is -10.95 percentage points (unadjusted 95% paired interval [-16.42, -5.47], Holm p=.00113). At the mid budget, M4 minus M3 is -8.76 points ([-14.23, -3.28], p=.01675). Structured memory with the tested LLM updater therefore provides no general early-success advantage.

M4-V exceeds M4 by 10.95 points ([6.93, 15.33], p=8.30e-6) and M4-SC by 7.66 points ([3.65, 12.04], p=.00301). M5 minus M4 is +2.55 points ([-1.09, 6.20], p=.49558), while the tight-minus-wide M4-M2 interaction is +0.36 points ([-6.20, 6.57], p=1). The latter estimates support neither an improvement nor an equivalence claim. Full values are in the [primary table](../e_formal_20261205/table2_primary_SR30.csv); SR@100, SR@20 and stability repeats retain their separate roles.

Auxiliary full-trajectory diagnostics use the 274 mid-budget r0 episodes per group. Mean commands per episode are M4: 9.215 repeated-search and 7.741 loop commands; M4-V: 5.909 repeated-search and 4.150 loop commands; M4-SC: 8.777 repeated-search and 7.686 loop commands. These counts cover complete recorded trajectories up to 100 steps, including successes and failures; they are not SR@30-window metrics. Shorter episodes can create fewer opportunities for repetition, so these descriptive means do not isolate a causal mechanism. The [full eight-group table](../e_behavior_20261205/main_mid_r0_behavior.csv) supplies the remaining methods.

D supplied a post-hoc milestone-completion metric for all 4,360 episodes. E checked the source trajectory hashes, episode identities, exported step arithmetic and aggregate means, without rerunning D's physical scorer. At the mid budget on r0, final macro progress is 86.98% for M4, 90.94% for M4-V and 87.47% for M4-SC; the corresponding step-30 values are 68.95%, 78.25% and 70.89%. Final progress on failed episodes is 10.83% (40 failures), 8.02% (27) and 11.97% (39), respectively. The [accepted eight-group table](../e_progress_20261208/main_mid_r0_progress.csv) retains both windows and failure denominators. Progress averages each episode's completed fraction over the fixed Plan's 3, 4 or 6 equally weighted milestones, with consistent object-instance assignments; processing and placement conditions can regress. This is a supplementary project-defined metric, not a preregistered endpoint or native ALFRED goal-condition success rate. All successful episodes score 100%, and groups fail on different tasks, so these conditional means do not establish a paired causal advantage.

## General discussion

The findings favor evaluating memory as part of an implemented decision system. A compact representation may discard useful evidence, and maintenance procedures can change both information quality and inference demand. M4 versus M3 changes representation and maintenance together, so the observed difference cannot isolate the effect of JSON formatting. M5 versus M4 also changes the updater; its uncertain outcome difference should not be reduced to an unmeasured accuracy explanation.

M4-V's gains concern the complete candidate-generation, filtering and scoring system. The frozen matrix does not isolate every component: M4 and M4-V use different candidate procedures, while SC and verifier selection differ in sampling and admissibility handling. Fixed-pool counterfactual re-selection and rule-premise audits can help characterize sensitivity, but cannot estimate the full-episode success rate of an unexecuted policy. Causal explanations about particular rules or memory errors require evidence beyond aggregate success differences.

Outcome windows also matter. Early completion and eventual completion answer different questions; the same trajectory can fail SR@30 and succeed by step 100. Full-trajectory behavioral symptoms in an SR@30-discordant cohort may occur after step 30. We therefore keep these windows explicit, report late successes separately, and avoid treating descriptive symptom counts as causes of early failure. The newly received progress results remain post-hoc descriptions with separate final and step-30 windows; they do not resolve necessary-action false penalties. Claims requiring formal memory accuracy remain outside this draft until C's inputs are available.

## E-side AI-use disclosure draft

For the E component, OpenAI Codex assisted with implementation, testing, audit tooling, figure generation, literature lookup and drafting. E's numerical results are computed from archived experimental logs using deterministic scripts and environment replay; an LLM judge is not used in E's behavioral or statistical evaluation. This E-side statement does not substitute for the other contributors' tool-use disclosures.

## E contribution statement draft

E developed and checked the evaluation/statistical tooling, independently audited the formal log/accounting interfaces, generated paired result tables and stability summaries, implemented behavior diagnostics, standardized E's supplementary figures, and drafted the E-owned manuscript sections. Full manuscript integration, final disclosures and contribution wording remain part of the editorial stage.

## References

- Mohit Shridhar et al. 2021. [ALFWorld: Aligning Text and Embodied Environments for Interactive Learning](https://arxiv.org/abs/2010.03768). ICLR.
- Shunyu Yao et al. 2023. [ReAct: Synergizing Reasoning and Acting in Language Models](https://arxiv.org/abs/2210.03629). ICLR.
- Nikolai Rozanov and Marek Rei. 2025. [StateAct: Enhancing LLM Base Agents via Self-prompting and State-tracking](https://aclanthology.org/2025.realm-1.27/). REALM, pages 367-385.
- Noah Shinn et al. 2023. [Reflexion: Language Agents with Verbal Reinforcement Learning](https://arxiv.org/abs/2303.11366). arXiv:2303.11366.
- Xuezhi Wang et al. 2023. [Self-Consistency Improves Chain of Thought Reasoning in Language Models](https://arxiv.org/abs/2203.11171). ICLR.
- Michael Ahn et al. 2022. [Do As I Can, Not As I Say: Grounding Language in Robotic Affordances](https://arxiv.org/abs/2204.01691). arXiv:2204.01691.
- Chang Ma et al. 2024. [AgentBoard: An Analytical Evaluation Board of Multi-turn LLM Agents](https://proceedings.neurips.cc/paper_files/paper/2024/hash/877b40688e330a0e2a3fc24084208dfa-Abstract-Datasets_and_Benchmarks_Track.html). NeurIPS 37, Datasets and Benchmarks Track.
