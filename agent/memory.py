"""C: real M5 feedback-rule and M4 model-patch backends for memory-v1."""
from copy import deepcopy
import json

from agent.llm_client import InfraFailure, ContentFilterError
from agent.memory_contract import empty_memory, validate_memory
from agent.memory_input import build_path_record_message
from agent.memory_patch import apply_operations
from agent.memory_prompt_p5 import MEMORY_SYSTEM_P5
from agent.memory_ports import MemoryUpdate
from agent.memory_render import render_memory, RENDERER_VERSIONS
from agent.memory_rules import apply_feedback

MEMORY_PROMPT_VERSION = "memory-p3"
MEMORY_SYSTEM = """Maintain a household agent's memory using only the supplied visible feedback.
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
"""


# B 的公共 p3 与 C 的 memory-p3/p4 独立，原 p3 文本完整保留。
MEMORY_PROMPT_VERSIONS = ("memory-p3", "memory-p4", "memory-p5", "memory-p6")
MEMORY_RENDERER_VERSIONS = RENDERER_VERSIONS
MEMORY_SYSTEM_P4 = MEMORY_SYSTEM + r"""
TARGET BINDING AND COHERENT UPDATES
Match the exact task object type before completing a target subgoal: mug is not cup,
pan is not pot, and pencil is not pen. Preserve other objects as exploration evidence.
Once a phase's take goal is done, merely seeing another object of that type must NOT
replace its find/take/processing target. Still record the newly observed object and
contents normally. The second phase of a two-object task selects its own distinct target.
A later successful take can explicitly select a different target. Rebind that phase's
find/take goals to it. If a clean/heat/cool goal was bound to a DIFFERENT object, set that
processing goal to todo, bind the new object, and clear its instance. Do not transfer the
old object's processing progress or states. Preserve the old object's known state.
Re-taking the SAME object preserves its confirmed processing state and progress; only
contrary feedback invalidates it. A placement goal retrieved from completion becomes todo.
After a successful take, update holding, location=hand, last_seen/source and source found
membership together. After placement, clear holding, set destination, update destination
found/last_placed_step while preserving its last search step. After successful processing,
update the object's state and observation metadata plus the matching subgoal/tool binding.
Check each supported effect; an attempted or failed command proves none of these successes.
No content listing means no new interior facts. No model confidence score is evidence.

SWITCH TARGET EXAMPLE (illustrative indices; use the supplied current path index):
At step 7, feedback is 'You pick up the cup 2 from the countertop 1.' Holding was null.
Cup 1 was heated and then put aside; its record has location=microwave 1 and states=[hot].
Cup 2 already has a record at countertop 1 with states=[]. /searched/0 is countertop 1,
last searched at step 6 with found=[cup 2]. Goals /subgoals/0, /1, /2 are find1, take1,
heat1, all done for cup 1; heat1's instance is microwave 1. place1 is still todo.
{"operations":[{"op":"set","path":"/holding","value":"cup 2"},
{"op":"set","path":"/objects/cup 2/location","value":"hand"},
{"op":"set","path":"/objects/cup 2/last_seen","value":7},
{"op":"set","path":"/objects/cup 2/source","value":"feedback"},
{"op":"set","path":"/searched/0/found","value":[]},
{"op":"set","path":"/subgoals/0/status","value":"done"},
{"op":"set","path":"/subgoals/0/object","value":"cup 2"},
{"op":"set","path":"/subgoals/0/instance","value":null},
{"op":"set","path":"/subgoals/1/status","value":"done"},
{"op":"set","path":"/subgoals/1/object","value":"cup 2"},
{"op":"set","path":"/subgoals/1/instance","value":null},
{"op":"set","path":"/subgoals/2/status","value":"todo"},
{"op":"set","path":"/subgoals/2/object","value":"cup 2"},
{"op":"set","path":"/subgoals/2/instance","value":null}]}
If feedback only listed cup 2 while cup 1 was already the taken target, record that
observation without rebinding these goals. If cup 1 itself were retrieved, preserve its
heat1 progress and hot state. These alternatives are not additional edits to this example.
"""


def _memory_system(prompt_version):
    if prompt_version not in MEMORY_PROMPT_VERSIONS:
        raise ValueError(f"Unknown memory prompt version: {prompt_version}")
    if prompt_version == "memory-p5":
        return MEMORY_SYSTEM_P5
    return MEMORY_SYSTEM if prompt_version in {"memory-p3", "memory-p6"} else MEMORY_SYSTEM_P4


def memory_path_index(memory):
    """Addresses derived solely from existing memory; no factual correction."""
    return {
        "searched": {entry["location"]: f"/searched/{i}"
                     for i, entry in enumerate(memory["searched"])},
        "subgoals": {goal["id"]: {"path": f"/subgoals/{i}", "kind": goal["kind"]}
                     for i, goal in enumerate(memory["subgoals"])},
    }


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


class RuleMemory:
    mode = "M5"
    prompt_version = None

    def __init__(self, *, renderer_version="memory-render-v1", omit=()):
        if renderer_version not in MEMORY_RENDERER_VERSIONS:
            raise ValueError(f"Unknown memory renderer version: {renderer_version}")
        if not set(omit) <= {"searched", "failures"}:
            raise ValueError("Only searched/failures view ablations are supported")
        self.renderer_version = renderer_version
        self.omit = tuple(omit)
        self.task_spec = None

    def initialize(self, *, task, plan, initial_observation):
        self.task_spec = plan.task_spec
        memory = empty_memory(plan.subgoals)
        return apply_feedback(memory, plan=plan, command="look", feedback=initial_observation,
                              step=0, initial=True)[0]

    def update(self, memory, *, task, plan, command, feedback, step, task_id, repeat_id):
        self.task_spec = plan.task_spec
        updated, diagnostic = apply_feedback(memory, plan=plan, command=command, feedback=feedback, step=step)
        result = MemoryUpdate(updated)
        # Structured parser diagnostics do not masquerade as model failures.
        result.diagnostics = diagnostic
        return result

    def render_memory(self, memory, budget_tokens=None, fmt="json", count=len):
        return render_memory(memory, budget_tokens, fmt, count, omit=self.omit,
                             renderer_version=self.renderer_version, task_spec=self.task_spec)


class ModelMemory(RuleMemory):
    mode = "M4"

    def __init__(self, llm, *, prompt_version=MEMORY_PROMPT_VERSION,
                 renderer_version="memory-render-v1", omit=()):
        _memory_system(prompt_version)
        super().__init__(renderer_version=renderer_version, omit=omit)
        self.prompt_version = prompt_version
        self.llm = llm

    def update(self, memory, *, task, plan, command, feedback, step, task_id, repeat_id):
        validate_memory(memory)
        self.task_spec = plan.task_spec
        messages = build_memory_messages(task, plan, memory, step, command, feedback,
                                         prompt_version=self.prompt_version)
        diagnostic = {"prompt_version": self.prompt_version}
        try:
            response = self.llm.chat(messages, purpose="memory_update", task_id=task_id,
                                     repeat_id=repeat_id, step=step)
        except (InfraFailure, ContentFilterError) as exc:
            log = {**exc.log, "purpose": "memory_update", "usage_unknown": True}
            return MemoryUpdate(deepcopy(memory), [log], True, exc.category, diagnostics=diagnostic)
        calls = [response.log]
        if response.truncated:
            return MemoryUpdate(deepcopy(memory), calls, True, "length", diagnostics=diagnostic)
        parsed = response.parsed
        if response.parse_error or not isinstance(parsed, dict) or set(parsed) != {"operations"} or not isinstance(parsed["operations"], list):
            return MemoryUpdate(deepcopy(memory), calls, True, "invalid_operations_envelope", diagnostics=diagnostic)
        updated, rejected = apply_operations(memory, parsed["operations"], step=step)
        result = MemoryUpdate(updated, calls, illegal_operations=rejected)
        result.diagnostics = {"prompt_version": self.prompt_version,
                              "operations_proposed": len(parsed["operations"]),
                              "operations_applied": len(parsed["operations"]) - len(rejected)}
        return result


def create_memory_backend(mode, llm, *, prompt_version=MEMORY_PROMPT_VERSION,
                          renderer_version="memory-render-v1", omit=()):
    _memory_system(prompt_version)
    if mode == "M5":
        return RuleMemory(renderer_version=renderer_version, omit=omit)
    if mode == "M4":
        if llm is None:
            raise ValueError("M4 requires B's model client")
        return ModelMemory(llm, prompt_version=prompt_version, renderer_version=renderer_version, omit=omit)
    raise ValueError("mode must be M4 or M5")
