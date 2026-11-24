"""C: real M5 feedback-rule and M4 model-patch backends for memory-v1."""
from copy import deepcopy
import json

from agent.llm_client import InfraFailure, ContentFilterError
from agent.memory_contract import empty_memory, validate_memory
from agent.memory_patch import apply_operations
from agent.memory_ports import MemoryUpdate
from agent.memory_render import render_memory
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


def memory_path_index(memory):
    """Addresses derived solely from existing memory; no factual correction."""
    return {
        "searched": {entry["location"]: f"/searched/{i}"
                     for i, entry in enumerate(memory["searched"])},
        "subgoals": {goal["id"]: {"path": f"/subgoals/{i}", "kind": goal["kind"]}
                     for i, goal in enumerate(memory["subgoals"])},
    }


def build_memory_messages(task, plan, memory, step, command, feedback):
    """Public-feedback prompt with explicit operation/addressing instructions."""
    return [{"role": "system", "content": MEMORY_SYSTEM}, {"role": "user", "content":
             f"Task: {task}\nPlan: {plan.plan_line}\nPrevious full memory:\n" +
             json.dumps(memory, ensure_ascii=False) +
             "\nCurrent path index (derived only from the memory above):\n" +
             json.dumps(memory_path_index(memory), ensure_ascii=False) +
             f"\nStep {step}\nCommand: {command}\nFeedback: {feedback}\nReturn JSON operations."}]


class RuleMemory:
    mode = "M5"

    def initialize(self, *, task, plan, initial_observation):
        memory = empty_memory(plan.subgoals)
        return apply_feedback(memory, plan=plan, command="look", feedback=initial_observation,
                              step=0, initial=True)[0]

    def update(self, memory, *, task, plan, command, feedback, step, task_id, repeat_id):
        updated, diagnostic = apply_feedback(memory, plan=plan, command=command, feedback=feedback, step=step)
        result = MemoryUpdate(updated)
        # Structured parser diagnostics do not masquerade as model failures.
        result.diagnostics = diagnostic
        return result

    render_memory = staticmethod(render_memory)


class ModelMemory(RuleMemory):
    mode = "M4"

    def __init__(self, llm):
        self.llm = llm

    def update(self, memory, *, task, plan, command, feedback, step, task_id, repeat_id):
        validate_memory(memory)
        messages = build_memory_messages(task, plan, memory, step, command, feedback)
        diagnostic = {"prompt_version": MEMORY_PROMPT_VERSION}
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
        result.diagnostics = {"prompt_version": MEMORY_PROMPT_VERSION,
                              "operations_proposed": len(parsed["operations"]),
                              "operations_applied": len(parsed["operations"]) - len(rejected)}
        return result


def create_memory_backend(mode, llm):
    if mode == "M5":
        return RuleMemory()
    if mode == "M4":
        if llm is None:
            raise ValueError("M4 requires B's model client")
        return ModelMemory(llm)
    raise ValueError("mode must be M4 or M5")
