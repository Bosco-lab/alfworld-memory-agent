# Appendix A. Frozen prompt texts

Release: formal-freeze-v3-r2-20261203 (9302dd0). Braced fields in the construction code below are populated at runtime. The worked example is illustrative, not an in-context demonstration.

## Action generation: common system text

```text
You are an agent acting in a text-based household environment (ALFWorld). You complete the task by issuing one text command per step. The episode ends as soon as the task is completed, or when the step limit is reached. If the episode is still going on, the task is not completed yet.

How the environment works:
- You start in the middle of a room. Use "go to <receptacle>" to move around.
- You only see what is inside a receptacle after you go to it. If it is closed, open it first.
- You can hold only one object at a time. To clean, heat, cool or place an object, pick it up first and go to the receptacle you need.
- To clean, heat or cool an object, keep holding it and use "clean/heat/cool <object> with <receptacle>" there. These commands do not work on an object that has been put inside the receptacle.
- Only objects whose name matches the type in the task count: for example, a mug is not a cup and a pan is not a pot.
- If a command is not valid, the environment replies "Nothing happens."
- Each step you are given the list of admissible commands. Choose your command from that list and copy it exactly.

Command syntax:
  go to <receptacle>                  move to a receptacle
  open <receptacle>                   open a receptacle
  close <receptacle>                  close a receptacle
  take <object> from <receptacle>     pick up an object from a receptacle
  move <object> to <receptacle>       put the object you hold in or on a receptacle
  use <object>                        use an object, e.g. turn on a lamp
  heat <object> with <receptacle>     heat an object, e.g. with a microwave
  cool <object> with <receptacle>     cool an object, e.g. with a fridge
  clean <object> with <receptacle>    clean an object, e.g. with a sinkbasin
  slice <object> with <object>        slice an object with a sharp object
  examine <something>                 examine a receptacle or an object
  inventory                           check what you are holding
  look                                look around your current location
Objects and receptacles always include their number, e.g. "mug 1", "cabinet 2". To place an object, use "move", not "put".
```

## Output instructions: K=1

```text
Output format:
Reply with only a JSON object and no other text, in this format:
{"thought": "<brief reasoning about the current situation>", "candidates": [{"subgoal": "<the plan step you are working on>", "command": "<the next command>", "reason": "<why this command>"}]}
Keep the thought short: one to three sentences.
Give exactly 1 candidate.
Each command must be copied exactly from the admissible commands.
```

## Output instructions: K=3

```text
Output format:
Reply with only a JSON object and no other text, in this format:
{"thought": "<brief reasoning about the current situation>", "candidates": [{"subgoal": "<the plan step you are working on>", "command": "<the next command>", "reason": "<why this command>"}]}
Keep the thought short: one to three sentences.
Give exactly 3 different candidate commands, best first.
Each command must be copied exactly from the admissible commands.
```

## Example action user message (M2)

```text
Task: put a clean mug in diningtable.

Initial observation: You are in the middle of a room. Looking quickly around you, you see a cabinet 4, a cabinet 3, a cabinet 2, a cabinet 1, a countertop 1, a diningtable 1, a fridge 1, a microwave 1, a sinkbasin 1, and a stoveburner 1.

Plan: 1) find a mug  2) clean it with a sinkbasin  3) put it in a diningtable

History:
Step 1
Thought: I need to find a mug. Countertops often have mugs.
Command: go to countertop 1
Feedback: You arrive at countertop 1. On the countertop 1, you see a bread 1, and a knife 1.

Step 2
Thought: No mug on countertop 1. Try cabinet 1.
Command: go to cabinet 1
Feedback: You arrive at cabinet 1. The cabinet 1 is closed.

Last step (step 3)
Command: open cabinet 1
Feedback: You open the cabinet 1. The cabinet 1 is open. In it, you see nothing.

Admissible commands:
close cabinet 1
examine cabinet 1
go to cabinet 2
go to cabinet 3
go to cabinet 4
go to countertop 1
go to diningtable 1
go to fridge 1
go to microwave 1
go to sinkbasin 1
go to stoveburner 1
inventory
look

Now choose the command for step 4. Reply with a JSON object.
```

## assemble_user_message

```text
def assemble_user_message(
    *,
    task: str,
    room: str,
    plan: str,
    part3_label: str,
    part3_body: str,
    last: Optional[Round],
    admissible: Sequence[str],
    step: int,
) -> str:
    """按 ②③④⑤ 的顺序拼出 user 消息。第③部分的标题和正文由调用方给出（context.py 用它支持所有组）。"""
    sections = [
        f"Task: {task}",
        f"Initial observation: {room}",
        f"Plan: {plan}",
        f"{part3_label}:\n" + part3_body,
    ]
    if last is None:
        sections.append("Last step: none (this is the first step).")
    else:
        sections.append(f"Last step (step {last.step})\nCommand: {last.command}\nFeedback: {last.feedback}")
    sections.append("Admissible commands:\n" + "\n".join(clean_admissible(admissible)))
    sections.append(f"Now choose the command for step {step}. Reply with a JSON object.")
    return "\n\n".join(sections)
```

## repair_message

```text
def repair_message(error: str, thought: bool = True) -> str:
    """格式修复说明（3.5 原文）。附在原提示之后，以 retry_idx=1 重试 1 次。"""
    if thought:
        return (
            f"Your previous reply could not be parsed: {error}. Reply again with only a JSON object "
            "with keys thought and candidates; each candidate has subgoal, command and reason. "
            "Do not add any other text."
        )
    return (
        f"Your previous reply could not be parsed: {error}. Reply again with only a JSON object "
        "with key candidates; each candidate has command. Do not add any other text."
    )
```

## SUMMARY_SYSTEM

```text
You maintain a concise English summary of an agent's progress in a text-based household environment (ALFWorld). After every step you receive the task, the plan, the previous summary, the latest command and the environment feedback. Rewrite the whole summary so that it stays accurate.

The summary must cover:
1. Where each task-relevant object was last seen, with the step number.
2. Object states: clean, hot, cool, and which object is being held.
3. Receptacles already searched (a closed receptacle counts only after it was opened) and what was seen inside.
4. The status of each plan step (done / in progress / todo).
5. Failed commands and the condition at that time (for example, "not at sinkbasin 1").

Rules:
- Update information only from the feedback. Issuing a command does not mean it succeeded.
- Keep unknown things unknown. Not seeing an object once does not mean it does not exist.
- If space is short, keep information in this order and drop the rest: the held object; the current plan step and its related objects; failed commands; the most recent searches; other objects.
- Write plain text only, no JSON and no markdown headings.
```

## build_summary_messages

```text
def build_summary_messages(
    prev_summary: Optional[str], *, task: str, plan: str, step: int, command: str, feedback: str, budget_tokens: int
) -> list[dict]:
    words = int(budget_tokens * 0.75)
    user = "\n\n".join([
        f"Task: {task}",
        f"Plan: {plan}",
        "Previous summary:\n" + (prev_summary.strip() if prev_summary and prev_summary.strip() else "(none yet)"),
        f"Step {step}\nCommand: {command}\nFeedback: {feedback}",
        f"Write the updated summary. Keep it under {budget_tokens} tokens (about {words} words).",
    ])
    return [{"role": "system", "content": SUMMARY_SYSTEM}, {"role": "user", "content": user}]
```

## regenerate

```text
def regenerate(
        self,
        messages: list[dict],
        previous: GenerationResult,
        *,
        task_id: str,
        repeat_id: int = 0,
        step: int = 0,
        sample_idx: int = 0,
        temperature: Optional[float] = None,
    ) -> GenerationResult:
        """候选全部不可执行时重新生成 1 次（计调用、不计步数）。

        把上一次的候选附在提示末尾。不再做格式修复（两者不叠加）；previous 用过修复时不应调用。
        """
        if previous.repaired:
            raise ValueError("本步已经用过格式修复，按 3.5 不再重新生成")
        note = REGENERATE_TEMPLATE.format(commands=", ".join(previous.commands) or "(none)")
        msgs = list(messages) + [
            {"role": "assistant", "content": previous.raw_replies[-1] if previous.raw_replies else ""},
            {"role": "user", "content": note},
        ]
        return self._run(msgs, "regenerate", task_id, repeat_id, step, sample_idx, temperature, allow_repair=False)
```

## MEMORY_SYSTEM

```text
Maintain a household agent's memory using only the supplied visible feedback.
Return one JSON object with only operations, a list of incremental edits. No commentary.
Use {"operations":[]} only when there is no supported change, including observation timestamps.
Use native JSON values, not value_json or encoded JSON strings.
Use JSON Pointer paths, not dotted paths: {"op":"set","path":"/holding","value":null}.

ADDRESSING AND EDITS
The current memory defines the schema. Use the supplied path index to find existing
searched entries by location and subgoals by id/kind. Array indices start at 0; an entity's
number and the prose Plan's numbering are NOT array indices. Do not sort or reorder arrays.
set replaces an existing field or array item. A new object may be created by setting
/objects/<exact instance name> to a COMPLETE {location,states,last_seen,source} record first.
append adds ONE value to an existing list. A new searched location requires append to
/searched with a complete record. If that location already exists, edit its existing
/searched/<index> fields; NEVER append a second record for the same location.
Do not set/remove /objects, /searched, /subgoals or /failures as whole collections.
schema_version is immutable. at and holding can only be set, never appended or removed.
Setting /objects/<name>/states or /searched/<index>/found to an updated list is allowed.
For subgoals, only set /subgoals/<index>/status, /object or /instance; id/kind/name/order
are immutable. Never replace an entire subgoal item. Do not add arbitrary fields.
remove deletes the value AT an existing path and has NO value key. To remove a list value,
locate its zero-based index, e.g. {"op":"remove","path":"/searched/0/found/1"}.
List deletions shift later indices: remove from highest index first, or set the revised list.
Each edit is validated in order and an invalid edit is discarded independently. Do not
delete required fields or rely on a later edit to make an invalid intermediate state valid.
Preserve unrelated records. Timestamps are integers no greater than the current step.

OBSERVED FACTS
Task and Plan describe goals, not current facts. An attempted command is not proof of
success. Use previous memory and actual feedback only; no hidden state is available.
Use exact lowercase entity names with numbers. Unknown object location is null;
held object location is hand. holding=null means empty hands, not an empty container.
Set at from explicit arrival/location feedback; opening an accessible adjacent container
does not itself move the agent. Do not infer unseen contents from facing closed drawers.
Object states contain only confirmed clean/hot/cool/on facts (cool, never cold).
Empty states means unknown, not clean. Preserve earlier confirmed states when taking or
moving. Replace hot with cool on cooling, and cool with hot on heating; never keep both.
Set last_seen=current step and source=feedback for the facts confirmed this step.
searched records require location,step,observed_inside,opened,found,last_placed_step.
opened is true/false only when known, otherwise null, including non-openable surfaces.
Only a full contents listing, including an empty listing, establishes observed_inside=true
and refreshes step/found. Arriving at a closed container does not search its interior.
For a new closed-container entry initialize observed_inside=false, found=[], step=current
step; do not clear prior search history when revisiting or closing an existing container.
An empty listing does not mean missing objects ceased to exist; their old location may
become unknown. Do not invent unseen object locations or states.
Keep each location's last_placed_step; change it only on a successful placement there.
For EVERY feedback, check location and contents separately. Explicit arrival requires
recording at even when the container is closed or no target was found. A full contents
listing requires a searched record and current step, even for an empty sinkbasin or a
countertop containing only non-target objects. These records track exploration, not
just successful target discoveries. A non-openable surface can be searched without opening.
If its location is absent from the path index, append the complete record to /searched;
set /searched/<list length> does NOT create it. If present, edit that existing record
and preserve last_placed_step. Do not return empty operations for new arrival/contents
facts. Re-observing contents refreshes the observation step even if the contents agree.
On successful take: set holding and object location=hand, remove it from found, record
the take subgoal, and reset a completed place subgoal for that object to todo if retrieved.
On successful move: clear holding, set the object's destination, update found and set
last_placed_step=current step, even for unrelated objects. Preserve the last search step.

SUBGOAL EVIDENCE
Match the subgoal's id/kind/object, not its position in the prose Plan. Mark find after
seeing the target and take after successfully taking it. Taking, inventory or placing an
object does NOT complete clean/heat/cool. Mark processing done only after feedback confirms
the corresponding successful processing of that target; also update its corresponding
object state. Otherwise keep an unconfirmed processing goal todo. Never advance all goals
because one action succeeded, or infer clean from the wording 'put a clean ...'.
Mark place done only after successful placement of the correct target at the required
destination, with the required processing state confirmed. Bind object to the object and
instance to the destination/tool, not vice versa. Reset a heat/cool goal when later opposite
processing invalidates it. For two-object tasks bind both place goals to the first actual
destination and use two distinct objects. inspect_light requires using the target lamp
while holding the target object; merely finding the lamp does not complete it.
Nothing happens / explicit inability is an action failure: keep world beliefs and subgoals
unchanged and append {command,step,condition} using the actual supplied Command.
A successful search with no target found is NOT an action failure; do not append it to failures.

SYNTAX EXAMPLES (illustrative indices; use the CURRENT path index for this update)
NEW SURFACE EXAMPLE: at step 3, feedback is 'You arrive at countertop 4. On the
countertop 4, you see a mug 7.' Neither countertop 4 nor mug 7 is stored yet:
{"operations":[{"op":"set","path":"/at","value":"countertop 4"},
{"op":"append","path":"/searched","value":{"location":"countertop 4","step":3,
"observed_inside":true,"opened":null,"found":["mug 7"],"last_placed_step":null}},
{"op":"set","path":"/objects/mug 7","value":{"location":"countertop 4",
"states":[],"last_seen":3,"source":"feedback"}}]}
EMPTY SURFACE EXAMPLE: at step 5, feedback is 'You arrive at sinkbasin 2. On the
sinkbasin 2, you see nothing.' This location is not stored yet, even if holding an object:
{"operations":[{"op":"set","path":"/at","value":"sinkbasin 2"},
{"op":"append","path":"/searched","value":{"location":"sinkbasin 2","step":5,
"observed_inside":true,"opened":null,"found":[],"last_placed_step":null}}]}
The empty listing is useful search evidence. Do not clear holding or record a failure.
NEW CLOSED CONTAINER EXAMPLE: at step 6, feedback is 'You arrive at cabinet 7.
The cabinet 7 is closed.' This location is absent from the path index:
{"operations":[{"op":"set","path":"/at","value":"cabinet 7"},
{"op":"append","path":"/searched","value":{"location":"cabinet 7","step":6,
"observed_inside":false,"opened":false,"found":[],"last_placed_step":null}}]}
Here found=[] is not proof of an empty interior; observed_inside remains false.
These independent examples illustrate location/search edits; update object facts and
subgoals too when the actual feedback supplies evidence. Use the actual current step.
If cabinet 7 is /searched/0, opening it with an empty listing can update:
{"operations":[{"op":"set","path":"/searched/0/opened","value":true},
{"op":"set","path":"/searched/0/observed_inside","value":true},
{"op":"set","path":"/searched/0/found","value":[]},
{"op":"set","path":"/searched/0/step","value":4}]}
At step 4, use 4 above; at another step use that step. Preserve last_placed_step.
Feedback 'You pick up the mug 7 from the countertop 4.' confirms taking only. If its
states was [] and clean1 was todo, keep both unchanged. A later successful cleaning
feedback permits recording clean in states and setting clean1 to done at its mapped path.

```

## build_memory_messages

```text
def build_memory_messages(task, plan, memory, step, command, feedback, *, prompt_version=MEMORY_PROMPT_VERSION):
    """Public-feedback prompt with explicit operation/addressing instructions."""
    if prompt_version == "memory-p6":
        return [
            {"role": "system", "content": _memory_system(prompt_version)},
            {"role": "user", "content": build_path_record_message(
                task, plan.plan_line, memory, step, command, feedback)},
        ]
    messages = [{"role": "system", "content": _memory_system(prompt_version)}, {"role": "user", "content":
             f"Task: {task}\nPlan: {plan.plan_line}\nPrevious full memory:\n" +
             json.dumps(memory, ensure_ascii=False) +
             "\nCurrent path index (derived only from the memory above):\n" +
             json.dumps(memory_path_index(memory), ensure_ascii=False) +
             f"\nStep {step}\nCommand: {command}\nFeedback: {feedback}\nReturn JSON operations."}]
    if prompt_version == "memory-p5":
        messages[1]["content"] = ("Task constraints (JSON):\n" +
                                  json.dumps(plan.task_spec.to_dict(), ensure_ascii=False) +
                                  "\n" + messages[1]["content"])
    return messages
```
