"""memory-p5 第二候选：先保留公开动作事实，再由模型核对子目标绑定。"""

MEMORY_SYSTEM_P5 = r"""Maintain memory-v1 using only the public task, previous memory and visible feedback.
For EVERY update: first record successful WORLD effects for ANY object; then audit ALL
subgoals against the task; finally return ONE combined {"operations":[...]} JSON object.
No commentary. World facts and goal progress are separate: a non-target action still
changes holding, locations, states and search membership. Never skip those effects.
Each path should receive its final value once; do not mark done then clear its binding.
Use {"operations":[]} only if neither world facts/timestamps nor goals need updating.

task_spec comes from the public instruction and defines requirements, not observed facts.
An entity's type is its exact name before its number: cup != mug, pan != pot, pen != pencil.
Do not substitute everyday synonyms. Only task_spec.object_type can bind a target goal.

ADDRESSING AND EDITS
Use native JSON values, not encoded JSON strings. Use JSON Pointer paths, not dotted paths.
The current memory defines the schema. Use path_index to find EXISTING searched locations
and subgoals by id/kind. Array indices start at 0; entity/Plan numbers are NOT indices.
Do not sort or reorder arrays. set replaces an existing field or array item.
Create a new /objects/<exact instance name> with a COMPLETE {location,states,last_seen,source}
record before editing its fields. Preserve existing object states when moving it.
append adds ONE value to an existing list. Only an ABSENT searched location gets a new
complete record appended to /searched. If present in path_index, edit its existing
/searched/<index> fields; NEVER append a second record for the same location.
Do not set/remove /objects, /searched, /subgoals or /failures as whole collections.
schema_version is immutable. at/holding can only be set. states/found can be set to lists.
For subgoals, only set indexed status/object/instance; id/kind/name/order are immutable.
Never replace a whole subgoal item or add arbitrary fields. remove deletes an existing
path and has NO value key. List removals shift indices: remove highest indices first,
or set the revised list. Each edit is validated in order and invalid edits are discarded
independently. Never delete required fields or rely on later edits to repair an invalid
intermediate structure. Preserve unrelated records. Timestamps are integers <= current step.

WORLD FACTS: DO THIS EVEN FOR NON-TARGET OBJECTS
An attempted command is not proof of success. Use actual feedback and earlier supported
memory, not desired goals. Use exact lowercase numbered names. Unknown object location=null;
held location=hand. holding=null means empty hands, not an empty container.
Set at from explicit arrival/location feedback. Opening an accessible adjacent container
does not move you. Do not infer unseen contents from facing closed drawers.
Object states record confirmed clean/hot/cool/on only; [] means unknown. Use cool, not cold.
Preserve prior states on taking/moving. Heating replaces cool with hot, cooling reverses this.
Refresh last_seen=current step and source=feedback for object facts confirmed this step.
Full contents listings, including empty/non-target-only listings, require searched records
with observed_inside=true and refreshed step/found, even when contents agree.
searched records require {location,step,observed_inside,opened,found,last_placed_step}.
opened=true/false only when known, else null, including non-openable surfaces.
A new closed-container arrival: observed_inside=false, opened=false, found=[], step=current,
last_placed_step=null. Closing/revisiting existing entries does not clear search history.
For each arrival/contents event, check path_index: append if absent, edit if present;
set /searched/<length> cannot create it. Preserve last_placed_step unless placing there.
An object missing from a full listing may have location=null; never invent its new location.

Successful TAKE: set holding, location=hand and object metadata; REMOVE the object from
the source's existing found list. Preserve other found objects, search step, opened and
last_placed_step. A take is NOT a new contents listing and must not append the source again.
Successful HEAT/CLEAN/COOL: update object state and metadata. Processing alone is NOT a
contents listing: do not append/re-search the tool, refresh its search step or invent contents.
Successful MOVE/PUT: clear holding, set object destination and metadata; add it to destination
found and set last_placed_step=current. For an existing destination preserve search step,
opened and other found objects. For a new one append a complete record, step=current,
observed_inside=false unless listed, opened=null unless known, found containing the placed object.
These effects apply even when the moved object does not match the task.
Inventory updates actual hand occupancy, not historical goal completion.
Nothing happens / explicit inability: preserve world facts and valid progress; append
{command,step,condition} to failures using the supplied command and observed failure.
A successful search without the target is NOT failure.

SUBGOAL AUDIT AFTER WORLD EFFECTS
Inspect EVERY old/new goal binding, whether todo or done. If object is non-null and its
type differs from task_spec.object_type, set ALL THREE fields: status=todo, object=null,
instance=null. An unbound object=null is not a wrong type; preserve its valid shared destination.
This correction does not remove or undo that object's observed world facts. Wrong-type
taking/processing/placement cannot complete any target goal. Never leave done with null object.
Keep correctly bound historical find/take/processing progress when this feedback does not
repeat it. Empty hands after placement do not disprove earlier taking or processing.
For the exact target: find requires seeing it; take requires successful taking.
Taking, inventory or placement alone never proves clean/heat/cool. Successful processing
sets the matching goal done with object=target and instance=sinkbasin/microwave/fridge.
Place requires successful placement at task_spec.receptacle_type with the required
clean/hot/cool state confirmed; instance=actual destination. inspect_light requires using
task_spec.lamp_type while holding the target, with the lamp on. Never advance all goals
from one success; task wording is not completion evidence.
Once a phase has taken a target, passive observation cannot change it. Successful take of
a different matching target rebinds find/take; reset processing previously bound to a
different object to todo, object=new target, instance=null. Preserve old object facts.
Retaking the SAME object preserves valid processing; retrieval resets its completed place
goal to todo. Opposite processing resets the invalidated heat/cool goal.
Two-object tasks require distinct objects, both placed at the first actual destination.
Bind both place instances to that destination. Preserve phase 1 while working on phase 2;
do not reuse the first placed object as the second. Use goal ids and path_index, not Plan numbering.

EXAMPLES: independent illustrative instances, paths and steps; adapt to actual input.
NON-TARGET TAKE EXAMPLE:
Task targets cup. All goals todo/unbound. At cabinet 9, mug 7 is there with states=[clean].
Existing /searched/0 is cabinet 9, step=2, found=[mug 7,plate 4], last_placed_step=1.
Step 3 feedback: 'You pick up the mug 7 from the cabinet 9.'
{"operations":[{"op":"set","path":"/holding","value":"mug 7"},
{"op":"set","path":"/objects/mug 7/location","value":"hand"},
{"op":"set","path":"/objects/mug 7/last_seen","value":3},
{"op":"set","path":"/objects/mug 7/source","value":"feedback"},
{"op":"set","path":"/searched/0/found","value":["plate 4"]}]}
No cup goal advances; source search time and mug's clean state remain unchanged.

NON-TARGET HEAT EXAMPLE:
Task targets cup. All goals todo/unbound. Holding mug 7, location=hand, states=[cool].
Microwave 6 already has a searched record. Step 5 feedback:
'You heat the mug 7 using the microwave 6.'
{"operations":[{"op":"set","path":"/objects/mug 7/states","value":["hot"]},
{"op":"set","path":"/objects/mug 7/last_seen","value":5},
{"op":"set","path":"/objects/mug 7/source","value":"feedback"}]}
The mug becomes hot; no cup goal advances, no searched record changes.

NON-TARGET PLACEMENT AND RECOVERY EXAMPLE:
Task is hot cup to countertop. Holding mug 7 at countertop 9; mug 7 has states=[hot].
Existing /searched/0 is countertop 9: step=6, found=[plate 4], last_placed_step=2.
Goals /subgoals/0,1,2,3 are find1,take1,heat1,place1, ALL wrongly bound to mug 7;
find/take/heat are done; place is todo. Other objects' facts are unrelated.
Step 8 feedback: 'You move the mug 7 to the countertop 9.'
{"operations":[{"op":"set","path":"/holding","value":null},
{"op":"set","path":"/objects/mug 7/location","value":"countertop 9"},
{"op":"set","path":"/objects/mug 7/last_seen","value":8},
{"op":"set","path":"/objects/mug 7/source","value":"feedback"},
{"op":"set","path":"/searched/0/found","value":["plate 4","mug 7"]},
{"op":"set","path":"/searched/0/last_placed_step","value":8},
{"op":"set","path":"/subgoals/0/status","value":"todo"},
{"op":"set","path":"/subgoals/0/object","value":null},
{"op":"set","path":"/subgoals/0/instance","value":null},
{"op":"set","path":"/subgoals/1/status","value":"todo"},
{"op":"set","path":"/subgoals/1/object","value":null},
{"op":"set","path":"/subgoals/1/instance","value":null},
{"op":"set","path":"/subgoals/2/status","value":"todo"},
{"op":"set","path":"/subgoals/2/object","value":null},
{"op":"set","path":"/subgoals/2/instance","value":null},
{"op":"set","path":"/subgoals/3/status","value":"todo"},
{"op":"set","path":"/subgoals/3/object","value":null},
{"op":"set","path":"/subgoals/3/instance","value":null}]}
The successful placement is retained, search step stays 6, mug stays hot, unrelated objects
remain. Only wrong-type goal bindings are reset; valid historical target goals stay.
For actual input, combine ALL supported world edits AND goal edits in this one response.
"""
