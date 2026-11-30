"""v2独立候选：完整实例字段、显式三字段目标及公开实体目录。

只作响应结构转换；不注册正式M4，不调用M5，不纠正模型语义。
"""
from copy import deepcopy
import json

from agent.llm_client import ContentFilterError, InfraFailure
from agent.memory_contract import entity_type, validate_memory
from agent.memory_input import build_path_record_message
from agent.memory_ports import MemoryUpdate
from analysis.memory_delta_draft_v2 import convert_delta_v2

VERSION = "memory-delta-candidate-v2"

SYSTEM = """Update memory-v1 using only the supplied task, previous memory and public feedback.
Return one JSON object, no prose:
{"schema_version":"memory-delta-draft-v2","fact_delta":[],"goal_delta":[]}
Root keys must be exactly these three. Use native JSON values, not encoded JSON strings.
Separate observed world edits (fact_delta) from task-progress edits (goal_delta).
First check the current feedback for ALL supported fact changes; then evaluate goals.
The task and plan specify desired outcomes, not facts. A command alone proves no success.

FACT SYNTAX
Each fact entry has record, path, value and its selector below. value is required.
There is NO op key. No other entry keys. path is a relative JSON Pointer: "" means the
whole record; "/" means its empty-name extension field. Escape ~ as ~0 and / as ~1.
record=root: no selector; path is only /at or /holding; sets the supplied value.
record=object: key is the exact object instance; path addresses its fields; sets the value.
record=searched: key is the exact existing location text; path addresses its fields; sets it.
record=searched_list: no selector; path=""; appends ONE COMPLETE new searched record as value.
record=failure: index is the zero-based existing failure index; path addresses fields; sets it.
record=failures_list: no selector; path=""; appends ONE {command,step,condition} record as value.
New objects use object/key with path="" and complete {location,states,last_seen,source}.
New searched locations MUST use searched_list. Existing locations must use searched/key and
field edits; never append duplicates. Required searched fields: location,step,observed_inside,
opened,found,last_placed_step. Never invent defaults for known history. Never set root
collections objects/searched/subgoals/failures. Do not add fields or delete records/fields.
For found/states changes, supply the FINAL COMPLETE list as value, preserving its other
members where appropriate. This format has no remove or member-append action; the adapter
never removes, merges, deduplicates or supplies members for you. /00 is not an array index.
Entries execute fact_delta in order, then goal_delta in order. Each invalid atomic edit is
discarded independently; later addressing sees only accepted earlier edits. Do not rely on
a later edit to repair an invalid intermediate state. Timestamps are integers <= current step.

GOAL SYNTAX AND EVIDENCE
Each goal entry is {"goal_id":"<existing id>","target_instance":...,
"tool_or_destination_instance":...,"status":"todo|done","evidence":[...]}.
All four non-evidence keys are required together; evidence is optional. No other keys.
Use exact existing IDs from memory, not plan numbering. Never replace, add, delete or reorder
goals or change id/kind/name. One entry specifies all three values, even unchanged ones.
target_instance maps to the goal's object; tool_or_destination_instance maps to its instance.
They are full instance text with a number, such as "plate 83", or null; status is todo/done.
The public task_spec.object_type is a TYPE/class name, not an instance. Never copy that type
name into target_instance. Without evidence identifying a concrete instance, use null.
The entity_directory lists literal instances/types already in memory, including non-target
and possibly wrong bindings. It is reference material, NOT an allowlist or target decision.
A new instance named in current feedback may be used even when absent from the directory.
A complete goal entry expands in target_instance, tool_or_destination_instance, status order;
these are independently validated atomic edits, not a transaction or semantic correction.
Supply short references for proposed goal changes, once per complete goal entry:
{"source":"task","quote":"short exact task text"} or
{"source":"feedback","quote":"short exact feedback text"} or
{"source":"memory","path":"/subgoals/0/object"}.
Memory references address the ORIGINAL memory, not newly generated edits. Evidence is only
recorded; it is not a semantic filter or automatic correction. You must assess whether the
reference really supports the fields. Do not add explanations outside the envelope.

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
{"schema_version":"memory-delta-draft-v2","fact_delta":[
{"record":"root","path":"/at","value":"shelf 91"},
{"record":"searched_list","path":"","value":{"location":"shelf 91","step":4,
"observed_inside":true,"opened":null,"found":["plate 83"],"last_placed_step":null}},
{"record":"object","key":"plate 83","path":"","value":{"location":"shelf 91",
"states":[],"last_seen":4,"source":"feedback"}}],"goal_delta":[
{"goal_id":"find1","target_instance":"plate 83","tool_or_destination_instance":null,
"status":"done","evidence":[{"source":"feedback","quote":"plate 83"}]}]}
For an existing drawer 92, a confirmed close fact entry is
{"record":"searched","key":"drawer 92","path":"/opened","value":false}.
Do not clear its other fields. Use empty deltas only if no supported change is needed.
Output is limited to 1024 tokens: use concise edits and short evidence, not repeated prose.
"""


def _entity_directory(memory):
    """从指定原记忆字段摘出字面实例，不读取反馈、不按任务类型筛选。"""
    names = [memory.get("at"), memory.get("holding"), *memory["objects"]]
    names.extend(record.get("location") for record in memory["objects"].values())
    for record in memory["searched"]:
        names.append(record["location"])
        names.extend(record["found"])
    for record in memory["subgoals"]:
        names.extend((record["object"], record["instance"]))
    instances = sorted({name for name in names if entity_type(name) is not None})
    return [{"instance": name, "entity_type": entity_type(name)} for name in instances]


def build_candidate_messages(task, plan, memory, step, command, feedback):
    """保留p6完整公开输入，另附公开TaskSpec和未过滤的记忆实体目录。"""
    public = {"task_spec": plan.task_spec.to_dict(),
              "entity_directory": _entity_directory(memory)}
    user = build_path_record_message(task, plan.plan_line, memory, step, command, feedback)
    user += "\n\nPUBLIC TASK SPEC AND MEMORY ENTITY DIRECTORY\n"
    user += json.dumps(public, ensure_ascii=False, separators=(",", ":"))
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]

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
    conversion = convert_delta_v2(memory, response.parsed, step=step)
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
