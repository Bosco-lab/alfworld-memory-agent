# Context construction and prompts

At each step the agent received the same household rules and command grammar, followed by the task and plan, a condition-specific history or memory, the previous action and its feedback, and the current admissible commands. Only the history or memory block was subject to the experimental token budget. Task instructions and legal commands therefore remained available even when earlier observations were dropped. The plan was supplied across conditions, rather than being an extra cue available only to memory agents.

M1 kept the last three earlier interaction rounds. M2 retained the available history, dropping the oldest whole rounds first. M3 rewrote an English summary after each step and kept the previous summary when an update failed. M4 used model-generated updates to a structured memory; M5 updated the structure with rules. Both rendered the memory under the same budget. Wide imposed no experimental cap on the block; mid and tight allowed 1,700 and 376 tokens. The tight M3 summarizer had a separate output ceiling of 632 tokens. These are different limits: a failed rewrite can leave the agent reading stale text even when the text fits.

All formal runs used qwen3.5-flash-2026-02-23 and public prompt p3. Candidates were returned as JSON. An unparseable response or empty candidate list received one format-repair attempt; if that failed the agent executed look. SR@30 measures success by step 30 on a trajectory allowed up to 100 steps. It does not shorten the run or reduce its recorded cost.

# RQ1. Does structured memory become more useful under tighter budgets?

With uncapped history, M2 completed 204 of 274 paired tasks by step 30 (74.5%), compared with 174 (63.5%) for M4. Of the discordant tasks, 47 favored M2 and 17 favored M4. The M4-minus-M2 difference was -10.95 percentage points (unadjusted 95% paired bootstrap interval -16.42 to -5.47; exact McNemar, Holm-adjusted p=.00113). Keeping the raw interaction record was the better early-success policy in this setting.

Compression did not reverse that ranking. At 376 tokens M2 succeeded on 190 tasks and M4 on 161. Relative to wide, the paired change in their gap was +0.36 points (95% interval -6.20 to +6.57; paired sign-flip, Holm p=1.00). The data do not establish equal sensitivity: changes of several points in either direction remain compatible with the interval. The secondary 100-step endpoint shows why the horizon matters: the tight-budget gap reached -19.71 points, versus -2.19 under the wide budget (Figure 2).

Against the rolling summary at the mid budget, M4 also had lower pooled SR@30 (174 versus 198 wins; -8.76 points; Holm p=.01675). This pooled comparison covers both splits. The three-budget M4-versus-M3 curve uses only the 134 unseen tasks because M3 wide and tight were not run on seen tasks. Its tight-budget gap was -14.18 points. The two comparisons answer different questions.

# Figure captions

**Figure 2. Paired effects of budget on success.** Each point subtracts the baseline success rate from M4 on the same repeat-0 tasks. Left: M2 baseline, 140 seen and 134 unseen tasks. Right: M3 baseline, 134 unseen tasks. Intervals are unadjusted 95% paired bootstrap intervals stratified by split and task type; they are not intervals for the wide-to-tight interaction.

**Figure 4. Success and nominal inference cost.** Each point represents one mid-budget group on the same 274 repeat-0 tasks. The horizontal coordinate is mean nominal cost per completed episode, including failures to solve the task; the two panels report SR@30 and SR@100. Horizontal intervals are stratified task-bootstrap intervals; vertical intervals are Wilson intervals (both 95%). M2 and M4-V each won 204 tasks by step 30, at mean nominal costs of CNY 0.0183 and 0.0480 respectively. Equal counts need not mean success on the same tasks. The actual bill for the full matrix, including repeats and caching, was CNY 157.85.

# Limitations and conclusion

The experiment isolates a budget applied to the memory block, not a cap on total model input or on inference cost. It compares complete maintenance policies: a summary is rewritten, while structured state is updated and then rendered. Without the paired natural-language renderings of M4 and M5 we cannot attribute a difference to JSON syntax. The single model snapshot, text environment, supplied plans and admissible actions also limit transfer to unconstrained agents. Repeated tasks are paired observations, not independent additions to the primary sample.

The admissible-command list constrains the syntax and immediate feasibility of actions, not whether they advance the goal. Offline state facts were used for evaluation rather than supplied as privileged observations to the acting model. A successful simulated task therefore provides no evidence that the same action policy would be safe in a physical household.

A structured record was not a substitute for action history on this benchmark. Its strongest practical role in the measured comparisons was downstream: at the mid budget M4-V exceeded M4 by 10.95 points at SR@30 (Holm p<.001), although that comparison changes candidate generation and selection together. For an agent optimized for early success at low nominal cost, raw history remains a strong baseline; a more elaborate memory should justify both what it preserves and how the decision policy uses it.
