"""独立真实验证候选：一次模型响应，仅调用既有草案做结构转换。

不注册正式记忆版本，不调用 M5 或 checked_update；语义判断全部由模型作出。
"""
from copy import deepcopy

from agent.llm_client import ContentFilterError, InfraFailure
from agent.memory_contract import validate_memory
from agent.memory_input import build_path_record_message
from agent.memory_ports import MemoryUpdate
from analysis.memory_delta_draft import convert_delta

VERSION = "memory-delta-candidate-v1"

SYSTEM = """Update memory-v1 using only the supplied task, previous memory and public feedback.
Return one JSON object, no prose:
{"schema_version":"memory-delta-draft-v1","fact_delta":[],"goal_delta":[]}
Root keys must be exactly these three. Use native JSON values, not encoded JSON strings.
Separate observed world edits (fact_delta) from task-progress edits (goal_delta).
First check the current feedback for ALL supported fact changes; then evaluate goals.
The task and plan specify desired outcomes, not facts. A command alone proves no success.

FACT SYNTAX
Each fact entry has record, path, op and its selector below. set/append requires value;
remove forbids value. No other entry keys. path is a relative JSON Pointer: "" means the
whole record; "/" means its empty-name extension field. Escape ~ as ~0 and / as ~1.
record=root: no selector; path is only /at or /holding.
record=object: key is the exact object instance; path addresses its fields.
record=searched: key is the exact existing location text; path addresses its fields.
record=searched_list: no selector; path=""; append ONE COMPLETE new searched record.
record=failure: index is the zero-based existing failure index; path addresses its fields.
record=failures_list: no selector; path=""; append ONE {command,step,condition} record.
set replaces a field/item; append adds one list value; remove deletes an existing value.
New objects need set with path="" and complete {location,states,last_seen,source}.
New searched locations MUST append a complete record to searched_list. Existing locations
must use searched/key and field edits; never append duplicates. Required searched fields:
location,step,observed_inside,opened,found,last_placed_step. Never invent defaults for known
history. Never set/remove root collections objects/searched/subgoals/failures or remove required
fields. List-valued fields such as states/found may be set. Do not add fields.
List indices are zero-based, never entity numbers. Removing shifts indices; remove from
highest index first or set the revised list. /00 is not an array index.
Entries execute fact_delta in order, then goal_delta in order. Each invalid edit is discarded
independently; later addressing sees only accepted earlier edits. Do not rely on a later
edit to repair an invalid intermediate state. Timestamps are integers <= current step.

GOAL SYNTAX AND EVIDENCE
Each goal entry is {"id":"<existing id>","field":"status|object|instance","value":...,
"evidence":[...]}: one field per entry. Only id,field,value are required; evidence is optional.
Use exact existing IDs from memory, not plan numbering. Never replace, add, delete or reorder
goals or change id/kind/name. status is todo/done; object and instance are exact instance text
or null. object binds the target; instance binds its tool/destination where applicable.
Supply short references for proposed goal changes:
{"source":"task","quote":"short exact task text"} or
{"source":"feedback","quote":"short exact feedback text"} or
{"source":"memory","path":"/subgoals/0/object"}.
Memory references address the ORIGINAL memory, not newly generated edits. Evidence is only
recorded; it is not a semantic filter or automatic correction. You must assess whether the
reference really supports the field. Do not add explanations outside the envelope.

WORLD FACTS: COVERAGE AND HISTORY
Use exact lowercase entity names with numbers. Cup and Mug are distinct types; record
non-target objects too, without turning them into target achievements.
Explicit arrival/location feedback updates at. Opening a nearby container does not imply
arrival. Successful open/close always updates opened=true/false, even without a listing.
No interior listing means no new interior evidence: preserve prior observed_inside, found,
search step and last_placed_step when closing, revisiting, or processing with a tool.
A complete contents listing, including empty, sets observed_inside=true, refreshes search
step and found, and records all listed objects with current last_seen/source=feedback.
Non-openable surfaces have opened=null. For a NEW closed container use observed_inside=false,
opened=false,found=[],step=current and last_placed_step=null; these are not an empty search.
Missing previously listed objects may become location=null; never invent their destinations.
Object location=null means unknown, hand means held. holding=null means empty hands.
On successful take: set holding, object location=hand and current observation metadata,
remove that object from its source found while preserving other contents and search history.
On successful move: clear holding, set object destination/current metadata, add it to the
destination found without duplicates, set last_placed_step=current; preserve search step
and observed_inside. These changes also apply when the moved object is the wrong task type.
On successful clean/heat/cool: update that object's states/current metadata. Keep confirmed
unrelated states, replace hot with cool or cool with hot; never both. Allowed known states:
clean,hot,cool,on. [] means unknown. Processing is not a new contents listing: retain tool
search history and openness unless feedback explicitly changes them. Preserve other objects.
Explicit failure/Nothing happens does not prove effects: preserve world facts and append
the actual command, current step and concise feedback condition to failures. A successful
empty search is not failure. Check every supported fact even if no target was found.

GOAL PROGRESS AND RECOVERY
Match the exact task object type: a mug cannot satisfy a cup task. Assess old bindings too.
If an existing goal binds the wrong task type, decide from public task/memory evidence to
clear its object/instance to null and status to todo; world facts about that object remain.
Do not clear valid history merely because hands are now empty or a target is out of view.
Find requires seeing the target; take requires successful taking. Neither completes
clean/heat/cool. Processing done requires confirmed processing of that target; bind its
tool instance. Place done requires successful placement of the correct target at the
required destination with required processing confirmed. Bind destination instance.
Once a target was taken, passive sightings of another same-type object do not switch it.
A successful take of a different correct target can switch the phase: retain old world facts,
reset that phase's processing progress/tool, and do not transfer old states to the new object.
Re-taking the SAME target retains confirmed processing; retrieving a placed target resets
its place goal to todo. Opposite processing invalidates an earlier heat/cool achievement.
Two-object tasks require distinct targets and the same actual destination; preserve the
completed first phase. inspect_light requires using the appropriate lamp while holding
the target, not merely seeing a lamp. Never advance unrelated goals after one success.

SYNTAX EXAMPLE (independent names; use the actual current input):
At step 4, arrival lists plate 83 on shelf 91, neither stored, in a plate task:
{"schema_version":"memory-delta-draft-v1","fact_delta":[
{"record":"root","path":"/at","op":"set","value":"shelf 91"},
{"record":"searched_list","path":"","op":"append","value":{"location":"shelf 91","step":4,
"observed_inside":true,"opened":null,"found":["plate 83"],"last_placed_step":null}},
{"record":"object","key":"plate 83","path":"","op":"set","value":{"location":"shelf 91",
"states":[],"last_seen":4,"source":"feedback"}}],"goal_delta":[
{"id":"find1","field":"object","value":"plate 83","evidence":[{"source":"feedback","quote":"plate 83"}]},
{"id":"find1","field":"status","value":"done","evidence":[{"source":"feedback","quote":"plate 83"}]}]}
For an existing drawer 92, a confirmed close fact entry is
{"record":"searched","key":"drawer 92","path":"/opened","op":"set","value":false}.
Do not clear its other fields. Use empty deltas only if no supported change is needed.
Output is limited to 1024 tokens: use concise edits and short evidence, not repeated prose.
"""


def build_candidate_messages(task, plan, memory, step, command, feedback):
    """用户段逐字复用 p6；系统段单独版本化，不附带断言或隐藏信息。"""
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": build_path_record_message(
            task, plan.plan_line, memory, step, command, feedback)},
    ]


def update_candidate(llm, memory, *, task, plan, command, feedback, step,
                     task_id, repeat_id) -> MemoryUpdate:
    """一且仅一次客户端调用；不做内容重试、语义过滤、补写或后端注册。"""
    validate_memory(memory)
    if type(step) is not int or step < 0:
        raise ValueError("step必须是非负整数")
    messages = build_candidate_messages(task, plan, memory, step, command, feedback)
    diagnostics = {"prompt_version": VERSION, "raw_content": None, "raw_delta": None,
                   "conversion": None}
    try:
        # 与 p6 同参数：输出上限、温度、JSON 模式及传输重试均沿用 B 客户端。
        response = llm.chat(messages, purpose="memory_update", task_id=task_id,
                            repeat_id=repeat_id, step=step)
    except (InfraFailure, ContentFilterError) as exc:
        log = {**deepcopy(exc.log), "purpose": "memory_update", "usage_unknown": True}
        return MemoryUpdate(deepcopy(memory), [log], True, exc.category,
                            diagnostics=diagnostics)
    calls = [deepcopy(response.log)]
    diagnostics.update(raw_content=response.content, raw_delta=deepcopy(response.parsed),
                       parse_error=response.parse_error)
    if response.truncated:
        return MemoryUpdate(deepcopy(memory), calls, True, "length", diagnostics=diagnostics)
    if response.parse_error:
        return MemoryUpdate(deepcopy(memory), calls, True, "parse_error",
                            diagnostics=diagnostics)
    conversion = convert_delta(memory, response.parsed, step=step)
    diagnostics["conversion"] = deepcopy(conversion)
    # 封套失败与条目拒绝分开；拒绝记录不能在实验评分时遗漏。
    rejected = [
        {**deepcopy(entry), "stage": stage}
        for stage, key in (("conversion", "conversion_rejections"),
                           ("patch", "patch_rejections"))
        for entry in conversion[key]
    ]
    return MemoryUpdate(
        conversion["memory"], calls, conversion["failed"], conversion["reason"],
        illegal_operations=rejected, diagnostics=diagnostics,
    )
